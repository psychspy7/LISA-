# LISA v1.0.2 Beta — Independent Security & Privacy Audit Report

**Audit Scope:** Full source tree (`188` tracked files), full Git commit history (`git log --all -p`), Android APKs (`LISA-V1.0.2-android.apk`, `LISA-V1.0.2-debug.apk`), Windows executable packaging (`LISA-V1.0.2-win64.exe`), Cloudflare Workers (`beta_backend/worker` and `deploy/cloudflare_worker`), Supabase schema & RLS (`0001_lisa_beta_schema.sql`), R2 storage (`r2.js`), PC sync daemon (`pc_sync/`), and desktop/web clients (`lisa_client/`, `lisa_server/`).  
**Audit Date:** 2026-11-30  
**Target Tag / Version:** `v1.0.2-beta` (candidate based on `883cb7d` + post-audit fixes)  

---

## 1. Executive Security Summary

- **Critical Findings:** `0` unresolved (`1` cross-tenant conversation deletion collision identified and fixed in workspace)
- **High Findings:** `2` (`1` same-ms consent ordering race fixed in workspace; `1` open/unprovisioned production store & legacy unauthenticated gateway finding)
- **Medium Findings:** `3` (`Android usesCleartextTraffic="true"` + debug signing fallback, permissive CORS default `"*"`, unprovisioned cloud secret posture / admin setup & CSP `'unsafe-inline'`)
- **Low Findings:** `2` (`provider_configs` error truncation & `PC_SYNC` retry exhaustion stalling in `'failed'`, client-local queue behavior)
- **Real Exposed Credentials Found:** `0` across tracked files, `.env` absent, full Git history, and built APK archives (`33` regex matches in tracked files and `18` in Git history were all `.env.example` templates or synthetic test strings like `sk-1234...` / `gsk_test_...`).

---

## 2. Detailed Security Findings

### Finding SEC-01 — Cross-Tenant Conversation Collision During Deletion & Admin Update *(RESOLVED in Workspace)*
- **Severity:** High (Fixed)
- **Component:** [`beta_backend/worker/src/storage.js`](beta_backend/worker/src/storage.js), [`beta_backend/worker/src/index.js`](beta_backend/worker/src/index.js)
- **Observation:** `0001_lisa_beta_schema.sql` enforces uniqueness on `(user_id, conversation_id)`, allowing different users to share the same `conversation_id` (such as `"default"`). Previously, `updateConversationFlags(conversationId, patch)` queried and patched by `conversation_id` alone without filtering by `user_id`. A deletion request from User A could patch or mark deleted User B's row in Supabase (or mutate the wrong user's record in `MemoryStore`).
- **Remediation Applied:** Updated `updateConversationFlags(conversationId, patch, userId = null)` in both `SupabaseStore` and `MemoryStore` to scope by `user_id`, updated `delete_request` in `index.js` to pass `session.sub`, and added `?user_id=` support on admin conversation endpoints.
- **Verification Status:** **Passed** (verified in `beta_backend/worker/test/worker.test.mjs`).

### Finding SEC-02 — Same-Millisecond Consent Ordering Race Condition *(RESOLVED in Workspace)*
- **Severity:** High (Fixed)
- **Component:** [`beta_backend/worker/src/storage.js`](beta_backend/worker/src/storage.js)
- **Observation:** `recordConsent()` relied on JavaScript `new Date().toISOString()` millisecond precision while `getLatestConsent()` ordered strictly by `consent_timestamp DESC`. Rapid transitions (e.g., `cancel` -> `agree` or `agree` -> `withdraw` within 1 ms — reproduced directly in `worker.test.mjs`) resulted in stale consent status being returned, potentially permitting collection after rapid withdrawal or blocking an enrolled user.
- **Remediation Applied:** Enforced strictly monotonic millisecond timestamps in both `SupabaseStore` and `MemoryStore`, plus monotonic `_seq` tie-breaking in `MemoryStore.getLatestConsent()`, and added active account status enforcement (`user.account_status === "active"`) on `GET`/`POST /api/v1/beta/consent`.
- **Verification Status:** **Passed** (`worker.test.mjs` 5/5 passing across rapid loops).

### Finding SEC-03 — Silent MemoryStore Fallback When Production Cloud Credentials Are Unset
- **Severity:** High *(Architectural / Operational Gate)*
- **Component:** [`beta_backend/worker/src/index.js`](beta_backend/worker/src/index.js) (`resolveInfra`), [`deploy/cloudflare_worker/worker.js`](deploy/cloudflare_worker/worker.js)
- **Observation:**
  1. When `SUPABASE_URL` or `SUPABASE_SERVICE_ROLE_KEY` is absent, `lisa-beta-gateway` silently falls back to ephemeral per-isolate `MemoryStore`. In a multi-isolate Cloudflare production deployment, revoked tokens, user consents, admin accounts, and audit logs would be lost between isolates or cold starts. `/api/v1/health` now exposes `storage_mode: "supabase" | "memory_ephemeral"` so this state is observable, but deploying without secrets remains unsafe.
  2. In legacy [`deploy/cloudflare_worker/worker.js`](deploy/cloudflare_worker/worker.js#L26-L31), `authorize()` returns `true` whenever `GATEWAY_BEARER_TOKEN` is unset, leaving `/api/chat` unauthenticated if deployed without setting that secret.
- **Required Action:** Provision `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `JWT_SIGNING_SECRET`, `VAULT_MASTER_KEY`, `ADMIN_SETUP_SECRET`, `PC_SYNC_SECRET` via `wrangler secret put` before deploying `beta_backend/worker`, and set `GATEWAY_BEARER_TOKEN` if deploying `deploy/cloudflare_worker`.
- **Verification Status:** **Blocked by Missing Credentials** (live Cloudflare/Supabase state not provisioned).

### Finding SEC-04 — Android Cleartext Traffic Flag & Debug Keystore Fallback
- **Severity:** Medium
- **Component:** [`packaging/android/app/src/main/AndroidManifest.xml`](packaging/android/app/src/main/AndroidManifest.xml#L15), [`packaging/android/app/build.gradle.kts`](packaging/android/app/build.gradle.kts#L36-L48)
- **Observation:**
  1. `android:usesCleartextTraffic="true"` permits plaintext `http://` globally rather than restricting cleartext strictly to `localhost` / RFC1918 LAN targets via `networkSecurityConfig`.
  2. Release APK builds fall back to Android debug signing (`signingConfigs.getByName("debug")`) when `LISA_KEYSTORE_*` environment variables are unset (`isMinifyEnabled = false`). Debug keys are publicly known and unsuitable for store distribution or high-trust production upgrades.
- **Recommended Fix:** Supply dedicated private release keystore secrets (`LISA_ANDROID_KEYSTORE_B64`, `LISA_KEYSTORE_PASSWORD`, `LISA_KEY_ALIAS`, `LISA_KEY_PASSWORD`) in GitHub Secrets and replace global `usesCleartextTraffic="true"` with a scoped `network_security_config.xml`.

### Finding SEC-05 — Permissive Default CORS (`*`) & Admin UI CSP `'unsafe-inline'`
- **Severity:** Medium
- **Component:** [`beta_backend/worker/wrangler.toml`](beta_backend/worker/wrangler.toml#L19), [`beta_backend/worker/src/index.js`](beta_backend/worker/src/index.js#L64-L75), [`lisa_server/main.py`](lisa_server/main.py#L146-L152)
- **Observation:**
  - `CORS_ALLOW_ORIGINS = "*"` in `wrangler.toml` and `allow_origins=["*"]` with `allow_credentials=True` in FastAPI (`lisa_server/main.py`) are overly permissive (though current endpoints authenticate via explicit `Authorization: Bearer` headers rather than ambient cookies, limiting classic cookie-CSRF risk).
  - `/admin` sets `Content-Security-Policy: default-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:;`. While dynamic tables in `admin_ui.js` safely use `textContent` (avoiding DOM XSS), moving the inline `<script>` to an external hashed asset would allow removing `'unsafe-inline'`.
- **Verification Status:** Static code inspection **Passed** for XSS/SQLi (`supabase` calls use `encodeURIComponent` query params, `lisa_server` SQLite uses parameterized `?` queries, `app.js` subtitle pill uses `textContent`).

### Finding SEC-06 — Policy & Retention Disclosure Mismatch *(RESOLVED in Workspace)*
- **Severity:** Medium (Fixed)
- **Component:** `lisa_client/web/index.html`, `lisa_client/web/js/app.js`, `docs/BETA_DATA_POLICY.md`, `docs/R2_SETUP.md`
- **Observation:** Client disclosed `2026-11-beta-v1` and `180 days` retention while the Worker enforced `2026-11-30.v1` and `90 days` retention.
- **Remediation Applied:** Unified across frontend, Worker, tests, and docs to `2026-11-30.v1` and `90 days`.

### Finding SEC-07 — PC Sync SHA-256 Digest Not Enforced *(RESOLVED in Workspace)*
- **Severity:** Medium (Fixed)
- **Component:** [`beta_backend/worker/src/index.js`](beta_backend/worker/src/index.js) (`/api/v1/sync/pending`), [`pc_sync/agent.py`](pc_sync/agent.py)
- **Observation:** `pc_sync/agent.py` previously computed `actual_sha` and discarded it (`_ = actual_sha`), failing to validate downloaded archive integrity against `content_sha256`.
- **Remediation Applied:** Worker `/api/v1/sync/pending` now supplies `raw_json` and `integrity_ok`; `pc_sync/agent.py` now compares `hmac.compare_digest(sha256(raw_json), expected_sha)` and rejects tampered/corrupt jobs.

### Finding SEC-08 — Local Server Secret Persistence Claim vs Runtime Behavior *(Informational)*
- **Severity:** Low / Documentation Discrepancy
- **Component:** `AGENTS.md`, `README.md`, [`lisa_server/config.py`](lisa_server/config.py)
- **Observation:** `AGENTS.md` and `README.md` mention Fernet-encrypted provider secrets in `lisa_server/auth/security.py`, whereas `lisa_server` actually stores provider API keys in memory only as Pydantic `SecretStr` values (`server_settings.json` omits `provider_secrets`), while `beta_backend/worker` encrypts provider keys in Supabase using AES-GCM (`VAULT_MASTER_KEY`). Neither exposes plaintext secrets on disk.

---

## 3. Secret Exposure & Artifact Verification

| Target Inspected | Scope | Method | Result |
| :--- | :--- | :--- | :--- |
| Git Working Tree | 188 tracked files | Regex scan (`sk-`, `gsk_`, `AIza`, `ghp_`, `AKIA`, PEM, JWT) + manual review of all hits | **Passed** (`0` real credentials; all hits are `.env.example` placeholders or test fixtures) |
| Full Git Commit History | `git log --all -p` | Full commit diff regex scan across all historical commits | **Passed** (`0` real credentials; 18 hits verified as `.env.example` / synthetic unit/E2E fixtures) |
| Env Files | Workspace root & `beta_backend/worker/` | Checked `.env` & `.dev.vars` presence + checked process env var names | **Passed** (no `.env` or `.dev.vars` present; `ENV_KEYS_PRESENT = []`) |
| Android APKs | `dist/LISA-V1.0.2-android.apk`, `LISA-V1.0.2-debug.apk` | Zip entry inspection + regex scan across DEX/assets/XML | **Passed** (`SECRET_HITS: []`) |
| Supabase RLS | `beta_backend/supabase/migrations/0001_lisa_beta_schema.sql` | Schema & policy inspection | **Passed** statically (`ENABLE ROW LEVEL SECURITY` + `for all to anon, authenticated using (false)` on all 15 tables). Live DB verification **Blocked by Missing Credentials**. |
| Live Cloudflare / R2 / Tunnel | Remote Worker & R2 bucket privacy | Checked live config & env | **Blocked by Missing Credentials** (unprovisioned in repo/env). |
