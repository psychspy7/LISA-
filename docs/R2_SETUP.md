# LISA Beta — Cloudflare R2 Storage Architecture

Cloudflare R2 stores all archived beta conversations, training datasets, exports, and audit snapshots in private object storage (`LISA_R2` binding -> bucket `lisa-beta-archive`).

---

## 1. Bucket Creation & Privacy

1. In Cloudflare Dashboard -> **R2 Object Storage**, click **Create bucket**.
2. Name the bucket `lisa-beta-archive` (must match `bucket_name` in `beta_backend/worker/wrangler.toml`).
3. **Keep Public Access disabled.** Never enable `r2.dev` public URLs or public bucket policies on `lisa-beta-archive`.

---

## 2. Logical Key Hierarchy (`lisa-beta/`)

```text
lisa-beta/
├── conversations/
│   └── YYYY-MM-DD/
│       └── <user_uuid>/
│           └── <conversation_id>.json
├── training-datasets/
│   └── dataset-v<timestamp>.jsonl
├── exports/
├── metadata/
└── audit-exports/
```

---

## 3. Data Integrity, Deduplication & Deletion Rules

- **SHA-256 Digest Verification:** Every JSON object written by [`beta_backend/worker/src/r2.js`](../beta_backend/worker/src/r2.js) computes `SHA-256` digests stored in both R2 custom metadata and Supabase `conversation_index.content_sha256`.
- **Idempotent Message Deduplication:** Repeated client retries with matching `message_id` values are skipped without duplicating turns.
- **Secret Redaction Before Persistence:** API keys, bearer tokens, passwords, and AWS/GitHub tokens are scrubbed (`[REDACTED:*]`) before archiving to R2.
- **Deletion Cascade:** When an admin deletes a conversation or a user triggers `delete_request`:
  1. The R2 object is deleted server-side.
  2. `conversation_index` marks `deleted_at` and `excluded_from_training = true`.
  3. A `delete_propagate` sync job is queued so `pc_sync` purges the copy from `LISA-TRAINING/raw_conversations/` and rebuilds `training.md` & `training.jsonl`.

---

## 4. Retention Policy Enforcement

Configure `retention_days` (default `180`) in `/admin -> Settings` (stored in `app_settings`). Expired objects can be swept server-side via admin cleanup actions without touching consented active windows.
