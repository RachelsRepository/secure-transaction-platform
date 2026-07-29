"""Wallet ORM model."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Index, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from stip.infrastructure.database import Base


class WalletModel(Base):
    """Persistence model for wallets."""

    __tablename__ = "wallets"
    __table_args__ = (
        Index("ix_wallets_owner_id_created_at", "owner_id", "created_at"),
        CheckConstraint(
            "available_balance_minor >= 0",
            name="ck_wallets_available_balance_non_negative",
        ),
        CheckConstraint(
            "pending_balance_minor >= 0",
            name="ck_wallets_pending_balance_non_negative",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    available_balance_minor: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    pending_balance_minor: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
