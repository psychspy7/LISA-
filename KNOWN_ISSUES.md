# LISA v1.0.2 Beta — Known Issues & Blockers Register

**Date:** 2026-11-30  
**Target:** LISA v1.0.2 Beta (`psychspy7/LISA-`)  

---

## 1. Release-Blocking Infrastructure / Credential Gaps

1. **Cloudflare Worker (`lisa-beta-gateway`) Not Provisioned / No Live Deployment URL**
   - **Status:** Blocked by Missing Credentials
   - **Details:** `beta_backend/worker/wrangler.toml` has `# SUPABASE_URL` commented out and no production secrets (`JWT_SIGNING_SECRET`, `VAULT_MASTER_KEY`, `ADMIN_SETUP_SECRET`, `PC_SYNC_SECRET`, `SUPABASE_SERVICE_ROLE_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`) configured locally or in env. Default UI/client `betaUrl` is empty (`""`).
   - **Impact:** Live cloud consent, R2 archival, centralized chat gateway, and `/admin` dashboard cannot run end-to-end against live Cloudflare/Supabase until provisioned.

2. **Live Supabase PostgreSQL Database Not Executed Against Live Schema**
   - **Status:** Blocked by Missing Credentials
   - **Details:** `0001_lisa_beta_schema.sql` has been audited statically, and `SupabaseStore` REST paths reviewed, but `supabase` CLI is not installed and no `SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY` exists locally to run live SQL migrations, RLS penetration tests with `anon` vs `service_role` tokens, or concurrent Postgres write tests.

3. **Live Cloudflare R2 Bucket (`lisa-beta-archive`) & Cloudflare Tunnel (`cloudflared`) Live Verification**
   - **Status:** Blocked by Missing Credentials
   - **Details:** `cloudflared version 2026.11.2` is installed locally, but no tunnel UUID/credentials JSON or deployed Worker URL exists. R2 upload/download/SHA-256/deletion behavior is verified against `MockR2Bucket`, not a live R2 bucket.

4. **Live Upstream AI Providers (Groq / Cloudflare Workers AI / OpenRouter)**
   - **Status:** Blocked by Missing Credentials
   - **Details:** `ENV_KEYS_PRESENT = []`. Live network requests, token billing, streaming latency, and real rate-limit recovery against upstream vendor APIs are untested; all 8 failover scenarios (`Tests A–H`) were verified using deterministic HTTP mocks and Workers `AI.run` stubs.

---

## 2. Platform Runtime & Packaging Limitations

5. **macOS Native Runtime Verification Not Executed Locally**
   - **Status:** Not Tested (Windows host environment)
   - **Details:** `scripts/package_macos_bundle.py` stages `dist/macos/LISA.app` structurally on Windows, and earlier commit `883cb7d` passed the `macos-latest` GitHub Actions build (`LISA-V1.0.2-macos.zip`). However, post-audit fixes in this workspace have not been built/smoke-tested on an Apple macOS machine or interactive macOS GUI session.

6. **Android Physical Device / Emulator Runtime Not Executed Locally**
   - **Status:** Not Tested (`adb devices` returned 0 attached devices/emulators)
   - **Details:** `build_android.ps1` compiles and signs both `LISA-V1.0.2-debug.apk` and `LISA-V1.0.2-android.apk` locally, and the shared web frontend passes headless Chromium tests at `390x844` mobile viewport. Interactive launch on physical Android hardware, `MainActivity.kt` microphone permission dialog, and `FileProvider` self-update APK installation flow were reviewed in code but **not executed on an Android OS runtime**.

7. **Android Release APK Currently Uses Debug Signing Fallback**
   - **Status:** Medium Limitation
   - **Details:** Without `LISA_KEYSTORE_PATH` / `LISA_ANDROID_KEYSTORE_B64` configured, `assembleRelease` signs `LISA-V1.0.2-android.apk` with the Android debug keystore so sideloading works immediately, but production distribution requires a dedicated private release keystore.

---

## 3. Functional & Technical Debt Notes

8. **Worker `/api/v1/chat/stream` Buffers Full Completion Before Emitting SSE**
   - **Details:** [`beta_backend/worker/src/index.js`](beta_backend/worker/src/index.js) waits for `router.routeChat()` (`stream: false`) before emitting a single `event: delta` + `event: done` SSE response, rather than true token-by-token upstream SSE piping.

9. **`lisa_server` Local Provider Runtime Uses Single Configured Provider + Offline Fallback**
   - **Details:** Multi-provider priority failover (`Groq -> Cloudflare -> OpenRouter`) lives in `beta_backend/worker` (`MultiProviderRouter`). Local `lisa_server/brain/mind.py` falls back directly to LISA's offline persona engine if its configured provider fails.

10. **In-App WebView Updater Comparison Strips Pre-Release Suffix (`1.0.2-beta` == `1.0.2`)**
    - **Details:** Both `shared/lisa_protocol/updater.py` (`parse_semver`) and `lisa_client/web/js/app.js` (`_compareSemver`) compare numeric `(major, minor, patch)` tuples. Publishing a GitHub Release tagged `v1.0.2-beta` alongside an existing `v1.0.2` non-prerelease will not trigger `is_newer_version` upgrades on `1.0.2` installs, and GitHub `/releases/latest` skips releases flagged `--prerelease`.

11. **PC Sync Failed Jobs Require Admin/Manual Re-Queue After `status = "failed"`**
    - **Details:** If `pc_sync` acks a job as `failed` (e.g., SHA mismatch or corrupt payload), `ackSyncJob` sets `status = 'failed'`, excluding it from `/api/v1/sync/pending` (`status=eq.pending`) until manually reset, preventing infinite poison-pill loops while requiring manual intervention for recovery.
