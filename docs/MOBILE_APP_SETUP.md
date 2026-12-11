# Mobile App Setup & Android Runbook (Step 14)

## Prerequisites

- **Node.js** 20+ (verified on Node 24.12.0) and **npm** 10+
- Running local backend stack (`postgres`, `redis`, and FastAPI on port `8000`)
- **Android testing options**:
  - **Android Emulator** (Android Studio AVD), OR
  - **Physical Android Device** on the same Wi-Fi network with **Expo Go** (SDK 52) installed

---

## 1. Start the Backend (Accessible to Mobile Device)

For an **Android Emulator**, `http://10.0.2.2:8000` maps to `127.0.0.1:8000` on your host PC.  
For a **Physical Android Device** on Wi-Fi, bind FastAPI to `0.0.0.0` so your LAN IP (e.g., `192.168.1.25`) is reachable:

```powershell
# Start PostgreSQL 16 + Redis 7
docker compose up -d postgres redis

# Ensure migrations & seed data are applied
cd backend
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\python.exe -m app.db.seed

# Start FastAPI listening on all LAN interfaces
.\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000
```

---

## 2. Configure & Start the Expo Mobile App

```powershell
cd mobile
Copy-Item .env.example .env
# Edit mobile/.env:
#   - Android Emulator: EXPO_PUBLIC_API_URL=http://10.0.2.2:8000
#   - Physical Android: EXPO_PUBLIC_API_URL=http://<YOUR_PC_LAN_IP>:8000

npm install --legacy-peer-deps
npx expo start
```

- Press **`a`** in the Expo terminal to open on a running **Android Emulator**, OR
- Scan the QR code with **Expo Go** on your physical Android device.
- On the **Welcome & Onboarding** screen, you can also change and test the Backend API URL at runtime without rebuilding!

---

## 3. Verification Commands

```powershell
cd mobile
npm run typecheck        # Strict TypeScript verification
npm test                 # Vitest mobile API, route, error & security tests
npm run export:android   # Verifies full Expo Android Metro JS bundle builds cleanly
```

---

## 4. Known Local Demo Limitations

- **Simulator Disclosures**: Local UPI Intent/Collect webhooks, carrier tracking events, and voice/vision adapters run in clearly labelled local simulator mode until external provider credentials are configured on the FastAPI backend.
- **Native UPI Apps on Emulator**: Standard Android Emulators do not have Google Pay/PhonePe/BHIM installed; tapping *Open Native UPI App Deep-Link* gracefully reports no installed UPI app and lets you verify payment completion via the server-signed sandbox webhook button.
- **End-User Authentication**: Like the web workspace, mobile currently selects a seeded shopper profile on onboarding until Amazon Cognito / OIDC JWT authentication is added before public store release.
