# LISA Beta — 6-Stage Training-Data Pipeline (`pc_sync/pipeline.py`)

LISA Beta turns raw consented beta logs into clean, auditable training datasets without unsupervised auto-deployment.

---

## Pipeline Stages

| Stage | Name | Responsibility | Output Artifact |
| :--- | :--- | :--- | :--- |
| **1** | **Collection** | Ingest only records with `consented == true`, `excluded_from_training == false`, `deleted_at == null`. | `raw_conversations/*.json` |
| **2** | **Preparation** | Sort chronologically, deduplicate `message_id`s, strip secrets/emails/phones (`[REDACTED_*]`), flag incomplete/unanswered turns. | `processed_data/prepared.jsonl` |
| **3** | **Dataset Generation** | Convert complete multi-turn conversations into versioned ChatML JSONL (`{"messages": [...]}`), compatible with OpenAI/OpenRouter SFT or RAG/eval pipelines, plus SHA-256 manifest. | `datasets/<version>.jsonl` + `.manifest.json` |
| **4** | **Analysis** | Compute real user topic frequencies, platform breakdown, model breakdown, unanswered query counts, redaction events, and negative-feedback counts. | `processed_data/analytics_report.json` |
| **5** | **Evaluation** | Deterministic held-out evaluation split (`~15%` when >= 5 conversations) and automated completeness/redaction readiness gate. | `processed_data/eval_report.json` |
| **6** | **Controlled Training Gate** | Create versioned training jobs in `awaiting_approval` state (`TrainingJobRegistry` & `/admin -> Training Control Center`), supporting explicit admin approval and rollback. | `datasets/training_registry.json` & Supabase `training_jobs` |

---

## Provider Compatibility Note

- **Groq & Cloudflare Workers AI** are used primarily as inference providers; curated datasets inform prompt engineering, RAG evaluation benchmarks, and external LoRA/SFT pipelines.
- **OpenRouter / OpenAI-compatible SFT** natively consume `{"messages": [...]}` ChatML JSONL emitted in Stage 3.

---

## Executing Manually

```powershell
# Full sync -> update training.md -> run 6-stage preparation
.venv\Scripts\python.exe -m pc_sync.agent --once
.venv\Scripts\python.exe -m pc_sync.agent --pipeline
```
