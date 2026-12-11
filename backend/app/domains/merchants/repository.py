from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import ConflictError, NotFoundError
from app.domains.merchants.models import Merchant, MerchantIntegration, MerchantSetting
from app.domains.merchants.schemas import MerchantCreateRequest


class MerchantRepository:
    """Data-access repository for the Merchant Management domain."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_merchant(self, payload: MerchantCreateRequest) -> Merchant:
        merchant = Merchant(
            code=payload.code,
            name=payload.name,
            legal_name=payload.legal_name,
            integration_type=payload.integration_type,
            gstin=payload.gstin,
            support_email=payload.support_email.lower(),
            support_phone=payload.support_phone,
            website_url=payload.website_url,
            rating=payload.rating,
            status=payload.status,
            is_verified=payload.is_verified,
        )
        self._session.add(merchant)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError(
                "A merchant with this code or GSTIN already exists.",
                details={"code": payload.code, "gstin": payload.gstin},
            ) from exc

        if payload.integration is not None:
            self._session.add(
                MerchantIntegration(
                    merchant_id=merchant.id,
                    **payload.integration.model_dump(),
                )
            )
        else:
            self._session.add(
                MerchantIntegration(
                    merchant_id=merchant.id,
                    integration_type=payload.integration_type,
                    auth_scheme="NONE"
                    if payload.integration_type == "DEMO_MERCHANT"
                    else "API_KEY",
                    status="ACTIVE"
                    if payload.integration_type == "DEMO_MERCHANT"
                    else "CONFIGURED",
                )
            )

        settings_data = payload.settings.model_dump() if payload.settings else {}
        self._session.add(MerchantSetting(merchant_id=merchant.id, **settings_data))

        await self._session.commit()
        return await self.get_merchant_by_id(merchant.id)

    async def get_merchant_by_id(self, merchant_id: uuid.UUID) -> Merchant:
        stmt = (
            select(Merchant)
            .where(Merchant.id == merchant_id, Merchant.deleted_at.is_(None))
            .options(
                selectinload(Merchant.integrations),
                selectinload(Merchant.settings),
            )
        )
        result = await self._session.execute(stmt)
        merchant = result.scalar_one_or_none()
        if merchant is None:
            raise NotFoundError(f"Merchant '{merchant_id}' was not found.")
        return merchant

    async def get_merchant_by_code(self, code: str) -> Merchant | None:
        stmt = (
            select(Merchant)
            .where(Merchant.code == code, Merchant.deleted_at.is_(None))
            .options(
                selectinload(Merchant.integrations),
                selectinload(Merchant.settings),
            )
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_merchants(
        self,
        *,
        integration_type: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Merchant]:
        stmt = (
            select(Merchant)
            .where(Merchant.deleted_at.is_(None))
            .options(
                selectinload(Merchant.integrations),
                selectinload(Merchant.settings),
            )
            .order_by(Merchant.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        if integration_type:
            stmt = stmt.where(Merchant.integration_type == integration_type)
        if status:
            stmt = stmt.where(Merchant.status == status)
        result = await self._session.execute(stmt)
        return list(result.scalars().all())
