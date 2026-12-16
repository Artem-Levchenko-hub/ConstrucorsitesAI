"""Turn an approved module layout's art direction into durable project images."""

import asyncio
import base64
import json
from collections.abc import Iterator
from io import BytesIO
from typing import Any
from uuid import UUID

import httpx
import structlog
from PIL import Image

from yleum_api.core.config import get_settings
from yleum_api.core.errors import ApiError
from yleum_api.core.redis import get_redis
from yleum_api.schemas.max_module_apps import (
    DesignComment,
    InterfaceActionArt,
    InterfaceArtwork,
    InterfaceImage,
    ModuleInterfaceDesign,
    ModuleInterfaceIdeas,
)
from yleum_api.services import image_resolver
from yleum_api.services.max_content_images import MAX_CONTENT_IMAGE_BYTES

log = structlog.get_logger()
_MODELS = {
    "photo": "flux-3-1-image",
    "illustration": "recraft-v4.1-flash-v2",
    "cutout": "gemini-nano-banana-3",
}
_MAX_IMAGES = 4
_TIMEOUT = 95
type Proposal = ModuleInterfaceDesign | ModuleInterfaceIdeas
type Art = InterfaceArtwork | InterfaceActionArt

IMAGE_INSTRUCTIONS = (
    "Сам решай, нужны ли изображения, на каких экранах и в каких блоках. "
    "Для выразительного редизайна используй генерацию там, где важна фактура, "
    "образ услуги или предмета. Для текста, простых узоров и точечных правок "
    "без новых картинок её не вызывай. Внутрь home_artwork, artwork экрана, "
    "artwork компонента или primary_art можно добавить поле "
    'image: {"kind":"photo","prompt":"описание кадра"}. '
    "kind выбирает модель: photo — FLUX, реалистичное фото, "
    "illustration — Recraft, авторская графика, cutout — Gemini, предмет без фона "
    "(особенно для primary_art, где допустим только cutout). "
    "В каждом prompt до 600 символов укажи сюжет, композицию, свет, цвета и стиль. "
    "Кадр 16:9, центрируй объект с запасом по краям. Без текста, данных людей, "
    "логотипов, ссылок и элементов интерфейса. Обязательно сохрани в том же блоке "
    "shapes как простой запасной рисунок и background для artwork. "
    "Не подменяй фото реальных товаров и работ. Для сохранения картинки из current "
    "оставь её image с ref без изменений. До четырёх разных картинок на весь ответ. "
)


def _artwork(design: ModuleInterfaceDesign) -> Iterator[tuple[str, Art]]:
    for role, layout in design.roles.items():
        if layout.home_artwork:
            yield f"{role}/home", layout.home_artwork
        if layout.primary_art:
            yield f"{role}/primary", layout.primary_art
        for section, screen in layout.screens.items():
            if screen.artwork:
                yield f"{role}/{section}", screen.artwork
        for area_name, area in (("home", layout), *layout.screens.items()):
            for index, component in enumerate(area.components or ()):
                if component.artwork:
                    yield f"{role}/{area_name}/{index}/{component.title}", component.artwork


def project_artwork_urls(design: ModuleInterfaceDesign, project_id: UUID) -> set[str]:
    urls = {art.image.url for _, art in _artwork(design) if art.image}
    if any(url.split("/")[-2] != str(project_id) for url in urls):
        raise ValueError("Изображение принадлежит другому проекту")
    return urls


def validate_image_project(design: ModuleInterfaceDesign, project_id: UUID) -> None:
    project_artwork_urls(design, project_id)


def _png(encoded: str, transparent: bool) -> bytes:
    # Accept only decoded pixels. The storage fallback serves PNG even if WebP is disabled.
    if len(encoded) > (MAX_CONTENT_IMAGE_BYTES + 2) // 3 * 4:
        raise ValueError("Image too large")
    raw = base64.b64decode(encoded, validate=True)
    with Image.open(BytesIO(raw), formats=["JPEG", "PNG", "WEBP"]) as im:
        if im.width * im.height > 4_194_304:
            raise ValueError("Unexpected image resolution")
        im.load()
        out = BytesIO()
        pixels = im.convert("RGBA" if "A" in im.getbands() or "transparency" in im.info else "RGB")
        if transparent:
            if pixels.mode != "RGBA":
                raise ValueError("Missing transparent background")
            low, high = pixels.getchannel("A").getextrema()
            if low == 255 or high == 0:
                raise ValueError("Missing cutout")
        pixels.save(out, "PNG")
        return out.getvalue()


class ImagePlan:
    """Plan during parsing, spend only after validation. Never store provider prompts in a draft."""

    def __init__(
        self, project_id: UUID, request_id: UUID, saved: ModuleInterfaceDesign | None = None,
    ) -> None:
        self.project_id = str(project_id)
        self.request_id = str(request_id)
        self.jobs: dict[str, dict[str, str]] = {}
        self.refs: dict[str, dict[str, str]] = {}
        self.saved = saved
        self.current: ModuleInterfaceDesign | None = None
        settings = get_settings()
        self.enabled = settings.use_image_gen and settings.image_gen_max_unique > 0
        if self.enabled:
            try:
                _, url = image_resolver.image_location(self.project_id, "")
                InterfaceImage(kind="photo", url=url)
            except ValueError:
                self.enabled = False
        self.previous: dict[str, Art] = {}

    def context(self, design: ModuleInterfaceDesign) -> dict[str, Any]:
        self.current = design
        self.previous = dict(_artwork(design))

        def substitute(obj: dict[str, Any]) -> dict[str, Any]:
            # Send only editable sources to the model, not a second copy of the tree.
            if "jsx" in obj and "css" in obj:
                obj.pop("compiled", None)
            if (image := obj.get("image")) and "url" in image:
                ref = image["url"].split("/")[-1].removesuffix(".png")[:12]
                self.refs[ref] = image
                obj["image"] = {"ref": ref, "kind": image["kind"]}
            return obj

        data: dict[str, Any] = json.loads(
            design.model_dump_json(exclude_defaults=True), object_hook=substitute,
        )
        return data

    def _plan(self, obj: dict[str, Any]) -> dict[str, Any]:
        image = obj.get("image")
        if not isinstance(image, dict) or "type" in image:
            return obj
        if isinstance(ref := image.get("ref"), str) and ref in self.refs:
            obj["image"] = self.refs[ref]
            return obj
        if not self.enabled:
            obj.pop("image")
            return obj
        kind, prompt = image.get("kind"), image.get("prompt")
        if (
            not isinstance(kind, str) or kind not in _MODELS
            or not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 600
            or "url" in image
        ):
            raise ValueError("Invalid image direction")
        job = {
            "model": _MODELS[kind], "aspect_ratio": "16:9",
            "prompt": prompt.strip() + ". Centered composition, no text, no logos, no UI.",
        }
        if kind == "cutout":
            job["background"] = "transparent"
            job["prompt"] += " Single isolated object, transparent background, no floor."
        elif kind == "photo":
            job["quality"] = "high"
        key = json.dumps(job, sort_keys=True, ensure_ascii=False)
        _, url = image_resolver.image_location(self.project_id, key)
        self.jobs[url] = job
        obj["image"] = {"url": url, "kind": kind}
        return obj

    def parse(self, raw: str) -> str:
        self.jobs.clear()
        return json.dumps(json.loads(raw, object_hook=self._plan), ensure_ascii=False)

    async def _generate(self, url: str) -> bool:
        job = self.jobs[url]
        key = json.dumps(job, sort_keys=True, ensure_ascii=False)
        receipt = log.bind(request_id=self.request_id, model=job["model"])
        try:
            lock = get_redis().lock(
                f"max:design-image:{url.rsplit('/', 1)[1]}", timeout=_TIMEOUT + 15,
                blocking_timeout=_TIMEOUT - 5, sleep=0.5,
            )
            async with asyncio.timeout(_TIMEOUT), lock:
                if await asyncio.to_thread(
                    image_resolver._cached_image_url, self.project_id, key, strict=True,
                ):
                    receipt.info("max.design_image_cached")
                    return True
                gateway = get_settings().llm_gateway_url.rstrip("/")
                async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                    response = await client.post(f"{gateway}/v1/images/generations", json=job)
                response.raise_for_status()
                body = response.json()
                meta = body.get("metadata", {})
                receipt.info(
                    "max.design_image_generated", cost_rub=meta.get("cost_rub"),
                    cost_source=meta.get("cost_source"), provider_id=meta.get("request_id"),
                )
                png = await asyncio.to_thread(
                    _png, body["data"][0]["b64_json"], "background" in job,
                )
                saved = await asyncio.to_thread(
                    image_resolver._upload_image, png, self.project_id, key,
                )
                return saved == url
        except Exception as exc:
            receipt.warning("max.design_image_fallback", reason=type(exc).__name__)
            return False

    async def render(self, proposal: Proposal) -> None:
        designs = (
            [idea.design for idea in proposal.choices]
            if isinstance(proposal, ModuleInterfaceIdeas) else [proposal]
        )
        slots = dict.fromkeys(
            art.image.url for design in designs for _, art in _artwork(design)
            if art.image and art.image.url in self.jobs
        )
        limit = min(_MAX_IMAGES, max(0, get_settings().image_gen_max_unique))
        selected = list(slots)[:limit]
        successes = await asyncio.gather(*(self._generate(url) for url in selected))
        ready = {url for url, ok in zip(selected, successes, strict=True) if ok}
        if len(ready) == len(slots):
            return
        for idx, design in enumerate(designs):
            missed = False
            for name, art in _artwork(design):
                if art.image and art.image.url in slots and art.image.url not in ready:
                    previous = self.previous.get(name)
                    art.image = previous.image if previous else None
                    missed = True
            comment = (
                proposal.choices[idx] if isinstance(proposal, ModuleInterfaceIdeas) else design
            )
            if missed and isinstance(comment, DesignComment):
                comment.explanation = (
                    "Часть изображений не удалось создать. Для них сохранены прежние картинки "
                    "или показаны запасные рисунки."
                )
        if (
            any(self.current and item.roles == self.current.roles for item in designs)
            or (len(designs) == 2 and (
                designs[0].roles == designs[1].roles
                or any(self.saved and item.roles == self.saved.roles for item in designs)
            ))
        ):
            raise ApiError(
                "integration_provider_unavailable",
                "Не удалось подготовить новое оформление. ИИ-правка не потрачена.", 503,
            )
