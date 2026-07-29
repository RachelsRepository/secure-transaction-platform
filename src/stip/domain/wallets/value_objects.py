"""Wallet value objects and status definitions."""

from __future__ import annotations

import re
from enum import StrEnum

from stip.domain.exceptions import ValidationError

_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


class WalletStatus(StrEnum):
    """Lifecycle status of a wallet."""

    ACTIVE = "active"
    FROZEN = "frozen"
    CLOSED = "closed"


def normalize_currency(currency: str) -> str:
    """Validate and normalize an ISO 4217 alphabetic currency code."""
    normalized = currency.strip().upper()
    if not _CURRENCY_RE.fullmatch(normalized):
        msg = "currency must be a 3-letter ISO 4217 code"
        raise ValidationError(msg)
    return normalized


def ensure_non_negative_balance(amount_minor: int, *, field_name: str) -> int:
    """Ensure a balance field is a non-negative integer (minor units)."""
    if not isinstance(amount_minor, int) or isinstance(amount_minor, bool):
        msg = f"{field_name} must be an integer"
        raise ValidationError(msg)
    if amount_minor < 0:
        msg = f"{field_name} must be greater than or equal to 0"
        raise ValidationError(msg)
    return amount_minor
