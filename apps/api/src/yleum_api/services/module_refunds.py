"""Owner-only settlement adjustments. A refund never reopens a paid order for collection."""

import hashlib
import json
import re
from datetime import datetime
from uuid import UUID

import httpx
from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from yleum_api.core.errors import ApiError
from yleum_api.models.app_integration import AccountIntegration, ProjectIntegrationBinding
from yleum_api.models.integration_operation import IntegrationOperation as Op
from yleum_api.services import integration_operations, max_management
from yleum_api.services.integration_credentials import load_credentials
from yleum_api.services.module_refund_lines import (
    RefundRequest,
    Row,
    invalid,
    lines,
    minor,
    money,
    receipt_payload,
)


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def identifier(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{10,128}", value):
        raise invalid()
    return value


def payments(project: UUID) -> Select[tuple[Op]]:
    return select(Op).where(
        Op.project_id == project,
        Op.provider == "yookassa",
        Op.kind == "module-payment",
        Op.status == "succeeded",
    )


def purchase_info(row: Op) -> Row | None:
    value = row.result.get("purchase")
    if value is None:
        return None
    if (
        not isinstance(value, dict)
        or value.get("kind") not in ("booking", "order")
        or type(value.get("amount")) is not int
        or type(value.get("fiscal")) is not bool
    ):
        raise invalid()
    return dict(
        kind=value["kind"],
        subject=identifier(value.get("subject")),
        amount=value["amount"],
        fiscal=value["fiscal"],
    )


async def active_shop(
    db: AsyncSession,
    project: UUID,
    owner: UUID,
) -> tuple[AccountIntegration, ProjectIntegrationBinding] | None:
    pair = (
        await db.execute(
            select(AccountIntegration, ProjectIntegrationBinding)
            .join(
                ProjectIntegrationBinding,
                ProjectIntegrationBinding.integration_id == AccountIntegration.id,
            )
            .where(
                AccountIntegration.user_id == owner,
                AccountIntegration.provider == "yookassa",
                AccountIntegration.status == "active",
                ProjectIntegrationBinding.project_id == project,
                ProjectIntegrationBinding.provider == "yookassa",
                ProjectIntegrationBinding.enabled.is_(True),
                ProjectIntegrationBinding.status == "ready",
            )
        )
    ).one_or_none()
    return pair._t if pair else None


async def listing(db: AsyncSession, project: UUID, owner: UUID, page: int, number: str) -> Row:
    shop = await active_shop(db, project, owner)
    query = payments(project)
    if number:
        # The app shows the first eight UUID characters. Older payments have
        # only an intent and a provider ID, without a purchase snapshot.
        subject = Op.result["purchase"]["subject"].astext
        normalized = number.removeprefix("№").strip().lower()
        match = subject == normalized
        if re.fullmatch(r"[a-f0-9]{8}", normalized):
            match = subject.startswith(normalized)
        query = query.where(
            (Op.result["id"].astext == number) | (Op.client_key == normalized) | match
        )
    rows = (
        await db.scalars(
            query.order_by(Op.created_at.desc(), Op.id.desc()).offset(page * 12).limit(13)
        )
    ).all()
    return {
        "connected": shop is not None,
        "more": len(rows) > 12,
        "items": [
            dict(
                id=str(row.id),
                number=identifier(row.result.get("id")),
                created=row.created_at.isoformat(),
                purchase=purchase_info(row),
            )
            for row in rows[:12]
        ],
    }


async def call(
    client: httpx.AsyncClient,
    path: str,
    params: dict[str, str] | None = None,
    *,
    body: Row | None = None,
    key: str = "",
) -> Row:
    try:
        if body is None:
            response = await client.get(path, params=params)
        else:
            response = await client.post(path, json=body, headers={"Idempotence-Key": key})
            if response.status_code in (400, 401, 403) and response.headers.get(
                "content-type", ""
            ).startswith("application/json"):
                error = response.json()
                if (
                    isinstance(error, dict)
                    and error.get("type") == "error"
                    and error.get("code")
                    in (
                        "invalid_request",
                        "invalid_credentials",
                        "forbidden",
                        "insufficient_funds",
                        "payment_method_limit_exceeded",
                        "permission_denied",
                        "invalid_parameter",
                        "not_found",
                    )
                ):
                    raise ApiError(
                        "integration_request_rejected",
                        "ЮKassa отклонила возврат. Проверьте права магазина, баланс и данные чека.",
                        422,
                    )
        response.raise_for_status()
        value = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ApiError(
            "refund_unavailable",
            "Нет подтверждения от ЮKassa. Обновите статус платежа перед следующим действием.",
            503,
        ) from exc
    if not isinstance(value, dict):
        raise invalid()
    return value


async def collection(client: httpx.AsyncClient, path: str, field: str, number: str) -> list[Row]:
    data = await call(client, path, {field: number, "limit": "100"})
    rows = data.get("items")
    if (
        data.get("next_cursor")
        or not isinstance(rows, list)
        or not all(isinstance(item, dict) for item in rows)
    ):
        raise invalid()
    return rows


def registration(row: Row) -> str | None:
    value = row.get("receipt_registration")
    if value not in (None, "pending", "succeeded", "canceled"):
        raise invalid()
    return str(value) if value else None


def refund_info(row: Row, number: str) -> Row:
    amount = minor(row.get("amount"))
    if (
        row.get("payment_id") != number
        or row.get("status") not in ("pending", "canceled", "succeeded")
        or not amount
    ):
        raise invalid()
    return dict(
        id=identifier(row.get("id")),
        amount=amount,
        status=row["status"],
        receipt=registration(row),
        created=row.get("created_at") if isinstance(row.get("created_at"), str) else None,
    )


async def remaining_lines(
    client: httpx.AsyncClient, number: str, total: int, paid: list[Row]
) -> list[Row]:
    available = lines(
        await collection(client, "receipts", "payment_id", number), "payment", number, total
    )
    for refund in paid:
        rid = refund["id"]
        available.subtract(
            lines(
                await collection(client, "receipts", "refund_id", rid),
                "refund",
                rid,
                refund["amount"],
            )
        )
    if any(n < 0 for n in available.values()):
        raise invalid()
    return [
        dict(name=name, price=price, vat=vat, subject=subject, count=count)
        for (name, price, vat, subject), count in sorted(available.items())
        if count
    ]


async def inspect_payment(
    db: AsyncSession,
    client: httpx.AsyncClient,
    op: Op,
    shop: str,
    test_only: bool,
    requires_receipt: bool,
) -> Row:
    number = identifier(op.result.get("id"))
    attempts = (
        await db.scalars(
            select(Op).where(
                Op.project_id == op.project_id,
                Op.provider == "yookassa",
                Op.kind == "module-refund",
                Op.client_key.startswith(str(op.id) + ":"),
            )
        )
    ).all()
    payment = await call(client, "payments/" + number)
    meta = payment.get("metadata")
    recipient = payment.get("recipient")
    test = payment.get("test")
    if (
        payment.get("id") != number
        or not isinstance(meta, dict)
        or meta.get("omnia_project_id") != str(op.project_id)
        or meta.get("module_intent") != op.client_key
        or meta.get("max_user_id") != op.max_user_id
        or not isinstance(recipient, dict)
        or recipient.get("account_id") != shop
        or type(test) is not bool
        or (test_only and not test)
        or payment.get("status") not in ("succeeded", "pending", "canceled", "waiting_for_capture")
    ):
        raise invalid()
    total = minor(payment.get("amount"))
    returned = minor(payment.get("refunded_amount", money(0)))
    if not 0 <= returned <= total or not total:
        raise invalid()
    purchase = purchase_info(op)
    if purchase:
        if purchase["amount"] != total:
            raise invalid()
        requires_receipt = requires_receipt or purchase["fiscal"]
    receipt = registration(payment)
    fiscal = (
        requires_receipt or receipt is not None or op.result.get("receipt_registration") is not None
    )
    history = await collection(client, "refunds", "payment_id", number)
    refunds = sorted([refund_info(x, number) for x in history], key=lambda x: x["id"])
    paid = [x for x in refunds if x["status"] == "succeeded"]
    if len({x["id"] for x in refunds}) != len(refunds):
        raise invalid()
    blocked = ""
    if payment["status"] in ("pending", "waiting_for_capture"):
        blocked = (
            "Оплата пока не подтверждена. Сверьте статус позже. "
            "Если деньги уже списаны, проверьте платёж в ЮKassa по его номеру."
        )
    elif payment["status"] != "succeeded" or payment.get("paid") is not True:
        blocked = "Возврат доступен только после успешной оплаты."
    elif any(x["status"] == "pending" for x in refunds):
        blocked = "ЮKassa обрабатывает возврат. Обновите статус позже."
    elif sum(x["amount"] for x in paid) != returned:
        blocked = "ЮKassa ещё сверяет суммы. Обновите статус позже."
    elif returned == total:
        blocked = "Вся сумма возвращена."
    elif payment.get("refundable") is not True:
        blocked = "ЮKassa пока не разрешает возврат по этому платежу."
    elif fiscal and receipt != "succeeded":
        blocked = "Проверьте регистрацию исходного чека в ЮKassa."
    for attempt in attempts:
        if attempt.status == "rejected":
            continue
        saved = attempt.result
        matches = [
            row
            for row in history
            if (
                row["id"] == saved["id"]
                if saved.get("id")
                else bool(saved.get("reference"))
                and row.get("description") == saved.get("reference")
            )
        ]
        if len(matches) != 1 or minor(matches[0]["amount"]) != saved.get("amount"):
            blocked = "Повтор заблокирован. Сверьте возврат в ЮKassa и обновите статус."
    items: list[Row] = []
    if fiscal and not blocked:
        try:
            items = await remaining_lines(client, number, total, paid)
        except ApiError:
            if returned:
                blocked = "Состав оставшихся позиций не подтверждён. Оформите возврат в ЮKassa."
    final = (payment["status"] == "succeeded" and payment.get("paid") is True) or (
        payment["status"] == "canceled" and payment.get("paid") is False and not returned
    )
    can_sync = (
        final
        and not any(row["status"] == "pending" for row in refunds)
        and sum(row["amount"] for row in paid) == returned
    )
    state = dict(
        can_sync=can_sync,
        captured=payment.get("captured_at") if payment["status"] == "succeeded" else None,
        number=number,
        shop=shop,
        test=test,
        status=payment["status"],
        total=total,
        returned=returned,
        fiscal=fiscal,
        receipt=receipt,
        lines=items,
        refunds=refunds,
        blocked=blocked,
    )
    return dict(
        **state,
        attempt=len(attempts),
        version=digest([str(op.id), str(op.integration_id), len(attempts), state]),
    )


async def process(
    db: AsyncSession, project: UUID, owner: UUID, operation: UUID, request: RefundRequest | None
) -> Row:
    op = await db.scalar(payments(project).where(Op.id == operation))
    if op is None:
        raise ApiError("not_found", "Платёж не найден", 404)
    pair = await active_shop(db, project, owner)
    if not pair or pair[0].id != op.integration_id:
        raise ApiError("conflict", "Подключите исходный магазин ЮKassa в настройках проекта.", 409)
    connection, binding = pair
    credentials = await load_credentials(db, connection)
    shop = str(connection.public_config.get("shop_id") or "")
    if not shop or not (credentials.get("access_token") or credentials.get("secret_key")):
        raise invalid()
    token = credentials.get("access_token")
    headers = {"Authorization": "Bearer " + token} if token else {}
    config = binding.config or {}
    async with httpx.AsyncClient(
        base_url="https://api.yookassa.ru/v3/",
        timeout=10,
        headers=headers,
        auth=None if token else (shop, credentials["secret_key"]),
    ) as client:
        state = await inspect_payment(
            db,
            client,
            op,
            shop,
            config.get("test_payments_only") is True
            or connection.public_config.get("shop_mode") == "test",
            config.get("receipt_vat_code") is not None,
        )
        if request is None:
            return state
        if (
            state["blocked"]
            or request.version != state["version"]
            or request.amount > state["total"] - state["returned"]
        ):
            raise ApiError(
                "conflict", "Условия изменились. Обновите статус и проверьте сумму.", 409
            )
        # Competing tabs share one durable dispatch slot even when their amounts differ.
        key = digest([str(op.id), state["attempt"]])
        reference = "Yleum " + key[:24]
        audit = dict(owner=str(owner), amount=request.amount, reference=reference)
        body = dict(
            payment_id=state["number"],
            amount=money(request.amount),
            description=reference,
            **receipt_payload(request, state),
        )

        async def send() -> Row:
            result = refund_info(await call(client, "refunds", body=body, key=key), state["number"])
            if result["amount"] != request.amount:
                raise invalid()
            return {**audit, **result}

        try:
            result = await integration_operations.execute_once(
                db,
                project_id=project,
                integration_id=connection.id,
                provider="yookassa",
                max_user_id=int(op.max_user_id),
                kind="module-refund",
                client_key=f"{op.id}:{key}",
                payload=audit,
                dispatch_result=lambda: audit,
                send=send,
            )
        except ApiError as exc:
            if exc.code == "integration_request_rejected":
                raise
            raise ApiError(
                "conflict",
                "Сверьте статус в ЮKassa до повторной отправки.",
                409,
            ) from exc
        return {k: result[k] for k in ("id", "amount", "status", "receipt")}


def _timestamp(value: object) -> str:
    if not isinstance(value, str):
        raise invalid()
    try:
        instant = datetime.fromisoformat(value)
    except ValueError as exc:
        raise invalid() from exc
    if instant.tzinfo is None:
        raise invalid()
    return instant.isoformat()


async def sync_returns(db: AsyncSession, project: UUID, owner: UUID, operation: UUID) -> Row:
    """Reconcile a final provider state in the app. No provider writes or new intents."""
    state = await process(db, project, owner, operation, None)
    if not state["can_sync"]:
        raise invalid()
    op = await db.scalar(payments(project).where(Op.id == operation))
    if op is None or op.result.get("id") != state["number"]:
        raise invalid()
    purchase = purchase_info(op)
    entries = [
        {"id": row["id"], "amount": row["amount"], "created": _timestamp(row["created"])}
        for row in state["refunds"]
        if row["status"] == "succeeded"
    ]
    settlement = {
        "state": state["status"],
        "captured": _timestamp(state["captured"]) if state["captured"] is not None else None,
        "purchase": (
            {"kind": purchase["kind"], "subject": purchase["subject"]} if purchase else None
        ),
    }
    owned = await max_management._owned(db, project, owner)
    try:
        target = await max_management._prepare(db, owned, owner, module_operations=True)
        result = await max_management._rpc(
            db,
            target,
            owner,
            {
                "op": "module-refund-sync",
                "actor": op.max_user_id,
                "intent": op.client_key,
                "total": state["total"],
                "refunds": entries,
                "settlement": settlement,
            },
        )
    except (max_management._State, ApiError, httpx.HTTPError, TimeoutError) as exc:
        raise ApiError(
            "conflict",
            "Нет подтверждения от приложения. Проверьте сумму и обновите публикацию, "
            "если она старая. Затем повторите сверку. Повторно платить не нужно.",
            409,
        ) from exc
    if (
        not isinstance(result, dict)
        or type(result.get("count")) is not int
        or result["count"] != len(entries)
    ):
        raise invalid()
    return {"count": len(entries), "status": state["status"]}
