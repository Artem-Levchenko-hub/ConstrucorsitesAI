"""One chat completion on the project's owner-provided provider key."""

import asyncio
import json

import httpx

from yleum_api.core.errors import ApiError
from yleum_api.schemas.integration_runtime import RuntimeAIPublic
from yleum_api.schemas.max_module_apps import AssistantProfile, AssistantTurn
from yleum_api.services.secret_safety import redact_provider_secrets

PROVIDER_URLS = {
    "aitunnel": "https://api.aitunnel.ru/v1/chat/completions",
    "llmgw": "https://api.llmgw.ru/v1/chat/completions",
}


async def request_assistant_answer(
    profile: AssistantProfile,
    key: str,
    message: str,
    history: list[AssistantTurn],
    *,
    max_tokens: int = 1400,
) -> RuntimeAIPublic:
    messages = [
        {"role": "system", "content": profile.instructions},
        *[turn.model_dump() for turn in history],
        {"role": "user", "content": message},
    ]
    body = bytearray()
    try:
        async with asyncio.timeout(35), httpx.AsyncClient(follow_redirects=False) as client:
            async with client.stream(
                "POST",
                PROVIDER_URLS[profile.provider],
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": profile.model,
                    "max_tokens": max_tokens,
                    "stream": False,
                    "messages": messages,
                },
                timeout=httpx.Timeout(30, connect=5),
            ) as response:
                if response.status_code in {401, 403}:
                    raise ApiError(
                        "integration_credentials_invalid", "Провайдер отклонил ключ помощника", 409
                    )
                if response.status_code == 429:
                    raise ApiError("rate_limited", "Помощник занят. Попробуйте чуть позже.", 429)
                if response.status_code == 402:
                    raise ApiError(
                        "integration_provider_unavailable",
                        "Помощник временно недоступен у провайдера",
                        503,
                    )
                if response.status_code != 200:
                    raise ApiError(
                        "integration_provider_unavailable", "Провайдер не обработал сообщение", 503
                    )
                async for chunk in response.aiter_bytes(chunk_size=8192):
                    body.extend(chunk)
                    if len(body) > 256_000:
                        raise ValueError("provider response exceeds the chat payload budget")
        answer = json.loads(body)["choices"][0]["message"]["content"]
        if not isinstance(answer, str) or not answer.strip() or len(answer) > 24_000:
            raise ValueError("invalid chat content")
    except (TimeoutError, httpx.HTTPError, ValueError, TypeError, KeyError, IndexError) as exc:
        raise ApiError(
            "integration_provider_unavailable",
            "Не удалось получить ответ помощника",
            503,
        ) from exc
    return RuntimeAIPublic(
        answer=redact_provider_secrets(answer.replace(key, "[скрыто]")), model=profile.model
    )
