# LISA Beta — Primary PC Synchronization Setup (`pc_sync/`)

Your primary PC acts as the private training-data processor, maintaining a structured local workspace under `LISA-TRAINING/` (gitignored by default).

---

## 1. Workspace Layout (`LISA-TRAINING/`)

Automatically initialized by `pc_sync/training_md.py`:

```text
LISA-TRAINING/
├── training.md              # Structured human/model-readable dataset blocks
├── training.md.bak          # Automatic safety backup before updates
├── training.jsonl           # Deduplicated master conversation records
├── raw_conversations/       # Verified raw JSON downloads from R2
├── processed_data/          # prepared.jsonl, analytics_report.json, eval_report.json
├── datasets/                # Versioned ChatML SFT files (.jsonl, .eval.jsonl, manifest)
├── exports/                 # Curated export bundles
├── logs/                    # pc_sync.log
├── config/                  # Local pipeline presets
└── sync_state/              # checkpoint.json (idempotent job ledger)
```

---

## 2. Running the Synchronization Agent

Set environment variables (never commit these to Git):

```powershell
$env:LISA_BETA_API_URL = "https://lisa-beta-gateway.<your-subdomain>.workers.dev"
$env:PC_SYNC_SECRET = "<your-worker-pc-sync-secret>"
$env:LISA_TRAINING_DIR = "C:\Users\HP\Downloads\LISA\LISA-TRAINING"
```

### Continuous Daemon + Local Tunnel Listener (`127.0.0.1:8780`)
```powershell
.venv\Scripts\python.exe -m pc_sync.agent --poll-sec 20 --tunnel-port 8780
```

### Useful One-Off Commands
```powershell
# Single poll cycle + exit
.venv\Scripts\python.exe -m pc_sync.agent --once

# Rebuild training.md & training.jsonl safely from raw_conversations/
.venv\Scripts\python.exe -m pc_sync.agent --rebuild

# Run 6-stage preparation, dataset generation, analytics & evaluation report
.venv\Scripts\python.exe -m pc_sync.agent --pipeline
```

---

## 3. Data Integrity, Offline Recovery & Deletion Propagation

- **Deduplication & Incremental Appends:** `append_or_update_training_files()` checks existing conversation IDs and message counts so duplicate sync polls never duplicate blocks in `training.md` or `training.jsonl`.
- **Automatic Recovery:** If your PC is offline for hours or days, pending `ingest_sync` and `delete_propagate` jobs remain queued in Supabase `sync_jobs` and sync cleanly when you restart the agent.
- **Hard Deletion Cascade:** When a `delete_propagate` job executes, `pc_sync` removes the matching `.json` file from `raw_conversations/` and rebuilds `training.md`, `training.jsonl`, and `datasets/` cleanly so deleted beta data is purged locally as well as in R2.
- **Heartbeat Telemetry:** Every sync pass posts non-sensitive status (`last_sync_at`, `total_local_conversations`, `dataset_bytes`, hostname) to `/api/v1/sync/heartbeat`, visible live in `/admin -> System Monitoring`.
