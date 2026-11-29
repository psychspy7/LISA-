# LISA (Kitty Corp) — Windows Desktop Anime Companion

LISA is a cute, expressive, intelligent Windows desktop anime companion designed for daily personal use on an **HP 15s (Intel Core i3-1315U, 8 GB RAM, Intel UHD integrated graphics)**, featuring a **Distributed Client–Backend Architecture** so Release 1 runs locally out of the box while allowing seamless migration of AI services to Oracle Cloud Infrastructure (OCI) or a dedicated second server machine without rewriting the desktop client.

---

## Architecture Overview

```text
+-------------------------------------------------------------------+
| Windows Desktop Client (lisa_client/)                             |
|  - PySide6 QtWebEngine shell + PixiJS articulated 2D LISA stage   |
|  - Local mic/speaker (sounddevice) & explicit-consent camera      |
|  - Local ESP32 DevKit V1 serial bridge (pyserial + mock sim)      |
|  - Zero AI API keys; stores only backend_url & scoped auth token  |
+---------------------------------+---------------------------------+
                                  | HTTPS REST (/api/v1/*)
                                  | WSS Streaming (/ws/v1/dialog, /ws/v1/vlm_feed)
                                  v
+-------------------------------------------------------------------+
| Configurable AI Backend (lisa_server/) — Local or Remote          |
|  - Owner vs Visitor authentication & RBAC                         |
|  - 3-Tier Companion Brain (Surface filler -> Deep -> Reflection)  |
|  - Deliberate Persistent Memory (SQLite + BM25 + optional vector) |
|  - Voice Pipeline (VAD, 400-600ms barge-in, STT/TTS + fallbacks)  |
|  - Quiet-Hours Proactive Scheduler & Optional VLM                 |
+-------------------------------------------------------------------+
```

---

## Repository Layout

```text
C:\Users\HP\Downloads\LISA\
├── pyproject.toml                 # Hatchling build config & CLI scripts
├── README.md
├── docs/
│   ├── ARCHITECTURE.md            # Distributed separation, OCI/remote guide, HP 15s RAM budget
│   ├── API_CONTRACT.md            # REST & WebSocket protocol specification
│   └── HARDWARE_ESP32.md          # Wiring, pinout, CP210x guard, serial protocol
├── shared/
│   └── lisa_protocol/             # Canonical import: `import lisa_protocol`
│       ├── __init__.py
│       ├── emotions.py            # Pure-stdlib 69-key emotion contract + 10 presets + 8 gestures
│       ├── messages.py            # Pydantic v2 REST & WebSocket DTOs + TypeAdapters
│       └── config.py              # Client/Server config models, secret isolation, ESP32 bounds
├── lisa_client/                   # Lightweight Windows desktop client
├── lisa_server/                   # Configurable local/remote FastAPI AI backend
├── firmware/esp32_lisa/           # ESP32 DevKit V1 Arduino sketch (M4)
├── scripts/                       # Character rig & HP 15s memory benchmark tools
└── tests/
    ├── unit/                      # Fast unit tests
    ├── integration/               # Client-server & hardware integration tests
    └── e2e/                       # Opaque-box E2E verification suite
```

> **Canonical Import Rule**: `shared/lisa_protocol/` is mapped directly to top-level `lisa_protocol` via `pyproject.toml` (there is intentionally no `shared/__init__.py`). Always import `from lisa_protocol ...` — never `from shared.lisa_protocol ...` — so `sys.modules` remains singular across editable installs, wheels, and remote server deployments.

---

## Quickstart (Windows / Python 3.14)

### 1. Create the Virtual Environment & Install

Using `uv` (recommended):

```powershell
cd "C:\Users\HP\Downloads\LISA"
uv venv --python 3.14 --seed ".venv"
uv pip install --python ".venv\Scripts\python.exe" -e ".[dev]"
```

### 2. Verify CLI Entrypoints

```powershell
.\.venv\Scripts\lisa-client.exe --version
.\.venv\Scripts\lisa-server.exe --version
.\.venv\Scripts\lisa-app.exe --version
```

### 3. Run Unit Tests

```powershell
.\.venv\Scripts\python.exe -m pytest tests/unit -v
```

---

## Security & Git Hygiene

- **Zero Secrets in Desktop Client**: `ClientConfig` mechanically forbids API keys, passwords, secret key names, secret-shaped strings (`sk-...`, `gsk_...`, `AIza...`, `bearer ...`), and embedded URL credentials (`user:pass@host`). All AI provider credentials reside exclusively on `lisa_server` (`ServerConfig` / server `.env`).
- **Owner vs Visitor Privacy**: Memory access, settings updates, and ESP32 actuator commands are strictly server-enforced for authenticated `owner` sessions.
- **Clean Git Workflow**: Local repository initialized on `main` with `origin = https://github.com/psychspy7/LISA-`. Never auto-push commits and never merge history from external/prototype repositories.

---

## Documentation Index

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — Distributed architecture, OCI/remote deployment guide, and HP 15s memory budget.
- [`docs/API_CONTRACT.md`](docs/API_CONTRACT.md) — Complete REST (`/api/v1/*`) and WebSocket (`/ws/v1/dialog`, `/ws/v1/vlm_feed`) contract.
- [`docs/HARDWARE_ESP32.md`](docs/HARDWARE_ESP32.md) — ESP32 DevKit V1 pinout, wiring, CP210x Windows DTR/RTS fix, and serial mock protocol.
