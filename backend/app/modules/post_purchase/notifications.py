from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utc_now
from app.domains.operations.models import Notification
from app.domains.users.models import User, UserConsent
from app.modules.post_purchase.adapters import (
    LocalNotificationSimulator,
    WhatsAppNotificationAdapter,
)

NOTIFICATION_TYPES = (
    "ORDER_CONFIRMED",
    "ORDER_DISPATCHED",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
    "DELIVERY_FAILED",
    "CANCELLATION_CONFIRMED",
    "RETURN_APPROVED",
    "REFUND_INITIATED",
    "REFUND_SUCCEEDED",
    "GRIEVANCE_STATUS_CHANGED",
    "PRICE_DROP_ALERT",
    "RESTOCK_ALERT",
)


class NotificationDispatcher:
    """Deduplicated proactive notification dispatcher respecting DPDP user consents."""

    def __init__(self, whatsapp_adapter: WhatsAppNotificationAdapter | None = None) -> None:
        self._whatsapp = whatsapp_adapter or LocalNotificationSimulator()

    async def _has_consent(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        consent_type: str,
    ) -> bool:
        stmt = (
            select(UserConsent)
            .where(
                UserConsent.user_id == user_id,
                UserConsent.consent_type == consent_type,
                UserConsent.granted.is_(True),
                UserConsent.revoked_at.is_(None),
            )
            .limit(1)
        )
        consent = (await session.execute(stmt)).scalar_one_or_none()
        return consent is not None

    async def _create_if_new(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        channel: str,
        notification_type: str,
        title: str,
        body: str,
        reference_type: str | None,
        reference_id: str | None,
        dedup_key: str,
        simulated: bool,
        metadata: dict[str, Any],
    ) -> Notification | None:
        existing = (
            await session.execute(select(Notification).where(Notification.dedup_key == dedup_key))
        ).scalar_one_or_none()
        if existing is not None:
            return None

        now = utc_now()
        notification = Notification(
            user_id=user_id,
            channel=channel,
            notification_type=notification_type,
            title=title,
            body=body,
            status="SENT",
            reference_type=reference_type,
            reference_id=reference_id,
            dedup_key=dedup_key,
            simulated=simulated,
            metadata_json=metadata,
            sent_at=now,
        )
        try:
            async with session.begin_nested():
                session.add(notification)
                await session.flush()
            return notification
        except IntegrityError:
            return None

    async def dispatch_event(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        notification_type: str,
        title: str,
        body: str,
        dedup_base_key: str,
        reference_type: str | None = None,
        reference_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        channels: list[str] | None = None,
        whatsapp_consent_types: tuple[str, ...] | None = None,
    ) -> list[Notification]:
        """Dispatch deduplicated notifications respecting channels and DPDP consents."""
        created: list[Notification] = []
        base_meta = dict(metadata or {})
        target_channels = (
            {c.upper() for c in channels} if channels is not None else {"IN_APP", "WHATSAPP"}
        )

        if "IN_APP" in target_channels:
            in_app_key = f"IN_APP:{dedup_base_key}"[:190]
            in_app = await self._create_if_new(
                session,
                user_id=user_id,
                channel="IN_APP",
                notification_type=notification_type,
                title=title,
                body=body,
                reference_type=reference_type,
                reference_id=reference_id,
                dedup_key=in_app_key,
                simulated=False,
                metadata={**base_meta, "channel_mode": "in_app_persisted"},
            )
            if in_app is not None:
                created.append(in_app)

        if "WHATSAPP" in target_channels:
            consent_types = whatsapp_consent_types or ("ORDER_NOTIFICATIONS", "MARKETING_WHATSAPP")
            has_wa_consent = False
            for c_type in consent_types:
                if await self._has_consent(session, user_id, c_type):
                    has_wa_consent = True
                    break

            if has_wa_consent:
                user = (
                    await session.execute(select(User).where(User.id == user_id))
                ).scalar_one_or_none()
                if user is not None and user.phone:
                    wa_key = f"WHATSAPP:{dedup_base_key}"[:190]
                    delivery = self._whatsapp.send_message(
                        phone=user.phone,
                        title=title,
                        body=body,
                        dedup_key=wa_key,
                    )
                    wa_notification = await self._create_if_new(
                        session,
                        user_id=user_id,
                        channel="WHATSAPP",
                        notification_type=notification_type,
                        title=title,
                        body=body,
                        reference_type=reference_type,
                        reference_id=reference_id,
                        dedup_key=wa_key,
                        simulated=delivery.simulated,
                        metadata={
                            **base_meta,
                            "provider_message_id": delivery.provider_message_id,
                            "disclaimer": delivery.disclaimer,
                            "consent_verified": True,
                            "verified_consent_types": list(consent_types),
                        },
                    )
                    if wa_notification is not None:
                        created.append(wa_notification)

        return created
