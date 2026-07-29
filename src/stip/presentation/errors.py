"""Shared HTTP error mapping for domain exceptions."""

from fastapi import HTTPException, status

from stip.domain.exceptions import (
    ConflictError,
    DomainError,
    InsufficientFundsError,
    NotFoundError,
    ValidationError,
)


def map_domain_error(exc: DomainError) -> HTTPException:
    if isinstance(exc, NotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=exc.message)
    if isinstance(exc, InsufficientFundsError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.message)
    if isinstance(exc, ConflictError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.message)
    if isinstance(exc, ValidationError):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.message,
        )
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message)
