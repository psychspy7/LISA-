# LISA Beta — Backend Setup Guide

This guide walks through deploying the independent **LISA Beta** backend (`beta_backend/`) from scratch. It uses fresh credentials completely isolated from legacy KITTY AI deployments and never modifies the main KITTY CORP Vercel site.

---

## Architecture Components

1. **Cloudflare Worker (`beta_backend/worker/`)** — Unified API gateway (`/api/v1/*`), Multi-Provider AI Router (`Groq -> Cloudflare Workers AI -> OpenRouter`), Consent & Version gate, and Admin SPA (`/admin`).
2. **Supabase PostgreSQL (`beta_backend/supabase/`)** — Structured tables, RLS policies, consent history, devices, provider metrics, and audit logs.
3. **Cloudflare R2 (`lisa-beta/`)** — Private encrypted archive of consented conversations and training exports.
4. **Cloudflare Tunnel + Primary PC (`pc_sync/`)** — Outbound-only private connection to synchronize R2 records into `LISA-TRAINING/` (`training.md`, `training.jsonl`, 6-stage pipeline).

---

## Step-by-Step Deployment Order

1. **Provision Supabase** → Follow [SUPABASE_SETUP.md](SUPABASE_SETUP.md) and execute [`beta_backend/supabase/migrations/0001_lisa_beta_schema.sql`](../beta_backend/supabase/migrations/0001_lisa_beta_schema.sql).
2. **Create Cloudflare R2 Bucket** → Follow [R2_SETUP.md](R2_SETUP.md) to create the private `lisa-beta-archive` bucket.
3. **Configure Worker Secrets & Deploy** → Follow [CLOUDFLARE_SETUP.md](CLOUDFLARE_SETUP.md) to set `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `JWT_SIGNING_SECRET`, `VAULT_MASTER_KEY`, `ADMIN_SETUP_SECRET`, `PC_SYNC_SECRET`, and AI keys (`GROQ_API_KEY`, `OPENROUTER_API_KEY`), then run `npx wrangler deploy`.
4. **Bootstrap Initial Admin Account** → Follow [ADMIN_PANEL.md](ADMIN_PANEL.md) to create your admin credentials via `POST /api/v1/auth/admin/setup`, then open `https://<worker>/admin`.
5. **Connect Primary PC Sync + Tunnel** → Follow [TUNNEL_SETUP.md](TUNNEL_SETUP.md) and [PC_SYNC_SETUP.md](PC_SYNC_SETUP.md).
6. **Point Clients at the Beta Worker** → Configure `LISA_BETA_API_URL` (desktop env / `ClientConfig.beta_api_url`) or enter the URL once under **Settings -> LISA Beta & Privacy**.

---

## Automated Verification Before Deploying

Run the self-contained local tests before deploying to Cloudflare:

```powershell
# Worker router, consent gate, R2 archive & admin tests (Node.js built-in test runner)
node --test beta_backend/worker/test/worker.test.mjs

# Python PC sync, 6-stage pipeline, client queue & E2E consent flow
.venv\Scripts\python.exe -m pytest tests\unit\test_beta_infrastructure.py tests\e2e\test_beta_consent_stage.py --basetemp=.pytest_tmp -v --tb=short
```
