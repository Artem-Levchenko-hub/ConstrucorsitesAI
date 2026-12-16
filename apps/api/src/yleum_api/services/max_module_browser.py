"""Render the same React preview the owner sees, with project products and simulated actions."""
import asyncio
from dataclasses import dataclass
from io import BytesIO
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import structlog
from PIL import Image
from playwright.async_api import Browser, Page, Request, Route, async_playwright

from yleum_api.schemas.max_module_apps import ModuleCatalogPage, ModuleComposition, ModuleTheme
from yleum_api.services.bounded_https import public_addresses, read_pinned
from yleum_api.services.max_module_appearance import (
    EDITOR_FONT_ROOT,
    appearance_catalog,
    font_file,
    font_stylesheet,
)

log = structlog.get_logger()
_WEB = "http://web:3000"
VIEWPORTS = ((320, 694), (390, 844))
_SLOTS = asyncio.Semaphore(2)


@dataclass(frozen=True)
class Screen:
    idea: int
    role: str
    section: str
    sources: dict[str, str]
    design: dict[str, Any]

    @property
    def key(self) -> str:
        return f"{self.role}/{self.section}"


@dataclass(frozen=True)
class Shot:
    screen: Screen
    width: int
    png: bytes
    issues: tuple[str, ...]
    scroll: int = 0


@dataclass(frozen=True)
class Fixture:
    name: str
    composition: ModuleComposition
    theme: ModuleTheme
    catalog: tuple[ModuleCatalogPage, ...] = ()


def _still_type(data: bytes) -> str | None:
    # The browser also awaits decode() before accepting a frame. Check the
    # actual format here so an extension or a misleading header is not enough.
    with Image.open(BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as image:
        if getattr(image, "is_animated", False) or image.width * image.height > 16_000_000:
            return None
        return Image.MIME.get(image.format or "")


async def _catalog_photo(route: Route, failures: set[str]) -> None:
    # The renderer never connects to a merchant-supplied host. Only accept
    # bounded, public HTTPS raster images. No ambient credentials or redirects.
    try:
        async with asyncio.timeout(5):
            url = route.request.url
            parsed = urlsplit(url)
            host = parsed.hostname
            if (parsed.scheme != "https" or not host or parsed.username is not None
                    or parsed.password is not None or parsed.port not in (None, 443)):
                raise ValueError("Invalid photo address")
            addresses = await asyncio.to_thread(public_addresses, host)
            async with httpx.AsyncClient(
                trust_env=False, follow_redirects=False, headers={"Accept-Encoding": "identity"},
            ) as client:
                result = await read_pinned(client, url, host, addresses, max_bytes=5_000_000)
            if result:
                _, data = result
                if mime := _still_type(data):
                    await route.fulfill(body=data, content_type=mime)
                    return
    except (TimeoutError, ValueError, OSError, httpx.HTTPError, Image.DecompressionBombError):
        pass
    failures.add("product photo")
    await route.abort()


async def _route(route: Route, artwork: set[str], failures: set[str]) -> None:
    request = route.request
    url = request.url
    kind = request.resource_type
    if request.method == "GET":
        if url == f"{_WEB}/design-check" and kind == "document":
            await route.continue_(headers={**request.headers, "x-yleum-design-check": "1"})
            return
        if url.startswith(f"{_WEB}/_next/static/") and kind in {
            "script", "stylesheet", "font", "image",
        }:
            await route.continue_()
            return
        if kind == "font" and url.startswith(f"{_WEB}/fonts/") and url.endswith(".woff2"):
            await route.continue_()
            return
        if url.startswith(f"{_WEB}{EDITOR_FONT_ROOT}/") and kind == "font":
            font = font_file(urlsplit(url).path.rsplit("/", 1)[-1])
            if font:
                await route.fulfill(path=font, content_type="font/woff2")
                return
        # image_resolver keeps the project-scoped .png key even when the stored
        # pixels are optimized to WebP. Preserve the original response for Chromium.
        if kind == "image" and url in artwork:
            try:
                response = await route.fetch(max_redirects=0, timeout=5000)
                mime = response.headers.get("content-type", "").partition(";")[0].strip().lower()
                if response.ok and mime in {"image/png", "image/webp"}:
                    if _still_type(await response.body()) == mime:
                        await route.fulfill(response=response)
                        return
            except Exception:
                pass
            failures.add("artwork")
    await route.abort()


def _valid_png(png: bytes, width: int, height: int) -> bool:
    with Image.open(BytesIO(png), formats=["PNG"]) as image:
        if image.size != (width, height):
            return False
        low, high = image.convert("L").getextrema()
        return isinstance(low, int | float) and isinstance(high, int | float) and high - low > 12


async def _settled(
    page: Page, screen: Screen, width: int, height: int, frame_id: str, failures: set[str],
    scroll: int = 0, pending: set[Request] | None = None,
) -> Shot:
    expected = {
        "id": frame_id, "section": screen.section, "role": screen.role,
        "scopes": list(screen.sources.values()),
    }
    # Pixel equality also catches late layout shifts with unchanged outer bounds.
    last: tuple[list[float], bytes, list[str]] | None = None
    consecutive = 0
    for _ in range(14):
        if failures:
            raise ValueError("Preview asset did not load")
        state = await page.evaluate("(data) => window.inspectDesignFrame(data)", expected)
        if state and not pending:
            png = await page.screenshot(type="png", animations="disabled", caret="hide")
            pair = (state["geometry"], png, state["issues"])
            consecutive = consecutive + 1 if last == pair else 1
            if consecutive >= 3 and _valid_png(png, width, height):
                final = await page.evaluate("(data) => window.inspectDesignFrame(data)", expected)
                if final == state and not failures and not pending:
                    return Shot(screen, width, png, tuple(state["issues"]), scroll)
                consecutive = 0
            last = pair
        else:
            last = None
            consecutive = 0
        await asyncio.sleep(0.12)
    raise ValueError("Preview did not settle")


async def _render(
    browser: Browser, fixture: Fixture, screens: list[Screen], artwork: set[str],
) -> list[Shot]:
    context = await browser.new_context(
        locale="ru-RU", timezone_id="Europe/Moscow", color_scheme="light", device_scale_factor=1,
        reduced_motion="reduce", service_workers="block", accept_downloads=False,
    )
    try:
        failures: set[str] = set()

        photos = {item.photo for page in fixture.catalog for item in page.items if item.photo}

        photo_slots = asyncio.Semaphore(4)

        async def route(request: Route) -> None:
            req = request.request
            if req.method == "GET" and req.resource_type == "image" and req.url in photos:
                async with photo_slots:
                    if failures:
                        await request.abort()
                    else:
                        await _catalog_photo(request, failures)
                return
            await _route(request, artwork, failures)

        await context.route("**/*", route)
        page = await context.new_page()
        page.set_default_timeout(6500)
        pending: set[Request] = set()

        def track(req: Request) -> None:
            if req.resource_type in {"script", "stylesheet", "font", "image"}:
                pending.add(req)

        def fail(req: Request) -> None:
            if req in pending:
                failures.add(req.resource_type)
                pending.discard(req)

        page.on("pageerror", lambda _: failures.add("page"))
        page.on("request", track)
        page.on("requestfailed", fail)
        page.on("requestfinished", lambda req: pending.discard(req))
        page.on("response", lambda resp: fail(resp.request) if resp.status >= 400 else None)
        response = await page.goto(f"{_WEB}/design-check", wait_until="load")
        if not response or not response.ok:
            raise ValueError("Preview shell is unavailable")
        await page.wait_for_selector('html[data-design-check="ready"]', state="attached")
        await page.add_style_tag(content=font_stylesheet(EDITOR_FONT_ROOT))
        frame = {
            "name": fixture.name,
            "composition": fixture.composition.model_dump(mode="json"),
            "theme": fixture.theme.model_dump(mode="json"),
            "appearanceCatalog": appearance_catalog(),
        }
        if fixture.catalog:
            frame["catalog"] = {
                "items": [
                    item.model_dump(mode="json") for p in fixture.catalog for item in p.items
                ],
                "next_cursor": str(fixture.catalog[-1].next_cursor or "") or None,
            }
        shots = []
        for screen in screens:
            for width, height in VIEWPORTS:
                frame_id = uuid4().hex
                await page.set_viewport_size({"width": width, "height": height})
                await page.evaluate(
                    "(detail) => window.dispatchEvent(new CustomEvent('yleum:measure', {detail}))",
                    {**frame, "role": screen.role, "section": screen.section,
                     "id": frame_id, "design": screen.design},
                )
                selector = f'[data-measure-id="{frame_id}"] [data-visual-content]'
                await page.wait_for_selector(selector)
                shots.append(await _settled(
                    page, screen, width, height, frame_id, failures, pending=pending,
                ))
                # Show the reviewer content below the fold at the real viewport size too.
                position = await page.locator(selector).evaluate(
                    "(el) => { el.scrollTop = el.scrollHeight; return el.scrollTop; }"
                )
                if position > 8:
                    shots.append(await _settled(
                        page, screen, width, height, frame_id, failures, round(position), pending,
                    ))
        return shots
    finally:
        await context.close()


async def capture(
    fixture: Fixture, screens: list[Screen], artwork: set[str],
) -> list[Shot]:
    """An incomplete batch never goes to the reviewer. Retry once in a fresh context."""
    if not screens:
        return []
    try:
        async with asyncio.timeout(50), _SLOTS, async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True, channel="chromium")
            try:
                for attempt in range(2):
                    try:
                        async with asyncio.timeout(22):
                            return await _render(browser, fixture, screens, artwork)
                    except Exception as exc:
                        log.warning("max.visual_capture_failed", attempt=attempt + 1,
                                    error=type(exc).__name__)
            finally:
                await browser.close()
    except Exception as exc:
        log.warning("max.visual_browser_unavailable", error=type(exc).__name__)
    return []
