# LISA Architecture Guide — Distributed Client–Backend & HP 15s Fit

## 1. Design Goals

1. **Responsive Daily Companion on HP 15s**: Run smoothly on an HP 15s (`13th Gen Intel Core i3-1315U`, `8 GB` physical RAM / ~`880 MB` typical free Windows 11 desktop headroom, `Intel UHD` integrated graphics).
2. **Distributed / Server-Ready From Day One**: Keep `lisa_client` lightweight and decoupled from `lisa_server` via documented HTTPS REST (`/api/v1/*`) and WebSocket (`/ws/v1/dialog`, `/ws/v1/vlm_feed`) contracts.
3. **Zero-Rewrite Migration**: Release 1 defaults `backend_url` to `http://127.0.0.1:8765`, while moving `lisa_server` to Oracle Cloud Infrastructure (OCI) or a second dedicated laptop requires only changing `backend_url` to `https://<server-host>`.

---

## 2. Client vs. Backend Responsibilities

| Component | Package | Responsibilities | Explicitly Excluded |
|---|---|---|---|
| **Desktop Client** | `lisa_client/` | PySide6 `QtWebEngineView` shell (`lisa.ico`), PixiJS 2D articulated LISA stage (thigh-up, smooth face zoom, blink, gaze, gestures, Web Audio FFT lip-sync), local mic/speaker (`sounddevice`), explicit-consent camera capture (`<=1 fps`), local ESP32 `pyserial` bridge + mock simulator, DPAPI/local session token store, reconnect backoff & offline fallback | AI provider API keys, LLM/STT/TTS orchestration, raw memory database, owner credential storage |
| **AI Backend** | `lisa_server/` | FastAPI + Uvicorn, Owner vs Visitor RBAC (`PBKDF2-HMAC-SHA256` + signed tokens), 3-tier LISA persona brain (Surface filler -> Deep `[emotion]` -> Reflection), deliberate SQLite + BM25 (+ optional vector) memory, VAD + 400–600ms barge-in (`my_partial`), hybrid STT/TTS + offline fallbacks, quiet-hours proactive scheduler, optional consent-gated VLM | Desktop GUI rendering, direct USB/COM port access, webcam capture |
| **Shared Protocol** | `shared/lisa_protocol/` | Canonical import `lisa_protocol`: pure-stdlib 69-key emotion/preset/gesture contract (`emotions.py`), Pydantic v2 REST/WS DTOs & discriminated unions (`messages.py`), strict `ClientConfig` secret isolation & ESP32 bounds (`config.py`) | Runtime state, network I/O, secrets |

---

## 3. Local Mode vs. Remote Deployment (OCI / Second Laptop)

### Release 1 — Local Mode (`mode = "local"`)
- `lisa_client` connects to `http://127.0.0.1:8765` and `ws://127.0.0.1:8765/ws/v1/dialog`.
- `lisa_client` can supervise a local `lisa_server` child process or connect to an already-running instance.
- If `lisa_server` is offline or unreachable, `lisa_client` still launches cleanly into `"offline"` stage state, displays an offline indicator, plays local audio cues/greetings if available, and retries with exponential backoff (`ws_reconnect_min_s` .. `ws_reconnect_max_s`).

### Remote Mode (`mode = "remote"`) — OCI or Dedicated Second Laptop
Because `lisa_protocol` and `lisa_server` carry zero Windows-GUI dependencies (pure Python + FastAPI + Uvicorn + SQLite), `lisa_server` deploys directly to Linux (OCI Always Free / Ampere / VM) or a second laptop:

1. **Deploy `lisa_server` + `lisa_protocol`**:
   - Install `fastapi`, `uvicorn[standard]`, `pydantic`, `httpx`, `cryptography`, `websockets` alongside `lisa_protocol` and `lisa_server`.
   - Configure server-only secrets via `.env` on the server (`OPENROUTER_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, etc.) and run `lisa-server` bound to `127.0.0.1:8765` behind a TLS reverse proxy.
2. **Terminate TLS (`https://` + `wss://`)**:
   - Place **Caddy** or **Nginx** in front of Uvicorn so all REST requests and WebSocket streams (`/ws/v1/dialog`, `/ws/v1/vlm_feed`) travel over encrypted HTTPS/WSS.
3. **Point `lisa_client` to the Remote Server**:
   - Update `ClientConfig.backend_url` to `https://lisa.example.com` (never embedding `user:pass@` in the URL).
   - Authenticate via `POST /api/v1/auth/login`; the server returns a scoped Bearer token (`owner` or `visitor`).

---

## 4. HP 15s Memory & Compute Budget

Target hardware: **HP 15s (Core i3-1315U, 7.65 GiB usable RAM, Intel UHD integrated graphics)**.

- **Why OpenAmika's local ML stack is NOT bundled by default**: Running `SenseVoice` + `bge-m3` + `GPT-SoVITS` locally requires ~`5.5+ GB` RAM and pins `numpy==1.26.4` (incompatible with Python 3.14), which would starve Windows 11 on an 8 GB HP 15s.
- **LISA's Budgeted Footprint**:
  - `lisa_client` (PySide6 `QtWebEngineView` + PixiJS 2D rig with Intel UHD texture caps): **~200–350 MB RSS**
  - `lisa_server` (local FastAPI + SQLite/BM25 + lightweight VAD/HTTP providers): **~60–150 MB RSS**
  - **Combined Release 1 Target**: **~300–500 MB RSS** total, with bounded audio/conversation buffers so working-set memory remains flat across extended multi-turn sessions.

---

## 5. Security & Privacy Boundaries

1. **Client Zero-Secret Enforcement**: `ClientConfig` uses `ConfigDict(extra="forbid")` plus recursive validators rejecting secret key names (`*_api_key`, `password`, `secret`, `private_key`, etc.), secret-shaped string values (`sk-...`, `gsk_...`, `AIza...`, `bearer ...`), and URL userinfo (`https://user:pass@host`).
2. **Server-Side RBAC**: All Owner resources (`/api/v1/settings`, `/api/v1/memory*`, `hardware_command` emission) enforce `role == "owner"` on the server via Bearer token verification. Visitor sessions receive `403 Forbidden` on owner endpoints and zero owner `memory_refs` in chat turns.
3. **Secret Masking**: `GET /api/v1/settings` returns `MaskedProviderSettings` (`configured_keys` booleans and `"••••XXXX"` suffixes) — raw provider keys are write-only via server `.env` or `PUT /api/v1/settings`.
4. **Memory Secret Guard**: `MemoryCreateRequest` rejects strings matching known API key or bearer patterns before persistence.
5. **Camera Consent**: Webcam capture is off by default (`camera_consent = False`), rate-limited (`<= 1 fps`), and raw frames are never persisted on disk.

---

## Centralized LISA Beta Architecture (`beta_backend/` + `pc_sync/`)

For controlled beta testing across Windows, macOS, and Android, LISA connects to an independent Cloudflare-centered backend (`lisa-beta-gateway`):

1. **Client Consent & Offline Queue (`lisa_client/`)**: First-launch consent modal (`AGREE & ENTER` / `CANCEL`) blocks collection until explicitly approved; offline turns queue locally (`lisa_beta_queue_v1` / `beta_queue.json`) and upload idempotently once online.
2. **Cloudflare Worker Gateway (`beta_backend/worker/`)**: Serves `/api/v1/*` and `/admin`, verifies consent/version headers (`403 CONSENT_REQUIRED` / `426 Upgrade Required`), routes AI inference cleanly across **Groq -> Cloudflare Workers AI -> OpenRouter** with circuit-breaker failover, and scrubs accidental secrets prior to persistence.
3. **Supabase + Cloudflare R2 (`beta_backend/supabase/`)**: Stores structured user/consent/device/config/metric/audit rows in RLS-locked Supabase PostgreSQL and stores full conversation objects privately in Cloudflare R2 (`lisa-beta/conversations/YYYY-MM-DD/<user_id>/<conv_id>.json`).
4. **Cloudflare Tunnel + PC Sync (`pc_sync/`)**: Syncs authorized R2 archives and delete cascades to the developer's private `LISA-TRAINING/` directory over an authenticated outbound tunnel (`cloudflared`), incrementally maintaining `training.md`, `training.jsonl`, and running the 6-stage training preparation pipeline.
