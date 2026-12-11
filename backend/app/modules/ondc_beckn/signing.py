from __future__ import annotations

import base64
import hashlib
import os
import re
import time
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Pure-Python RFC 8032 Ed25519 Implementation (zero external C dependencies)
# Reference: RFC 8032 Section 5.1 (Ed25519 over Curve25519 twisted Edwards curve)
# ---------------------------------------------------------------------------

_P = (1 << 255) - 19
_L = (1 << 252) + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, _P - 2, _P)) % _P
_I = pow(2, (_P - 1) // 4, _P)  # sqrt(-1) mod p


def _xrecover(y: int) -> int:
    xx = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    x = pow(xx, (_P + 3) // 8, _P)
    if (x * x - xx) % _P != 0:
        x = (x * _I) % _P
    if x % 2 != 0:
        x = _P - x
    return x


_BY = (4 * pow(5, _P - 2, _P)) % _P
_BX = _xrecover(_BY)
_B = (_BX % _P, _BY % _P, 1, (_BX * _BY) % _P)
_NEUTRAL = (0, 1, 1, 0)


def _point_add(
    p1: tuple[int, int, int, int], p2: tuple[int, int, int, int]
) -> tuple[int, int, int, int]:
    x1, y1, z1, t1 = p1
    x2, y2, z2, t2 = p2
    a = ((y1 - x1) * (y2 - x2)) % _P
    b = ((y1 + x1) * (y2 + x2)) % _P
    c = (2 * _D * t1 * t2) % _P
    d = (2 * z1 * z2) % _P
    e = (b - a) % _P
    f = (d - c) % _P
    g = (d + c) % _P
    h = (b + a) % _P
    return ((e * f) % _P, (g * h) % _P, (f * g) % _P, (e * h) % _P)


def _scalar_mul(p: tuple[int, int, int, int], s: int) -> tuple[int, int, int, int]:
    q = _NEUTRAL
    r = p
    k = s
    while k > 0:
        if k & 1:
            q = _point_add(q, r)
        r = _point_add(r, r)
        k >>= 1
    return q


def _point_encode(p: tuple[int, int, int, int]) -> bytes:
    x, y, z, _ = p
    zinv = pow(z, _P - 2, _P)
    ax = (x * zinv) % _P
    ay = (y * zinv) % _P
    bits = ay | ((ax & 1) << 255)
    return bits.to_bytes(32, "little")


def _point_decode(encoded: bytes) -> tuple[int, int, int, int] | None:
    if len(encoded) != 32:
        return None
    val = int.from_bytes(encoded, "little")
    y = val & ((1 << 255) - 1)
    sign = (val >> 255) & 1
    if y >= _P:
        return None
    u = (y * y - 1) % _P
    v = (_D * y * y + 1) % _P
    # Compute candidate x = sqrt(u/v) mod p using RFC 8032 Section 5.1.3
    v3 = (v * v * v) % _P
    v7 = (v3 * v3 * v) % _P
    x = (u * v3 * pow((u * v7) % _P, (_P - 5) // 8, _P)) % _P
    vx2 = (v * x * x) % _P
    if vx2 == u:
        pass
    elif vx2 == (-u) % _P:
        x = (x * _I) % _P
    else:
        return None
    if x == 0 and sign == 1:
        return None
    if (x & 1) != sign:
        x = _P - x
    return (x, y, 1, (x * y) % _P)


def _clamp_scalar(digest_low: bytes) -> int:
    arr = bytearray(digest_low)
    arr[0] &= 248
    arr[31] &= 127
    arr[31] |= 64
    return int.from_bytes(arr, "little")


def ed25519_public_key(seed: bytes) -> bytes:
    """Derive 32-byte Ed25519 public key from a 32-byte private seed (RFC 8032)."""
    if len(seed) != 32:
        raise ValueError("Ed25519 private seed must be exactly 32 bytes.")
    h = hashlib.sha512(seed).digest()
    a = _clamp_scalar(h[:32])
    return _point_encode(_scalar_mul(_B, a))


def ed25519_keygen(seed: bytes | None = None) -> tuple[bytes, bytes]:
    """Generate an Ed25519 (seed_32, public_key_32) keypair."""
    sk = seed if seed is not None else os.urandom(32)
    return sk, ed25519_public_key(sk)


def ed25519_sign(seed: bytes, message: bytes) -> bytes:
    """Produce a 64-byte RFC 8032 Ed25519 signature over `message`."""
    if len(seed) != 32:
        raise ValueError("Ed25519 private seed must be exactly 32 bytes.")
    h = hashlib.sha512(seed).digest()
    a = _clamp_scalar(h[:32])
    prefix = h[32:]
    pub = _point_encode(_scalar_mul(_B, a))

    r_hash = hashlib.sha512(prefix + message).digest()
    r = int.from_bytes(r_hash, "little") % _L
    r_enc = _point_encode(_scalar_mul(_B, r))

    k_hash = hashlib.sha512(r_enc + pub + message).digest()
    k = int.from_bytes(k_hash, "little") % _L
    s = (r + k * a) % _L
    return r_enc + s.to_bytes(32, "little")


def ed25519_verify(public_key: bytes, message: bytes, signature: bytes) -> bool:
    """Verify a 64-byte RFC 8032 Ed25519 signature against `public_key` and `message`."""
    if len(public_key) != 32 or len(signature) != 64:
        return False
    a_pt = _point_decode(public_key)
    r_pt = _point_decode(signature[:32])
    if a_pt is None or r_pt is None:
        return False
    s = int.from_bytes(signature[32:], "little")
    if s >= _L:
        return False
    k_hash = hashlib.sha512(signature[:32] + public_key + message).digest()
    k = int.from_bytes(k_hash, "little") % _L
    lhs = _scalar_mul(_B, s)
    rhs = _point_add(r_pt, _scalar_mul(a_pt, k))
    return _point_encode(lhs) == _point_encode(rhs)


def derive_deterministic_keypair(label: str) -> tuple[str, str]:
    """Derive a reproducible base64 (private_seed_b64, public_key_b64) for local simulator mode."""
    seed = hashlib.sha256(f"ondc-local-simulator::{label}".encode()).digest()
    sk, pk = ed25519_keygen(seed)
    return base64.b64encode(sk).decode("ascii"), base64.b64encode(pk).decode("ascii")


# ---------------------------------------------------------------------------
# ONDC / Beckn Authorization Header (BLAKE-512 + Ed25519)
# Spec: ONDC Beckn Auth Header Format
#   Signature keyId="{subscriber_id}|{unique_key_id}|ed25519",
#             algorithm="ed25519",created="{ts}",expires="{exp}",
#             headers="(created) (expires) digest",signature="{sig_b64}"
# ---------------------------------------------------------------------------

_AUTH_PAIR_RE = re.compile(r'([a-zA-Z0-9_]+)="([^"]*)"')


@dataclass(frozen=True)
class ParsedBecknAuthHeader:
    subscriber_id: str
    unique_key_id: str
    key_algorithm: str
    algorithm: str
    created: int
    expires: int
    headers: str
    signature_b64: str


@dataclass(frozen=True)
class SignatureVerificationResult:
    valid: bool
    reason_code: str | None = None
    error_message: str | None = None
    subscriber_id: str | None = None
    unique_key_id: str | None = None
    created: int | None = None
    expires: int | None = None


def compute_blake512_digest(raw_body: bytes) -> str:
    """Compute base64-encoded BLAKE2b-512 digest per ONDC Beckn signing specification."""
    digest_bytes = hashlib.blake2b(raw_body, digest_size=64).digest()
    return base64.b64encode(digest_bytes).decode("ascii")


def build_beckn_signing_string(raw_body: bytes, *, created: int, expires: int) -> str:
    """Build canonical ONDC signing string: (created) + (expires) + BLAKE-512 digest."""
    digest_b64 = compute_blake512_digest(raw_body)
    return f"(created): {created}\n(expires): {expires}\ndigest: BLAKE-512={digest_b64}"


def create_beckn_authorization_header(
    *,
    raw_body: bytes,
    subscriber_id: str,
    unique_key_id: str,
    private_key_b64: str,
    created: int | None = None,
    ttl_seconds: int = 300,
) -> str:
    """Sign a Beckn JSON body and return the ONDC `Authorization` header value."""
    now_ts = int(time.time()) if created is None else int(created)
    expires_ts = now_ts + int(ttl_seconds)
    signing_string = build_beckn_signing_string(raw_body, created=now_ts, expires=expires_ts)
    seed = base64.b64decode(private_key_b64)
    if len(seed) == 64:
        # Support NaCl-style 64-byte (seed + pubkey) secret key format gracefully
        seed = seed[:32]
    sig = ed25519_sign(seed, signing_string.encode("utf-8"))
    sig_b64 = base64.b64encode(sig).decode("ascii")
    return (
        f'Signature keyId="{subscriber_id}|{unique_key_id}|ed25519",'
        f'algorithm="ed25519",'
        f'created="{now_ts}",'
        f'expires="{expires_ts}",'
        f'headers="(created) (expires) digest",'
        f'signature="{sig_b64}"'
    )


def parse_beckn_authorization_header(header_value: str) -> ParsedBecknAuthHeader:
    """Parse an ONDC `Authorization: Signature ...` header strictly."""
    if not header_value or not header_value.strip().startswith("Signature "):
        raise ValueError("Authorization header must start with 'Signature '.")
    params = dict(_AUTH_PAIR_RE.findall(header_value))
    required = {"keyId", "algorithm", "created", "expires", "headers", "signature"}
    missing = required - set(params.keys())
    if missing:
        raise ValueError(f"Missing required Signature parameters: {sorted(missing)}")

    key_parts = params["keyId"].split("|")
    if len(key_parts) != 3:
        raise ValueError("keyId must match '<subscriber_id>|<unique_key_id>|<algorithm>'.")

    return ParsedBecknAuthHeader(
        subscriber_id=key_parts[0],
        unique_key_id=key_parts[1],
        key_algorithm=key_parts[2].lower(),
        algorithm=params["algorithm"].lower(),
        created=int(params["created"]),
        expires=int(params["expires"]),
        headers=params["headers"],
        signature_b64=params["signature"],
    )


def verify_beckn_authorization_header(
    *,
    header_value: str | None,
    raw_body: bytes,
    public_key_b64: str | None,
    max_skew_seconds: int = 300,
    now_ts: int | None = None,
) -> SignatureVerificationResult:
    """Verify ONDC Ed25519 + BLAKE-512 signature, header format, and timestamp bounds."""
    if not header_value:
        return SignatureVerificationResult(
            valid=False,
            reason_code="MISSING_SIGNATURE",
            error_message="Missing ONDC Authorization signature header.",
        )

    try:
        parsed = parse_beckn_authorization_header(header_value)
    except (ValueError, TypeError) as exc:
        return SignatureVerificationResult(
            valid=False,
            reason_code="MALFORMED_SIGNATURE_HEADER",
            error_message=str(exc),
        )

    if parsed.algorithm != "ed25519" or parsed.key_algorithm != "ed25519":
        return SignatureVerificationResult(
            valid=False,
            reason_code="UNSUPPORTED_ALGORITHM",
            error_message=f"Unsupported signing algorithm '{parsed.algorithm}'; expected ed25519.",
            subscriber_id=parsed.subscriber_id,
            unique_key_id=parsed.unique_key_id,
        )

    if parsed.headers.strip() != "(created) (expires) digest":
        return SignatureVerificationResult(
            valid=False,
            reason_code="INVALID_SIGNED_HEADERS",
            error_message="Signed headers must equal '(created) (expires) digest'.",
            subscriber_id=parsed.subscriber_id,
            unique_key_id=parsed.unique_key_id,
        )

    current_ts = int(time.time()) if now_ts is None else int(now_ts)
    if parsed.expires < current_ts - max_skew_seconds:
        return SignatureVerificationResult(
            valid=False,
            reason_code="SIGNATURE_EXPIRED",
            error_message="ONDC signature has expired beyond allowed clock skew.",
            subscriber_id=parsed.subscriber_id,
            unique_key_id=parsed.unique_key_id,
            created=parsed.created,
            expires=parsed.expires,
        )
    if parsed.created > current_ts + max_skew_seconds:
        return SignatureVerificationResult(
            valid=False,
            reason_code="SIGNATURE_FUTURE_TIMESTAMP",
            error_message="ONDC signature created timestamp is too far in the future.",
            subscriber_id=parsed.subscriber_id,
            unique_key_id=parsed.unique_key_id,
            created=parsed.created,
            expires=parsed.expires,
        )
    if parsed.expires <= parsed.created:
        return SignatureVerificationResult(
            valid=False,
            reason_code="INVALID_SIGNATURE_WINDOW",
            error_message="Signature expires timestamp must be after created timestamp.",
            subscriber_id=parsed.subscriber_id,
            unique_key_id=parsed.unique_key_id,
            created=parsed.created,
            expires=parsed.expires,
        )

    if not public_key_b64:
        return SignatureVerificationResult(
            valid=False,
            reason_code="UNKNOWN_SUBSCRIBER_KEY",
            error_message=(
                f"No public signing key registered for subscriber '{parsed.subscriber_id}'."
            ),
            subscriber_id=parsed.subscriber_id,
            unique_key_id=parsed.unique_key_id,
            created=parsed.created,
            expires=parsed.expires,
        )

    try:
        pub_bytes = base64.b64decode(public_key_b64)
        sig_bytes = base64.b64decode(parsed.signature_b64)
    except Exception:
        return SignatureVerificationResult(
            valid=False,
            reason_code="INVALID_SIGNATURE_ENCODING",
            error_message="Base64 decoding failed for signature or public key.",
            subscriber_id=parsed.subscriber_id,
            unique_key_id=parsed.unique_key_id,
        )

    signing_string = build_beckn_signing_string(
        raw_body, created=parsed.created, expires=parsed.expires
    )
    if not ed25519_verify(pub_bytes, signing_string.encode("utf-8"), sig_bytes):
        return SignatureVerificationResult(
            valid=False,
            reason_code="INVALID_SIGNATURE",
            error_message="Ed25519 cryptographic signature verification failed.",
            subscriber_id=parsed.subscriber_id,
            unique_key_id=parsed.unique_key_id,
            created=parsed.created,
            expires=parsed.expires,
        )

    return SignatureVerificationResult(
        valid=True,
        subscriber_id=parsed.subscriber_id,
        unique_key_id=parsed.unique_key_id,
        created=parsed.created,
        expires=parsed.expires,
    )


# ---------------------------------------------------------------------------
# Credential & PII Redaction for Protocol Message Metadata & Logs
# ---------------------------------------------------------------------------

_SENSITIVE_KEY_TOKENS = (
    "authorization",
    "private_key",
    "secret",
    "password",
    "api_key",
    "token",
    "upi_pin",
    "pin",
    "card_number",
    "cvv",
    "phone",
    "email",
    "street",
    "line1",
    "line2",
    "building",
    "locality",
    "gps",
)


def redact_sensitive_payload(data: Any) -> Any:
    """Recursively redact secrets and PII before storing protocol metadata or writing logs."""
    if isinstance(data, dict):
        redacted: dict[str, Any] = {}
        for k, v in data.items():
            key_lower = str(k).lower()
            if any(tok in key_lower for tok in _SENSITIVE_KEY_TOKENS):
                redacted[k] = "[REDACTED]"
            else:
                redacted[k] = redact_sensitive_payload(v)
        return redacted
    if isinstance(data, list):
        return [redact_sensitive_payload(item) for item in data]
    return data
