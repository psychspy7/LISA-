# LISA Beta — Cloudflare Tunnel Setup Guide (`cloudflared`)

Cloudflare Tunnel connects your primary training/processing PC to Cloudflare's edge over an **outbound-only** encrypted QUIC/HTTP2 tunnel without exposing your public IP or opening router ports.

---

## 1. Security Model

- `pc_sync/agent.py` binds its optional wakeup webhook strictly to `127.0.0.1:8780` (never `0.0.0.0`).
- Every wakeup request on `/wake` verifies `X-PC-Sync-Secret` using constant-time HMAC comparison (`hmac.compare_digest`).
- Even if your PC is offline or the tunnel is temporarily down, all pending ingest and delete jobs remain queued in Supabase `sync_jobs` and automatically replay on the next sync poll.

---

## 2. Create & Authorize Tunnel (`cloudflared`)

Verify installation (`cloudflared` is installed at `C:\Program Files (x86)\cloudflared\cloudflared.exe` on Windows):

```powershell
cloudflared --version
cloudflared tunnel login
cloudflared tunnel create lisa-pc-sync
```

Record the generated Tunnel UUID and credentials JSON path (typically `C:\Users\<USER>\.cloudflared\<TUNNEL_UUID>.json`).

---

## 3. Configure Tunnel Ingress & DNS

Copy [`pc_sync/tunnel_config.yml.example`](../pc_sync/tunnel_config.yml.example) to `%USERPROFILE%\.cloudflared\config.yml` and fill in your Tunnel UUID and domain:

```yaml
tunnel: YOUR_TUNNEL_UUID
credentials-file: C:\Users\YOUR_USER\.cloudflared\YOUR_TUNNEL_UUID.json

ingress:
  - hostname: lisa-pc-sync.yourdomain.com
    service: http://127.0.0.1:8780
  - service: http_status:404
```

Route DNS cleanly inside Cloudflare Zero Trust:

```powershell
cloudflared tunnel route dns lisa-pc-sync lisa-pc-sync.yourdomain.com
```

---

## 4. Optional Cloudflare Access Defense-in-Depth

For extra protection on `lisa-pc-sync.yourdomain.com`, enable a Cloudflare Zero Trust **Service Auth** policy requiring a Service Token (`CF-Access-Client-Id` / `CF-Access-Client-Secret`) in addition to `PC_SYNC_SECRET`.

---

## 5. Run & Verify

Start the PC sync agent first, then launch the tunnel:

```powershell
cloudflared tunnel run lisa-pc-sync
```

Health check locally:

```powershell
curl http://127.0.0.1:8780/health
```
