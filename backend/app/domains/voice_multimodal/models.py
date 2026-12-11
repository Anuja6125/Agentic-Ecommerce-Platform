from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

VOICE_SESSION_STATES = (
    "IDLE",
    "LISTENING",
    "TRANSCRIBING",
    "PROCESSING",
    "SPEAKING",
    "PERMISSION_DENIED",
    "TRANSCRIPTION_FAILED",
    "PROCESSING_FAILED",
    "SPEECH_GENERATION_FAILED",
    "CANCELLED",
)
_VOICE_STATE_SQL = ", ".join(f"'{s}'" for s in VOICE_SESSION_STATES)


class VoiceSessionMetadata(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Persistent voice session state, language preference, provider telemetry & consent link."""

    __tablename__ = "voice_session_metadata"
    __table_args__ = (
        CheckConstraint(f"state IN ({_VOICE_STATE_SQL})", name="valid_voice_session_state"),
        CheckConstraint("total_turns >= 0", name="non_neg_voice_turns"),
        Index("ix_voice_session_user_updated", "user_id", "updated_at"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("conversation_sessions.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    state: Mapped[str] = mapped_column(
        String(32), nullable=False, default="IDLE", server_default="IDLE", index=True
    )
    selected_language: Mapped[str] = mapped_column(
        String(16), nullable=False, default="en", server_default="en"
    )
    detected_language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    asr_provider: Mapped[str] = mapped_column(
        String(40), nullable=False, default="local_demo", server_default="local_demo"
    )
    tts_provider: Mapped[str] = mapped_column(
        String(40), nullable=False, default="local_demo", server_default="local_demo"
    )
    consent_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    consent_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    simulated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    total_turns: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_turn_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    metrics_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )


class MultimodalMediaRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Short-lived privacy-safe metadata record for processed audio/image inputs (no raw blobs)."""

    __tablename__ = "multimodal_media_records"
    __table_args__ = (
        CheckConstraint("media_type IN ('AUDIO', 'IMAGE')", name="valid_media_type"),
        CheckConstraint(
            "retention_status IN ('EPHEMERAL_DISCARDED', 'ACTIVE', 'EXPIRED', 'DELETED')",
            name="valid_retention_status",
        ),
        CheckConstraint("byte_size >= 0", name="non_neg_media_bytes"),
        Index("ix_multimodal_media_user_created", "user_id", "created_at"),
        Index("ix_multimodal_media_retention", "retention_status", "retention_expires_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("conversation_sessions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    media_type: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    mime_type: Mapped[str] = mapped_column(String(64), nullable=False)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    width_px: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height_px: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sha256_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    exif_stripped: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    raw_persisted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    consent_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    provider_used: Mapped[str] = mapped_column(String(64), nullable=False)
    simulated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    extracted_payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    retention_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="EPHEMERAL_DISCARDED",
        server_default="EPHEMERAL_DISCARDED",
        index=True,
    )
    retention_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
