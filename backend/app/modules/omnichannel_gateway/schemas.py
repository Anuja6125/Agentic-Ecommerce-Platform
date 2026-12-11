from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.schemas import ModuleDescriptor

ChannelType = Literal["web", "mobile_web", "whatsapp", "voice"]


class SessionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel: ChannelType = Field(default="web")
    locale: str = Field(default="en-IN", pattern=r"^[a-z]{2}-[A-Z]{2}$")
    user_ref: str | None = Field(default=None, max_length=128)


class SessionEnvelope(BaseModel):
    session_id: str
    channel: ChannelType
    locale: str
    user_ref: str | None = None
    persisted_in_redis: bool
    ttl_seconds: int
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class GatewayStatusResponse(BaseModel):
    module: ModuleDescriptor
    supported_channels: list[ChannelType]
    session_store: Literal["redis"] = "redis"
    default_ttl_seconds: int
