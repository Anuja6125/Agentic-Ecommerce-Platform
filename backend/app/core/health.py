from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.core.schemas import ModuleDescriptor

router = APIRouter(tags=["Health & Diagnostics"])


class LivenessResponse(BaseModel):
    status: Literal["alive"] = "alive"
    service: str
    version: str
    environment: str
    aws_region: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class DependencyHealth(BaseModel):
    status: Literal["healthy", "degraded", "unhealthy"]
    latency_ms: float
    details: dict[str, Any] = Field(default_factory=dict)


class ReadinessResponse(BaseModel):
    status: Literal["ready", "degraded", "unhealthy"]
    service: str
    version: str
    environment: str
    aws_region: str
    dependencies: dict[str, dict[str, Any]]
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class SystemHealthResponse(ReadinessResponse):
    architecture: Literal["modular_monolith"] = "modular_monolith"
    module_count: int
    modules: list[ModuleDescriptor]


@router.get(
    "/health/live",
    response_model=LivenessResponse,
    summary="Process liveness probe",
)
async def liveness(request: Request) -> LivenessResponse:
    settings = request.app.state.settings
    return LivenessResponse(
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
        aws_region=settings.aws_region,
    )


@router.get(
    "/health/ready",
    response_model=ReadinessResponse,
    summary="Readiness probe verifying PostgreSQL (pgvector) and Redis connectivity",
)
async def readiness(request: Request) -> JSONResponse:
    settings = request.app.state.settings
    db_health = await request.app.state.db.check_health()
    redis_health = await request.app.state.redis.check_health()

    all_healthy = db_health.get("status") == "healthy" and redis_health.get("status") == "healthy"
    overall: Literal["ready", "degraded", "unhealthy"] = (
        "ready"
        if all_healthy
        else (
            "degraded"
            if "healthy" in (db_health.get("status"), redis_health.get("status"))
            else "unhealthy"
        )
    )

    payload = ReadinessResponse(
        status=overall,
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
        aws_region=settings.aws_region,
        dependencies={"postgresql": db_health, "redis": redis_health},
    )
    code = status.HTTP_200_OK if all_healthy else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(status_code=code, content=payload.model_dump(mode="json"))


@router.get(
    "/health",
    response_model=SystemHealthResponse,
    summary="Aggregated system health and registered modular monolith inventory",
)
async def system_health(request: Request) -> SystemHealthResponse:
    settings = request.app.state.settings
    db_health = await request.app.state.db.check_health()
    redis_health = await request.app.state.redis.check_health()
    container = request.app.state.container

    all_healthy = db_health.get("status") == "healthy" and redis_health.get("status") == "healthy"
    overall: Literal["ready", "degraded", "unhealthy"] = (
        "ready"
        if all_healthy
        else (
            "degraded"
            if "healthy" in (db_health.get("status"), redis_health.get("status"))
            else "unhealthy"
        )
    )

    modules = container.list_module_descriptors()
    return SystemHealthResponse(
        status=overall,
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
        aws_region=settings.aws_region,
        dependencies={"postgresql": db_health, "redis": redis_health},
        module_count=len(modules),
        modules=modules,
    )
