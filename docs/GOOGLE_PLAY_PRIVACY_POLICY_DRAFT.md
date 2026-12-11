# Privacy Policy Draft — Wildcatter Commerce

**Effective Date**: `[PENDING_PRODUCTION_LAUNCH]`  
**Public URL**: `[PENDING_PRODUCTION_HOSTING]/privacy-policy`  
**Support Contact**: `[PENDING_SUPPORT_EMAIL]`

---

## 1. Information We Collect
1. **Account & Profile Information**: Full name, email address, phone number, delivery addresses, and shopping preferences (clothing/shoe sizes, preferred brands, preferred Indic language).
2. **Commerce & Transaction Data**: Universal cart items, locked checkout snapshots, order history, shipment tracking events, return/exchange requests, and refund records.
3. **Optional Voice & Image Inputs**:
   - Push-to-talk voice audio is processed **only** after explicit `VOICE_PROCESSING` consent. No background microphone recording is performed.
   - Product photos/screenshots are used **only** when explicitly uploaded for visual product search.

## 2. Sensitive Financial Credentials
Wildcatter Commerce **never** collects, stores, or transmits UPI PINs, raw credit/debit card numbers, or CVV codes.

## 3. How We Use & Share Information
- To operate conversational product discovery, multi-merchant cart management, checkout validation, and post-purchase support.
- Order details are shared only with the selected fulfillment merchant(s) and configured payment provider to complete your order.
- We do **not** sell user data or bundle third-party advertising SDKs.

## 4. Data Security & Retention
- Production builds enforce HTTPS-only API transport (`usesCleartextTraffic: false`) and disable Android cloud backup (`allowBackup: false`).
- Authenticated sessions use signed tokens with explicit expiration and revocation (`POST /api/v1/auth/logout`).

## 5. Account & Data Deletion
You can deactivate and soft-delete your account directly inside the app via **Profile → Delete Account** (`DELETE /api/v1/users/{user_id}`), or by submitting a request at `[PENDING_PRODUCTION_HOSTING]/account-deletion`.
