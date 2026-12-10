from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from yleum_api.core.deps import SessionDep
from yleum_api.core.ratelimit import rate_limit_auth
from yleum_api.core.request_origin import require_web_origin
from yleum_api.services import product_metrics_access as access

router = APIRouter(prefix="/api/admin/product-metrics", tags=["product-metrics"])


class DashboardLogin(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    password: SecretStr = Field(min_length=1, max_length=128)


@router.get("/session", dependencies=[Depends(access.require_product_metrics_admin)])
async def session_status(response: Response) -> dict[str, bool]:
    response.headers["Cache-Control"] = "private, no-store"
    return {"authenticated": True}


@router.post(
    "/login", status_code=204, dependencies=[Depends(require_web_origin), Depends(rate_limit_auth)],
)
async def login(payload: DashboardLogin, session: SessionDep, response: Response) -> None:
    token = await access.create_dashboard_session(session, payload.password.get_secret_value())
    response.headers["Cache-Control"] = "private, no-store"
    response.set_cookie(access.COOKIE, token, max_age=access.TTL_SECONDS, path="/", httponly=True,
                        secure=True, samesite="strict")


@router.post("/logout", status_code=204, dependencies=[Depends(require_web_origin)])
async def logout(request: Request, response: Response) -> None:
    await access.close_dashboard_session(request)
    response.headers["Cache-Control"] = "private, no-store"
    response.delete_cookie(access.COOKIE, path="/", httponly=True, secure=True, samesite="strict")
