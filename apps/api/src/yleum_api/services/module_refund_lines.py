"""Only reconstruct the simple prepayment lines issued by modular applications."""

import re
from collections import Counter
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StrictInt

from yleum_api.core.errors import ApiError

Row = dict[str, Any]
Line = tuple[str, int, int, str]


class RefundRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(pattern=r"^[a-f0-9]{64}$")
    amount: int = Field(strict=True, gt=0, le=99999999999)
    quantities: list[StrictInt] = Field(default_factory=list, max_length=80)
    email: EmailStr | None = Field(default=None, repr=False, max_length=254)
    automatic_receipt: bool = Field(default=False, strict=True)


def invalid() -> ApiError:
    return ApiError("conflict", "Не удалось сверить платёж или чек. Проверьте его в ЮKassa.", 409)


def minor(value: object) -> int:
    if not isinstance(value, dict) or value.get("currency") != "RUB":
        raise invalid()
    raw = value.get("value")
    if not isinstance(raw, str) or not re.fullmatch(r"[0-9]{1,9}\.\d{2}", raw, re.ASCII):
        raise invalid()
    return int(raw.replace(".", ""))


def money(amount: int) -> Row:
    return {"value": f"{amount // 100}.{amount % 100:02d}", "currency": "RUB"}


def lines(receipts: list[Row], field: str, identifier: str, expected: int) -> Counter[Line]:
    # A payment lookup can also include receipts from earlier refunds.
    if field == "payment":
        receipts = [row for row in receipts if row.get("type") != "refund"]
    if len(receipts) != 1:
        raise invalid()
    receipt = receipts[0]
    items = receipt.get("items")
    if (
        receipt.get(field + "_id") != identifier
        or receipt.get("type") != field
        or receipt.get("status") != "succeeded"
        or not isinstance(items, list)
        or not 1 <= len(items) <= 80
        or receipt.get("tax_system_code")
    ):
        raise invalid()
    counts: Counter[Line] = Counter()
    for item in items:
        if not isinstance(item, dict):
            raise invalid()
        name, vat, subject = (
            item.get("description"),
            item.get("vat_code"),
            item.get("payment_subject"),
        )
        quantity = item.get("quantity")
        if (
            not isinstance(name, str)
            or not 1 <= len(name.strip()) <= 120
            or type(vat) is not int
            or not 1 <= vat <= 12
            or subject not in ("commodity", "service")
            or item.get("payment_mode") != "full_prepayment"
            or any(
                item.get(k)
                for k in (
                    "mark_code_info",
                    "mark_code",
                    "agent_type",
                    "supplier",
                    "excise",
                    "country_of_origin_code",
                    "customs_declaration_number",
                    "payment_subject_industry_details",
                )
            )
            or item.get("measure") not in (None, "piece")
            or not isinstance(quantity, str)
            or not re.fullmatch(r"[1-9][0-9]?(?:\.0{1,3})?", quantity)
        ):
            raise invalid()
        price = minor(item.get("amount"))
        if not price:
            raise invalid()
        counts[name, price, vat, subject] += int(Decimal(quantity))
    if sum(k[1] * q for k, q in counts.items()) != expected:
        raise invalid()
    return counts


def receipt_payload(request: RefundRequest, state: Row) -> Row:
    if not state["fiscal"]:
        if request.email or request.quantities or request.automatic_receipt:
            raise invalid()
        return {}
    if request.automatic_receipt:
        if request.amount != state["total"] or request.email or request.quantities:
            raise invalid()
        return {}
    available = state["lines"]
    if not request.email or len(available) != len(request.quantities):
        raise invalid()
    items = []
    total = 0
    for line, count in zip(available, request.quantities, strict=True):
        if not 0 <= count <= line["count"]:
            raise invalid()
        if count:
            total += count * line["price"]
            items.append(
                dict(
                    description=line["name"],
                    quantity=str(count),
                    amount=money(line["price"]),
                    vat_code=line["vat"],
                    payment_mode="full_prepayment",
                    payment_subject=line["subject"],
                )
            )
    if total != request.amount:
        raise invalid()
    return {"receipt": {"customer": {"email": str(request.email)}, "items": items}}
