"""SQLAlchemy model for processed provider callbacks (idempotent receiver)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, Index, String, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from stip.infrastructure.database import Base


class ProviderCallbackModel(Base):
    __tablename__ = "provider_callbacks"
    __table_args__ = (
        UniqueConstraint("provider", "event_id", name="uq_provider_callbacks_provider_event"),
        Index("ix_provider_callbacks_external_payment_id", "external_payment_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    event_id: Mapped[str] = mapped_column(String(255), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    external_payment_id: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
