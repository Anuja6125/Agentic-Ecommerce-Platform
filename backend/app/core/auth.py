from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import jwt
from fastapi import Depends, Header, Request, status

from app.core.config import Settings, get_settings
from app.core.errors import AppError

logger = logging.getLogger(__name__)

_LOCAL_REVOKED_TOKENS: dict[str, float] = {}

DEMO_ISSUER = "agentic-commerce-demo"
DEMO_AUDIENCE = "shopper-api"


@dataclass(frozen=True)
class ShopperSession:
    """Authenticated shopper context resolved from verified Bearer JWT."""

    user_id: uuid.UUID
    jti: str
    channel: str
    auth_mode: str
    is_demo: bool = True
    exp: int = 0


def _prune_local_revocations() -> None:
    now = time.time()
    expired = [k for k, exp_ts in _LOCAL_REVOKED_TOKENS.items() if exp_ts <= now]
    for k in expired:
        _LOCAL_REVOKED_TOKENS.pop(k, None)


def issue_demo_token(
    *,
    user_id: uuid.UUID,
    email: str,
    full_name: str,
    channel: str,
    settings: Settings,
) -> tuple[str, str, int]:
    """Issue a signed HS256 session JWT strictly labelled as demo authentication."""
    if settings.auth_mode != "demo_jwt":
        raise AppError(
            "Demo login is disabled outside demo_jwt auth mode.",
            error_code="DEMO_AUTH_DISABLED",
            status_code=status.HTTP_403_FORBIDDEN,
        )
    now = datetime.now(UTC)
    jti = str(uuid.uuid4())
    expires_in = int(settings.auth_token_ttl_seconds)
    exp = now + timedelta(seconds=expires_in)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "email": email,
        "name": full_name,
        "jti": jti,
        "iss": DEMO_ISSUER,
        "aud": DEMO_AUDIENCE,
        "channel": channel,
        "auth_mode": "DEMO_MODE",
        "is_demo": True,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    token = jwt.encode(payload, settings.demo_auth_jwt_secret, algorithm="HS256")
    return token, jti, expires_in


async def revoke_demo_session(request: Request, *, jti: str, exp: int) -> None:
    """Persist token revocation in Redis with graceful local fallback if Redis is down."""
    ttl = max(60, int(exp - time.time()))
    _prune_local_revocations()
    _LOCAL_REVOKED_TOKENS[jti] = float(time.time() + ttl)

    redis_mgr = getattr(request.app.state, "redis", None)
    if redis_mgr is not None:
        try:
            key = redis_mgr.namespaced_key("auth_revoked", jti)
            await redis_mgr.client.setex(key, ttl, "1")
        except Exception as exc:
            logger.warning(
                "Redis unavailable while revoking session; using local fallback: %s", exc
            )


async def is_session_revoked(request: Request, jti: str) -> bool:
    _prune_local_revocations()
    if jti in _LOCAL_REVOKED_TOKENS:
        return True
    redis_mgr = getattr(request.app.state, "redis", None)
    if redis_mgr is not None:
        try:
            key = redis_mgr.namespaced_key("auth_revoked", jti)
            val = await redis_mgr.client.get(key)
            return val is not None
        except Exception:
            # Graceful Redis failure degradation
            return False
    return False


async def get_optional_shopper_auth(
    request: Request,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> ShopperSession | None:
    """Validate Bearer session JWT if present; enforce required auth when configured."""
    settings: Settings = getattr(request.app.state, "settings", None) or get_settings()

    if not authorization:
        if settings.require_authenticated_shopper:
            raise AppError(
                "Authentication required. Sign in via /api/v1/auth/demo-login or OIDC.",
                error_code="AUTH_REQUIRED",
                status_code=status.HTTP_401_UNAUTHORIZED,
            )
        return None

    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise AppError(
            "Invalid Authorization header format; expected Bearer token.",
            error_code="AUTH_INVALID_TOKEN",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    token = parts[1].strip()
    try:
        decoded = jwt.decode(
            token,
            settings.demo_auth_jwt_secret,
            algorithms=["HS256"],
            audience=DEMO_AUDIENCE,
            issuer=DEMO_ISSUER,
        )
        user_id = uuid.UUID(str(decoded["sub"]))
        jti = str(decoded["jti"])
    except jwt.ExpiredSignatureError as exc:
        raise AppError(
            "Session token has expired. Please sign in again.",
            error_code="SESSION_EXPIRED",
            status_code=status.HTTP_401_UNAUTHORIZED,
        ) from exc
    except Exception as exc:
        raise AppError(
            "Invalid or tampered session token.",
            error_code="AUTH_INVALID_TOKEN",
            status_code=status.HTTP_401_UNAUTHORIZED,
        ) from exc

    if await is_session_revoked(request, jti):
        raise AppError(
            "Session has been signed out.",
            error_code="AUTH_SESSION_REVOKED",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    return ShopperSession(
        user_id=user_id,
        jti=jti,
        channel=str(decoded.get("channel", "web")),
        auth_mode=str(decoded.get("auth_mode", "DEMO_MODE")),
        is_demo=bool(decoded.get("is_demo", True)),
        exp=int(decoded.get("exp", 0)),
    )


async def require_shopper_auth(
    session_ctx: Annotated[ShopperSession | None, Depends(get_optional_shopper_auth)],
) -> ShopperSession:
    if session_ctx is None:
        raise AppError(
            "Authentication required. Please sign in first.",
            error_code="AUTH_REQUIRED",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )
    return session_ctx


def assert_actor_owns_user(
    auth: ShopperSession | None,
    target_user_id: uuid.UUID,
) -> None:
    """Prevent authenticated users from acting on or reading another user's resources."""
    if auth is not None and auth.user_id != target_user_id:
        raise AppError(
            "Authenticated session is not authorized for the requested shopper.",
            error_code="AUTH_USER_MISMATCH",
            status_code=status.HTTP_403_FORBIDDEN,
        )


def resolve_scoped_user_id(
    auth: ShopperSession | None,
    provided_user_id: uuid.UUID | None,
) -> uuid.UUID | None:
    """Bind resource queries to the authenticated shopper ID while checking mismatches."""
    if auth is None:
        return provided_user_id
    if provided_user_id is not None and provided_user_id != auth.user_id:
        raise AppError(
            "Authenticated session is not authorized for the requested shopper.",
            error_code="AUTH_USER_MISMATCH",
            status_code=status.HTTP_403_FORBIDDEN,
        )
    return auth.user_id


OptionalShopperAuth = Annotated[ShopperSession | None, Depends(get_optional_shopper_auth)]
RequiredShopperAuth = Annotated[ShopperSession, Depends(require_shopper_auth)]
