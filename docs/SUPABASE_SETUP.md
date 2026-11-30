# LISA Beta — Supabase Database Setup Guide

LISA Beta uses **Supabase PostgreSQL** exclusively for structured application state, consent history, device tracking, provider configuration, training/sync job state, and audit logs. Full conversation bodies are stored privately in **Cloudflare R2** — not stuffed row-by-row into PostgreSQL.

---

## 1. Create an Independent Supabase Project

1. Sign in to [Supabase](https://supabase.com/) and create a **new project** (for example `lisa-beta-prod`) dedicated solely to LISA Beta.
2. Copy **Project URL** (`https://<ref>.supabase.co`) -> set as Worker secret `SUPABASE_URL`.
3. Copy **Service Role Key** (`service_role`) -> set as Worker secret `SUPABASE_SERVICE_ROLE_KEY`.
   - **Never embed `service_role` or `anon` keys in Android APKs, Windows/macOS bundles, or `lisa_client/web/`.**

---

## 2. Apply Schema & Row Level Security (RLS)

1. Open Supabase **SQL Editor -> New Query**.
2. Paste and run [`beta_backend/supabase/migrations/0001_lisa_beta_schema.sql`](../beta_backend/supabase/migrations/0001_lisa_beta_schema.sql).

### Tables Created
- `users`: internal UUIDs, `external_user_ref`, `display_name`, `account_status`, activity timestamps.
- `admin_users`: salted PBKDF2-SHA256 admin credentials & active flags.
- `beta_consents`: immutable audit trail of `agreed` / `withdrawn` / `deleted`, `consent_policy_version`, `client_platform`, timestamps.
- `devices`: platform (`android`, `windows`, `macos`, `web`), `app_version`, `device_status`, `last_seen_at`.
- `app_settings`: `min_supported_version`, `consent_policy_version`, `maintenance_mode`, `rate_limit_rpm`, `retention_days`, `pc_sync_heartbeat`.
- `provider_configs`, `provider_metrics`, `provider_failover_events`: encrypted vault keys, latency/error telemetry, failover history.
- `model_configurations`: versioned system prompts & generation hyperparameters with rollback.
- `conversation_index`: non-identifying metadata pointer (`r2_key`, `content_sha256`, `message_count`, `excluded_from_training`, `deleted_at`).
- `sync_jobs`, `training_jobs`, `deletion_requests`, `audit_logs`, `revoked_tokens`.

---

## 3. Security & RLS Verification

Every table enables Row Level Security (`ENABLE ROW LEVEL SECURITY`) and attaches explicit **default-deny policies** (`USING (false) WITH CHECK (false)`) for `anon` and `authenticated` roles. Only the Cloudflare Worker holding `SUPABASE_SERVICE_ROLE_KEY` server-side can read or mutate database state.
