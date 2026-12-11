# Google Play Release Blockers — Wildcatter Commerce

The Android project (`in.agenticcommerce.mobile`) is configured for **API 36 (Android 16)**, **AAB production builds**, **HTTPS-only production transport**, and **demo-auth lockout in production**, but **cannot be submitted to Google Play Console** until the following mandatory blockers are resolved:

| # | Blocker | Category | Current State | Required Action |
|---|---|---|---|---|
| 1 | **Production Authentication Provider** | Auth / Security | `IS_PRODUCTION_RELEASE` blocks demo login; OIDC/Cognito login UI is not yet wired to a live user pool | Deploy AWS Cognito / OIDC IdP and wire production sign-in flow |
| 2 | **HTTPS Production Backend Hosting** | Infrastructure | Localhost / `10.0.2.2:8000` only | Deploy backend behind HTTPS (`ap-south-1` ALB + ACM TLS) and set `EXPO_PUBLIC_API_URL=https://...` |
| 3 | **Public Privacy Policy & Account Deletion Web URLs** | Play Policy | In-app Privacy Policy (`app/privacy.tsx`) and Delete Account (`DELETE /api/v1/users/{id}`) implemented; public HTTPS URLs not hosted | Host `privacy-policy` and `account-deletion` pages on production domain |
| 4 | **Live Payment Provider Credentials** | Commerce / Finance | `local_sandbox` simulator only; `auto_order_payment_auth_enabled=false` | Complete Razorpay / Cashfree production onboarding if real payments are enabled |
| 5 | **Release Signing Keystore & EAS Account** | Build / Signing | `eas.json` AAB profile configured; no EAS project ID or upload keystore provisioned | Run `eas build --platform android --profile production` with Play App Signing |
| 6 | **Real Phone Screenshots & Emulator Verification** | Store Listing | `adb devices` showed 0 attached devices/emulators | Capture real phone screenshots on a booted Android 16 emulator/device |
| 7 | **Google Play Console Account & Reviewer Credentials** | Store Ops | No Play Console account assumed | Create Play Developer account, complete Data Safety & IARC forms, and provide reviewer test credentials |
