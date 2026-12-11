from __future__ import annotations

from typing import Protocol

from app.core.schemas import ModuleDescriptor
from app.modules.user_memory.schemas import (
    PreferenceValidationResponse,
    UserMemoryStatusResponse,
    UserPreferenceProfile,
)


class UserMemoryProtocol(Protocol):
    """Typed boundary contract for User Memory & Preference Engine."""

    def descriptor(self) -> ModuleDescriptor: ...

    def get_status(self) -> UserMemoryStatusResponse: ...

    def validate_preferences(
        self, payload: UserPreferenceProfile
    ) -> PreferenceValidationResponse: ...
