# Release Notes — LISA v1.0.2 Beta (`KITTY CORP · KITTY LABS`)

> **Status:** Pre-Release Beta Audit Build (**GitHub Release `v1.0.2-beta` Held Pending Cloud Credentials & Device Validation**)  
> **Organization:** KITTY CORP · KITTY LABS (`support@thekittycorp.com`)  
> **Notice:** [`docs/notices/KC-NOT-2026-003.md`](docs/notices/KC-NOT-2026-003.md)

---

## Highlights & Improvements Since Commit `883cb7d`

### Beta Privacy & Consent Reliability
- **Same-Millisecond Consent Race Fixed:** Enforced strictly monotonic consent event timestamps in both `SupabaseStore` and `MemoryStore` (with `_seq` tie-breaking) so rapid `Cancel -> Agree` or `Agree -> Withdraw` transitions always reflect the user's final explicit choice.
- **Policy & Retention Alignment:** Unified the consent policy version (`2026-11-30.v1`) and default archive retention (`90` days) consistently across the web UI, Cloudflare Worker, database schema, and policy documentation.
- **Withdrawal & Account-Status Enforcement:** Stopped unconsented or suspended accounts from accessing `/api/v1/beta/consent`, cleared interrupted prompt state cleanly, and ensured withdrawal clears unsent local queue entries.

### Backend Gateway, PC Sync & Admin Panel Fixes
- **Tenant-Safe Deletion:** Scoped `updateConversationFlags()` by `(user_id, conversation_id)` so one tester deleting `"default"` never affects another tester's `"default"` conversation.
- **Duplicate Request Protection & Redaction:** `/api/v1/chat` now returns cached replies with `deduplicated: true` on matching `(conversation_id, user_message_id)` retries without triggering duplicate LLM calls or `sync_jobs`, and scrubs secrets from assistant replies prior to R2 archival.
- **Auth Error Signaling:** Upstream provider `401`/`403` errors now raise `PROVIDER_AUTH_ERROR` immediately instead of silently cascading across providers.
- **Cryptographic PC Sync Integrity:** `/api/v1/sync/pending` now serves exact `raw_json` alongside `content_sha256` and `integrity_ok`, and `pc_sync/agent.py` strictly verifies `SHA-256` digests before appending to `LISA-TRAINING/training.md` / `training.jsonl`. Both `/sync/wake` and `/wake` authenticated tunnel endpoints are supported.
- **Admin Dashboard Enhancements:** Added conversation Search/Platform filter controls, per-conversation JSON Export, `retention_days` configuration under Application Settings, and inline error feedback on admin actions.

### Desktop, Diagnostics & Build Verification
- **Launcher Parity:** `lisa_launcher.py` now forwards `LISA_BETA_API_URL` / `ClientConfig.beta_api_url` cleanly into the desktop WebView stage, matching `lisa_client/app.py`.
- **Real OS RAM Telemetry:** Fixed 64-bit Windows `ctypes` handle/function signatures in `scripts/measure_memory.py` so real process Working Set MB is measured instead of falling back to a stub constant.

---

## Supported Platforms

| Platform | Package / Entrypoint | Local Audit Status |
| :--- | :--- | :--- |
| **Windows 10/11 (x64)** | `LISA-V1.0.2-win64.exe` / `lisa_launcher.py` | Built, smoke-tested, & full PySide6/Chromium E2E verified locally |
| **Android 8+ (API 26–35)** | `LISA-V1.0.2-android.apk`, `LISA-V1.0.2-debug.apk` | Compiled & signed cleanly; mobile responsive UI (`390x844`) verified in Chromium; physical device runtime **Not Tested** |
| **macOS 12+ (Universal Wrapper)** | `LISA-V1.0.2-macos.zip` (`LISA.app`) | Structural wrapper staged locally; post-audit macOS native runtime **Not Tested** on Windows host |

---

## Known Limitations (See `KNOWN_ISSUES.md` for Full List)
- GitHub Releases (`v1.0.2`) updates **already-installed** clients only when they check via **Settings → App Updates** (auto-check runs on startup; users trigger install).
- Live Cloudflare Worker deployment, Supabase PostgreSQL runtime, Cloudflare R2 live bucket, Cloudflare Tunnel, and live Groq/CF AI/OpenRouter inference remain **Blocked by Missing Credentials** in this audit environment.
