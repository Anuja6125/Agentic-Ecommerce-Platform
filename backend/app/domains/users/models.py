from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import (
    DEFAULT_CURRENCY,
    EMBEDDING_DIMENSIONS,
    MONEY_TYPE,
    Base,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)


class User(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Core shopper account entity."""

    __tablename__ = "users"
    __table_args__ = (
        Index("ix_users_email_active", "email", postgresql_where=text("deleted_at IS NULL")),
        Index("ix_users_phone_active", "phone", postgresql_where=text("deleted_at IS NULL")),
    )

    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    phone: Mapped[str] = mapped_column(String(20), nullable=False, unique=True, index=True)
    preferred_language: Mapped[str] = mapped_column(
        String(16), nullable=False, default="en-IN", server_default="en-IN"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )

    profile: Mapped[UserProfile | None] = relationship(
        back_populates="user", uselist=False, cascade="all, delete-orphan"
    )
    addresses: Mapped[list[UserAddress]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    preferences: Mapped[UserPreference | None] = relationship(
        back_populates="user", uselist=False, cascade="all, delete-orphan"
    )
    consents: Mapped[list[UserConsent]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class UserProfile(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Extended shopper demographic and profile information."""

    __tablename__ = "user_profiles"

    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    display_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    gender: Mapped[str | None] = mapped_column(String(32), nullable=True)
    date_of_birth: Mapped[date | None] = mapped_column(Date, nullable=True)
    avatar_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    preferred_city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    preferred_pincode: Mapped[str | None] = mapped_column(String(12), nullable=True)
    bio: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )

    user: Mapped[User] = relationship(back_populates="profile")


class UserAddress(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Delivery addresses associated with a shopper."""

    __tablename__ = "user_addresses"
    __table_args__ = (Index("ix_user_addresses_user_pincode", "user_id", "pincode"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    label: Mapped[str] = mapped_column(
        String(50), nullable=False, default="Home", server_default="Home"
    )
    recipient_name: Mapped[str] = mapped_column(String(150), nullable=False)
    recipient_phone: Mapped[str] = mapped_column(String(20), nullable=False)
    address_line_1: Mapped[str] = mapped_column(String(255), nullable=False)
    address_line_2: Mapped[str | None] = mapped_column(String(255), nullable=True)
    landmark: Mapped[str | None] = mapped_column(String(150), nullable=True)
    city: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    state: Mapped[str] = mapped_column(String(100), nullable=False)
    pincode: Mapped[str] = mapped_column(String(12), nullable=False, index=True)
    country: Mapped[str] = mapped_column(
        String(64), nullable=False, default="India", server_default="India"
    )
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )

    user: Mapped[User] = relationship(back_populates="addresses")


class UserPreference(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Persistent shopper preferences (sizing, brands, budget, and pgvector profile)."""

    __tablename__ = "user_preferences"
    __table_args__ = (
        CheckConstraint(
            "budget_min_inr IS NULL OR budget_min_inr >= 0",
            name="budget_min_non_negative",
        ),
        CheckConstraint(
            "budget_max_inr IS NULL OR budget_max_inr >= 0",
            name="budget_max_non_negative",
        ),
        CheckConstraint(
            "budget_min_inr IS NULL OR budget_max_inr IS NULL OR budget_max_inr >= budget_min_inr",
            name="budget_range_valid",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    preferred_language: Mapped[str] = mapped_column(
        String(16), nullable=False, default="en-IN", server_default="en-IN"
    )
    preferred_currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default=DEFAULT_CURRENCY,
        server_default=DEFAULT_CURRENCY,
    )
    clothing_sizes: Mapped[dict[str, str]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    shoe_size: Mapped[str | None] = mapped_column(String(20), nullable=True)
    preferred_brands: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    excluded_brands: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    preferred_categories: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    product_preferences: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    budget_min_inr: Mapped[Decimal | None] = mapped_column(MONEY_TYPE, nullable=True)
    budget_max_inr: Mapped[Decimal | None] = mapped_column(MONEY_TYPE, nullable=True)
    preference_embedding: Mapped[list[float] | None] = mapped_column(
        Vector(EMBEDDING_DIMENSIONS), nullable=True
    )

    user: Mapped[User] = relationship(back_populates="preferences")


class UserConsent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """DPDP Act 2023 compliant user consent audit records."""

    __tablename__ = "user_consents"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "consent_type",
            "consent_version",
            name="uq_user_consents_user_type_version",
        ),
        CheckConstraint(
            "consent_type IN ('PERSONALIZATION', 'VOICE_PROCESSING', 'MARKETING_WHATSAPP', "
            "'ORDER_NOTIFICATIONS', 'AUTONOMOUS_CHECKOUT', 'DATA_ANALYTICS')",
            name="valid_consent_type",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    consent_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    consent_version: Mapped[str] = mapped_column(
        String(32), nullable=False, default="v1.0", server_default="v1.0"
    )
    granted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    granted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_channel: Mapped[str] = mapped_column(
        String(32), nullable=False, default="web", server_default="web"
    )
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)

    user: Mapped[User] = relationship(back_populates="consents")
