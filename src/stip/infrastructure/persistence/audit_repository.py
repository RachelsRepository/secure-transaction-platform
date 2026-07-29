"""SQLAlchemy audit log repository."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from stip.domain.audit.audit_log import AuditLog
from stip.infrastructure.persistence.audit_model import AuditLogModel


class SqlAlchemyAuditRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, audit: AuditLog) -> AuditLog:
        model = AuditLogModel(
            id=audit.id,
            actor_id=audit.actor_id,
            action=audit.action,
            resource_type=audit.resource_type,
            resource_id=audit.resource_id,
            wallet_id=audit.wallet_id,
            correlation_id=audit.correlation_id,
            before_state=audit.before_state,
            after_state=audit.after_state,
            created_at=audit.created_at,
        )
        self._session.add(model)
        await self._session.flush()
        return audit
