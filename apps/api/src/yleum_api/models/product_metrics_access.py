from sqlalchemy import Boolean, CheckConstraint, String
from sqlalchemy.orm import Mapped, mapped_column

from yleum_api.models.base import Base


class ProductMetricsCredential(Base):
    """One credential scoped to reading aggregate product metrics."""

    __tablename__ = "product_metrics_credential"
    __table_args__ = (CheckConstraint("singleton", name="ck_product_metrics_singleton"),)

    singleton: Mapped[bool] = mapped_column(Boolean, primary_key=True)
    password_hash: Mapped[str] = mapped_column(String(160), nullable=False)
