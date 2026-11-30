# LISA V1.0.1 — KITTY AI Unified Edge Worker

Optional Cloudflare Worker edge gateway unified inside LISA V1.0.1 (ported from KITTY.AI-v2).

## Deploy

```bash
cd deploy/cloudflare_worker
npx wrangler login
npx wrangler secret put GATEWAY_BEARER_TOKEN
npx wrangler deploy
```

Point any LISA V1.0.1 Desktop, Web, or Android APK client to the deployed URL under **KITTY AI Worker URL** in Settings.
