from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import ConflictError, NotFoundError
from app.db.base import utc_now
from app.domains.users.models import (
    User,
    UserAddress,
    UserConsent,
    UserPreference,
    UserProfile,
)
from app.domains.users.schemas import (
    UserCreateRequest,
    UserPreferenceUpdateRequest,
)


class UserRepository:
    """Data-access repository for the User Management domain."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_user(self, payload: UserCreateRequest) -> User:
        user = User(
            full_name=payload.full_name,
            email=payload.email.lower(),
            phone=payload.phone,
            preferred_language=payload.preferred_language,
        )
        self._session.add(user)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError(
                "A user with this email or phone number already exists.",
                details={"email": payload.email, "phone": payload.phone},
            ) from exc

        profile_data = payload.profile.model_dump() if payload.profile else {}
        profile = UserProfile(user_id=user.id, **profile_data)
        self._session.add(profile)

        pref_data = payload.preferences.model_dump(exclude_none=True) if payload.preferences else {}
        pref_data.setdefault("preferred_language", payload.preferred_language)
        preference = UserPreference(user_id=user.id, **pref_data)
        self._session.add(preference)

        for address_in in payload.addresses:
            self._session.add(UserAddress(user_id=user.id, **address_in.model_dump()))

        now = utc_now()
        for consent_in in payload.consents:
            self._session.add(
                UserConsent(
                    user_id=user.id,
                    consent_type=consent_in.consent_type,
                    consent_version=consent_in.consent_version,
                    granted=consent_in.granted,
                    granted_at=now if consent_in.granted else None,
                    revoked_at=None if consent_in.granted else now,
                    source_channel=consent_in.source_channel,
                )
            )

        await self._session.commit()
        return await self.get_user_by_id(user.id)

    async def get_user_by_id(self, user_id: uuid.UUID) -> User:
        stmt = (
            select(User)
            .where(User.id == user_id, User.deleted_at.is_(None))
            .options(
                selectinload(User.profile),
                selectinload(User.addresses),
                selectinload(User.preferences),
                selectinload(User.consents),
            )
        )
        result = await self._session.execute(stmt)
        user = result.scalar_one_or_none()
        if user is None:
            raise NotFoundError(f"User '{user_id}' was not found.")
        return user

    async def get_user_by_email(self, email: str) -> User | None:
        stmt = (
            select(User)
            .where(User.email == email.lower(), User.deleted_at.is_(None))
            .options(
                selectinload(User.profile),
                selectinload(User.addresses),
                selectinload(User.preferences),
                selectinload(User.consents),
            )
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_users(self, *, limit: int = 20, offset: int = 0) -> list[User]:
        stmt = (
            select(User)
            .where(User.deleted_at.is_(None))
            .options(
                selectinload(User.profile),
                selectinload(User.addresses),
                selectinload(User.preferences),
                selectinload(User.consents),
            )
            .order_by(User.created_at.asc())
            .limit(limit)
            .offset(offset)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def update_preferences(
        self, user_id: uuid.UUID, payload: UserPreferenceUpdateRequest
    ) -> UserPreference:
        user = await self.get_user_by_id(user_id)
        updates = payload.model_dump(exclude_unset=True)

        pref = user.preferences
        if pref is None:
            pref = UserPreference(
                user_id=user.id,
                preferred_language=user.preferred_language,
            )
            self._session.add(pref)

        for field_name, value in updates.items():
            if value is not None:
                setattr(pref, field_name, value)

        if "preferred_language" in updates and updates["preferred_language"] is not None:
            user.preferred_language = updates["preferred_language"]

        await self._session.commit()
        await self._session.refresh(pref)
        return pref
