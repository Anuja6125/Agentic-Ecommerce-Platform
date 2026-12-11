from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ModuleDescriptor(BaseModel):
    """Canonical metadata published by each bounded backend module."""

    module_id: str = Field(..., description="Unique snake_case module identifier")
    name: str = Field(..., description="Human-readable module title")
    number: int = Field(..., ge=1, le=8, description="Architecture module number (1-8)")
    api_prefix: str = Field(..., description="Mounted versioned API prefix")
    database_schema: str | None = Field(
        default=None, description="Owning PostgreSQL schema if stateful"
    )
    stage: Literal["foundation", "active", "unconfigured"] = Field(default="foundation")
    responsibility: str = Field(..., description="Bounded domain responsibility")
    extraction_target: str = Field(..., description="Future independent microservice boundary")
