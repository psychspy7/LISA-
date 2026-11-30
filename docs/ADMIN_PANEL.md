# LISA Beta — Admin Panel Guide (`/admin`)

The **LISA Beta Admin Dashboard** is served directly by the Cloudflare Worker at `https://<worker-url>/admin`. All metrics, user lists, conversations, AI provider statuses, failover logs, model configurations, training jobs, and audit trails are queried live from Supabase and Cloudflare R2 via authenticated `/api/v1/admin/*` endpoints.

---

## 1. Initial Admin Bootstrap

Before logging in for the first time, create an initial `superadmin` account using the one-time `ADMIN_SETUP_SECRET` you uploaded with `wrangler secret put`:

```powershell
curl -X POST https://lisa-beta-gateway.<your-subdomain>.workers.dev/api/v1/auth/admin/setup `
  -H "Content-Type: application/json" `
  -d '{"username":"virat","password":"UseAStrongPassword123!","setup_secret":"YOUR_ADMIN_SETUP_SECRET"}'
```

> [!IMPORTANT]
> Password hashing uses per-user random salt + PBKDF2-SHA256 (`100,000` iterations). Once one admin exists, `/api/v1/auth/admin/setup` returns `409 Conflict` to block unauthorized takeovers.

---

## 2. Dashboard Modules (7 Tabs)

1. **Overview Metrics** — Active beta users, device counts by platform (`android`, `windows`, `macos`), active consents, withdrawals, pending PC sync jobs, R2 archive byte totals, and PC sync heartbeat.
2. **Users & Consent Control** — Inspect consent status/policy version, suspend/reactivate accounts, revoke user consent immediately, or export structured user audit records.
3. **Conversation Browser** — Filter conversations by user ID, platform, model, or exclusion state; read full decrypted JSON turns from R2; toggle **Exclude from Training**; export JSON/JSONL/CSV; or permanently delete records (triggers R2 + PC Sync purge).
4. **AI Providers & Routing** — Manage live priority order (`Groq -> Cloudflare Workers AI -> OpenRouter`), enable/disable or toggle maintenance mode, rotate encrypted API keys (write-only AES-GCM vault returning masked `••••1234` only), run live **Test Connection**, and inspect `provider_failover_events`.
5. **Models & Rollouts** — Save versioned LISA system prompts & inference settings (`temperature`, `max_tokens`) with one-click **Rollback** to any prior version.
6. **Training Control Center** — Trigger R2 JSONL dataset preparation, dataset evaluation checks (including secret scan verification), queue controlled training jobs (`awaiting_approval`), and explicitly approve jobs.
7. **System & Audit Logs** — Configure `min_supported_version` (enforces `426 Upgrade Required` on outdated clients), `consent_policy_version` (forces renewed consent), `maintenance_mode`, `rate_limit_rpm`, `retention_days`, monitor Cloudflare Tunnel heartbeat, and review immutable `audit_logs`.
