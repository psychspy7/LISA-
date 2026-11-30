# LISA Beta Data Policy, Retention & Withdrawal Process

**Policy Version:** `2026-11-beta-v1`  
**Organization:** KITTY CORP · KITTY LABS (`support@thekittycorp.com`)

---

## 1. Informed Beta Consent

When opening **LISA Beta** for the first time on Android, Windows, or macOS, users see the mandatory consent notice (`Welcome to LISA Beta`) presenting two equal choices:
- **AGREE & ENTER**: Records explicit consent (`consent_status = "agreed"`), policy version (`2026-11-beta-v1`), timestamp, and client platform, registers the device, and unlocks LISA.
- **CANCEL**: Enters zero-collection paused state; no conversations are sent to the Worker, R2, or `LISA-TRAINING/`.

No backend endpoint accepts `/api/v1/chat` or `/api/v1/conversations` without a verified consented session matching the active policy version (`403 CONSENT_REQUIRED` / `403 CONSENT_RENEWAL_REQUIRED`).

---

## 2. What Is Collected

- Conversation turn text (`user` and `assistant`), message timestamps, client platform (`android` / `windows` / `macos`), app version, model used, and non-identifying internal UUIDs (`user_id`, `device_id`, `conversation_id`).
- Automated server-side and PC-side **Secret & PII Redaction** strips detected API keys, bearer tokens, passwords, email addresses, and phone numbers before R2 archiving and training dataset generation.

Users are explicitly instructed **never to share passwords, API keys, financial credentials, or sensitive personal data** in LISA Beta conversations.

---

## 3. Infrastructure Storage & Retention

- **Supabase PostgreSQL:** Metadata, device tracking, consent logs, and audit events protected by strict Row Level Security (`service_role` only).
- **Cloudflare R2:** Private bucket (`lisa-beta-archive`, public access disabled) partitioned by date/user/conversation (`lisa-beta/conversations/YYYY-MM-DD/<user_id>/<conv_id>.json`). Default configurable retention: **`180` days**.
- **Authorized Private Workstation (`LISA-TRAINING/`):** Synced over outbound authenticated Cloudflare Tunnel (`PC_SYNC_SECRET`) for quality curation and controlled model improvement.

---

## 4. Consent Withdrawal & Full Deletion Workflow

Users can exercise their rights anytime under **Settings -> LISA Beta & Privacy**:
1. **Withdraw Consent:** Immediately marks `consent_status = "withdrawn"` in Supabase, stops all further chat archival and PC ingestion, and re-locks the stage behind consent review.
2. **Delete My Data:** Marks account data deleted, removes conversation objects from Cloudflare R2, flags `conversation_index` (`deleted_at`, `excluded_from_training = true`), clears local offline queues, and enqueues a `delete_propagate` job so the primary PC purges raw files and rebuilds `training.md` / `training.jsonl`.
