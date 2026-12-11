from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class PriceAlertResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    product_id: uuid.UUID
    product_variant_id: uuid.UUID | None
    target_price: Decimal
    currency: str
    status: str
    last_checked_price: Decimal | None
    triggered_at: datetime | None
    created_at: datetime


class AuditLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    actor_type: str
    actor_id: str | None
    action: str
    resource_type: str
    resource_id: str | None
    request_id: str | None
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class SystemEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    event_type: str
    event_source: str
    severity: str
    correlation_id: str | None
    payload: dict[str, Any] = Field(default_factory=dict)
    processed: bool
    created_at: datetime
