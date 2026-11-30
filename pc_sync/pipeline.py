"""6-Stage Controlled Training-Data Pipeline for LISA Beta.

Stages:
1. Collection: ingest eligible raw consented conversations
2. Preparation: normalize, deduplicate, order, flag incomplete turns, redact secrets/PII
3. Dataset Generation: versioned ChatML JSONL + provider compatibility manifest
4. Analysis: real FAQ/topic frequencies, incomplete/failure trends, user feedback stats
5. Evaluation: deterministic held-out eval split & quality checks
6. Controlled Training Gate: admin-approved job creation, approval & rollback tracking
"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import time
from typing import Any

from lisa_protocol.config import contains_secret_value
from pc_sync.training_md import ensure_training_workspace

_WORD_RE = re.compile(r"[a-zA-Z0-9]{3,}")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3}\)?[\s.-]?)\d{3}[\s.-]?\d{4}(?!\d)")


def _redact_text(text: str) -> tuple[str, list[str]]:
    rules: list[str] = []
    out = str(text or "")
    if contains_secret_value(out):
        rules.append("secret_pattern")
        out = "[REDACTED_SECRET]"
    if _EMAIL_RE.search(out):
        rules.append("email")
        out = _EMAIL_RE.sub("[REDACTED_EMAIL]", out)
    if _PHONE_RE.search(out):
        rules.append("phone")
        out = _PHONE_RE.sub("[REDACTED_PHONE]", out)
    return out.strip(), rules


def run_six_stage_pipeline(
    training_root: Path,
    *,
    dataset_version: str | None = None,
    system_prompt: str = "You are LISA, KITTY CORP's intelligent, warm, expressive AI companion.",
) -> dict[str, Any]:
    """Execute Stages 1-5 deterministically and return structured metrics + file paths."""
    paths = ensure_training_workspace(training_root)
    raw_dir = paths["raw_conversations"]
    proc_dir = paths["processed_data"]
    ds_dir = paths["datasets"]

    # Stage 1: Collection
    raw_records: list[dict[str, Any]] = []
    for fp in sorted(raw_dir.glob("*.json")):
        try:
            obj = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not obj.get("consented", False) or obj.get("excluded_from_training", False) or obj.get("deleted_at"):
            continue
        raw_records.append(obj)

    # Stage 2: Preparation & Redaction
    prepared: list[dict[str, Any]] = []
    seen_conv_ids: set[str] = set()
    incomplete_count = 0
    redaction_hits = 0

    for rec in raw_records:
        cid = str(rec.get("conversation_id") or "").strip()
        if not cid or cid in seen_conv_ids:
            continue
        seen_conv_ids.add(cid)

        msgs = sorted(list(rec.get("messages") or []), key=lambda m: str(m.get("timestamp") or ""))
        seen_msg_ids: set[str] = set()
        norm_msgs: list[dict[str, Any]] = []
        for m in msgs:
            mid = str(m.get("message_id") or len(norm_msgs))
            if mid in seen_msg_ids:
                continue
            seen_msg_ids.add(mid)
            clean_txt, r_rules = _redact_text(str(m.get("content") or ""))
            if r_rules:
                redaction_hits += 1
            if not clean_txt:
                continue
            norm_msgs.append(
                {
                    "message_id": mid,
                    "role": "assistant" if m.get("role") == "assistant" else "user",
                    "content": clean_txt,
                    "timestamp": m.get("timestamp"),
                    "feedback": m.get("feedback"),
                }
            )

        has_user = any(m["role"] == "user" for m in norm_msgs)
        has_assistant = any(m["role"] == "assistant" for m in norm_msgs)
        is_complete = has_user and has_assistant and norm_msgs[-1]["role"] == "assistant"
        if not is_complete:
            incomplete_count += 1

        prepared.append(
            {
                "conversation_id": cid,
                "user_id": rec.get("user_id"),
                "platform": rec.get("platform", "unknown"),
                "model": rec.get("model", "unknown"),
                "is_complete": is_complete,
                "messages": norm_msgs,
            }
        )

    prepared_path = proc_dir / "prepared.jsonl"
    prepared_path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in prepared) + ("\n" if prepared else ""),
        encoding="utf-8",
    )

    # Stage 3: Dataset Generation (ChatML JSONL for complete conversations)
    ver = dataset_version or time.strftime("dataset-%Y%m%d-%H%M%S", time.gmtime())
    eligible_examples: list[dict[str, Any]] = []
    for r in prepared:
        if not r["is_complete"]:
            continue
        chatml = [{"role": "system", "content": system_prompt}]
        for m in r["messages"]:
            chatml.append({"role": m["role"], "content": m["content"]})
        eligible_examples.append({"messages": chatml, "meta": {"conversation_id": r["conversation_id"], "platform": r["platform"], "model": r["model"]}})

    # Split 85% train / 15% eval (Stage 5)
    train_examples: list[dict[str, Any]] = []
    eval_examples: list[dict[str, Any]] = []
    for idx, ex in enumerate(eligible_examples):
        if len(eligible_examples) >= 5 and idx % 6 == 0:
            eval_examples.append(ex)
        else:
            train_examples.append(ex)

    train_path = ds_dir / f"{ver}.jsonl"
    eval_path = ds_dir / f"{ver}.eval.jsonl"
    train_text = "\n".join(json.dumps({"messages": e["messages"]}, ensure_ascii=False) for e in train_examples) + ("\n" if train_examples else "")
    eval_text = "\n".join(json.dumps({"messages": e["messages"]}, ensure_ascii=False) for e in eval_examples) + ("\n" if eval_examples else "")
    train_path.write_text(train_text, encoding="utf-8")
    eval_path.write_text(eval_text, encoding="utf-8")

    ds_sha = hashlib.sha256(train_text.encode("utf-8")).hexdigest()
    manifest = {
        "dataset_version": ver,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "train_file": train_path.name,
        "eval_file": eval_path.name,
        "train_records": len(train_examples),
        "eval_records": len(eval_examples),
        "sha256": ds_sha,
        "provider_compatibility": {
            "openai_or_openrouter_sft": "Supported directly via {\"messages\": [...]} JSONL schema.",
            "groq_or_cloudflare_workers_ai": "Inference-first providers; use prepared datasets for prompt tuning, RAG evals, or external LoRA/fine-tuning hosts.",
        },
    }
    (ds_dir / f"{ver}.manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    # Stage 4: Analysis Report
    topic_counts: Counter[str] = Counter()
    platform_counts: Counter[str] = Counter()
    model_counts: Counter[str] = Counter()
    negative_feedback = 0
    unanswered_queries = 0

    for r in prepared:
        platform_counts[str(r["platform"])] += 1
        model_counts[str(r["model"])] += 1
        if not r["is_complete"]:
            unanswered_queries += 1
        for m in r["messages"]:
            if m["role"] == "user":
                for w in _WORD_RE.findall(m["content"].lower()):
                    if w not in {"what", "when", "where", "that", "this", "with", "have", "from", "your", "about", "lisa"}:
                        topic_counts[w] += 1
            if str(m.get("feedback") or "").lower() in ("down", "negative", "bad", "thumbs_down"):
                negative_feedback += 1

    analytics = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "total_collected": len(raw_records),
        "prepared_unique": len(prepared),
        "incomplete_conversations": incomplete_count,
        "unanswered_queries": unanswered_queries,
        "redaction_events": redaction_hits,
        "negative_feedback_count": negative_feedback,
        "top_topics": topic_counts.most_common(15),
        "platforms": dict(platform_counts),
        "models": dict(model_counts),
    }
    (proc_dir / "analytics_report.json").write_text(json.dumps(analytics, indent=2), encoding="utf-8")

    # Stage 5: Evaluation Baseline Report
    avg_turns = (sum(len(r["messages"]) for r in prepared) / max(1, len(prepared))) if prepared else 0.0
    eval_report = {
        "dataset_version": ver,
        "eval_count": len(eval_examples),
        "completion_rate": round((len(prepared) - incomplete_count) / max(1, len(prepared)), 4) if prepared else 0.0,
        "avg_messages_per_conversation": round(avg_turns, 2),
        "redaction_clean": True,
        "ready_for_admin_approval": len(train_examples) > 0,
    }
    (proc_dir / "eval_report.json").write_text(json.dumps(eval_report, indent=2), encoding="utf-8")

    return {
        "dataset_version": ver,
        "manifest": manifest,
        "analytics": analytics,
        "eval_report": eval_report,
    }


class TrainingJobRegistry:
    """Local controlled training job ledger requiring explicit admin approval & rollback support."""

    def __init__(self, training_root: Path) -> None:
        self.paths = ensure_training_workspace(training_root)
        self.registry_path = self.paths["datasets"] / "training_registry.json"

    def _load(self) -> list[dict[str, Any]]:
        if not self.registry_path.is_file():
            return []
        try:
            return json.loads(self.registry_path.read_text(encoding="utf-8"))
        except Exception:
            return []

    def _save(self, items: list[dict[str, Any]]) -> None:
        tmp = self.registry_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, indent=2), encoding="utf-8")
        tmp.replace(self.registry_path)

    def create_controlled_job(self, *, dataset_version: str, target_model: str) -> dict[str, Any]:
        items = self._load()
        job = {
            "job_id": f"train-{int(time.time())}",
            "dataset_version": dataset_version,
            "target_model": target_model,
            "status": "awaiting_approval",
            "approved_by": None,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        items.insert(0, job)
        self._save(items)
        return job

    def approve_job(self, job_id: str, admin_id: str) -> dict[str, Any]:
        items = self._load()
        for j in items:
            if j["job_id"] == job_id:
                j["status"] = "approved"
                j["approved_by"] = admin_id
                j["approved_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                self._save(items)
                return j
        raise KeyError(f"Training job {job_id} not found")

    def rollback_job(self, job_id: str, admin_id: str) -> dict[str, Any]:
        items = self._load()
        for j in items:
            if j["job_id"] == job_id:
                j["status"] = "rolled_back"
                j["rolled_back_by"] = admin_id
                j["rolled_back_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                self._save(items)
                return j
        raise KeyError(f"Training job {job_id} not found")
