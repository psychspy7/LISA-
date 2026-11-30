"""Safe, lock-protected incremental writer & rebuilder for LISA-TRAINING/training.md and training.jsonl."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import threading
from typing import Any

from lisa_protocol.config import contains_secret_value

_WRITE_LOCK = threading.RLock()

TRAINING_MD_HEADER = "# LISA Beta Training Dataset\n\n"


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        backup = path.with_suffix(path.suffix + ".bak")
        shutil.copy2(path, backup)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)


def ensure_training_workspace(root: Path) -> dict[str, Path]:
    """Create the canonical LISA-TRAINING/ directory structure."""
    root = Path(root)
    dirs = {
        "root": root,
        "raw_conversations": root / "raw_conversations",
        "processed_data": root / "processed_data",
        "datasets": root / "datasets",
        "exports": root / "exports",
        "logs": root / "logs",
        "config": root / "config",
        "sync_state": root / "sync_state",
    }
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)

    md_path = root / "training.md"
    if not md_path.is_file():
        md_path.write_text(TRAINING_MD_HEADER, encoding="utf-8")
    jsonl_path = root / "training.jsonl"
    if not jsonl_path.is_file():
        jsonl_path.write_text("", encoding="utf-8")
    return {**dirs, "training_md": md_path, "training_jsonl": jsonl_path}


def _scrub_secret_text(text: str) -> str:
    if contains_secret_value(text):
        return "[REDACTED_SENSITIVE_MATERIAL]"
    return str(text or "").strip()


def format_markdown_record(record: dict[str, Any]) -> str:
    conv_id = str(record.get("conversation_id") or "unknown")
    date_str = str(record.get("updated_at") or record.get("created_at") or "")[:19]
    platform = str(record.get("platform") or "unknown")
    model = str(record.get("model") or "unknown")

    lines = [
        "## Conversation Record\n",
        f"- Conversation ID: {conv_id}",
        f"- Date: {date_str}",
        f"- Platform: {platform}",
        f"- Model: {model}",
        "",
    ]
    for msg in record.get("messages") or []:
        role = "LISA" if msg.get("role") == "assistant" else "User"
        content = _scrub_secret_text(str(msg.get("content") or ""))
        lines.append(f"### {role}")
        lines.append(content)
        lines.append("")
    lines.append("---\n")
    return "\n".join(lines)


def _load_existing_jsonl_index(jsonl_path: Path) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    if not jsonl_path.is_file():
        return records
    for line in jsonl_path.read_text(encoding="utf-8").splitlines():
        raw = line.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
            cid = str(obj.get("conversation_id") or "")
            if cid:
                records[cid] = obj
        except ValueError:
            continue
    return records


def append_or_update_training_files(training_root: Path, record: dict[str, Any]) -> bool:
    """Safely append new conversation record to training.md & training.jsonl without duplicating."""
    if not record.get("consented", False) or record.get("excluded_from_training", False):
        return False
    conv_id = str(record.get("conversation_id") or "").strip()
    if not conv_id:
        return False

    paths = ensure_training_workspace(training_root)
    md_path = paths["training_md"]
    jsonl_path = paths["training_jsonl"]

    clean_messages = []
    for m in record.get("messages") or []:
        clean_messages.append(
            {
                "message_id": m.get("message_id"),
                "role": "assistant" if m.get("role") == "assistant" else "user",
                "content": _scrub_secret_text(str(m.get("content") or "")),
                "timestamp": m.get("timestamp"),
                "feedback": m.get("feedback"),
            }
        )
    clean_record = {
        "schema_version": record.get("schema_version", "1.0.1"),
        "conversation_id": conv_id,
        "user_id": record.get("user_id"),
        "platform": record.get("platform", "unknown"),
        "app_version": record.get("app_version", "1.0.1"),
        "model": record.get("model", "unknown"),
        "provider": record.get("provider", "unknown"),
        "created_at": record.get("created_at"),
        "updated_at": record.get("updated_at"),
        "messages": clean_messages,
    }

    with _WRITE_LOCK:
        existing = _load_existing_jsonl_index(jsonl_path)
        prev = existing.get(conv_id)
        if prev and len(prev.get("messages") or []) == len(clean_messages):
            # Identical conversation length already synced; skip duplicate append
            return False

        if prev is None:
            # Pure incremental append (no full-file overwrite!)
            if md_path.is_file():
                shutil.copy2(md_path, md_path.with_suffix(".md.bak"))
            with md_path.open("a", encoding="utf-8") as mf:
                mf.write(format_markdown_record(clean_record))
            if jsonl_path.is_file():
                shutil.copy2(jsonl_path, jsonl_path.with_suffix(".jsonl.bak"))
            with jsonl_path.open("a", encoding="utf-8") as jf:
                jf.write(json.dumps(clean_record, ensure_ascii=False) + "\n")
            return True

        # Conversation grew with new turns: update cleanly via raw rebuild for that record
        existing[conv_id] = clean_record
        jsonl_lines = [json.dumps(v, ensure_ascii=False) for v in existing.values()]
        _atomic_write_text(jsonl_path, "\n".join(jsonl_lines) + ("\n" if jsonl_lines else ""))
        md_blocks = [TRAINING_MD_HEADER] + [format_markdown_record(v) for v in existing.values()]
        _atomic_write_text(md_path, "".join(md_blocks))
        return True


def rebuild_from_raw_directory(training_root: Path) -> dict[str, int]:
    """Rebuild training.md and training.jsonl cleanly from LISA-TRAINING/raw_conversations/."""
    paths = ensure_training_workspace(training_root)
    raw_dir = paths["raw_conversations"]
    records: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for fp in sorted(raw_dir.glob("*.json")):
        try:
            obj = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            continue
        cid = str(obj.get("conversation_id") or "")
        if not cid or cid in seen_ids:
            continue
        if not obj.get("consented", False) or obj.get("excluded_from_training", False) or obj.get("deleted_at"):
            continue
        seen_ids.add(cid)
        records.append(obj)

    records.sort(key=lambda r: str(r.get("created_at") or ""))
    with _WRITE_LOCK:
        jsonl_lines = [json.dumps(r, ensure_ascii=False) for r in records]
        _atomic_write_text(paths["training_jsonl"], "\n".join(jsonl_lines) + ("\n" if jsonl_lines else ""))
        md_blocks = [TRAINING_MD_HEADER] + [format_markdown_record(r) for r in records]
        _atomic_write_text(paths["training_md"], "".join(md_blocks))
    return {"rebuilt_conversations": len(records)}
