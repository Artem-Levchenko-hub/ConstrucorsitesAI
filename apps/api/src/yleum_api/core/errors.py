from collections.abc import Sequence
from typing import Any, Literal

from fastapi import Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel

ErrorCode = Literal[
    "feature_disabled",
    "validation_failed",
    "unauthorized",
    "forbidden",
    "not_found",
    "rate_limited",
    "wallet_empty",
    "generation_credits_exhausted",
    "design_allowance_exhausted",
    "module_trial_exhausted",
    "design_request_in_progress",
    "model_unavailable",
    "advice_unavailable",
    "internal_error",
    "conflict",
    # Typed owner-management and managed-business failures.
    "unsupported",
    "unavailable",
    "revision_conflict",
    "operation_conflict",
    "quote_changed",
    "invalid_request",
    # Separate project team and work queues.
    "staff_access_denied",
    "staff_assignee_unavailable",
    "staff_checkout_not_enabled",
    "staff_invite_account_mismatch",
    "staff_invite_invalid",
    "staff_member_exists",
    "staff_order_scheduled",
    "staff_queue_active",
    "staff_queue_already_enabled",
    "staff_record_changed",
    "staff_team_limit",
    "staff_test_order",
    "staff_verification_required",
    # Why a prompt (or another claim on the project) was refused with 409. The
    # client must not guess: only `generation_active` means "a build is running".
    "generation_active",
    "project_busy",
    "generation_draining",
    "restoration_active",
    "publication_migration_active",
    "idempotency_conflict",
    "project_question_required",
    "source_changed",
    # V2: orchestrator-proxy errors surfaced through apps/api/services/orchestrator_client.
    # `unavailable` = transport / 5xx / token missing (503). `rejected` = orchestrator
    # returned 4xx that we passed through (400/404/etc).
    "orchestrator_unavailable",
    "orchestrator_rejected",
    "project_empty",
    "bad_request",
    "topup_disabled",
    "too_large",
    "upload_failed",
    "reference_images_expired",
    "font_unavailable",
    "font_target_unavailable",
    "no_snapshot",
    # Проект без своей ячейки: среды приложения не существует.
    "runtime_unavailable",
    "deploy_not_proven",
    "max_integration_not_found",
    "max_integration_required",
    "max_token_invalid",
    "max_bot_already_bound",
    "max_bot_binding_busy",
    "max_api_unavailable",
    "max_api_tls_untrusted",
    "max_project_required",
    "max_deploy_required",
    "max_webhook_failed",
    "integration_not_found",
    "integration_credentials_invalid",
    "integration_credentials_corrupted",
    "integration_provider_unavailable",
    "integration_connection_failed",
    "integration_oauth_unavailable",
    "integration_oauth_state_invalid",
    "account_connection_replacement_requires_confirmation",
    "integration_request_rejected",
    "integration_request_failed",
    "integration_configuration_invalid",
    "integration_response_invalid",
    "integration_operation_unknown",
    "integration_operation_conflict",
    "integration_configuration_required",
    "consent_required",
    "consent_revoked",
    "consent_policy_outdated",
    "consent_policy_invalid",
    "consent_revision_conflict",
    "consent_event_conflict",
    "consent_busy",
    "integration_provider_failed",
    "moysklad_admin_required",
    "moysklad_already_linked",
    "moysklad_app_invalid",
    "moysklad_connection_conflict",
    "moysklad_context_invalid",
    "moysklad_not_found",
    "moysklad_pairing_invalid",
    "moysklad_replay",
    "moysklad_request_invalid",
    "moysklad_unauthorized",
    "moysklad_unavailable",
    "max_init_data_invalid",
    "unsafe_generated_backend",
    "payment_integration_required",
    "ai_integration_required",
    "crm_integration_required",
    # Yleum account, legal and payment lifecycle.
    "max_registration_required",
    "email_verification_required",
    "phone_verification_required",
    "promo_unavailable",
    "phone_invalid",
    "phone_delivery_unavailable",
    "phone_rate_limited",
    "phone_already_registered",
    "legal_acceptance_required",
    "legal_version_outdated",
    "account_unavailable",
    "billing_account_not_found",
    "email_delivery_unavailable",
    "token_invalid",
    "code_invalid",
    "code_expired",
    "code_attempts_exceeded",
    "payments_unavailable",
    "payment_provider_unavailable",
    "invalid_webhook",
    "subscription_already_active",
    "subscription_checkout_in_progress",
    "subscription_plan_not_purchasable",
    "subscription_consent_required",
    "subscription_auto_renew_unavailable",
    "subscription_management_unavailable",
    "subscription_entitlement_required",
    # A numeric plan limit (projects, publish slots, always-on slots) is used up.
    # `details` carries {entitlement, limit, used, plan_code, plan_version} so
    # the client can say exactly which limit and by how much.
    "entitlement_exceeded",
    "refund_unavailable",
    "refund_balance_used",
    # Вход через VK ID / Яндекс ID — routers/auth_oauth.py. Ошибки самого
    # рукопожатия (браузер приходит на callback навигацией, не fetch-ем)
    # возвращаются редиректом на /login?oauth_error=<код> с теми же кодами.
    "oauth_provider_unavailable",
    "oauth_state_invalid",
    "oauth_exchange_failed",
    "oauth_email_required",
    "oauth_ticket_invalid",
    "oauth_account_confirmation_required",
]


class ErrorBody(BaseModel):
    code: ErrorCode
    message: str
    details: dict[str, Any] | None = None


class ApiError(Exception):
    def __init__(
        self,
        code: ErrorCode,
        message: str,
        status_code: int = status.HTTP_400_BAD_REQUEST,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details
        super().__init__(message)


async def api_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ApiError)
    body = ErrorBody(code=exc.code, message=exc.message, details=exc.details)
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": body.model_dump(exclude_none=True)},
    )


_RUNTIME_FORM_ROUTES = {
    "/api/runtime/projects/{project_id}/leads": (
        ("name", "phone", "email"),
        "Проверьте данные заявки и повторите отправку.",
    ),
    "/api/runtime/projects/{project_id}/orders": (
        ("buyer_name", "phone"),
        "Проверьте данные заказа и повторите отправку.",
    ),
}
_RUNTIME_FIELD_MESSAGES = {
    "name": {
        "missing": "Укажите имя.",
        "string_too_short": "Укажите имя.",
        "string_too_long": "Имя должно содержать не более 200 символов.",
        "string_type": "Имя должно быть текстом.",
    },
    "buyer_name": {
        "missing": "Укажите имя покупателя.",
        "string_too_short": "Укажите имя покупателя.",
        "string_too_long": "Имя покупателя должно содержать не более 200 символов.",
        "string_type": "Имя покупателя должно быть текстом.",
    },
    "phone": dict.fromkeys(
        ("value_error", "string_too_long", "string_type"),
        "Введите корректный телефон.",
    ),
    "email": dict.fromkeys(
        ("value_error", "string_too_long", "string_type"),
        "Введите корректную электронную почту.",
    ),
}


def _validation_message(request: Request, errors: Sequence[Any]) -> str:
    route = request.scope.get("route")
    if (
        request.method != "POST"
        or not isinstance(route, APIRoute)
        or "POST" not in route.methods
        or route.path not in _RUNTIME_FORM_ROUTES
    ):
        return "request validation failed"
    fields, fallback = _RUNTIME_FORM_ROUTES[route.path]
    failures: set[tuple[str, str]] = set()
    for error in errors:
        if not isinstance(error, dict):
            continue
        location, kind = error.get("loc"), error.get("type")
        if (
            isinstance(location, (list, tuple))
            and len(location) == 2
            and location[0] == "body"
            and isinstance(location[1], str)
            and isinstance(kind, str)
        ):
            failures.add((location[1], kind))
    # Fixed field/type priority and fixed strings: never echo input, msg or ctx.
    for field in fields:
        for kind, message in _RUNTIME_FIELD_MESSAGES[field].items():
            if (field, kind) in failures:
                return message
    return fallback


async def validation_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    body = ErrorBody(
        code="validation_failed",
        message=_validation_message(request, exc.errors()),
        # Pydantic input, ctx and custom validator messages can contain passwords
        # or complete rejected bodies. Only stable field/type metadata is public.
        details={"errors": [
            {"type": error["type"], "loc": error["loc"]}
            for error in exc.errors()
        ]},
    )
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={"error": body.model_dump(exclude_none=True)},
    )


async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    body = ErrorBody(code="internal_error", message="internal server error")
    return JSONResponse(status_code=500, content={"error": body.model_dump(exclude_none=True)})
