"""Centralized environment-driven configuration.

R-02 (hide what changes): all env access goes through `get_settings()`. If we
later swap pydantic-settings for vault / SSM, only this module changes.

Text generation runs through **llmgw.ru** and its OpenAI-compatible API at
`https://api.llmgw.ru/v1`. Omnia's native-agent endpoint adapts Anthropic-shaped
tool turns to llmgw's documented OpenAI tool-calling contract.

AITunnel text fallback has a separate credential and is disabled by default.
Its optional image/video products retain their own key. `proxyapi.ru` remains only for
speech-to-text (whisper) and the optional `gpt-image-1` model.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated
from uuid import UUID

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- llmgw.ru — text, vision, and tool-calling LLM upstream ---
    llmgw_api_key: SecretStr | None = None
    llmgw_base_url: str = "https://api.llmgw.ru/v1"
    # Non-secret, operator-verified provider account identity. Unset means
    # statements cannot automatically confirm this call's organization.
    llmgw_organization_id: str | None = None

    @field_validator("llmgw_organization_id", "aitunnel_text_organization_id", mode="before")
    @classmethod
    def empty_organization_is_unconfigured(cls, value: object) -> object:
        # Compose supplies an empty default for existing deployments.
        return None if value == "" else value

    # --- aitunnel.ru — optional image/video upstream only ---
    aitunnel_api_key: SecretStr | None = None
    aitunnel_base_url: str = "https://api.aitunnel.ru/v1"

    # Text fallback never borrows the media credential or organization.
    aitunnel_text_api_key: SecretStr | None = None
    aitunnel_text_fallback_enabled: bool = False
    aitunnel_text_organization_id: str | None = None

    # --- proxyapi.ru — ONLY for whisper speech-to-text (+ legacy gpt-image) ---
    # Speech-to-text (whisper) + the optional gpt-image-1 image model. Same key +
    # balance for both. The openai contract expects the `/v1` already on the base.
    proxyapi_api_key: SecretStr | None = None
    proxyapi_openai_base_url: str = "https://api.proxyapi.ru/openai/v1"

    database_url: str = "postgresql://omnia:omnia@localhost:5432/omnia"
    generation_provider_attempts_enabled: bool = False
    max_demo_opencode: bool = False
    # At most two explicit projects can use signed, retained Kimi turns.
    max_kimi_pilot_project_ids: Annotated[tuple[UUID, ...], NoDecode] = Field(default=(), validate_default=False)
    max_kimi_repair_project_ids: Annotated[tuple[UUID, ...], NoDecode] = Field(default=(), validate_default=False)

    @field_validator("max_kimi_pilot_project_ids", "max_kimi_repair_project_ids", mode="before")
    @classmethod
    def parse_kimi_pilot_project_ids(cls, value: object) -> tuple[UUID, ...]:
        if not isinstance(value, str):
            raise ValueError("Kimi pilot projects must be a comma-separated UUID list")
        if not value.strip():
            return ()
        entries = [entry.strip() for entry in value.split(",")]
        if len(entries) > 2 or len(set(entries)) != len(entries):
            raise ValueError("Kimi pilot requires at most two distinct project UUIDs")
        try:
            projects = tuple(UUID(entry) for entry in entries)
        except ValueError:
            raise ValueError("Kimi pilot project IDs must be canonical UUIDs") from None
        if any(str(project) != entry for project, entry in zip(projects, entries, strict=True)):
            raise ValueError("Kimi pilot project IDs must be canonical UUIDs")
        return projects
    # Durable response bodies remain private and OFF until rollout readiness.
    generation_response_retention_enabled: bool = False
    generation_response_cleanup_enabled: bool = False
    generation_response_signing_secret: SecretStr | None = None
    generation_response_capacity_signing_secret: SecretStr | None = None
    generation_response_capacity_url: str = "http://api:8000/api/_internal/generation-response-capacity"
    generation_response_s3_endpoint: str = "minio:9000"
    generation_response_s3_access_key: SecretStr | None = None
    generation_response_s3_secret_key: SecretStr | None = None
    generation_response_s3_secure: bool = False
    generation_response_s3_bucket: str = "generation-responses"
    generation_response_retention_seconds: int = 604800
    generation_response_storage_epoch: str | None = None
    generation_response_storage_budget_bytes: int | None = None
    generation_response_capacity_min_free_bytes: int | None = None

    @field_validator(
        "generation_response_storage_budget_bytes", "generation_response_capacity_min_free_bytes",
        mode="before",
    )
    @classmethod
    def empty_response_capacity_is_unconfigured(cls, value: object) -> object:
        return None if value == "" else value

    redis_url: str = "redis://localhost:6379/1"

    # Speech-to-text (voice prompt dictation) upstream model on proxyapi's OpenAI
    # surface. whisper-1 is the cheap, RU-capable default; swap to
    # gpt-4o-mini-transcribe for higher quality. Env: TRANSCRIBE_MODEL.
    transcribe_model: str = "whisper-1"

    safety_filter_enabled: bool = True
    cache_ttl_seconds: int = 3600
    min_balance_rub: float = 5.0

    # Read timeout for one long agentic pass, which can spend tens of
    # seconds; 240s tolerates the spike while staying under the api llm_client's
    # 300s read timeout so a genuine hang still surfaces cleanly.
    # Env: REQUEST_TIMEOUT_SECONDS.
    request_timeout_seconds: int = 240

    # Trusted Project Cell runner auth for /v1/project-cell/messages. Legacy
    # /v1/messages stays public to the API service and does not require this.
    runner_auth_secret: SecretStr | None = None
    runner_auth_issuer: str | None = None
    runner_auth_audience: str = "omnia-project-cell-runner"
    runner_auth_max_ttl_seconds: int = 300

    log_level: str = "INFO"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
