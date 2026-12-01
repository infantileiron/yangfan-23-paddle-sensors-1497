from datetime import datetime

from sqlalchemy import JSON, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.constants.workflow import ForecastStage
from src.models.base import Base, new_id, utcnow


class ForecastOrder(Base):
    """A new paddle batch forecast bound to one signed RIG-04 refit order."""

    __tablename__ = "forecast_orders"
    __table_args__ = (UniqueConstraint("run_id", name="one_forecast_per_run"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    order_no: Mapped[str] = mapped_column(String(64), unique=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), index=True)
    label: Mapped[str] = mapped_column(String(100))
    channels: Mapped[list] = mapped_column(JSON)
    rows: Mapped[list] = mapped_column(JSON)
    checksum: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default=ForecastStage.RECEIVED.value, index=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text)
    lease: Mapped[str | None] = mapped_column(String(36))
    attempts: Mapped[int] = mapped_column(default=0)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    actor: Mapped[str] = mapped_column(String(160))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Actual(Base):
    """One measured laser reading reported for a frozen forecast row."""

    __tablename__ = "forecast_actuals"
    __table_args__ = (UniqueConstraint("order_id", "sample_id", name="one_actual_per_sample"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    order_id: Mapped[str] = mapped_column(ForeignKey("forecast_orders.id"), index=True)
    sample_id: Mapped[str] = mapped_column(String(120))
    laser_flex: Mapped[float]
    actor: Mapped[str] = mapped_column(String(160))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
