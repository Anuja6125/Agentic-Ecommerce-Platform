# Google Play Submission Checklist — Wildcatter Commerce

## 1. App Identity & Build Configuration
- **App Name**: Wildcatter Commerce
- **Android Application ID (`package`)**: `in.agenticcommerce.mobile`
- **Version Name (`version`)**: `1.0.0`
- **Version Code (`versionCode`)**: `1` (increment monotonically for every Play Console upload)
- **Target API Level (`targetSdkVersion`)**: `36` (Android 16) via `expo-build-properties`
- **Compile SDK Level (`compileSdkVersion`)**: `36`
- **Build Output**: Android App Bundle (`.aab`) via EAS `production` profile (`mobile/eas.json`)

## 2. Store Listing Copy & Assets

### App Title (30 chars max)
`Wildcatter Commerce` (19 chars)

### Short Description (80 chars max)
`AI-assisted multi-merchant shopping, price watchlists, and checkout for India.` (78 chars)

### Full Description (Accurate Feature Scope)
Wildcatter Commerce is an autonomous multi-merchant shopping assistant built for India:
- **Conversational & Multimodal Discovery**: Search products in natural language across 9 Indic languages, or discover items via consent-gated push-to-talk voice and visual image search.
- **Multi-Merchant Universal Cart**: Compare normalized specifications across verified sellers, group items by merchant, and apply deterministic coupon optimization.
- **Explicit Checkout Guardrails**: Review locked INR totals, GST breakdowns, and delivery estimates with mandatory user confirmation before initiating payment.
- **Post-Purchase Tracking & Watchlists**: Track shipments, request cancellations or returns, and monitor price-drop/restock alerts.

*Note: This release candidate operates with local sandbox payment, simulated carrier tracking, and simulated ONDC adapters unless live production credentials are configured.*

### Graphic & Media Assets
- **App Icon (1024×1024 PNG)**: `mobile/assets/icon.png`
- **Adaptive Icon (1024×1024 PNG)**: `mobile/assets/adaptive-icon.png`
- **Splash Icon (1024×1024 PNG)**: `mobile/assets/splash-icon.png`
- **Feature Graphic (1024×500 PNG)**: `mobile/assets/feature-graphic.png`
- **Phone Screenshots**: *Pending real Android device/emulator capture (`mobile/assets/screenshots/` — not fabricated).*
- **Support Email & Privacy Policy URL**: *Pending production domain and support mailbox (`[PENDING_PRODUCTION_HOSTING]`).*

## 3. Play Console Declarations
- **App Access Instructions**: Production builds disable demo login (`IS_PRODUCTION_RELEASE=true`); Play reviewers must be provided a dedicated OIDC test account once production Cognito/OIDC is deployed.
- **Ads**: **No** (no ad SDKs integrated).
- **Target Audience**: **18+ / Adults** (e-commerce transactions).
- **Content Rating**: **IARC Everyone / Teen (E-Commerce)** — no violence, gambling, or mature content.
- **Permissions**:
  - `android.permission.INTERNET` — Backend API & image loading.
  - `android.permission.CAMERA` — Consent-gated visual product discovery.
  - `android.permission.RECORD_AUDIO` — Consent-gated push-to-talk voice search.
  - *Blocked*: `SYSTEM_ALERT_WINDOW`, `READ_PHONE_STATE`, `READ_EXTERNAL_STORAGE`, `WRITE_EXTERNAL_STORAGE`.
- **Financial / Payment Functionality**: Declares e-commerce checkout; **no** UPI PIN, raw card number, or CVV collection. Auto-order payment execution is disabled (`auto_order_payment_auth_enabled=false`).

## 4. Reproducible Build Commands
```powershell
cd mobile
npm run typecheck
npm test
npm run export:android
# Production AAB (requires EAS account + production HTTPS API URL):
# npx eas-cli build --platform android --profile production
```
