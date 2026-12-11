# ONDC Security, Cryptographic Signing & Guardrails

## Cryptographic Specification (`backend/app/modules/ondc_beckn/signing.py`)

Every outbound Beckn request and inbound callback uses **RFC 8032 Ed25519** signatures over a **BLAKE2b-512 (`BLAKE-512`)** body digest per the ONDC/Beckn network authentication specification:

1. **Digest Calculation**: `digest = base64(BLAKE2b-512(raw_utf8_json_body))` using Python stdlib `hashlib.blake2b(..., digest_size=64)`.
2. **Canonical Signing String**:
   ```text
   (created): <unix_epoch_seconds>
   (expires): <unix_epoch_seconds + ttl>
   digest: BLAKE-512=<base64_digest>
   ```
3. **Authorization Header**:
   ```text
   Authorization: Signature keyId="<subscriber_id>|<unique_key_id>|ed25519",algorithm="ed25519",created="<ts>",expires="<exp>",headers="(created) (expires) digest",signature="<base64_ed25519_sig>"
   ```
4. **RFC 8032 Verification**: Pure-Python Ed25519 curve arithmetic is verified byte-for-byte against **RFC 8032 Section 7.1 Test Vector #1** in automated unit tests (`test_ondc_beckn.py`).

## Callback Verification Controls

Incoming callbacks to `POST /api/v1/ondc/callbacks/{action}` pass through 6 mandatory gates:
1. Strict Pydantic v2 Beckn v1.2.0 envelope schema validation (`extra="forbid"`).
2. Endpoint `{action}` vs `context.action` equality check.
3. Timestamp skew validation (`|now - context.timestamp| <= ONDC_CALLBACK_MAX_SKEW_SECONDS`, default 300s).
4. Public-key lookup (`subscriber_id`, `unique_key_id`) + Ed25519 + BLAKE-512 signature & header window check.
5. Replay protection via unique `idempotency_key` (`cb:{tx_id}:{action}:{bpp_id}:{message_id}`).
6. Strict lifecycle state check (`CALLBACK_REQUIRED_STATES`).

## Commerce & Authorization Guardrails

- **Explicit User Confirmation**: `POST /api/v1/ondc/confirm` and `POST /api/v1/ondc/cancel` require `explicit_user_confirmation=True` and `confirmation_actor="USER"`. Any `AGENT` or `SYSTEM` attempt raises HTTP `422 GUARDRAIL_VIOLATION` and writes an `AuditLog` entry.
- **User Ownership Enforcement**: Cross-user access to any ONDC transaction returns HTTP `403 ONDC_TRANSACTION_OWNERSHIP_DENIED`.
- **Credential & PII Redaction**: `redact_sensitive_payload()` strips `authorization`, `private_key`, `secret`, `token`, `phone`, `email`, `pin`, `card_number`, and street address fields before persisting `ondc_protocol_messages`, `ondc_dead_letters`, or `audit_logs`.
- **Zero Hardcoded Secrets**: Private keys and gateway URLs are loaded strictly from environment variables (`ONDC_*`).
