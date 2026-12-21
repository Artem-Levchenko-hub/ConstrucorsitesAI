"""Secretless runtime capabilities consumed by generated MAX Mini Apps."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import time
from asyncio import timeout
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, cast
from urllib.parse import parse_qsl, urlsplit
from uuid import UUID

import httpx
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Header, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, EmailStr, Field, ValidationError, model_validator
from sqlalchemy import select, text

from yleum_api.core.config import get_settings
from yleum_api.core.crypto import decrypt_strong
from yleum_api.core.deps import SessionDep
from yleum_api.core.errors import ApiError
from yleum_api.core.redis import get_redis
from yleum_api.models.app_integration import (
    AccountIntegration,
    ProjectIntegrationBinding,
)
from yleum_api.models.integration_operation import IntegrationOperation
from yleum_api.models.max_integration import MaxIntegration
from yleum_api.models.max_module_project import MaxModuleProject
from yleum_api.models.project import Project
from yleum_api.schemas.integration_runtime import (
    RuntimeAIPublic,
    RuntimeAIRequest,
    RuntimeCatalogPublic,
    RuntimeIntegrationStatus,
    RuntimeLeadPublic,
    RuntimeLeadRequest,
    RuntimeOrderPublic,
    RuntimeOrderRequest,
    RuntimePaymentPublic,
    RuntimePaymentRequest,
    RuntimePaymentStatusRequest,
)
from yleum_api.schemas.max_module_apps import (
    AssistantContext,
    AssistantProfile,
    AssistantTurn,
    ModuleComposition,
)
from yleum_api.services import (
    integration_operations,
    integration_providers,
    max_client,
    max_management,
    max_runtime_observation,
)
from yleum_api.services.integration_auth import (
    verify_business_analytics_assertion,
    verify_integration_assertion_claims,
)
from yleum_api.services.integration_consent import (
    actor_dispatch_guard,
    consent_state,
    policy_context,
    record_consent,
    require_consent,
)
from yleum_api.services.integration_credentials import load_credentials, lock_account_provider
from yleum_api.services.integration_responses import (
    invalid_response,
    lead_id,
    payment_response,
    response_object,
)
from yleum_api.services.max_module_ai_tasks import (
    FormTaskContext,
    TaskDispatch,
    TaskFormat,
    format_task_result,
    legacy_chat_guard,
    run_form_task,
    run_saved_chat,
)
from yleum_api.services.max_module_assistant import request_assistant_answer
from yleum_api.services.max_module_payment_receipts import ModuleReceiptLine, prepayment_receipt
from yleum_api.services.runtime_ai_idempotency import has_aitunnel_request, reserve_runtime_ai
from yleum_api.services.runtime_nutrition_ai import (
    LEGACY_MEAL_PLAN_DAYS,
    MEAL_PLAN_TASK,
    NUTRITION_TASK,
    estimate_nutrition,
    request_aitunnel_text,
    validate_nutrition_request,
)
from yleum_api.services.secret_safety import redact_provider_secrets

router = APIRouter(prefix="/api/runtime/projects", tags=["integration-runtime"])
log = logging.getLogger(__name__)
MAX_INIT_DATA_AGE_SECONDS = 24 * 60 * 60
_RUNTIME_AI_LIMIT_SCRIPT = """
for i = 1, #KEYS do
  local count = redis.call("INCR", KEYS[i])
  if count == 1 then
    redis.call("EXPIRE", KEYS[i], tonumber(ARGV[i * 2]))
  end
  if count > tonumber(ARGV[(i - 1) * 2 + 1]) then
    return i
  end
end
return 0
"""


@dataclass(frozen=True)
class RuntimeContext:
    project_id: UUID
    max_user_id: int
    same_origin: bool = False
    pending_launch: tuple[UUID, datetime] | None = None


class RuntimeConsentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    expected_revision: int = Field(ge=0, strict=True)
    policy_version: str = Field(min_length=1, max_length=32)
    policy_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    granted: bool = Field(strict=True)


async def _consent_context(
    session: SessionDep, project_id: UUID, request: Request
) -> RuntimeContext:
    # Only the immutable Core can attest to an explicit consent instruction.
    # Raw MAX identity can send leads, but never manufacture a consent record.
    if not request.headers.get("X-Omnia-Integration-Assertion"):
        raise ApiError("forbidden", "Согласие должно быть записано приложением", 403)
    return await _runtime_context(session, project_id, "", request)


@router.get("/{project_id}/consent-policy")
async def runtime_consent_policy(
    project_id: UUID, session: SessionDep, request: Request
) -> JSONResponse:
    await _consent_context(session, project_id, request)
    policy = await policy_context(session, project_id)
    return JSONResponse(
        {
            "enabled": policy.enabled,
            "policy_version": policy.policy_version,
            "policy_hash": policy.policy_hash,
        },
        headers={"Cache-Control": "private, no-store"},
    )


@router.get("/{project_id}/consents")
async def runtime_consent_state(
    project_id: UUID, session: SessionDep, request: Request
) -> JSONResponse:
    context = await _consent_context(session, project_id, request)
    return JSONResponse(
        await consent_state(session, project_id, context.max_user_id),
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/{project_id}/consents")
async def runtime_record_consent(
    project_id: UUID, payload: RuntimeConsentRequest, session: SessionDep, request: Request
) -> JSONResponse:
    context = await _consent_context(session, project_id, request)
    result = await record_consent(
        session,
        project_id,
        context.max_user_id,
        event_id=payload.event_id,
        expected_revision=payload.expected_revision,
        granted=payload.granted,
        policy_version=payload.policy_version,
        policy_hash=payload.policy_hash,
    )
    return JSONResponse(result, headers={"Cache-Control": "private, no-store"})


def _validate_init_data(init_data: str, bot_token: str) -> int:
    if not init_data or len(init_data) > 16_384:
        raise ValueError("invalid MAX initData")
    pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True)
    if len({key for key, _ in pairs}) != len(pairs):
        raise ValueError("duplicate MAX initData parameter")
    values = dict(pairs)
    expected = values.pop("hash", "")
    if len(expected) != 64:
        raise ValueError("invalid MAX initData signature")
    check_string = "\n".join(f"{key}={values[key]}" for key in sorted(values))
    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    actual = hmac.new(secret_key, check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected.lower(), actual.lower()):
        raise ValueError("invalid MAX initData signature")
    auth_date = int(values.get("auth_date", "0"))
    now = int(time.time())
    if auth_date < now - MAX_INIT_DATA_AGE_SECONDS or auth_date > now + 300:
        raise ValueError("expired MAX initData")
    user = json.loads(values.get("user", ""))
    user_id = user.get("id") if isinstance(user, dict) else None
    if isinstance(user_id, str) and user_id.isdecimal():
        user_id = int(user_id)
    if not isinstance(user_id, int) or isinstance(user_id, bool):
        raise ValueError("invalid MAX user")
    return user_id


async def _runtime_context(
    session: SessionDep, project_id: UUID, init_data: str, request: Request,
    *, business_analytics: bool = False, capture_launch: bool = False,
) -> RuntimeContext:
    max_integration = (
        await session.execute(select(MaxIntegration).where(MaxIntegration.project_id == project_id))
    ).scalar_one_or_none()
    if max_integration is None:
        raise ApiError(
            "max_integration_required",
            "MAX-бот проекта не подключён",
            status.HTTP_409_CONFLICT,
        )
    same_origin = False
    try:
        token = decrypt_strong(max_integration.bot_token_enc)
        assertion = request.headers.get(
            "X-Yleum-Business-Assertion" if business_analytics else "X-Omnia-Integration-Assertion",
        )
        if assertion:
            if request.url.query:
                raise ValueError("unsigned integration query")
            verify = (
                verify_business_analytics_assertion if business_analytics
                else verify_integration_assertion_claims
            )
            verified = verify(
                assertion,
                token,
                project_id=project_id,
                method=request.method,
                path=request.url.path,
                body=await request.body(),
            )
            if isinstance(verified, int):
                max_user_id = verified
            else:
                max_user_id = verified.max_user_id
                same_origin = verified.same_origin
        else:
            max_user_id = _validate_init_data(init_data, token)
    except (InvalidToken, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise ApiError(
            "max_init_data_invalid",
            "Не удалось подтвердить запуск приложения из MAX",
            status.HTTP_401_UNAUTHORIZED,
        ) from exc
    pending_launch = None
    if (
        capture_launch and assertion and not business_analytics
        and max_integration.launch_verified_at is None
    ):
        pending_launch = (max_integration.id, max_integration.updated_at)
    return RuntimeContext(
        project_id=project_id, max_user_id=max_user_id, same_origin=same_origin,
        pending_launch=pending_launch,
    )


async def _connections(session: SessionDep, project_id: UUID) -> dict[str, AccountIntegration]:
    rows = (
        await session.execute(
            select(AccountIntegration)
            .join(
                ProjectIntegrationBinding,
                ProjectIntegrationBinding.integration_id == AccountIntegration.id,
            )
            .where(
                ProjectIntegrationBinding.project_id == project_id,
                ProjectIntegrationBinding.enabled.is_(True),
                ProjectIntegrationBinding.status == "ready",
                AccountIntegration.status == "active",
            )
        )
    ).scalars()
    return {row.provider: row for row in rows}


async def _secrets(session: SessionDep, connection: AccountIntegration) -> dict[str, str]:
    return await load_credentials(session, connection)


def _provider_failure(provider: str, response: httpx.Response) -> ApiError:
    title = "-"
    codes: set[str] = set()
    paths: set[str] = set()
    try:
        body = response.json()
    except (ValueError, TypeError):
        body = None
    if isinstance(body, dict):
        candidate_title = body.get("title")
        if candidate_title in {"Bad Request", "Unauthorized", "Forbidden"}:
            title = candidate_title
        validation_errors = body.get("validation-errors")
        if isinstance(validation_errors, list):
            for validation_error in validation_errors[:10]:
                if not isinstance(validation_error, dict):
                    continue
                errors = validation_error.get("errors")
                if not isinstance(errors, list):
                    continue
                for error in errors[:10]:
                    if not isinstance(error, dict):
                        continue
                    for key, target in (("code", codes), ("path", paths)):
                        value = error.get(key)
                        if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,120}", value):
                            target.add(value)
    log.warning(
        "integration_provider_rejected provider=%s status=%s title=%s codes=%s paths=%s",
        provider,
        response.status_code,
        title,
        ",".join(sorted(codes)) or "-",
        ",".join(sorted(paths)) or "-",
    )
    if response.status_code in {400, 401, 403}:
        return ApiError(
            "integration_request_rejected",
            f"{provider} отклонил запрос. Проверьте настройки подключения.",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    if response.status_code == 429 or response.status_code >= 500:
        return ApiError(
            "integration_provider_unavailable",
            f"{provider} временно недоступен",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    return ApiError(
        "integration_request_failed",
        f"{provider} вернул HTTP {response.status_code}",
        status.HTTP_502_BAD_GATEWAY,
    )


@router.get("/{project_id}/integrations", response_model=RuntimeIntegrationStatus)
async def runtime_integration_status(
    project_id: UUID,
    session: SessionDep,
    request: Request,
    x_max_init_data: Annotated[str, Header(alias="X-MAX-Init-Data")] = "",
) -> RuntimeIntegrationStatus:
    await _runtime_context(session, project_id, x_max_init_data, request)
    project = await session.get(Project, project_id)
    if project is None:
        raise ApiError("not_found", "Проект не найден", status.HTTP_404_NOT_FOUND)
    connections = await _connections(session, project_id)
    connections.pop("aitunnel", None)
    metrica = connections.get("yandex_metrica")
    providers = set(connections)
    capabilities = {
        capability
        for connection in connections.values()
        for capability in integration_providers.get_provider(connection.provider).capabilities
    }
    ai_provider: Literal["aitunnel", "llmgw"] | None = None
    if project.runtime_ai_enabled:
        providers.add("llmgw")
        capabilities.update(integration_providers.get_provider("llmgw").capabilities)
        ai_provider = "llmgw"
    if project.runtime_nutrition_ai_key_enc:
        providers.add("aitunnel")
        capabilities.add("Оценка КБЖУ")
        if project.runtime_aitunnel_ai_enabled:
            capabilities.update(integration_providers.get_provider("aitunnel").capabilities)
            ai_provider = "aitunnel"
    return RuntimeIntegrationStatus(
        providers=sorted(providers),
        capabilities=sorted(capabilities),
        ai_provider=ai_provider,
        analytics_counter_id=(
            str(metrica.public_config.get("counter_id"))
            if metrica and metrica.public_config.get("counter_id")
            else None
        ),
    )


async def _enforce_runtime_ai_limits(
    project_id: UUID, max_user_id: int, *, nutrition: bool = False,
) -> None:
    """Fail closed before sending a billed request."""
    prefix = "omnia:runtime-nutrition-ai" if nutrition else "omnia:runtime-ai"
    minute, day, project_day = (3, 20, 100) if nutrition else (8, 120, 2_000)
    buckets = (
        (f"{prefix}:minute:{project_id}:{max_user_id}", minute, 60),
        (f"{prefix}:day:{project_id}:{max_user_id}", day, 86_400),
        (f"{prefix}:project-day:{project_id}", project_day, 86_400),
    )
    try:
        redis = get_redis()
        keys = [key for key, _limit, _ttl in buckets]
        args = [str(value) for _key, limit, ttl in buckets for value in (limit, ttl)]
        eval_command = cast(Any, redis.eval)
        async with timeout(2):
            exceeded_bucket = int(await eval_command(
                _RUNTIME_AI_LIMIT_SCRIPT, len(keys), *keys, *args,
            ))
        if exceeded_bucket:
            raise ApiError(
                "rate_limited",
                "Лимит ИИ-запросов временно исчерпан. Попробуйте позже.",
                status.HTTP_429_TOO_MANY_REQUESTS,
            )
    except ApiError:
        raise
    except Exception as exc:
        raise ApiError(
            "integration_provider_unavailable",
            "Проверка лимита ИИ временно недоступна. Попробуйте позже.",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        ) from exc


async def _request_gateway_ai(
    *,
    owner_id: UUID,
    project_id: UUID,
    system_prompt: str,
    user_message: str,
    model: str | None = None,
    max_tokens: int | None = None,
    timeout_seconds: float | None = None,
    require_complete: bool = False,
    included_module_edit: bool = False,
    preview_pngs: tuple[bytes, ...] = (),
) -> RuntimeAIPublic:
    """Visitor inference uses the owner's wallet; reserved editor edits are plan-funded."""
    settings = get_settings()
    content: str | list[dict[str, Any]] = user_message
    if preview_pngs:
        if not included_module_edit or sum(map(len, preview_pngs)) > 6_000_000:
            raise ValueError("Invalid design preview batch")
        content = [{"type": "text", "text": user_message}]
        for png in preview_pngs:
            data = base64.b64encode(png).decode("ascii")
            content.append({
                "type": "image_url", "image_url": {"url": f"data:image/png;base64,{data}"},
            })
    timeout = httpx.Timeout(35.0 if timeout_seconds is None else timeout_seconds, connect=5.0)
    selected_model = settings.max_runtime_ai_model if model is None else model
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "Omnia-MAX-Runtime/1.0",
    }
    if timeout_seconds is not None:
        headers["x-yleum-provider-timeout-seconds"] = str(timeout_seconds)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                f"{settings.llm_gateway_url.rstrip('/')}/v1/chat/completions",
                headers=headers,
                json={
                    "model": selected_model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": content},
                    ],
                    "user": str(owner_id),
                    # The gateway still records provider expense on plan-funded edits.
                    # Only the internal editor sets this flag, after reserving a unit.
                    "metadata": {
                        "project_id": str(project_id),
                        "free": included_module_edit,
                        "require_billing": not included_module_edit,
                        "stage": "runtime_ai" if not included_module_edit else "module_design",
                    },
                    "stream": False,
                    # Pinned Sol uses the gateway's long-response path without a token cap.
                    **({} if included_module_edit and max_tokens is None else {
                        "max_tokens": 1_600 if max_tokens is None else max_tokens,
                    }),
                    "temperature": 0.35,
                },
            )
    except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as exc:
        raise ApiError(
            "integration_provider_unavailable",
            "ИИ временно недоступен. Попробуйте ещё раз.",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        ) from exc
    if response.status_code == 402 and not included_module_edit:
        raise ApiError(
            "wallet_empty",
            "На балансе владельца приложения недостаточно средств для ИИ-запроса.",
            status.HTTP_402_PAYMENT_REQUIRED,
        )
    if response.status_code == 429:
        raise ApiError(
            "rate_limited",
            "Лимит ИИ-запросов временно исчерпан. Попробуйте позже.",
            status.HTTP_429_TOO_MANY_REQUESTS,
        )
    if response.status_code == 402 or response.status_code >= 500:
        raise ApiError(
            "integration_provider_unavailable",
            "ИИ временно недоступен. Попробуйте ещё раз.",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    if response.status_code >= 300:
        raise ApiError(
            "integration_request_failed",
            "Не удалось выполнить ИИ-запрос. Попробуйте позже.",
            status.HTTP_502_BAD_GATEWAY,
        )
    try:
        body = response.json()
    except ValueError as exc:
        raise invalid_response() from exc
    if not isinstance(body, dict) or body.get("error"):
        raise invalid_response()
    choices = body.get("choices")
    first = choices[0] if isinstance(choices, list) and choices else None
    message = first.get("message") if isinstance(first, dict) else None
    answer = message.get("content") if isinstance(message, dict) else None
    actual_model = body.get("model", selected_model)
    if require_complete and (
        not isinstance(first, dict) or first.get("finish_reason") != "stop"
        or not isinstance(answer, str) or not answer.strip()
    ):
        raise ApiError(
            "integration_response_invalid", "Модель не завершила ответ для интерфейса.", 502,
        )
    if not isinstance(answer, str) or not answer.strip() or not isinstance(actual_model, str):
        raise invalid_response()
    answer = redact_provider_secrets(answer).strip()
    return RuntimeAIPublic(
        answer=answer if require_complete else answer[:16_000],
        model=redact_provider_secrets(actual_model)[:200],
    )


def _runtime_ai_messages(payload: RuntimeAIRequest) -> tuple[str, str]:
    system_prompt = (
        "Ты — ИИ-функция внутри MAX Mini App. Отвечай на русском языке, кратко и "
        "по существу. Используй только переданный контекст, не выдумывай измерения "
        "или действия, которых не было. Для медицинских, юридических и финансовых "
        "тем явно обозначай ограничения и не выдавай ответ за профессиональный диагноз."
    )
    if payload.instructions:
        system_prompt += "\n\nЗадача продукта:\n" + payload.instructions
    user_message = payload.message
    if payload.context:
        user_message += "\n\nКонтекст продукта (JSON):\n" + json.dumps(
            payload.context, ensure_ascii=False, default=str,
        )
    return system_prompt, user_message


def _require_aitunnel_key(project: Project, request: Request, *, general: bool) -> str:
    # _runtime_context has already verified the assertion's signature and scope.
    if not request.headers.get("X-Omnia-Integration-Assertion"):
        raise ApiError(
            "max_init_data_invalid", "Откройте приложение из чата MAX.",
            status.HTTP_401_UNAUTHORIZED,
        )
    encrypted_key = project.runtime_nutrition_ai_key_enc
    if not encrypted_key or (general and not project.runtime_aitunnel_ai_enabled):
        raise ApiError(
            "ai_integration_required", "AITunnel не подключён к этому приложению.",
            status.HTTP_409_CONFLICT,
        )
    return encrypted_key


def _decrypt_aitunnel_key(encrypted_key: str) -> str:
    try:
        return decrypt_strong(encrypted_key)
    except (InvalidToken, ValueError):
        raise ApiError(
            "integration_credentials_corrupted", "Переподключите AITunnel в настройках.",
            status.HTTP_409_CONFLICT,
        ) from None


async def _request_project_aitunnel_ai(
    context: RuntimeContext,
    payload: RuntimeAIRequest,
    encrypted_key: str,
    session: SessionDep,
    *,
    legacy_meal_plan: bool,
) -> RuntimeAIPublic:
    if not context.same_origin:
        raise ApiError(
            "max_deploy_required",
            "Обновите опубликованную версию приложения, затем снова откройте его в MAX.",
            status.HTTP_409_CONFLICT,
        )
    key = _decrypt_aitunnel_key(encrypted_key)
    system_prompt, user_message = _runtime_ai_messages(payload)
    # Return the read transaction's connection before Redis and paid inference.
    await session.rollback()
    reservation = await reserve_runtime_ai(
        get_redis,
        project_id=context.project_id,
        max_user_id=context.max_user_id,
        payload=payload,
    )
    if isinstance(reservation, RuntimeAIPublic):
        return reservation
    try:
        await _enforce_runtime_ai_limits(context.project_id, context.max_user_id)
    except ApiError:
        await reservation.cancel_before_dispatch()
        raise
    try:
        result = await request_aitunnel_text(
            key, system_prompt=system_prompt, user_message=user_message,
            json_mode=payload.json_mode, legacy_meal_plan=legacy_meal_plan,
        )
    except ApiError as exc:
        await reservation.record_outcome(exc)
        raise
    await reservation.record_outcome(result)
    return result


@router.post("/{project_id}/ai", response_model=RuntimeAIPublic)
async def request_runtime_ai(
    project_id: UUID,
    payload: RuntimeAIRequest,
    session: SessionDep,
    request: Request,
    x_max_init_data: Annotated[str, Header(alias="X-MAX-Init-Data")] = "",
) -> RuntimeAIPublic:
    """Run a project-enabled AI operation for an authenticated MAX visitor."""

    context = await _runtime_context(session, project_id, x_max_init_data, request)
    project = await session.get(Project, project_id)
    if project is None:
        raise ApiError("not_found", "Проект не найден", status.HTTP_404_NOT_FOUND)
    operation = max_runtime_observation.ai_operation(payload.context.get("task"))
    try:
        result = await _run_authenticated_ai(context, project, payload, session, request)
    except ApiError as exc:
        await max_runtime_observation.record_ai_outcome(project_id, operation, exc.code)
        raise
    await max_runtime_observation.record_ai_outcome(project_id, operation, "ok")
    return result


async def _run_authenticated_ai(
    context: RuntimeContext,
    project: Project,
    payload: RuntimeAIRequest,
    session: SessionDep,
    request: Request,
) -> RuntimeAIPublic:
    project_id = context.project_id
    if getattr(project, "source", None) == "modules":
        return await _run_module_assistant(session, project, context, payload)
    if payload.context.get("task") == NUTRITION_TASK:
        encrypted_key = _require_aitunnel_key(
            project, request, general=payload.provider is not None,
        )
        dish, portion_g = validate_nutrition_request(payload)
        key = _decrypt_aitunnel_key(encrypted_key)
        # Do not tie up the shared database pool while a provider call is pending.
        await session.rollback()
        await _enforce_runtime_ai_limits(project_id, context.max_user_id, nutrition=True)
        return await estimate_nutrition(key, dish, portion_g)
    days = payload.context.get("days")
    legacy_meal_plan = (
        payload.model_fields_set.isdisjoint({"provider", "json_mode"})
        and payload.context.get("task") == MEAL_PLAN_TASK
        and type(days) is int
        and days == LEGACY_MEAL_PLAN_DAYS
    )
    if payload.provider == "aitunnel" or (
        project.runtime_aitunnel_ai_enabled and (legacy_meal_plan or not project.runtime_ai_enabled)
    ):
        encrypted_key = _require_aitunnel_key(project, request, general=True)
        return await _request_project_aitunnel_ai(
            context, payload, encrypted_key, session, legacy_meal_plan=legacy_meal_plan,
        )
    if not project.runtime_ai_enabled:
        raise ApiError(
            "ai_integration_required",
            "Включите ИИ в настройках приложения",
            status.HTTP_409_CONFLICT,
        )
    if (
        context.same_origin
        and payload.provider is None
        and await has_aitunnel_request(
            get_redis, project_id=project_id, max_user_id=context.max_user_id, payload=payload,
        )
    ):
        raise ApiError(
            "integration_operation_conflict",
            "Этот запрос уже зарегистрирован для AITunnel. Запустите новое действие в приложении.",
            status.HTTP_409_CONFLICT,
        )
    await _enforce_runtime_ai_limits(project_id, context.max_user_id)
    system_prompt, user_message = _runtime_ai_messages(payload)
    return await _request_gateway_ai(
        owner_id=project.owner_id,
        project_id=project.id,
        system_prompt=system_prompt,
        user_message=user_message,
    )


async def _run_module_assistant(
    session: SessionDep, project: Project, context: RuntimeContext, payload: RuntimeAIRequest,
) -> RuntimeAIPublic:
    if not context.same_origin:
        raise ApiError("forbidden", "Откройте помощника в приложении MAX", 403)
    if payload.instructions or payload.provider or payload.json_mode or not payload.idempotency_key:
        raise ApiError("validation_failed", "Настройки помощника задаёт владелец приложения", 422)
    try:
        operation = (
            FormTaskContext.model_validate(payload.context)
            if "form_submission_id" in payload.context
            else AssistantContext.model_validate(payload.context)
        )
    except ValidationError as exc:
        raise ApiError("validation_failed", "Некорректная история диалога", 422) from exc
    record = await session.get(MaxModuleProject, project.id)
    if (
        record is None or record.owner_id != project.owner_id
        or "assistant" not in ModuleComposition.model_validate(record.composition).modules
        or not record.assistant_config or not record.assistant_key_enc
    ):
        raise ApiError("ai_integration_required", "Владелец ещё не подключил помощника", 409)
    if (
        isinstance(operation, FormTaskContext)
        and "ai_tasks" not in ModuleComposition.model_validate(record.composition).modules
    ):
        raise ApiError("not_found", "ИИ-задачи не подключены к этому приложению", 404)
    profile = AssistantProfile.model_validate(record.assistant_config)
    if not profile.enabled:
        raise ApiError("ai_integration_required", "Помощник выключен", 409)
    try:
        key = decrypt_strong(record.assistant_key_enc)
    except (InvalidToken, ValueError) as exc:
        raise ApiError(
            "integration_credentials_corrupted", "Подключение помощника нужно обновить", 409
        ) from exc
    if isinstance(operation, FormTaskContext):
        async def infer(
            request: RuntimeAIRequest, task_profile: AssistantProfile, output: TaskFormat,
            start: TaskDispatch,
        ) -> RuntimeAIPublic:
            return await _run_module_inference(
                session, context, request, task_profile, key, [], output, before_dispatch=start,
            )

        return await run_form_task(session, project, context.max_user_id, operation, profile, infer)
    if operation.turn_id is not None:
        async def answer(
            request: RuntimeAIRequest, configured: AssistantProfile,
            history: list[AssistantTurn], start: TaskDispatch,
        ) -> RuntimeAIPublic:
            return await _run_module_inference(
                session, context, request, configured, key, history, before_dispatch=start,
            )

        return await run_saved_chat(
            session, project, context.max_user_id, operation, profile, answer,
        )
    if operation.recover_only:
        raise ApiError("validation_failed", "Укажите сохранённый вопрос", 422)
    guard = await legacy_chat_guard(session, project)
    return await _run_module_inference(
        session, context, payload, profile, key, operation.history, before_dispatch=guard,
    )


async def _run_module_inference(
    session: SessionDep, context: RuntimeContext, payload: RuntimeAIRequest,
    profile: AssistantProfile, key: str, history: list[AssistantTurn],
    output: TaskFormat | None = None,
    *, before_dispatch: TaskDispatch | None = None,
) -> RuntimeAIPublic:
    # Scope the paid operation to the signed caller and the actual owner profile.
    request_identity = payload.model_copy(update={
        "instructions": profile.instructions,
        "context": {**payload.context, "provider_model": f"{profile.provider}:{profile.model}"},
    })
    await session.rollback()
    reservation = await reserve_runtime_ai(
        get_redis, project_id=context.project_id, max_user_id=context.max_user_id,
        payload=request_identity,
    )
    if isinstance(reservation, RuntimeAIPublic):
        return reservation
    try:
        await _enforce_runtime_ai_limits(context.project_id, context.max_user_id)
        if before_dispatch is not None:
            await before_dispatch()
    except ApiError:
        await reservation.cancel_before_dispatch()
        raise
    try:
        if output == "meal_plan":
            result = await request_assistant_answer(
                profile, key, payload.message, history, max_tokens=5_200,
            )
        else:
            result = await request_assistant_answer(profile, key, payload.message, history)
        if output is not None:
            result = format_task_result(result, output)
    except ApiError as exc:
        await reservation.record_outcome(exc)
        raise
    await reservation.record_outcome(result)
    return result


@router.post("/{project_id}/payments", response_model=RuntimePaymentPublic)
async def create_runtime_payment(
    project_id: UUID,
    payload: RuntimePaymentRequest,
    session: SessionDep,
    request: Request,
    x_max_init_data: Annotated[str, Header(alias="X-MAX-Init-Data")] = "",
) -> RuntimePaymentPublic:
    context = await _runtime_context(session, project_id, x_max_init_data, request)
    if await session.get(MaxModuleProject, project_id) is not None:
        raise ApiError("not_found", "Откройте оплату заказа в приложении", 404)
    connection = (await _connections(session, project_id)).get("yookassa")
    if connection is None:
        raise ApiError(
            "payment_integration_required",
            "Подключите ЮKassa к этому приложению",
            status.HTTP_409_CONFLICT,
        )
    result = await _create_yookassa_payment(session, connection, context, payload)
    return payment_response(result)


async def _create_yookassa_payment(
    session: SessionDep,
    connection: AccountIntegration,
    context: RuntimeContext,
    payload: RuntimePaymentRequest,
    *,
    test_only: bool = False,
) -> dict[str, Any]:
    project_id = context.project_id
    credentials = await _secrets(session, connection)
    if test_only:
        try:
            profile = await integration_providers.verify_yookassa_oauth_shop(
                connection.public_config.get("shop_id"), credentials.get("access_token"),
            )
        except integration_providers.IntegrationProviderError as exc:
            raise integration_operations.SafePreDispatchError(
                "integration_configuration_required",
                "Проверьте подключение тестового магазина.",
                409,
            ) from exc
        if profile.get("shop_mode") != "test":
            raise integration_operations.SafePreDispatchError(
                "integration_configuration_required",
                "Для этого приложения нужен тестовый магазин.",
                409,
            )
    auth: tuple[str, str] | None = None
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        # YooKassa scopes keys to the merchant; reconnecting must not create a new payment.
        "Idempotence-Key": hashlib.sha256(
            (
                f"omnia:payment:v1:{project_id}:{context.max_user_id}:{payload.idempotency_key}"
            ).encode()
        ).hexdigest(),
        "User-Agent": "Omnia-MAX-Runtime/1.0",
    }
    if credentials.get("access_token"):
        headers["Authorization"] = f"Bearer {credentials['access_token']}"
    else:
        auth = (
            str(connection.public_config.get("shop_id") or ""),
            credentials.get("secret_key", ""),
        )
    body: dict[str, Any] = {
        "amount": {
            "value": f"{Decimal(payload.amount):.2f}",
            "currency": "RUB",
        },
        "capture": True,
        "confirmation": {
            "type": "redirect",
            "return_url": str(payload.return_url),
        },
        "description": payload.description,
        "metadata": {
            **payload.metadata,
            "omnia_project_id": str(project_id),
            "max_user_id": str(context.max_user_id),
        },
    }
    if payload.receipt:
        body["receipt"] = payload.receipt
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            request_kwargs: dict[str, Any] = {"headers": headers, "json": body}
            if auth is not None:
                request_kwargs["auth"] = auth
            response = await client.post("https://api.yookassa.ru/v3/payments", **request_kwargs)
    except (httpx.TimeoutException, httpx.NetworkError) as exc:
        raise ApiError(
            "integration_provider_unavailable",
            "ЮKassa временно недоступна",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        ) from exc
    if response.status_code >= 300:
        raise _provider_failure("ЮKassa", response)
    result = response_object(response)
    if test_only and result.get("test") is not True:
        raise invalid_response()
    return result


@router.post("/{project_id}/payments/status", response_model=RuntimePaymentPublic)
async def get_runtime_payment_status(
    project_id: UUID,
    payload: RuntimePaymentStatusRequest,
    session: SessionDep,
    request: Request,
    x_max_init_data: Annotated[str, Header(alias="X-MAX-Init-Data")] = "",
) -> RuntimePaymentPublic:
    context = await _runtime_context(session, project_id, x_max_init_data, request)
    if await session.get(MaxModuleProject, project_id) is not None:
        raise ApiError("not_found", "Откройте оплату заказа в приложении", 404)
    connection = (await _connections(session, project_id)).get("yookassa")
    if connection is None:
        raise ApiError(
            "payment_integration_required",
            "Подключите ЮKassa к этому приложению",
            status.HTTP_409_CONFLICT,
        )
    return payment_response(await _read_yookassa_payment(session, connection, context, payload))


async def _read_yookassa_payment(
    session: SessionDep,
    connection: AccountIntegration,
    context: RuntimeContext,
    payload: RuntimePaymentStatusRequest,
) -> dict[str, Any]:
    project_id = context.project_id
    credentials = await _secrets(session, connection)
    headers = {"Accept": "application/json", "User-Agent": "Omnia-MAX-Runtime/1.0"}
    auth: tuple[str, str] | None = None
    if credentials.get("access_token"):
        headers["Authorization"] = f"Bearer {credentials['access_token']}"
    else:
        auth = (
            str(connection.public_config.get("shop_id") or ""),
            credentials.get("secret_key", ""),
        )
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            if auth is None:
                response = await client.get(
                    f"https://api.yookassa.ru/v3/payments/{payload.payment_id}",
                    headers=headers,
                )
            else:
                response = await client.get(
                    f"https://api.yookassa.ru/v3/payments/{payload.payment_id}",
                    headers=headers,
                    auth=auth,
                )
    except (httpx.TimeoutException, httpx.NetworkError) as exc:
        raise ApiError(
            "integration_provider_unavailable",
            "ЮKassa временно недоступна",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        ) from exc
    if response.status_code >= 300:
        raise _provider_failure("ЮKassa", response)
    result = response_object(response)
    metadata = result.get("metadata")
    if (
        not isinstance(metadata, dict)
        or metadata.get("omnia_project_id") != str(project_id)
        or str(metadata.get("max_user_id")) != str(context.max_user_id)
    ):
        raise ApiError("not_found", "Платёж не найден", 404)
    if result.get("id") != payload.payment_id:
        raise invalid_response()
    return result


class ModuleTransactionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["payment-start", "payment-status", "notify"]
    # Omitted by publications built before quote binding. Their original
    # strictly validated RPC cannot accept the additional fields.
    expected_amount: str | None = Field(default=None, pattern=r"^[1-9][0-9]{0,13}$")
    pending_intent: UUID | None = None
    kind: Literal["order", "booking"]
    subject: UUID
    receipt_email: Annotated[EmailStr, Field(max_length=254)] | None = Field(
        default=None, repr=False,
    )

    @model_validator(mode="after")
    def receipt_only_at_start(self) -> ModuleTransactionRequest:
        if self.receipt_email is not None and self.action != "payment-start":
            raise ValueError("email is only accepted when starting payment")
        return self


class ModulePaymentClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    amount: str = Field(pattern=r"^[1-9][0-9]{0,13}$")
    state: Literal["pending", "succeeded", "canceled"]
    lines: list[ModuleReceiptLine] | None = Field(default=None, max_length=81)


class ModulePaymentResult(RuntimePaymentPublic):
    test: bool | None = None
    receipt_registration: Literal["pending", "succeeded", "canceled"] | None = None


_MODULE_NOTICES = {
    "order": {
        "submitted": "Заказ принят. Его статус можно посмотреть в приложении.",
        "ready": "Заказ готов к получению.",
        "collected": "Заказ выдан.",
    },
    "booking": {
        "booked": "Ваша запись подтверждена.",
        "completed": "Ваш визит завершён.",
    },
}


async def _module_target(
    session: SessionDep, context: RuntimeContext, integration: str,
) -> tuple[Project, max_management._Context]:
    record = await session.get(MaxModuleProject, context.project_id)
    if not context.same_origin or record is None:
        raise ApiError("not_found", "Подключение не найдено", 404)
    project = await max_management._owned(session, context.project_id, record.owner_id)
    if integration not in ModuleComposition.model_validate(record.composition).integrations:
        raise ApiError("not_found", "Подключение не найдено", 404)
    try:
        target = await max_management._prepare(
            session, project, project.owner_id, module_operations=True,
        )
    except max_management._State as exc:
        raise ApiError("conflict", "Сначала опубликуйте приложение в MAX", 409) from exc
    return project, target


def _validate_module_payment(
    value: dict[str, Any], context: RuntimeContext, claim: ModulePaymentClaim,
) -> ModulePaymentResult:
    payment = payment_response(value)
    metadata = value.get("metadata")
    money = value.get("amount")
    if (
        not re.fullmatch(r"[A-Za-z0-9_-]{10,128}", payment.id)
        or not isinstance(metadata, dict)
        or metadata.get("omnia_project_id") != str(context.project_id)
        or metadata.get("max_user_id") != str(context.max_user_id)
        or metadata.get("module_intent") != str(claim.id)
        or not isinstance(money, dict)
        or money.get("currency") != "RUB"
        or money.get("value") != f"{Decimal(claim.amount) / 100:.2f}"
        or (payment.status == "succeeded" and value.get("paid") is not True)
        or (payment.status == "canceled" and value.get("paid") is not False)
    ):
        raise invalid_response()
    test = value.get("test")
    receipt_status = value.get("receipt_registration")
    return ModulePaymentResult.model_validate({
        **payment.model_dump(),
        "test": test if type(test) is bool else None,
        "receipt_registration": (
            receipt_status if receipt_status in ("pending", "succeeded", "canceled") else None
        ),
    })


async def _confirm_module_shop(
    session: SessionDep, project_id: UUID, owner_id: UUID, integration_id: UUID,
) -> None:
    # Acquire the same lock as OAuth and staff checkout before writing the first
    # dispatch receipt. Re-read the binding after the reservation RPC.
    await lock_account_provider(session, owner_id, "yookassa")
    bound = await session.scalar(
        select(ProjectIntegrationBinding.integration_id).where(
            ProjectIntegrationBinding.project_id == project_id,
            ProjectIntegrationBinding.provider == "yookassa",
            ProjectIntegrationBinding.enabled.is_(True),
            ProjectIntegrationBinding.status == "ready",
        )
    )
    if bound != integration_id:
        raise ApiError(
            "integration_operation_conflict",
            "Магазин изменился. Обновите приложение перед оплатой.", 409,
        )


@router.post("/{project_id}/modules/transaction")
async def module_transaction(
    project_id: UUID, payload: ModuleTransactionRequest, session: SessionDep, request: Request,
) -> dict[str, Any]:
    context = await _runtime_context(session, project_id, "", request)
    provider = "max-notifications" if payload.action == "notify" else "yookassa"
    project, target = await _module_target(session, context, provider)
    identity: dict[str, object] = {
        "actor": str(context.max_user_id), "kind": payload.kind, "subject": str(payload.subject),
    }

    async def rpc(operation: str, **fields: object) -> object:
        return await max_management._rpc(session, target, project.owner_id, {
            **identity, "op": operation, **fields,
        })

    if provider == "max-notifications":
        notice = await rpc("module-notice")
        notice_status = notice.get("status") if isinstance(notice, dict) else None
        message = (
            _MODULE_NOTICES[payload.kind].get(notice_status)
            if isinstance(notice_status, str) else None
        )
        if not message:
            raise ApiError("not_found", "Статус недоступен", 404)

        async def send_notice() -> dict[str, Any]:
            try:
                await max_client.send_status_message(target.token, context.max_user_id, message)
            except max_client.MaxClientError as exc:
                raise ApiError(
                    "integration_provider_unavailable", "MAX не подтвердил отправку", 503
                ) from exc
            return {"status": "sent"}

        return await integration_operations.execute_once(
            session, project_id=project_id, integration_id=None, provider=provider,
            max_user_id=context.max_user_id, kind="module-notice",
            client_key=f"{payload.kind}:{payload.subject}:{notice_status}",
            payload=identity | {"status": notice_status},
            send=send_notice,
        )

    connection = (await _connections(session, project_id)).get(provider)
    if connection is None:
        raise ApiError("payment_integration_required", "Подключите ЮKassa в студии Yleum", 409)
    payment_start = payload.action == "payment-start"
    binding_config = await session.scalar(
        select(ProjectIntegrationBinding.config).where(
            ProjectIntegrationBinding.project_id == project_id,
            ProjectIntegrationBinding.integration_id == connection.id,
            ProjectIntegrationBinding.provider == provider,
        )
    ) or {}
    test_only = (
        binding_config.get("test_payments_only") is True
        or connection.public_config.get("shop_mode") == "test"
    )
    receipt_vat = binding_config.get("receipt_vat_code")
    if payment_start and (payload.receipt_email or receipt_vat is not None):
        if not payload.receipt_email:
            raise ApiError(
                "validation_failed", "Введите электронную почту для чека.", 422
            )
        if type(receipt_vat) is not int or not 1 <= receipt_vat <= 12:
            raise ApiError(
                "integration_configuration_required",
                "Кафе ещё настраивает чеки для онлайн-оплаты.",
                409,
            )
    quote: dict[str, object] = {}
    if payment_start and payload.expected_amount is not None:
        quote["expected_amount"] = payload.expected_amount
        quote["pending_intent"] = str(payload.pending_intent) if payload.pending_intent else None
    raw_claim = await rpc(
        "module-payment-reserve" if payment_start else "module-payment-current", **quote,
    )
    try:
        claim = ModulePaymentClaim.model_validate(raw_claim)
    except ValidationError as exc:
        raise invalid_response() from exc
    if payload.expected_amount is not None and claim.amount != payload.expected_amount:
        raise ApiError("conflict", "Сумма изменилась. Обновите счёт перед оплатой.", 409)
    if claim.state == "succeeded" and payment_start:
        return {"status": "succeeded"}
    if claim.state not in {"pending", "succeeded"}:
        raise invalid_response()

    async def settle(state: str) -> None:
        await rpc("module-payment-settle", intent=str(claim.id), amount=claim.amount, state=state)

    if payment_start:
        destination = urlsplit(target.target.url)
        receipt = None
        if payload.receipt_email and receipt_vat is not None:
            receipt = prepayment_receipt(
                email=payload.receipt_email, lines=claim.lines or [],
                amount_minor=claim.amount, vat_code=receipt_vat,
                is_booking=payload.kind == "booking",
            )
        payment_request = RuntimePaymentRequest.model_validate({
            "amount": Decimal(claim.amount) / 100,
            "description": "Заказ в MAX" if payload.kind == "order" else "Запись в MAX",
            "return_url": f"https://{destination.netloc}/?section=payments#payments-title",
            "idempotency_key": str(claim.id),
            "metadata": {"module_intent": str(claim.id)},
            "receipt": receipt,
        })

        async def confirm_shop() -> None:
            await _confirm_module_shop(session, project_id, project.owner_id, connection.id)

        async def start_payment() -> dict[str, Any]:
            result = await _create_yookassa_payment(
                session, connection, context, payment_request, test_only=test_only,
            )
            payment_data = _validate_module_payment(result, context, claim).model_dump()
            # Owner lookup must not rely on the initial (usually pending) payment status.
            payment_data["purchase"] = {
                "kind": payload.kind, "subject": str(payload.subject),
                "amount": int(claim.amount), "fiscal": receipt is not None,
            }
            return payment_data

        dispatch = identity | {"amount": claim.amount}
        if receipt is not None:
            # Keep the first receipt destination and tax data tied to this
            # attempt without storing the buyer's email in the operation log.
            receipt_bytes = json.dumps(receipt, sort_keys=True, ensure_ascii=True).encode()
            dispatch["fiscal_details"] = hmac.new(
                get_settings().jwt_secret.get_secret_value().encode(),
                b"module-fiscal-details\0" + claim.id.bytes + receipt_bytes,
                hashlib.sha256,
            ).hexdigest()
        try:
            dispatched = await integration_operations.execute_once(
                session, project_id=project_id, integration_id=connection.id, provider=provider,
                max_user_id=context.max_user_id, kind="module-payment", client_key=str(claim.id),
                payload=dispatch,
                send=start_payment, prepare=confirm_shop,
            )
        except ApiError as exc:
            if exc.code == "integration_request_rejected":
                await settle("canceled")
            raise
        payment = ModulePaymentResult.model_validate(
            {k: v for k, v in dispatched.items() if k != "purchase"}
        )
    else:
        recorded = (await session.scalars(select(IntegrationOperation).filter_by(
            project_id=project_id, integration_id=connection.id, provider=provider,
            max_user_id=str(context.max_user_id), kind="module-payment", client_key=str(claim.id),
            status="succeeded",
        ))).one_or_none()
        if recorded is None:
            raise ApiError("not_found", "Ссылка на оплату пока не подтверждена", 404)
        result = await _read_yookassa_payment(
            session, connection, context,
            RuntimePaymentStatusRequest(payment_id=recorded.result["id"]),
        )
        # Some status responses omit confirmation. Reuse the original redirect for
        # this exact payment only while the provider still reports it as pending.
        if (
            result.get("status") == "pending" and "confirmation" not in result
            and recorded.result.get("status") == "pending"
        ):
            result = result | {
                "confirmation": {"confirmation_url": recorded.result.get("confirmation_url")},
            }
        payment = _validate_module_payment(result, context, claim)
    if test_only and payment.test is not True:
        raise invalid_response()
    if claim.state == "succeeded" and payment.status != "succeeded":
        raise invalid_response()
    if claim.state == "pending" and payment.status in {"succeeded", "canceled"}:
        await settle(payment.status)
    return {
        "status": payment.status,
        # A fresh status lookup is bound to the same buyer, quote and provider ID.
        # Returning its pending redirect lets the buyer resume without starting again.
        "confirmation_url": payment.confirmation_url if payment.status == "pending" else None,
        "receipt_registration": payment.receipt_registration,
    }


@router.post("/{project_id}/leads", response_model=RuntimeLeadPublic)
async def create_runtime_lead(
    project_id: UUID,
    payload: RuntimeLeadRequest,
    session: SessionDep,
    request: Request,
    x_max_init_data: Annotated[str, Header(alias="X-MAX-Init-Data")] = "",
) -> RuntimeLeadPublic:
    context = await _runtime_context(session, project_id, x_max_init_data, request)
    connections = await _connections(session, project_id)
    connection = connections.get("bitrix24") or connections.get("amocrm")
    if connection is None:
        raise ApiError(
            "crm_integration_required",
            "Подключите Битрикс24 или amoCRM к этому приложению",
            status.HTTP_409_CONFLICT,
        )
    if connection.provider == "amocrm" and payload.idempotency_key is None:
        raise ApiError(
            "integration_request_rejected",
            "Обновите приложение: для заявки amoCRM требуется ключ безопасной отправки.",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    guard = (
        actor_dispatch_guard(session, project_id, context.max_user_id)
        if connection.provider == "amocrm"
        else nullcontext()
    )
    async with guard:
        credentials: dict[str, str] | None = None

        binding = (
            await session.scalars(
                select(ProjectIntegrationBinding).where(
                    ProjectIntegrationBinding.project_id == project_id,
                    ProjectIntegrationBinding.integration_id == connection.id,
                )
            )
        ).one_or_none()
        config = dict(binding.config) if binding else {}

        async def prepare() -> None:
            nonlocal credentials
            if connection.provider == "amocrm":
                await require_consent(session, project_id, context.max_user_id)
            if credentials is None:
                credentials = await _secrets(session, connection)

        async def send() -> dict[str, Any]:
            assert credentials is not None
            result = (
                await _send_runtime_lead(
                    connection,
                    credentials,
                    context,
                    payload,
                    config,
                )
            ).model_dump()
            if connection.provider == "amocrm":
                from yleum_api.services.amocrm import base_url

                result["_account_base_url"] = base_url(connection)
            return result

        if payload.idempotency_key is None:
            # Legacy Bitrix clients retain their response contract. amoCRM was
            # rejected above: its lead/note flow always needs a durable intent key.
            credentials = await _secrets(session, connection)
            return await _send_runtime_lead(connection, credentials, context, payload, config)
        operation_key = payload.idempotency_key
        result = await integration_operations.execute_once(
            session,
            project_id=project_id,
            integration_id=connection.id,
            provider=connection.provider,
            max_user_id=context.max_user_id,
            kind="lead",
            client_key=operation_key,
            payload=payload.model_dump(exclude={"idempotency_key"}),
            send=send,
            prepare=prepare,
        )
        if connection.provider == "amocrm":
            from yleum_api.services import amocrm

            if result.get("_account_base_url") != amocrm.base_url(connection):
                raise ApiError(
                    "integration_operation_conflict",
                    "Аккаунт CRM изменился. Проверьте предыдущую заявку.",
                    409,
                )

            # Persist the lead ID BEFORE the second external write. A note failure
            # must never turn a confirmed lead into a rejected/replayable creation.
            async def send_note() -> dict[str, Any]:
                assert credentials is not None
                async with amocrm.client(credentials) as client:
                    try:
                        response = await client.post(
                            f"{amocrm.base_url(connection)}/api/v4/leads/{result['id']}/notes",
                            json=[
                                {
                                    "note_type": "common",
                                    "params": {
                                        "text": amocrm.note_text(
                                            payload,
                                            project_id,
                                            context.max_user_id,
                                        )
                                    },
                                }
                            ],
                        )
                    except (
                        httpx.TimeoutException,
                        httpx.NetworkError,
                        httpx.RemoteProtocolError,
                    ) as exc:
                        raise ApiError(
                            "integration_provider_unavailable",
                            "Не удалось подтвердить примечание amoCRM",
                            503,
                        ) from exc
                if response.status_code >= 300:
                    raise _provider_failure("amoCRM", response)
                embedded = response_object(response).get("_embedded")
                notes = embedded.get("notes") if isinstance(embedded, dict) else None
                if not isinstance(notes, list) or not notes or not isinstance(notes[0], dict):
                    raise invalid_response()
                lead_id(notes[0].get("id"))
                return {"id": result["id"], "details_status": "recorded"}

            try:
                await integration_operations.execute_once(
                    session,
                    project_id=project_id,
                    integration_id=connection.id,
                    provider="amocrm",
                    max_user_id=context.max_user_id,
                    kind="lead_note",
                    client_key=operation_key,
                    payload={
                        "lead_id": result["id"],
                        "comment": payload.comment,
                        "source": payload.source,
                    },
                    send=send_note,
                    prepare=prepare,
                )
                result = {**result, "details_status": "recorded", "warning": None}
            except ApiError:
                result = {
                    **result,
                    "details_status": "unknown",
                    "warning": (
                        "Заявка создана. Передача комментария и источника не подтверждена. "
                        "Не отправляйте заявку повторно; свяжитесь с менеджером."
                    ),
                }
            receipt = (
                await session.scalars(
                    select(IntegrationOperation).where(
                        IntegrationOperation.project_id == project_id,
                        IntegrationOperation.provider == "amocrm",
                        IntegrationOperation.max_user_id == str(context.max_user_id),
                        IntegrationOperation.kind == "lead",
                        IntegrationOperation.client_key == operation_key,
                    )
                )
            ).one()
            receipt.result = result
            await session.commit()
        public = RuntimeLeadPublic.model_validate(result)
        from yleum_api.services.max_integration_analytics import record_confirmed_action

        await record_confirmed_action(
            session,
            project_id=project_id,
            user_id=context.max_user_id,
            provider=connection.provider,
            kind="lead",
            client_key=operation_key,
        )
        return public


async def _send_runtime_lead(
    connection: AccountIntegration,
    credentials: dict[str, str],
    context: RuntimeContext,
    payload: RuntimeLeadRequest,
    config: dict[str, Any] | None = None,
) -> RuntimeLeadPublic:
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            if connection.provider == "bitrix24":
                fields: dict[str, Any] = {
                    "TITLE": payload.name,
                    "NAME": payload.name,
                    "SOURCE_DESCRIPTION": payload.source,
                    "COMMENTS": (
                        f"{payload.comment or ''}\nMAX user: {context.max_user_id}"
                    ).strip(),
                }
                if payload.phone:
                    fields["PHONE"] = [{"VALUE": payload.phone, "VALUE_TYPE": "WORK"}]
                if payload.email:
                    fields["EMAIL"] = [{"VALUE": payload.email, "VALUE_TYPE": "WORK"}]
                if credentials.get("webhook_url"):
                    url = credentials["webhook_url"].rstrip("/") + "/crm.lead.add.json"
                    response = await client.post(url, json={"fields": fields})
                else:
                    endpoint = str(connection.public_config.get("client_endpoint") or "").rstrip(
                        "/"
                    )
                    response = await client.post(
                        f"{endpoint}/crm.lead.add.json",
                        json={
                            "auth": credentials.get("access_token"),
                            "fields": fields,
                        },
                    )
                if response.status_code >= 300:
                    raise _provider_failure("Битрикс24", response)
                result = response_object(response).get("result")
                return RuntimeLeadPublic(provider="bitrix24", id=lead_id(result))

            from yleum_api.services import amocrm

            base_url = amocrm.base_url(connection)
            response = await client.post(
                f"{base_url}/api/v4/leads/complex",
                headers={
                    "Authorization": f"Bearer {credentials.get('access_token', '')}",
                    "Content-Type": "application/json",
                },
                json=[amocrm.lead_body(payload, config or {})],
            )
            if response.status_code >= 300:
                raise _provider_failure("amoCRM", response)
            result = response.json()
            lead = result[0] if isinstance(result, list) and result else {}
            if not isinstance(lead, dict):
                raise invalid_response()
            return RuntimeLeadPublic(
                provider="amocrm",
                id=lead_id(lead.get("id")),
                details_status="unknown",
                warning="Заявка создана; передача комментария и источника ещё не подтверждена.",
            )
    except ApiError:
        raise
    except (httpx.TimeoutException, httpx.NetworkError) as exc:
        raise ApiError(
            "integration_provider_unavailable",
            "CRM временно недоступна",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        ) from exc
    except (ValueError, TypeError, KeyError) as exc:
        raise ApiError(
            "integration_response_invalid",
            "CRM вернула ответ неизвестного формата",
            status.HTTP_502_BAD_GATEWAY,
        ) from exc


@router.post(
    "/{project_id}/orders", response_model=RuntimeOrderPublic, response_model_exclude_unset=True
)
async def create_runtime_order(
    project_id: UUID,
    payload: RuntimeOrderRequest,
    session: SessionDep,
    request: Request,
    x_max_init_data: Annotated[str, Header(alias="X-MAX-Init-Data")] = "",
) -> RuntimeOrderPublic:
    context = await _runtime_context(session, project_id, x_max_init_data, request)
    connection = (await _connections(session, project_id)).get("moysklad")
    if connection is None:
        raise ApiError(
            "integration_not_found",
            "Подключите МойСклад к этому приложению",
            status.HTTP_409_CONFLICT,
        )
    credentials = await _secrets(session, connection)
    token = credentials.get("token")
    if not token:
        raise ApiError(
            "integration_configuration_invalid",
            "Переподключите МойСклад",
            status.HTTP_409_CONFLICT,
        )
    from yleum_api.services.integration_moysklad_orders import (
        PreparedOrder,
        prepare_customer_order,
        submit_customer_order,
    )

    try:
        async with httpx.AsyncClient(
            timeout=20,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json;charset=utf-8",
            },
        ) as client:
            prepared: PreparedOrder | None = None

            async def preflight() -> None:
                nonlocal prepared
                prepared = await prepare_customer_order(
                    client,
                    project_id=project_id,
                    max_user_id=context.max_user_id,
                    client_key=payload.idempotency_key,
                    buyer_name=payload.buyer_name,
                    phone=payload.phone,
                    lines=[(line.product_id, line.quantity) for line in payload.lines],
                    organization_id=connection.public_config.get("organization_id"),
                    store_id=connection.public_config.get("store_id"),
                )

            async def send() -> dict[str, Any]:
                assert prepared is not None
                buyer_lock = int.from_bytes(
                    hashlib.sha256(
                        f"moysklad:{project_id}:{context.max_user_id}".encode()
                    ).digest()[:8],
                    signed=True,
                )
                await session.execute(
                    text("SELECT pg_advisory_xact_lock(:key)"), {"key": buyer_lock}
                )
                return await submit_customer_order(client, prepared)

            result = await integration_operations.execute_once(
                session,
                project_id=project_id,
                integration_id=connection.id,
                provider="moysklad",
                max_user_id=context.max_user_id,
                kind="customer_order",
                client_key=payload.idempotency_key,
                payload=payload.model_dump(mode="json"),
                send=send,
                prepare=preflight,
                dispatch_result=lambda: {"snapshot": prepared.snapshot} if prepared else {},
            )
    except (httpx.TimeoutException, httpx.NetworkError) as exc:
        raise ApiError(
            "integration_provider_unavailable",
            "МойСклад временно недоступен",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        ) from exc
    public = RuntimeOrderPublic.model_validate(result)
    from yleum_api.services.max_integration_analytics import record_confirmed_action

    await record_confirmed_action(
        session,
        project_id=project_id,
        user_id=context.max_user_id,
        provider=connection.provider,
        kind="customer_order",
        client_key=payload.idempotency_key,
    )
    return public


@router.get("/{project_id}/catalog", response_model=RuntimeCatalogPublic)
async def get_runtime_catalog(
    project_id: UUID,
    session: SessionDep,
    request: Request,
    x_max_init_data: Annotated[str, Header(alias="X-MAX-Init-Data")] = "",
) -> RuntimeCatalogPublic:
    await _runtime_context(session, project_id, x_max_init_data, request)
    if await session.get(MaxModuleProject, project_id) is not None:
        raise ApiError("not_found", "Откройте импорт в каталоге приложения", 404)
    connections = await _connections(session, project_id)
    connection = connections.get("iiko") or connections.get("moysklad")
    if connection is None:
        raise ApiError(
            "integration_not_found",
            "Подключите iikoCloud или МойСклад к этому приложению",
            status.HTTP_409_CONFLICT,
        )
    return await _catalog_from_connection(session, connection)


class ModuleCatalogSource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["moysklad", "iiko"]


@router.post("/{project_id}/catalog/source", response_model=RuntimeCatalogPublic)
async def get_selected_module_catalog(
    project_id: UUID, payload: ModuleCatalogSource, session: SessionDep, request: Request,
) -> RuntimeCatalogPublic:
    context = await _runtime_context(session, project_id, "", request)
    project, target = await _module_target(session, context, payload.provider)
    result = await max_management._rpc(session, target, project.owner_id, {
        "op": "module-catalog-admin", "actor": str(context.max_user_id),
    })
    if result != {"allowed": True}:
        raise ApiError("not_found", "Откройте каталог администратора", 404)
    connection = (await _connections(session, project_id)).get(payload.provider)
    if connection is None:
        raise ApiError("integration_not_found", "Подключите сервис в студии Yleum", 409)
    return await _catalog_from_connection(session, connection)


async def _catalog_from_connection(
    session: SessionDep, connection: AccountIntegration,
) -> RuntimeCatalogPublic:
    credentials = await _secrets(session, connection)
    try:
        async with httpx.AsyncClient(
            timeout=20,
            headers={
                "Accept": (
                    "application/json;charset=utf-8"
                    if connection.provider == "moysklad"
                    else "application/json"
                ),
                "User-Agent": "Omnia-MAX-Runtime/1.0",
            },
        ) as client:
            if connection.provider == "moysklad":
                response = await client.get(
                    "https://api.moysklad.ru/api/remap/1.2/entity/product",
                    params={"limit": 100, "order": "updated,desc"},
                    headers={
                        "Authorization": f"Bearer {credentials.get('token', '')}",
                    },
                )
                if response.status_code >= 300:
                    raise _provider_failure("МойСклад", response)
                from yleum_api.services.integration_catalog import (
                    moysklad_items,
                    moysklad_quantities,
                )

                catalog = response_object(response)
                rows = catalog.get("rows")
                if not isinstance(rows, list):
                    raise invalid_response()
                identifiers = []
                for row in rows:
                    if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                        raise invalid_response()
                    identifiers.append(str(UUID(row["id"])))
                quantities: dict[str, float] = {}
                stock_store_id = connection.public_config.get("store_id")
                for offset in range(0, len(identifiers), 50):
                    stock_filter = "assortmentId=" + ",".join(identifiers[offset : offset + 50])
                    if stock_store_id:
                        stock_filter += ";storeId=" + str(stock_store_id)
                    stock_response = await client.get(
                        "https://api.moysklad.ru/api/remap/1.2/report/stock/all/current",
                        params={
                            "stockType": "freeStock",
                            "include": "zeroLines",
                            "filter": stock_filter,
                        },
                        headers={"Authorization": f"Bearer {credentials.get('token', '')}"},
                    )
                    if stock_response.status_code >= 300:
                        raise _provider_failure("МойСклад", stock_response)
                    for identifier, quantity in moysklad_quantities(stock_response.json()).items():
                        if identifier not in identifiers or identifier in quantities:
                            raise invalid_response()
                        quantities[identifier] = quantity
                items = moysklad_items(catalog, quantities)
                return RuntimeCatalogPublic(provider="moysklad", items=items)

            token_response = await client.post(
                "https://api-ru.iiko.services/api/1/access_token",
                json={"apiLogin": credentials.get("api_login", "")},
            )
            if token_response.status_code >= 300:
                raise _provider_failure("iikoCloud", token_response)
            access_token = response_object(token_response).get("token")
            if not isinstance(access_token, str) or not access_token.strip():
                raise invalid_response()
            auth_headers = {"Authorization": f"Bearer {access_token}"}
            organizations_response = await client.post(
                "https://api-ru.iiko.services/api/1/organizations",
                headers=auth_headers,
                json={},
            )
            if organizations_response.status_code >= 300:
                raise _provider_failure("iikoCloud", organizations_response)
            organizations = response_object(organizations_response).get("organizations")
            if not isinstance(organizations, list):
                raise invalid_response()
            if not organizations:
                raise ApiError(
                    "integration_configuration_invalid",
                    "В iikoCloud не найдена доступная организация",
                    status.HTTP_409_CONFLICT,
                )
            organization = organizations[0]
            if not isinstance(organization, dict):
                raise invalid_response()
            organization_id = organization.get("id")
            if not isinstance(organization_id, str) or not organization_id.strip():
                raise invalid_response()
            menu_response = await client.post(
                "https://api-ru.iiko.services/api/1/nomenclature",
                headers=auth_headers,
                json={"organizationId": organization_id, "startRevision": 0},
            )
            if menu_response.status_code >= 300:
                raise _provider_failure("iikoCloud", menu_response)
            from yleum_api.services.integration_catalog import iiko_items

            items = iiko_items(response_object(menu_response))
            return RuntimeCatalogPublic(provider="iiko", items=items)
    except ApiError:
        raise
    except (httpx.TimeoutException, httpx.NetworkError) as exc:
        raise ApiError(
            "integration_provider_unavailable",
            "Каталог временно недоступен",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        ) from exc
    except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
        raise ApiError(
            "integration_response_invalid",
            "Сервис каталога вернул неизвестный формат",
            status.HTTP_502_BAD_GATEWAY,
        ) from exc
