from __future__ import annotations

import hmac
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header

from app.core.config import get_settings
from app.core.errors import AppError

VALID_OPS_ROLES = {
    "OPS_ADMIN",
    "SRE_ENGINEER",
    "CATALOG_OPS",
    "GROWTH_OPS",
    "FINANCE_OPS",
    "OPS_VIEWER",
}


@dataclass(frozen=True)
class OpsActor:
    actor_id: str
    role: str


def verify_ops_actor(
    x_ops_api_key: Annotated[str | None, Header(alias="X-Ops-API-Key")] = None,
    x_ops_role: Annotated[str | None, Header(alias="X-Ops-Role")] = None,
    x_ops_actor: Annotated[str | None, Header(alias="X-Ops-Actor")] = None,
) -> OpsActor:
    """Authenticate operator API key and validate RBAC role header."""
    expected = get_settings().ops_api_key
    if not x_ops_api_key or not hmac.compare_digest(x_ops_api_key, expected):
        raise AppError(
            "Valid X-Ops-API-Key header is required for autonomous operations endpoints.",
            error_code="OPS_AUTH_REQUIRED",
            status_code=401,
        )

    role = (x_ops_role or "OPS_VIEWER").strip().upper()
    if role not in VALID_OPS_ROLES:
        raise AppError(
            f"Unsupported operator role '{role}'.",
            error_code="OPS_INVALID_ROLE",
            status_code=403,
        )

    actor_id = (x_ops_actor or f"operator:{role.lower()}").strip()[:128]
    return OpsActor(actor_id=actor_id, role=role)


def require_ops_roles(*allowed_roles: str):
    """Dependency factory enforcing RBAC authorization for privileged ops routes."""
    allowed = set(allowed_roles) | {"OPS_ADMIN"}

    def _checker(actor: Annotated[OpsActor, Depends(verify_ops_actor)]) -> OpsActor:
        if actor.role not in allowed:
            raise AppError(
                f"Role '{actor.role}' is not authorized for this action "
                f"(required: {', '.join(sorted(allowed))}).",
                error_code="OPS_FORBIDDEN_ROLE",
                status_code=403,
            )
        return actor

    return _checker
