"""Regression tests for taking evidence only after the preview is ready."""

from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from yleum_api.services import max_module_browser as browser

_SCREEN = browser.Screen(0, "customer", "home", {"customer/home": "scope-1"}, {})
_LAYOUT = {"geometry": [320, 720, 720, 0], "issues": []}


def _png(x: int | None = 5) -> bytes:
    with Image.new("RGB", (320, 720), "white") as image, BytesIO() as stream:
        if x is not None:
            image.putpixel((x, 0), (0, 0, 0))
        image.save(stream, format="PNG")
        return stream.getvalue()


@pytest.fixture
def page(monkeypatch):
    monkeypatch.setattr(browser.asyncio, "sleep", AsyncMock())
    return SimpleNamespace(
        evaluate=AsyncMock(return_value=_LAYOUT), screenshot=AsyncMock(return_value=_png()),
    )


async def test_waits_for_fonts_geometry_and_pixels_and_verifies_after_screenshot(page):
    a, b = _png(), _png(6)
    # Identical pixels but different layout, then an image update. The third match
    # is followed by a late loading state. Only the next stable set may be used.
    page.evaluate.side_effect = [
        None, {"geometry": [319], "issues": []}, _LAYOUT, _LAYOUT, _LAYOUT, _LAYOUT,
        None, _LAYOUT, _LAYOUT, _LAYOUT, _LAYOUT,
    ]
    page.screenshot.side_effect = [a, a, b, b, b, a, a, a]
    shot = await browser._settled(page, _SCREEN, 320, 720, "fresh", set())
    assert shot.png == a and page.screenshot.await_count == 8
    assert page.evaluate.await_args.args[1] == {
        "role": "customer", "section": "home", "scopes": ["scope-1"], "id": "fresh",
    }


@pytest.mark.parametrize("case", ["blank", "moving", "pending", "failed", "unmounted"])
async def test_never_reviews_a_partial_or_unstable_screen(page, case):
    pending, failures = set(), set()
    if case == "blank":
        page.screenshot.return_value = _png(None)
    if case == "moving":
        page.screenshot.side_effect = [_png(1), _png(2)] * 7
    if case == "pending":
        pending.add(object())
    if case == "failed":
        failures.add("font")
    if case == "unmounted":
        page.evaluate.return_value = None
    with pytest.raises(ValueError):
        await browser._settled(page, _SCREEN, 320, 720, "frame", failures, pending=pending)
    if case in {"pending", "failed", "unmounted"}:
        page.screenshot.assert_not_awaited()


async def test_visual_browser_only_fetches_the_expected_artwork_and_never_follows_redirects():
    known = "https://example.invalid/project/image.png"
    failures = set()
    route = SimpleNamespace(
        request=SimpleNamespace(url="https://example.invalid/other.png", resource_type="image",
                                method="GET"),
        abort=AsyncMock(), fulfill=AsyncMock(),
        fetch=AsyncMock(return_value=SimpleNamespace(ok=False, status=302)),
    )
    await browser._route(route, {known}, failures)
    route.fetch.assert_not_awaited()
    route.request.url = known
    await browser._route(route, {known}, failures)
    route.fetch.assert_awaited_once_with(max_redirects=0, timeout=5000)
    route.fulfill.assert_not_awaited()
    assert failures == {"artwork"} and route.abort.await_count == 2


@pytest.mark.parametrize("url", [
    "http://example.org/i", "https://127.0.0.1/i", "https://user:password@example.org/i",
    "https://example.org:8000/i",
])
async def test_catalog_photos_never_load_credentials_private_addresses_or_custom_ports(
    monkeypatch, url,
):
    fetch = AsyncMock()
    monkeypatch.setattr(browser, "read_pinned", fetch)
    route = SimpleNamespace(
        request=SimpleNamespace(url=url), abort=AsyncMock(), fulfill=AsyncMock(),
    )
    failures: set[str] = set()
    await browser._catalog_photo(route, failures)
    assert failures == {"product photo"}
    fetch.assert_not_awaited()
    route.abort.assert_awaited_once()
    route.fulfill.assert_not_awaited()
