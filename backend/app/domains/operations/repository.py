from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.operations.models import AuditLog, PriceAlert, SystemEvent


class OperationsRepository:
    """Data-access repository for autonomous operational tables and audit records."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record_audit_log(
        self,
        *,
        actor_type: str,
        action: str,
        resource_type: str,
        resource_id: str | None = None,
        actor_id: str | None = None,
        request_id: str | None = None,
        before_state: dict[str, Any] | None = None,
        after_state: dict[str, Any] | None = None,
        metadata_json: dict[str, Any] | None = None,
    ) -> AuditLog:
        entry = AuditLog(
            actor_type=actor_type,
            actor_id=actor_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            request_id=request_id,
            before_state=before_state,
            after_state=after_state,
            metadata_json=metadata_json or {},
        )
        self._session.add(entry)
        await self._session.commit()
        await self._session.refresh(entry)
        return entry

    async def list_active_price_alerts(self, user_id: uuid.UUID) -> list[PriceAlert]:
        stmt = (
            select(PriceAlert)
            .where(PriceAlert.user_id == user_id, PriceAlert.status == "ACTIVE")
            .order_by(PriceAlert.created_at.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def emit_system_event(
        self,
        *,
        event_type: str,
        event_source: str,
        payload: dict[str, Any],
        severity: str = "INFO",
        correlation_id: str | None = None,
    ) -> SystemEvent:
        event = SystemEvent(
            event_type=event_type,
            event_source=event_source,
            severity=severity,
            correlation_id=correlation_id,
            payload=payload,
        )
        self._session.add(event)
        await self._session.commit()
        await self._session.refresh(event)
        return event
