# ONDC Sandbox & Production Environment Setup

## Current Status

By default, this repository runs with `ONDC_ENV=simulator` and **zero hardcoded external credentials or production endpoints**. `GET /api/v1/ondc/health` reports:
- `connectivity_status: "SIMULATOR_ONLY"`
- `sandbox_credentials_configured: false`
- `live_network_connected: false`

No live ONDC staging, pre-production, or production network calls are fabricated or claimed.

## Environment Variables (`backend/app/core/config.py`)

| Variable | Default (Local Simulator) | Sandbox / Production Example |
|---|---|---|
| `ONDC_ENV` | `simulator` | `sandbox` or `production` |
| `ONDC_PROTOCOL_VERSION` | `1.2.0` | `1.2.0` |
| `ONDC_DOMAIN` | `ONDC:RET10` | `ONDC:RET10` |
| `ONDC_COUNTRY` | `IND` | `IND` |
| `ONDC_DEFAULT_CITY` | `std:080` | `std:080` |
| `ONDC_BAP_ID` | `buyer-app.agentic-commerce.local` | Your registered ONDC subscriber domain |
| `ONDC_BAP_URI` | `http://127.0.0.1:8000/api/v1/ondc/callbacks` | Public HTTPS callback base URL |
| `ONDC_SUBSCRIBER_UNIQUE_KEY_ID` | `bap-key-v1` | Registry-assigned `ukId` |
| `ONDC_SIGNING_PRIVATE_KEY_B64` | `""` | Base64 32-byte Ed25519 private seed (from secret manager) |
| `ONDC_SIGNING_PUBLIC_KEY_B64` | `""` | Base64 32-byte Ed25519 public key (published to ONDC Registry) |
| `ONDC_GATEWAY_URL` | `""` | Configured ONDC Staging/Pre-Prod Gateway URL |
| `ONDC_REGISTRY_URL` | `""` | Configured ONDC Registry `/lookup` endpoint |
| `ONDC_REQUEST_TIMEOUT_SECONDS` | `8.0` | `8.0` |
| `ONDC_MAX_RETRIES` | `3` | `3` |
| `ONDC_CALLBACK_MAX_SKEW_SECONDS` | `300` | `300` |
| `ONDC_SIGNATURE_TTL_SECONDS` | `300` | `300` |

## Connecting to ONDC Staging / Sandbox

1. Register your BAP subscriber ID, `bap_uri`, and Ed25519 public key with the ONDC Staging Registry and complete `/on_subscribe` challenge verification.
2. Store `ONDC_SIGNING_PRIVATE_KEY_B64` in AWS Secrets Manager (never in source code or `.env` commits).
3. Set `ONDC_ENV=sandbox`, `ONDC_GATEWAY_URL`, and `ONDC_REGISTRY_URL`.
4. Call `GET /api/v1/ondc/health` — it performs a live HTTP probe against `ONDC_GATEWAY_URL` and reports `SANDBOX_REACHABLE` or `SANDBOX_UNREACHABLE`.
