"""Domain exceptions shared across bounded contexts."""

from __future__ import annotations


class DomainError(Exception):
    """Base class for expected domain rule violations."""

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


class NotFoundError(DomainError):
    """Raised when an aggregate cannot be found."""


class ConflictError(DomainError):
    """Raised when an operation conflicts with current aggregate state."""


class ValidationError(DomainError):
    """Raised when input violates a domain invariant."""


class TemporaryError(DomainError):
    """Retryable transient failure (network, timeout, broker unavailable)."""


class InsufficientFundsError(ConflictError):
    """Raised when a debit exceeds available balance."""
