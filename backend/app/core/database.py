from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import Settings
from app.db.base import Base

logger = logging.getLogger(__name__)

EXPECTED_SCHEMAS = ("gateway", "memory", "catalog", "commerce", "ledger", "payments")

__all__ = ["Base", "DatabaseManager", "EXPECTED_SCHEMAS"]


class DatabaseManager:
    """Manages async PostgreSQL connection pooling and pgvector verification."""

    def __init__(self, settings: Settings) -> None:
        connect_args: dict[str, Any] = {"timeout": 5}
        if settings.db_ssl_mode == "require":
            connect_args["ssl"] = True
        self._engine: AsyncEngine = create_async_engine(
            settings.database_url,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_pre_ping=True,
            connect_args=connect_args,
        )
        self._session_factory = async_sessionmaker(
            bind=self._engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )

    @property
    def engine(self) -> AsyncEngine:
        return self._engine

    @property
    def session_factory(self) -> async_sessionmaker[AsyncSession]:
        return self._session_factory

    async def get_session(self) -> AsyncIterator[AsyncSession]:
        async with self._session_factory() as session:
            yield session

    async def check_health(self) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            async with self._engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
                vector_result = await conn.execute(
                    text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
                )
                pgvector_version = vector_result.scalar_one_or_none()

                schema_result = await conn.execute(
                    text(
                        "SELECT schema_name FROM information_schema.schemata "
                        "WHERE schema_name = ANY(:schemas)"
                    ),
                    {"schemas": list(EXPECTED_SCHEMAS)},
                )
                present_schemas = sorted(row[0] for row in schema_result.fetchall())

            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            return {
                "status": "healthy" if pgvector_version else "degraded",
                "latency_ms": latency_ms,
                "pgvector_enabled": pgvector_version is not None,
                "pgvector_version": pgvector_version,
                "schemas": present_schemas,
            }
        except Exception as exc:
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            logger.warning("PostgreSQL health check failed: %s", exc)
            return {
                "status": "unhealthy",
                "latency_ms": latency_ms,
                "pgvector_enabled": False,
                "pgvector_version": None,
                "schemas": [],
                "error": str(exc),
            }

    async def dispose(self) -> None:
        await self._engine.dispose()
