"""The public demo grants a private MAX workspace, never an operator account."""

from fastapi import Request

from yleum_api.core.config import Settings, get_settings
from yleum_api.core.errors import ApiError
from yleum_api.models.user import User

GUEST_SOURCE = "max_demo_guest"


def guest_identity(user: User) -> bool:
    return user.is_anon is True and user.signup_source == GUEST_SOURCE


def is_demo_guest(user: User, settings: Settings | None = None) -> bool:
    return bool(
        guest_identity(user)
        and user.status == "active" and user.role == "user"
        and user.email is None and user.password_hash is None
        and (settings or get_settings()).max_demo_opencode
    )


_PROJECT = "/api/projects/{project_id}"
_GUEST_WRITES = {
    ("POST", "/api/auth/demo-guest"),
    ("POST", "/api/auth/logout"),
    ("POST", "/api/projects"),
    ("DELETE", _PROJECT),
    ("POST", _PROJECT + "/prompt"),
    ("POST", _PROJECT + "/chat/question"),
    ("POST", _PROJECT + "/generation/cancel"),
    ("POST", _PROJECT + "/runtime/start"),
    ("POST", _PROJECT + "/max/preview-session"),
    ("POST", _PROJECT + "/max/sync-kit"),
    ("POST", _PROJECT + "/client-error"),
}


def check_guest_request(request: Request, user: User | None) -> None:
    """Match the resolved route, never raw paths. The handlers still check project ownership."""
    if user is None or not guest_identity(user):
        return
    path = request.scope["route"].path
    if is_demo_guest(user) and (
        (request.method, path) in _GUEST_WRITES
        or (request.method == "GET" and (
            path in {"/api/auth/me", "/api/max/account/access", "/api/projects", _PROJECT}
            or path.startswith(_PROJECT + "/")
        ))
    ):
        return
    raise ApiError("forbidden", "В деморежиме доступны генерация и предпросмотр.", 403)
