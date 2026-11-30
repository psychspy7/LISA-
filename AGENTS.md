# LISA V1.0.2 — Project Context & Engineering Guide (`KITTY CORP · KITTY LABS`)

> Read this file first in every new conversation or engineering task inside `C:\Users\HP\Downloads\LISA`.
> GitHub Remote: `https://github.com/psychspy7/LISA-` (`main`)

---

## 1. Corporate Direction & Official Notice (`KC-NOT-2026-003`)

- **Organization:** KITTY CORP · KITTY LABS (`support@thekittycorp.com`)
- **Leadership:** Virat Anand (Founder & CEO, KITTY CORP) · Aman (Co-Founder & CTO, KITTY CORP)
- **Product:** **LISA — A Multilingual AI Companion** (`Active Development / Pre-Release`, V1.0.2 unified foundation)
- **Target Market:** India (Primary), International (Future); planned freemium model + invited closed beta
- **Planned Multilingual Roadmap Targets:** `Hindi`, `English`, `Hinglish`, `Bengali`, `Marathi`, `Tamil`, `Telugu` (marked clearly as planned targets until fully shipped across voice/tools)
- **Consolidation & Independence:** Unifies legacy KITTY AI backend architecture and prior character research into one standalone repository (legacy `LISA AI` and `KITTY.AI-v2-main` folders retired/removed). Research and implementation are conducted independently, informed by publicly available desktop companion concepts (such as Amica), with **no implied ownership or affiliation** with any third-party project. No statutory IP protections or launch guarantees are claimed.

Archive: [`docs/notices/KC-NOT-2026-003.md`](docs/notices/KC-NOT-2026-003.md) · Architecture Blueprint: [`docs/LISA-V1.0-Architecture.pdf`](docs/LISA-V1.0-Architecture.pdf)

---

## 2. Repository Structure & Core Modules

- **`lisa_launcher.py`**: Single-click desktop launcher — starts embedded Uvicorn server (`lisa_server`) in-process on localhost and opens the PySide6 + PixiJS stage (`--smoke-test` verifies `/api/v1/health` headless).
- **`lisa_server/`**:
  - `main.py`: FastAPI + WebSocket `/ws/v1/dialog` + KITTY-compatible `POST /api/chat` (SSE), `GET /api/v1/models`, `GET /api/v1/corp`, `GET /api/health`, `/api/v1/kitty/*`, `/api/v1/memory`, `/api/v1/settings/test_voice`.
  - `brain/`: `mind.py` (Surface -> Deep -> Reflection + `[emotion]`/`[gesture:]` parser), `persona.py`, `providers.py` (Cloudflare, Groq, OpenAI, OpenRouter, Gemini, Ollama, Offline), `kitty_ai.py` (Google pairing + SSE client), `kitty_corp.py` (`KC-NOT-2026-003` directory), `registry.py` (extensible model catalog + `<data_dir>/custom_models.json`).
  - `voice/`: `amika_voice.py` (69->67 GPT-SoVITS V1 emotion remap), `tts.py` (GPT-SoVITS `:8002`/`:9880`, Fish Audio, ElevenLabs, OpenAI TTS, Cloudflare MeloTTS, SAPI5 SSML), `stt.py`, `vad.py`.
  - `auth/security.py`: PBKDF2 owner passcode + HMAC-SHA256 tokens + Fernet encrypted provider secrets.
  - `memory/store.py`: Owner-isolated SQLite memory store.
- **`lisa_client/web/`**:
  - `index.html`, `css/stage.css`, `js/app.js`: Animated `#boot-splash` featuring `assets/kitty-corp-intro.mp4` + `assets/lisa-icon-256.png`, zoom controls, bokeh blur slider, Velvet Dress (`dress`) + Classic Crop Top (`classic`) outfit switcher, full Settings drawer.
  - `js/avatar-engine.js`: `12x16` `PIXI.SimplePlane` deformer + `2.5D` `faceGroup` parallax + 8 expressions + visibility-aware FPS throttling (`60 -> 4 FPS`).
  - `js/audio-player.js`: WebAudio FFT `A/I/U/E/O` vowel formant lip-sync.
- **`lisa_client/ui/main_window.py`**: `QWebEngineView` host + `_HighBacklogHTTPServer` (`request_queue_size = 64` for Windows concurrent asset loading).
- **`deploy/cloudflare_worker/`**: Standalone KITTY AI / LISA serverless Cloudflare Worker (`wrangler.toml`, `worker.js`).
- **`packaging/`**:
  - `windows/lisa_v1.spec` -> `dist/LISA-V1.0.2-win64.exe`
  - `android/` -> Native AppCompat + `WebViewAssetLoader` APK -> `dist/LISA-V1.0.2-android.apk` / `dist/LISA-V1.0.2-debug.apk`
  - `macos/` -> `LISA.app` wrapper + PyInstaller macOS `.spec` + `.github/workflows/release-v1.yml`

---

## 3. Standard Development, Testing & Release Commands

```powershell
# Rebuild icons & 2D portrait rig (self-contained under assets/references/)
.venv\Scripts\python.exe scripts\build_icons.py
.venv\Scripts\python.exe scripts\build_lisa_rig.py

# Regenerate Architecture PDF
.venv\Scripts\python.exe scripts\generate_architecture_pdf.py

# Run complete unit + E2E test suite cleanly on Windows
.venv\Scripts\python.exe -m pytest tests\unit tests\e2e --basetemp=.pytest_tmp -v --tb=short

# Build Windows EXE / Android APK / macOS App wrapper
.venv\Scripts\python.exe scripts\package_macos_bundle.py
powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1
powershell -ExecutionPolicy Bypass -File scripts\build_android.ps1
```

## 4. Operational Notes for Future Agents
- Keep ESP32 hardware (`esp32_enabled`) disabled/opt-in by default so everyday desktop & mobile users require zero hardware.
- Keep `C:\Users\HP\Downloads\LISA` 100% self-contained (never depend on external `Downloads\LISA AI` or `Downloads\KITTY.AI-v2-main` paths).
- Never commit secrets (`.env`, API keys, `.tooling/`, `dist/`, `.pytest_tmp/` are gitignored).
- Use `git push origin main` (or GitHub MCP `push_files` / `create_or_update_file`) against `psychspy7/LISA-`.
