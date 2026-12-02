# LISA v1.0.2 Beta — QA Test Results & Performance Benchmarks

**Date:** 2026-11-30  
**Repository:** `psychspy7/LISA-` (`main`)  
**Environment:** Windows x64 (`Python 3.14.3`, `Node 22` / local Node runner, `PySide6 6.12.0`, `Gradle 8.13`, `Android SDK 35`, `cloudflared 2026.11.2`).  

---

## 1. Test Execution Summary

| Suite / Area | Scope & Mode | Executed | Passed | Failed | Blocked / Not Tested | Notes |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| **Cloudflare Worker Beta Suite (`beta_backend/worker/test/worker.test.mjs`)** | Simulated Worker (`MemoryStore` + `MockR2Bucket` + mock AI `fetch`) | 5 | **5** | 0 | Live Cloudflare/Supabase/R2 **Blocked** | Baseline run caught 1 real consent ordering race (`403 !== 200`); fixed & expanded to 5 tests |
| **Python Unit Suite (`tests/unit`)** | Protocol, Beta sync client, PC sync agent, SHA-256 rejection, 6-stage pipeline, updater, unified routes | 35 | **35** | 0 | 0 | Post-fix pass (`tests/unit` re-run after all edits) |
| **Beta Consent & Responsive UI E2E (`tests/e2e/test_beta_consent_stage.py`)** | Real headless Chromium/Edge against local stage (`390x844`, `1280x800`, `1920x1080`) | 4 | **4** | 0 | 0 | Verified Cancel/Agree flow, updater UI controls, zero console errors, no overflow across viewports, withdrawal reset |
| **Full Desktop/Stage/Voice/ESP32 E2E Suite (`tests/e2e`)** | 163 tests (baseline pre-fix full pass; 4 consent/responsive re-run post-fix) | 163 | **163** | 0 | 0 | Baseline: `163 passed in 572.88s`; `159` non-beta E2E specs unmodified since baseline; `4` beta specs re-verified post-fix |
| **Windows Build & Smoke Test (`scripts/build_windows.ps1`)** | PyInstaller single-EXE build + `--smoke-test` | 1 | **1** | 0 | 0 | `dist/LISA-V1.0.2-win64.exe` (`260,405,138` bytes) exited `0` with `{"ok": true, "version": "1.0.2"}` |
| **Android APK Build & Secret Scan (`scripts/build_android.ps1`)** | Gradle `assembleDebug` + `assembleRelease` + Zip secret scan | 2 | **2** | 0 | Device install/launch **Not Tested** | `adb devices` returned 0 devices; APKs built & scanned clean (`SECRET_HITS: []`) |
| **macOS App Bundle (`scripts/package_macos_bundle.py`)** | Structural `.app` wrapper staging on Windows | 1 | **1** | 0 | Native macOS runtime **Not Tested** | Windows host cannot run macOS Mach-O binaries |
| **Live Cloud / Supabase / R2 / Tunnel / AI Vendors** | Live `supabase.co`, `workers.dev`, `lisa-beta-archive`, `api.groq.com`, `openrouter.ai`, `cloudflared` tunnel | 0 | 0 | 0 | **Blocked by Missing Credentials** | `ENV_KEYS_PRESENT = []`; no live deployment URL or API keys provisioned |

---

## 2. Sub-System Audit Status Matrix

### A. Beta Consent & User Management (Section 4)
- **First-launch overlay, Agree & Enter, Cancel:** **Passed** (`test_beta_consent_screen_cancel_and_agree_flow`)
- **Zero unconsented collection / Direct API bypass blocked (`403 CONSENT_REQUIRED`):** **Passed** (`worker.test.mjs`, `test_beta_infrastructure.py`)
- **Policy renewal (`403 CONSENT_RENEWAL_REQUIRED`) on version bump:** **Passed** (`worker.test.mjs`)
- **Same-millisecond rapid transitions (`cancel` <-> `agree`):** **Failed baseline (`403 !== 200`), Fixed & Passed post-fix** (`worker.test.mjs`)
- **Withdrawal stops future collection + clears local queue:** **Passed** (`worker.test.mjs`, `test_beta_consent_stage.py`)
- **Cross-tenant deletion isolation & R2/PC purge propagation:** **Passed** locally (`worker.test.mjs`, `test_beta_infrastructure.py`)
- **Live Android/macOS physical consent enforcement:** **Not Tested** cleanly beyond shared HTML/JS stage tests

### B. AI Provider Routing & Failover Tests (Section 5 — Simulated Mock Transport)
- **Test A (All healthy -> Groq):** **Passed** (Worker mock)
- **Test B (Groq 429/unavailable -> Cloudflare Workers AI):** **Passed** (Worker mock)
- **Test C (Groq + Cloudflare down -> OpenRouter):** **Passed** (Worker mock)
- **Test D (All disabled/unavailable -> clean `503`):** **Passed** (Worker mock & `NO_PROVIDERS_AVAILABLE` path verified in `router.js`)
- **Test E (Groq recovery after fault/cooldown -> traffic returns to Groq):** **Passed** (Worker mock regression test added)
- **Test F (Authentication `401` failure -> immediate `PROVIDER_AUTH_ERROR`, no cascade):** **Passed** (Worker mock regression test added)
- **Test G (Rate limiting `429` retry + fallback):** **Passed** (Worker mock)
- **Test H (Duplicate `/api/v1/chat` request idempotency without double LLM call/sync):** **Passed** (Worker mock regression test added)
- **Real Upstream Vendor Calls (Groq / Cloudflare AI / OpenRouter):** **Blocked by Missing Credentials**

### C. Cloudflare, Supabase, R2, PC Sync & Training Pipeline (Sections 6–10)
- **Cloudflare Worker routes & Auth (`JWT`, PBKDF2 `100k`, AES-GCM Vault):** **Passed** in local Worker simulation; live deploy **Blocked by Missing Credentials**
- **Supabase SQL schema & RLS policies:** Statically **Passed** (`0001_lisa_beta_schema.sql`); live Postgres CRUD/RLS verification **Blocked by Missing Credentials**
- **Cloudflare R2 archive keys, redaction, deletion, dedup:** **Passed** against `MockR2Bucket`; live R2 bucket privacy check **Blocked by Missing Credentials**
- **PC Sync (`pc_sync/agent.py`, `training_md.py`, `/wake` + `/sync/wake`):** **Passed** with `MockTransport` and loopback HTTP tunnel listener; SHA-256 tamper rejection verified post-fix; live `cloudflared` edge tunnel **Blocked by Missing Credentials**
- **6-Stage Training Pipeline (`pc_sync/pipeline.py`):** **Passed** (`test_six_stage_pipeline_and_controlled_approval` — verifies ChatML JSONL, PII/secret redaction, unconsented/incomplete exclusion, approval gate, and rollback)

### D. Admin Dashboard (Section 11)
- **UI tabs, auth gate (`401` for non-admin), zero fake KPIs, XSS-safe DOM rendering:** **Passed** statically & via Worker `/admin` + `/api/v1/admin/*` API tests. Conversation filter bar, JSON Export button, and `retention_days` input added during audit. Live browser click-through against live Worker **Blocked by Missing Credentials**.

---

## 3. Actual Measured Performance & Resource Telemetry

1. **Worker Micro-Benchmark (`node`, `MemoryStore` + `MockR2Bucket` + mock fetch):**
   - `/api/v1/health` average latency (50 requests): **`0.594 ms`**
   - `20x` concurrent `/api/v1/conversations` ingest batch total time: **`6.42 ms`** (`20` R2 objects written cleanly)
2. **Backend Working-Set Memory (`scripts/measure_memory.py --cycles 10`, fixed 64-bit Windows `psapi.GetProcessMemoryInfo`):**
   - `idle_mb`: **`65.3 MB`**
   - `post_cycle_mb` (after 10 offline chat turns): **`74.63 MB`**
   - `peak_mb`: **`74.63 MB`**
   - `growth_mb_per_turn`: **`0.933 MB`**
   *(Note: Prior to this audit's `ctypes` fix in `scripts/measure_memory.py`, the script silently fell back to returning `32.0 MB`.)*
3. **Full Baseline Test Execution Timings:**
   - `beta_backend/worker/test/worker.test.mjs`: `1687.27 ms` (`5` tests)
   - `tests/unit` + `test_beta_consent_stage.py`: `26.85 s` (`39` tests)
   - Full `tests/e2e` (163 tests baseline): `572.88 s`
4. **Built Artifact Checksums (`dist/`, verified post-fix):**
   - `dist/LISA-V1.0.2-win64.exe`: `260,405,138` bytes · SHA-256 `cd0009b944c34242e91bbf7109c00acf40f566837d4c9f09a04c6c2e8e64468a`
   - `dist/LISA-V1.0.2-android.apk`: `6,973,075` bytes · SHA-256 `374b9dedd7df2298628107d7b67846117e41ac3228166c23535d5044527be257`
   - `dist/LISA-V1.0.2-debug.apk`: `7,856,120` bytes · SHA-256 `d7e2725fc51a993a42ba62d70a0744c888838662353589f01248f4b5e8195edf`
