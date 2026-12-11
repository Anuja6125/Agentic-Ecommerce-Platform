# Google Play Data Safety Worksheet — Wildcatter Commerce

*Prepared from actual codebase inspection (`mobile/`, `backend/`). Do not submit until production hosting and privacy policy URL are live.*

## 1. Overview
- **Does the app collect or share user data?** Yes (Account info, App activity, optional Voice/Photos).
- **Is all data encrypted in transit?** Yes in production (`usesCleartextTraffic: false`, `getApiBaseUrl()` enforces `https://` when `IS_PRODUCTION_RELEASE=true`).
- **Do you provide a way for users to request that their data is deleted?** Yes: In-app **Delete Account** in `Profile` (`DELETE /api/v1/users/{user_id}`), plus pending public web deletion URL (`[PENDING_PRODUCTION_HOSTING]/account-deletion`).

## 2. Data Types Collected

| Category | Data Type | Collected | Shared | Purpose | Optional / Consent |
|---|---|---|---|---|---|
| Personal Info | Name, Email, Phone, Delivery Address | Yes | Only with fulfillment merchant on order | Account, checkout, delivery | Required for orders |
| App Activity | Search queries, cart items, watchlists | Yes | No | Shopping assistant & alerts | Required for core app |
| Purchase History | Orders, returns, refunds | Yes | Fulfillment merchant / PSP | Order lifecycle & support | Required for orders |
| Audio | Voice recordings (push-to-talk) | Optional | Configured ASR provider (Sarvam/Bhashini) | Voice shopping | Explicit DPDP `VOICE_PROCESSING` consent |
| Photos & Videos | Uploaded product images | Optional | Configured Vision LLM provider | Visual product search | User-initiated upload only |
| Financial Info | UPI VPA (masked at rest) | Optional | Payment provider | UPI Collect initiation | Never stores UPI PIN or card CVV |

## 3. Third-Party SDKs
- `@tanstack/react-query`, `expo-router`, `@react-native-async-storage/async-storage`, `expo-av`, `expo-image-picker`, `expo-linking` — **no** advertising, analytics, or crash-reporting third-party trackers are bundled.
