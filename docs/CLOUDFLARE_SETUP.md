# LISA Beta — Cloudflare Workers Setup Guide

## 1. Prerequisites

- Dedicated Cloudflare account (free or paid Workers plan).
- Node.js 20+ installed locally (`node --version`).
- Wrangler CLI authenticated independently (`npx wrangler login`).

---

## 2. Configuration Review (`beta_backend/worker/wrangler.toml`)

Inspect [`beta_backend/worker/wrangler.toml`](../beta_backend/worker/wrangler.toml):
- Worker name: `lisa-beta-gateway` (isolated from `kitty-ai-v2`).
- `[ai]` binding: `AI` (enables Cloudflare Workers AI fallback at zero extra HTTP hop).
- `[[r2_buckets]]` binding: `LISA_R2` -> `lisa-beta-archive`.
- Non-secret runtime vars (`APP_VERSION = "1.0.2"`, `MIN_SUPPORTED_APP_VERSION = "1.0.0"`, `CURRENT_CONSENT_POLICY_VERSION = "2026-11-30.v1"`, `BETA_RETENTION_DAYS = "90"`).

> [!CAUTION]
> Never put API keys, `SUPABASE_SERVICE_ROLE_KEY`, or signing keys under `[vars]` in `wrangler.toml`. Always use `wrangler secret put`.

---

## 3. Setting Required Encrypted Secrets

Generate fresh cryptographic secrets locally (do **not** reuse secrets from any other repo) and upload them:

```powershell
cd C:\Users\HP\Downloads\LISA\beta_backend\worker

npx wrangler secret put SUPABASE_URL
npx wrangler secret put SUPABASE_SERVICE_ROLE_KEY
npx wrangler secret put JWT_SIGNING_SECRET
npx wrangler secret put VAULT_MASTER_KEY
npx wrangler secret put ADMIN_SETUP_SECRET
npx wrangler secret put PC_SYNC_SECRET

# Multi-provider AI routing secrets (server-side only):
npx wrangler secret put GROQ_API_KEY
npx wrangler secret put OPENROUTER_API_KEY
```

---

## 4. Deploy & Verify

```powershell
cd C:\Users\HP\Downloads\LISA\beta_backend\worker
npx wrangler deploy
```

Check live health immediately:

```powershell
curl https://lisa-beta-gateway.<your-subdomain>.workers.dev/api/v1/health
```

Expected JSON includes `"status": "ok"`, `"supabase": "connected"`, `"r2": "connected"`, and provider routing priorities (`groq`, `cloudflare`, `openrouter`).

---

## 5. Multi-Provider AI Failover Order

Configured in Supabase `provider_configs` and manageable live inside `/admin -> AI Providers`:
1. **Groq** (`llama-3.3-70b-versatile`) — Priority 1 (ultra-low latency primary).
2. **Cloudflare Workers AI** (`@cf/meta/llama-3.3-70b-instruct-fp8-fast`) — Priority 2 (built-in Workers binding fallback).
3. **OpenRouter** (`openai/gpt-4o-mini`, configurable in `/admin`) — Priority 3 (backup gateway).

Retryable HTTP failures (`408`, `429`, `5xx`, timeout) trigger bounded exponential backoff with jitter and fail over automatically. Repeated failures open the provider circuit breaker (`60s` default cooldown) and record a structured entry in `provider_failover_events`.
