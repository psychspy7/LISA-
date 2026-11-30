<div align="center">

<img src="assets/readme/hero-banner.svg" alt="LISA V1.0.1 — KITTY CORP · KITTY LABS" width="100%"/>

<br/><br/>

<a href="docs/LISA-V1.0-Architecture.pdf"><img src="https://img.shields.io/badge/Architecture-PDF%20Blueprint-a61e3f?style=for-the-badge&logo=adobeacrobatreader&logoColor=white" alt="Architecture PDF"/></a>
<a href="docs/notices/KC-NOT-2026-003.md"><img src="https://img.shields.io/badge/Notice-KC--NOT--2026--003-1b0a12?style=for-the-badge&logo=readthedocs&logoColor=f2c499" alt="Official Notice"/></a>
<img src="https://img.shields.io/badge/Status-Active%20Development%20(Pre--Release%20%C2%B7%20v1.0.2)-6b1028?style=for-the-badge" alt="Status"/>
<img src="https://img.shields.io/badge/Platforms-Windows%20%7C%20Android%20%7C%20macOS-08060a?style=for-the-badge&logo=windows&logoColor=white" alt="Platforms"/>
<img src="https://img.shields.io/badge/Voice-GPT--SoVITS%20%7C%20Cloud%20%7C%20SAPI5-8b1232?style=for-the-badge&logo=waveform&logoColor=white" alt="Voice"/>

<br/><br/>

<img src="assets/readme/stickers.svg" alt="LISA V1.0.2 Feature Stickers" width="100%"/>

</div>

<img src="assets/readme/wave-divider.svg" alt="" width="100%"/>

## ⬇️ Direct Downloads (`v1.0.2` · Windows · Android · macOS)

> Every official LISA release includes verified SHA-256 checksums and built-in **In-App Updates** (**Settings -> App Updates** or top-right **Update** badge when a new release ships).

| Platform | Package | Direct GitHub Release Link |
| :--- | :--- | :--- |
| **Windows 10/11 (x64)** | Standalone `.exe` | [`LISA-V1.0.2-win64.exe`](https://github.com/psychspy7/LISA-/releases/download/v1.0.2/LISA-V1.0.2-win64.exe) |
| **Android 8+ (ARM64/Universal)** | Signed Installable `.apk` | [`LISA-V1.0.2-android.apk`](https://github.com/psychspy7/LISA-/releases/download/v1.0.2/LISA-V1.0.2-android.apk) *(Debug build: [`LISA-V1.0.2-debug.apk`](https://github.com/psychspy7/LISA-/releases/download/v1.0.2/LISA-V1.0.2-debug.apk))* |
| **macOS 12+ (Apple Silicon / Intel)** | Native `.app` Archive | [`LISA-V1.0.2-macos.zip`](https://github.com/psychspy7/LISA-/releases/download/v1.0.2/LISA-V1.0.2-macos.zip) |
| **Verification** | SHA-256 Checksums | [`SHA256SUMS.txt`](https://github.com/psychspy7/LISA-/releases/download/v1.0.2/SHA256SUMS.txt) · [All Releases](https://github.com/psychspy7/LISA-/releases/latest) |

<img src="assets/readme/wave-divider.svg" alt="" width="100%"/>

## ✨ About LISA (`KITTY CORP · KITTY LABS`)

**LISA** is **KITTY CORP's** unified multilingual personal AI companion built primarily for the Indian consumer market with future international expansion. Rather than maintaining standalone predecessors, KITTY CORP consolidates its former **KITTY AI** backend architecture, prior AI research, and earlier character concepts into one modular product:

- **Sharpened 2.5D Neural Stage** — seamless breast-up & full framing, `12×16` `PIXI.SimplePlane` deformer, mouse/voice eye parallax, **8 expressions**, **F1/F2 `A/I/U/E/O` vowel formant lip-sync**, outfit switching (**Velvet Dress** default + **Classic Crop Top**), bokeh studio background slider, and live zoom controls.
- **Unified KITTY AI Multi-Provider Backend** — single FastAPI + WebSocket + KITTY SSE (`/api/chat`) engine supporting **KITTY AI Google pairing**, **Cloudflare Workers AI**, **Groq**, **OpenRouter**, **OpenAI**, **Google Gemini**, **Ollama**, and a zero-dependency **Offline Persona**, extensible via `<data_dir>/custom_models.json`.
- **Expressive Voice Pipeline** — local **67-emotion GPT-SoVITS V1**, **Fish Audio**, **ElevenLabs**, **OpenAI TTS**, **Cloudflare MeloTTS**, and **Windows SAPI5 SSML**.
- **Animated KITTY CORP Cinema Splash** — boots with the bespoke LISA × KITTY CORP crest and embedded `kitty-corp-intro.mp4` studio intro.

> **Official Project Notice ([KC-NOT-2026-003](docs/notices/KC-NOT-2026-003.md)) · 29 Nov 2026**
> - **Leadership:** Virat Anand (Founder & CEO, KITTY CORP) · Aman (Co-Founder & CTO, KITTY CORP)
> - **Contact:** `support@thekittycorp.com`
> - **Planned Language Targets (In Development):** Hindi, English, Hinglish, Bengali, Marathi, Tamil, and Telugu *(planned roadmap targets — not yet fully operational across all voice/productivity modules)*.
> - **Roadmap & Commercial Direction:** Modular foundation for future AI models, coding assistance, computer interaction, and authorised smart-home integrations; planned freemium model (starting in India) and invited closed-beta rollout.

<img src="assets/readme/wave-divider.svg" alt="" width="100%"/>

## 🧭 Unified Architecture Diagram

```mermaid
flowchart TB
    subgraph Clients["LISA V1.0.2 Clients (Windows .exe · Android .apk · macOS .app · Web)"]
        Splash["Animated Kitty Corp Intro Video + Flagship Crest"]
        Stage["PixiJS 8 2.5D Stage (12x16 Mesh + Parallax + A/I/U/E/O Lip-Sync)"]
        Splash --> Stage
    end

    subgraph Server["Unified FastAPI + WebSocket Backend (lisa_server & lisa_launcher.py)"]
        Auth["Owner / Visitor RBAC + Fernet Secret Vault"]
        Mind["Companion Mind (Surface -> Deep -> Reflection + KITTY CORP Notice Context)"]
        Registry["Extensible Model Registry (/api/v1/models + custom_models.json)"]
        Voice["Voice Pipeline (GPT-SoVITS V1 · Fish · ElevenLabs · MeloTTS · SAPI5)"]
        Mem["Owner-Isolated SQLite Memory"]
    end

    subgraph Cloud["Optional Edge & Providers"]
        Worker["KITTY AI Cloudflare Worker (deploy/cloudflare_worker/worker.js)"]
        LLMs["Cloudflare AI · Groq · OpenRouter · OpenAI · Gemini · Ollama"]
    end

    Stage <-->|"WS /ws/v1/dialog & SSE /api/chat"| Auth
    Auth --> Mind
    Mind --> Registry
    Mind --> Voice
    Mind --> Mem
    Registry --> LLMs
    Stage -.->|"Optional Remote URL"| Worker
```

📖 **Full Architecture Blueprint:** [docs/LISA-V1.0-Architecture.pdf](docs/LISA-V1.0-Architecture.pdf) · 📄 **Notice:** [docs/notices/KC-NOT-2026-003.md](docs/notices/KC-NOT-2026-003.md)

<img src="assets/readme/wave-divider.svg" alt="" width="100%"/>

## 🚀 Quickstart & Cross-Platform Builds

### Desktop (From Source)
```powershell
uv sync --extra dev
.venv\Scripts\python.exe lisa_launcher.py
```

### Build Windows Standalone `.exe`
```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1
# Output: dist\LISA-V1.0.2-win64.exe
```

### Build Android `.apk`
```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_android.ps1
# Output: dist\LISA-V1.0.2-debug.apk  (pass -Release for signed LISA-V1.0.2-android.apk)
```

### Build macOS `.app`
```bash
# On macOS (or via .github/workflows/release-v1.yml):
bash packaging/macos/build_macos_app.sh
# Staging structural .app wrapper from Windows/Linux:
python scripts/package_macos_bundle.py
```

### Deploy Optional Cloudflare Edge Worker
```bash
cd deploy/cloudflare_worker
npx wrangler login
npx wrangler secret put GATEWAY_BEARER_TOKEN
npx wrangler deploy
```

<img src="assets/readme/wave-divider.svg" alt="" width="100%"/>

## 🧩 Extending with Future AI Models

Drop new models directly into `<data_dir>/custom_models.json` without modifying server code:
```json
[
  {
    "id": "meta-llama/llama-4-maverick",
    "provider": "openrouter",
    "kind": "llm",
    "label": "Llama 4 Maverick",
    "tier": "cloud"
  }
]
```
Restart or query `GET /api/v1/models` to expose newly added models automatically.

<img src="assets/readme/wave-divider.svg" alt="" width="100%"/>

## 🛰️ LISA Beta Infrastructure, Admin Panel & Training Pipeline

LISA Beta includes a production-oriented centralized backend (`beta_backend/`) and private PC synchronization pipeline (`pc_sync/`) connecting Android, Windows, and macOS clients with explicit consent enforcement:

- **Cloudflare Worker API Gateway + Multi-Provider AI Router** ([`beta_backend/worker/`](beta_backend/worker/)): Failover routing (`Groq -> Cloudflare Workers AI -> OpenRouter`), circuit breaker, rate limiting, `426 Upgrade Required` client version gating, secret redaction, and live SPA Admin Dashboard at `/admin`.
- **Supabase PostgreSQL + RLS + Cloudflare R2** ([`beta_backend/supabase/`](beta_backend/supabase/)): Structured metadata, consent audit trail, and private R2 JSON archives (`lisa-beta/conversations/`).
- **Mandatory Beta Consent Screen**: Displayed before entry on Android, Windows, and macOS (`AGREE & ENTER` / `CANCEL`), plus withdrawal & deletion workflows.
- **Cloudflare Tunnel + PC Sync + 6-Stage Training Pipeline** ([`pc_sync/`](pc_sync/)): Outbound-only sync into `LISA-TRAINING/` generating `training.md`, `training.jsonl`, analytics, evaluation splits, and approval-gated dataset versions.

### Beta Setup & Architecture Guides
- [`.env.example`](.env.example) · [Backend Setup](docs/BACKEND_SETUP.md) · [Cloudflare Worker Setup](docs/CLOUDFLARE_SETUP.md) · [Supabase Setup](docs/SUPABASE_SETUP.md)
- [Cloudflare R2 Storage](docs/R2_SETUP.md) · [Cloudflare Tunnel (`cloudflared`)](docs/TUNNEL_SETUP.md) · [PC Sync Setup](docs/PC_SYNC_SETUP.md)
- [Admin Panel (`/admin`)](docs/ADMIN_PANEL.md) · [Beta Data Policy](docs/BETA_DATA_POLICY.md) · [Training Pipeline](docs/TRAINING_PIPELINE.md)

<img src="assets/readme/wave-divider.svg" alt="" width="100%"/>

## 📜 Important Disclosures & Non-Affiliation (`KC-NOT-2026-003`)

- All research and implementation are conducted **independently** by **KITTY CORP · KITTY LABS**, informed by publicly available desktop companion concepts (such as Amica), with **no implied ownership or affiliation with any third-party project**.
- LISA is under **active development (pre-release)**; planned regional Indian language support, voice capabilities, pricing, and productivity/smart-home modules are target milestones subject to change without launch or performance guarantees.
- Third-party technologies and APIs, where used, remain subject to their respective licences and terms. No patents, registrations, certifications, trademarks, or statutory IP protections are claimed.

<div align="center">
  <img src="assets/icon/lisa-v1-128.png" width="64" height="64" alt="LISA V1.0.2 Crest"/><br/>
  <strong>KITTY CORP · KITTY LABS · LISA (Ref: KC-NOT-2026-003)</strong><br/>
  <sub>Support: support@thekittycorp.com · Virat Anand (Founder & CEO) & Aman (Co-Founder & CTO)</sub>
</div>
