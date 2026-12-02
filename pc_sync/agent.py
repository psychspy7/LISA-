"""Primary PC Synchronization Agent for LISA Beta (Cloudflare Worker <-> LISA-TRAINING/).

Communicates outbound with the Cloudflare Beta Worker (and accepts optional local-only
webhook wakeups via Cloudflare Tunnel on 127.0.0.1:8780 protected by PC_SYNC_SECRET).
Never exposes the local PC directly to the public internet.
"""
from __future__ import annotations

import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import logging
import os
from pathlib import Path
import socket
import threading
import time
from typing import Any

import httpx

from pc_sync.pipeline import run_six_stage_pipeline
from pc_sync.training_md import (
    append_or_update_training_files,
    ensure_training_workspace,
    rebuild_from_raw_directory,
)

logger = logging.getLogger("lisa.pc_sync")


class PcSyncAgent:
    """Downloads authorized R2 records, verifies SHA-256 integrity, updates LISA-TRAINING/."""

    def __init__(
        self,
        *,
        backend_url: str,
        sync_secret: str,
        training_root: Path,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.backend_url = backend_url.rstrip("/")
        self.sync_secret = sync_secret
        self.paths = ensure_training_workspace(Path(training_root))
        self.checkpoint_path = self.paths["sync_state"] / "checkpoint.json"
        self._client = httpx.Client(timeout=20.0, transport=transport)
        self._checkpoint = self._load_checkpoint()

    def _load_checkpoint(self) -> dict[str, Any]:
        if self.checkpoint_path.is_file():
            try:
                return json.loads(self.checkpoint_path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"processed_job_ids": [], "last_sync_at": None, "total_synced": 0}

    def _save_checkpoint(self) -> None:
        tmp = self.checkpoint_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._checkpoint, indent=2), encoding="utf-8")
        tmp.replace(self.checkpoint_path)

    def _headers(self) -> dict[str, str]:
        return {"X-PC-Sync-Secret": self.sync_secret, "Content-Type": "application/json"}

    def _log_event(self, message: str) -> None:
        log_file = self.paths["logs"] / "pc_sync.log"
        line = f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {message}\n"
        with log_file.open("a", encoding="utf-8") as f:
            f.write(line)

    def sync_once(self) -> dict[str, Any]:
        """Fetch pending sync jobs, verify integrity, update datasets, and acknowledge."""
        resp = self._client.get(f"{self.backend_url}/api/v1/sync/pending", headers=self._headers())
        resp.raise_for_status()
        jobs = resp.json().get("jobs") or []

        synced = 0
        deleted = 0
        errors = 0
        processed_set = set(self._checkpoint.get("processed_job_ids") or [])

        for job in jobs:
            job_id = str(job.get("id") or "")
            jtype = str(job.get("job_type") or "")
            if not job_id:
                continue
            try:
                if jtype == "ingest_sync":
                    record = job.get("record")
                    if not isinstance(record, dict) or not record.get("conversation_id") or not isinstance(record.get("messages"), list):
                        raise ValueError("Corrupt conversation payload")
                    if job.get("integrity_ok") is False:
                        raise ValueError("R2 object integrity verification failed upstream")
                    expected_sha = str(job.get("content_sha256") or "").strip().lower()
                    raw_json = job.get("raw_json")
                    if expected_sha and isinstance(raw_json, str) and raw_json:
                        actual_sha = hashlib.sha256(raw_json.encode("utf-8")).hexdigest().lower()
                        if not hmac.compare_digest(actual_sha, expected_sha):
                            raise ValueError(f"SHA-256 integrity mismatch (expected {expected_sha}, got {actual_sha})")

                    conv_id = str(record["conversation_id"])
                    safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in conv_id)
                    raw_path = self.paths["raw_conversations"] / f"{safe_name}.json"
                    raw_text = raw_json if isinstance(raw_json, str) and raw_json else json.dumps(record, indent=2, ensure_ascii=False)
                    raw_tmp = raw_path.with_suffix(".tmp")
                    raw_tmp.write_text(raw_text, encoding="utf-8")
                    raw_tmp.replace(raw_path)

                    if job_id not in processed_set:
                        append_or_update_training_files(self.paths["root"], record)
                        processed_set.add(job_id)
                    synced += 1
                    self._ack_job(job_id, status="completed")

                elif jtype == "delete_propagate":
                    target_user = str(job.get("user_id") or "")
                    target_conv = str(job.get("conversation_id") or "")
                    removed = self._purge_local_records(user_id=target_user, conversation_id=target_conv)
                    deleted += removed
                    processed_set.add(job_id)
                    self._ack_job(job_id, status="completed")

            except Exception as exc:
                errors += 1
                self._log_event(f"ERROR job={job_id}: {exc}")
                try:
                    self._ack_job(job_id, status="failed", error_message=str(exc))
                except Exception:
                    pass

        self._checkpoint["processed_job_ids"] = list(processed_set)[-2000:]
        self._checkpoint["last_sync_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self._checkpoint["total_synced"] = int(self._checkpoint.get("total_synced", 0)) + synced
        self._save_checkpoint()
        self.send_heartbeat()
        self._log_event(f"SYNC_OK synced={synced} deleted={deleted} errors={errors}")
        return {"synced": synced, "deleted": deleted, "errors": errors}

    def _purge_local_records(self, *, user_id: str, conversation_id: str) -> int:
        removed = 0
        for fp in list(self.paths["raw_conversations"].glob("*.json")):
            try:
                obj = json.loads(fp.read_text(encoding="utf-8"))
            except Exception:
                continue
            match_user = user_id and str(obj.get("user_id") or "") == user_id
            match_conv = conversation_id and conversation_id != "*" and str(obj.get("conversation_id") or "") == conversation_id
            if (conversation_id == "*" and match_user) or match_conv:
                fp.unlink(missing_ok=True)
                removed += 1
        rebuild_from_raw_directory(self.paths["root"])
        run_six_stage_pipeline(self.paths["root"])
        return removed

    def _ack_job(self, job_id: str, *, status: str = "completed", error_message: str | None = None) -> None:
        self._client.post(
            f"{self.backend_url}/api/v1/sync/ack",
            headers=self._headers(),
            json={"job_id": job_id, "status": status, "error_message": error_message},
        ).raise_for_status()

    def send_heartbeat(self) -> None:
        raw_count = len(list(self.paths["raw_conversations"].glob("*.json")))
        ds_bytes = self.paths["training_jsonl"].stat().st_size if self.paths["training_jsonl"].is_file() else 0
        try:
            self._client.post(
                f"{self.backend_url}/api/v1/sync/heartbeat",
                headers=self._headers(),
                json={
                    "last_sync_at": self._checkpoint.get("last_sync_at"),
                    "total_local_conversations": raw_count,
                    "dataset_bytes": ds_bytes,
                    "hostname": socket.gethostname(),
                },
            )
        except Exception as exc:
            logger.debug("Heartbeat failed (PC or backend offline): %s", exc)

    def close(self) -> None:
        self._client.close()


def start_tunnel_webhook_server(agent: PcSyncAgent, *, host: str = "127.0.0.1", port: int = 8780) -> ThreadingHTTPServer:
    """Local-only HTTP listener bound to 127.0.0.1 for Cloudflare Tunnel (cloudflared)."""
    wake_event = threading.Event()

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/health":
                body = json.dumps({"status": "ok", "agent": "lisa-pc-sync"}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:  # noqa: N802
            supplied = self.headers.get("X-PC-Sync-Secret", "")
            if not agent.sync_secret or not hmac.compare_digest(supplied, agent.sync_secret):
                self.send_response(401)
                self.end_headers()
                return
            if self.path in ("/sync/wake", "/wake"):
                wake_event.set()
                res = agent.sync_once()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"ok": True, **res}).encode("utf-8"))
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    srv = ThreadingHTTPServer((host, port), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True, name="lisa-tunnel-sync")
    t.start()
    return srv


def main() -> int:
    parser = argparse.ArgumentParser(description="LISA Beta PC Synchronization Agent")
    parser.add_argument("--backend-url", default=os.environ.get("LISA_BETA_API_URL", "http://127.0.0.1:8787"))
    parser.add_argument("--sync-secret", default=os.environ.get("PC_SYNC_SECRET", ""))
    parser.add_argument("--training-dir", default=os.environ.get("LISA_TRAINING_DIR", "LISA-TRAINING"))
    parser.add_argument("--once", action="store_true", help="Run a single sync pass and exit")
    parser.add_argument("--rebuild", action="store_true", help="Rebuild training.md & training.jsonl from raw_conversations/")
    parser.add_argument("--pipeline", action="store_true", help="Run 6-stage training data preparation & analytics")
    parser.add_argument("--tunnel-port", type=int, default=8780, help="Local 127.0.0.1 port for cloudflared tunnel")
    parser.add_argument("--poll-sec", type=float, default=20.0)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    root = Path(args.training_dir).resolve()
    ensure_training_workspace(root)

    if args.rebuild:
        print(json.dumps(rebuild_from_raw_directory(root)))
        return 0
    if args.pipeline:
        print(json.dumps(run_six_stage_pipeline(root), indent=2))
        return 0

    if not args.sync_secret:
        raise SystemExit("PC_SYNC_SECRET env var or --sync-secret is required.")

    agent = PcSyncAgent(backend_url=args.backend_url, sync_secret=args.sync_secret, training_root=root)
    if args.once:
        print(json.dumps(agent.sync_once()))
        agent.close()
        return 0

    srv = start_tunnel_webhook_server(agent, port=args.tunnel_port)
    logger.info("LISA PC Sync Agent listening on 127.0.0.1:%d -> %s", args.tunnel_port, args.backend_url)
    backoff = args.poll_sec
    try:
        while True:
            try:
                res = agent.sync_once()
                if res["synced"] or res["deleted"]:
                    run_six_stage_pipeline(root)
                backoff = args.poll_sec
            except Exception as exc:
                logger.warning("Sync pass offline/failed (%s); retrying in %.0fs", exc, backoff)
                backoff = min(300.0, backoff * 1.5)
            time.sleep(backoff)
    except KeyboardInterrupt:
        return 0
    finally:
        srv.shutdown()
        agent.close()


if __name__ == "__main__":
    raise SystemExit(main())
