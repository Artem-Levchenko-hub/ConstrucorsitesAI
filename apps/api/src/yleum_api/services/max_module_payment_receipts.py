"""Receipt lines derived from the module's saved order, booking or estimate."""

from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from yleum_api.core.errors import ApiError


class ModuleReceiptLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120, pattern=r"\S")
    quantity: int = Field(strict=True, gt=0, le=99)
    unit_minor: str = Field(pattern=r"^(?:0|[1-9][0-9]{0,8})$")


def prepayment_receipt(
    *,
    email: str,
    lines: list[ModuleReceiptLine],
    amount_minor: str,
    vat_code: int,
    is_service: bool,
) -> dict[str, Any]:
    paid_lines = [line for line in lines if line.unit_minor != "0"]
    total = sum(line.quantity * int(line.unit_minor) for line in paid_lines)
    if not paid_lines or len(paid_lines) > 80 or total != int(amount_minor):
        raise ApiError(
            "quote_changed",
            "Не удалось сверить позиции для чека. Обратитесь к владельцу приложения.",
            409,
        )
    return {
        "customer": {"email": email},
        "items": [
            {
                "description": line.name.strip()[:120],
                "quantity": str(line.quantity),
                "amount": {"value": f"{Decimal(line.unit_minor) / 100:.2f}", "currency": "RUB"},
                "vat_code": vat_code,
                "payment_mode": "full_prepayment",
                "payment_subject": "service" if is_service else "commodity",
            }
            for line in paid_lines
        ],
    }
