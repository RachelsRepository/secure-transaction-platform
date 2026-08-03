"""Money amount bounds shared across domain and presentation layers."""

from __future__ import annotations

# PostgreSQL BIGINT signed maximum. Application rejects before DB/arithmetic overflow.
MAX_AMOUNT_MINOR: int = 9_223_372_036_854_775_807
# Practical product ceiling well below BIGINT to leave headroom for aggregate math.
MAX_SUPPORTED_AMOUNT_MINOR: int = 1_000_000_000_000_000  # 10^15 minor units


def ensure_bounded_positive_amount(amount_minor: int) -> int:
    """Validate a positive minor-unit amount within supported bounds.

    Raises:
        ValidationError: when the value is not a safe positive int in range.
    """
    from stip.domain.exceptions import ValidationError

    if not isinstance(amount_minor, int) or isinstance(amount_minor, bool):
        msg = "amount_minor must be an integer"
        raise ValidationError(msg)
    if amount_minor <= 0:
        msg = "amount_minor must be greater than 0"
        raise ValidationError(msg)
    if amount_minor > MAX_SUPPORTED_AMOUNT_MINOR:
        msg = f"amount_minor exceeds maximum supported value ({MAX_SUPPORTED_AMOUNT_MINOR})"
        raise ValidationError(msg)
    return amount_minor


def ensure_sum_within_bounds(*amounts: int) -> int:
    """Return the sum of amounts or raise if the aggregate would overflow."""
    from stip.domain.exceptions import ValidationError

    total = 0
    for amount in amounts:
        ensure_bounded_positive_amount(amount) if amount > 0 else None
        if amount < 0:
            msg = "aggregate components must be non-negative"
            raise ValidationError(msg)
        if total > MAX_AMOUNT_MINOR - amount:
            msg = "aggregate amount exceeds int64 range"
            raise ValidationError(msg)
        total += amount
    return total
