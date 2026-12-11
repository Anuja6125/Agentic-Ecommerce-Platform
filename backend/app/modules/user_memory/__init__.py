"""Module 4: User Memory & Preference Engine."""

from app.modules.user_memory.interfaces import UserMemoryProtocol
from app.modules.user_memory.router import router
from app.modules.user_memory.service import MODULE_DESCRIPTOR, UserMemoryService

__all__ = [
    "MODULE_DESCRIPTOR",
    "UserMemoryProtocol",
    "UserMemoryService",
    "router",
]
