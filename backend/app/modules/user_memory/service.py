from __future__ import annotations

from app.core.schemas import ModuleDescriptor
from app.modules.user_memory.schemas import (
    PreferenceValidationResponse,
    UserMemoryStatusResponse,
    UserPreferenceProfile,
)

MODULE_DESCRIPTOR = ModuleDescriptor(
    module_id="user_memory",
    name="User Memory & Preference Engine",
    number=4,
    api_prefix="/api/v1/memory",
    database_schema="memory",
    stage="foundation",
    responsibility=(
        "Stores DPDP-consented shopper preferences, budget ceilings, sizing, and "
        "pgvector preference embeddings isolated in the `memory` schema."
    ),
    extraction_target="user-memory-service",
)


class UserMemoryService:
    """Domain service owning user preference schemas and pgvector memory boundaries."""

    EMBEDDING_DIMENSION = 1536

    def descriptor(self) -> ModuleDescriptor:
        return MODULE_DESCRIPTOR

    def get_status(self) -> UserMemoryStatusResponse:
        return UserMemoryStatusResponse(
            module=MODULE_DESCRIPTOR,
            vector_dimension=self.EMBEDDING_DIMENSION,
        )

    def validate_preferences(self, payload: UserPreferenceProfile) -> PreferenceValidationResponse:
        deduped_brands = sorted(
            {brand.strip() for brand in payload.preferred_brands if brand.strip()}
        )
        normalized = payload.model_copy(update={"preferred_brands": deduped_brands})
        return PreferenceValidationResponse(
            valid=True,
            normalized_profile=normalized,
        )
