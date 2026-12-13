from __future__ import annotations

import json
from collections.abc import Iterator
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from yleum_gateway.main import create_app
from yleum_gateway.routers import images

_PROMPT = "Draw a quiet city square"
_IMAGE = {"b64_json": "aW1hZ2U=", "media_type": "image/png"}


@pytest.fixture
def client(neutralize_lifespan: None, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("AITUNNEL_API_KEY", "test-image-key")
    monkeypatch.setenv("AITUNNEL_BASE_URL", "https://aitunnel.example/v1")
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture
def upstream(monkeypatch: pytest.MonkeyPatch) -> Mock:
    provider = Mock(return_value=httpx.Response(200, json={"data": [_IMAGE]}))
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda _self, request: provider(request))
    monkeypatch.setattr(images.billing, "precheck_balance", AsyncMock())
    monkeypatch.setattr(images.billing, "charge", AsyncMock())
    monkeypatch.setattr(images.file_logger, "log_request", Mock())
    return provider


@pytest.mark.parametrize(("model", "options", "provider_options", "estimate"), [
    ("flux-3-1-image", {"aspect_ratio": "16:9", "quality": "high"},
     {"aspect_ratio": "16:9", "quality": "high", "resolution": "1K"}, "2.70"),
    ("flux-3-1-image", {"aspect_ratio": "1:1", "quality": "low"},
     {"aspect_ratio": "1:1", "quality": "low", "resolution": "1K"}, "1.35"),
    ("recraft-v4.1-flash-v2", {"aspect_ratio": "16:9"}, {"aspect_ratio": "16:9"}, "1.26"),
    ("gemini-nano-banana-3", {"aspect_ratio": "16:9"},
     {"aspect_ratio": "16:9", "resolution": "1K"}, "6.50"),
    ("gemini-nano-banana-3", {"aspect_ratio": "1:1", "background": "transparent"},
     {"aspect_ratio": "1:1", "background": "transparent", "resolution": "1K"}, "6.50"),
])
def test_max_images_use_native_options_and_model_estimates(
    client: TestClient, upstream: Mock, model: str, options: dict[str, str],
    provider_options: dict[str, str], estimate: str,
) -> None:
    response = client.post("/v1/images/generations", json={"model": model, "prompt": _PROMPT, "n": 1, **options})

    assert response.status_code == 200
    upstream.assert_called_once()
    request = upstream.call_args.args[0]
    assert request.url.path == "/v1/images/generations"
    assert json.loads(request.content) == {"model": model, "prompt": _PROMPT, "n": 1, **provider_options}
    result = response.json()
    assert result["data"] == [_IMAGE]
    assert result["metadata"] == {
        "actual_model_used": model, "cost_rub": estimate, "cost_source": "estimate", "images_returned": 1,
    }
    images.billing.precheck_balance.assert_not_awaited()
    images.billing.charge.assert_not_awaited()
    audit = images.file_logger.log_request.call_args.args[0]
    assert audit["cost_rub"] == Decimal(estimate)
    assert audit["cost_source"] == "estimate"
    assert _PROMPT not in repr(audit)
    assert _IMAGE["b64_json"] not in repr(audit)
    assert "test-image-key" not in repr(audit)


@pytest.mark.parametrize(("receipt", "headers", "expected_cost", "request_id"), [
    ({"usage": {"cost_rub": 3.4219}}, {"x-cost-rub": "4.20", "x-request-id": "img-1"}, "3.4219", "img-1"),
    ({"usage": {"cost_rub": 0}, "request_id": "img-2"}, {"x-cost-rub": "4.20"}, "0", "img-2"),
    ({"usage": {"cost_rub": "NaN"}}, {"x-aitunnel-cost-rub": "4.25", "request-id": "img-3"}, "4.25", "img-3"),
    ({"metadata": {"cost_rub": "4.30", "request_id": "img-4"}}, {"x-cost-rub": "-1"}, "4.30", "img-4"),
])
def test_max_cost_and_request_id_use_provider_receipt(
    client: TestClient, upstream: Mock, receipt: dict[str, Any], headers: dict[str, str],
    expected_cost: str, request_id: str,
) -> None:
    upstream.return_value = httpx.Response(200, headers=headers, json={"data": [_IMAGE], **receipt})

    response = client.post("/v1/images/generations", json={"model": "gemini-nano-banana-3", "prompt": _PROMPT})

    assert response.status_code == 200
    metadata = response.json()["metadata"]
    assert metadata["cost_rub"] == expected_cost
    assert metadata["cost_source"] == "provider"
    assert metadata["request_id"] == request_id
    assert images.file_logger.log_request.call_args.args[0]["cost_source"] == "provider"


def test_invalid_receipt_uses_the_model_estimate(client: TestClient, upstream: Mock) -> None:
    upstream.return_value = httpx.Response(
        200, headers={"x-cost-rub": "-1"}, json={"data": [_IMAGE], "usage": {"cost_rub": "NaN", "cost": 4}},
    )

    response = client.post("/v1/images/generations", json={"model": "recraft-v4.1-flash-v2", "prompt": _PROMPT})

    assert response.status_code == 200
    metadata = response.json()["metadata"]
    assert metadata["cost_rub"] == "1.26"
    assert metadata["cost_source"] == "estimate"


@pytest.mark.parametrize(("model", "upstream_model", "options"), [
    ("gpt-image-1", "gpt-image-1", {"quality": "high"}),
    ("img-flux/flux-2-klein-4b", "flux.2-klein-4b", {"response_format": "b64_json"}),
    ("img-flux/flux-2-pro", "flux.2-pro", {"response_format": "b64_json"}),
])
def test_legacy_images_preserve_payload_and_wallet_tariff(
    client: TestClient, upstream: Mock, model: str, upstream_model: str, options: dict[str, str],
) -> None:
    user = uuid4()
    upstream.return_value = httpx.Response(200, json={"data": [_IMAGE, _IMAGE], "usage": {"cost_rub": 8.25}})

    response = client.post("/v1/images/generations", json={
        "model": model, "prompt": _PROMPT, "size": "1536x1024", "quality": "high", "n": 2, "user": str(user),
    })

    assert response.status_code == 200
    assert json.loads(upstream.call_args.args[0].content) == {
        "model": upstream_model, "prompt": _PROMPT, "size": "1536x1024", "n": 2, **options,
    }
    assert response.json()["metadata"]["cost_rub"] == "3.00"
    images.billing.precheck_balance.assert_awaited_once_with(user, Decimal("3.00"))
    assert images.billing.charge.call_args.kwargs["cost_rub"] == Decimal("3.00")


@pytest.mark.parametrize("options", [{"n": 2}, {"quality": "medium"}, {"background": "transparent"}])
def test_unsupported_flux_options_fail_before_dispatch(client: TestClient, upstream: Mock, options: dict[str, Any]) -> None:
    response = client.post("/v1/images/generations", json={"model": "flux-3-1-image", "prompt": _PROMPT, **options})

    assert response.status_code == 422
    upstream.assert_not_called()


def test_max_rejects_url_only_response(client: TestClient, upstream: Mock) -> None:
    upstream.return_value = httpx.Response(200, json={"data": [{"url": "https://example.com/image"}]})

    response = client.post("/v1/images/generations", json={"model": "flux-3-1-image", "prompt": _PROMPT})

    assert response.status_code == 502
    assert "https://example.com/image" not in response.text


def test_max_read_timeout_does_not_repeat_a_paid_request(client: TestClient, upstream: Mock) -> None:
    upstream.side_effect = httpx.ReadTimeout("sensitive upstream text")

    response = client.post("/v1/images/generations", json={"model": "flux-3-1-image", "prompt": _PROMPT})

    assert response.status_code == 502
    assert "sensitive upstream text" not in response.text
    upstream.assert_called_once()


def test_provider_error_does_not_expose_upstream_body(client: TestClient, upstream: Mock) -> None:
    upstream.return_value = httpx.Response(400, text="sensitive upstream text")

    response = client.post("/v1/images/generations", json={"model": "flux-3-1-image", "prompt": _PROMPT})

    assert response.status_code == 502
    assert "sensitive upstream text" not in response.text
