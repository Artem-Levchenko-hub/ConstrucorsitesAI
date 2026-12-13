from dataclasses import dataclass
from typing import Literal

from yleum_api.core.config import Settings, get_settings
from yleum_api.core.demo_guest import is_demo_guest
from yleum_api.models.user import User


@dataclass(frozen=True, slots=True)
class ProjectCellAccessDecision:
    enabled: bool
    provider: Literal["legacy", "docker_owner_canary"]
    reason: str


def has_project_cell_identity_proof(user: User) -> bool:
    """Provider eligibility after canonical admission; never manufacture email proof.

    Keep existing email eligibility for legacy assignments while accepting the
    server-owned verified phone pair. Request admission separately enforces the
    active rollout policy and canonical email receipts where required.
    """
    return bool(
        user.email is not None
        and (user.email_verified_at is not None or (user.phone_e164 and user.phone_verified_at))
    )


def admit_new_project_cell(user: User, settings: Settings | None = None) -> bool:
    """New-project admission only; never use a rollout flag to classify old data."""
    config = settings or get_settings()
    return (
        config.project_cell_general_availability_enabled is True
        and user.status == "active"
        and (is_demo_guest(user, config) if user.is_anon else has_project_cell_identity_proof(user))
    )


def decide_project_cell_selection(
    user: User,
    *,
    project_cell_enabled: bool = False,
    has_workspace: bool = False,
    settings: Settings | None = None,
) -> ProjectCellAccessDecision:
    """Choose storage/runtime, not request authorization or record permissions.

    A persisted assignment cannot fall back to legacy when admission is disabled.
    Existing owner/active-account checks remain at the API and generation boundary.
    """
    if has_workspace is True:
        return ProjectCellAccessDecision(True, "docker_owner_canary", "durable_workspace")
    if project_cell_enabled is True:
        return ProjectCellAccessDecision(True, "docker_owner_canary", "project_admitted")
    return decide_project_cell_access(user, settings)


def decide_project_cell_access(
    user: User,
    settings: Settings | None = None,
) -> ProjectCellAccessDecision:
    config = settings or get_settings()
    if not config.project_cell_docker_canary_enabled:
        return ProjectCellAccessDecision(False, "legacy", "feature_disabled")
    if user.status != "active" or user.is_anon:
        return ProjectCellAccessDecision(False, "legacy", "account_ineligible")
    if user.email is None or not has_project_cell_identity_proof(user):
        return ProjectCellAccessDecision(False, "legacy", "email_unverified")
    if user.email.strip().casefold() not in config.project_cell_canary_email_set:
        return ProjectCellAccessDecision(False, "legacy", "account_not_allowlisted")
    return ProjectCellAccessDecision(True, "docker_owner_canary", "owner_canary")
