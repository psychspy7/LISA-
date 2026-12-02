"""Unit tests for LISA Beta PC sync agent, 6-stage pipeline, training.md writer, and client sync."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import threading
from urllib.request import Request, urlopen

import httpx
import pytest

from lisa_client.beta_client import BetaSyncClient
from lisa_protocol.beta import BetaConversationRecord, BetaMessage
from lisa_protocol.config import ClientConfig
from pc_sync.agent import PcSyncAgent, start_tunnel_webhook_server
from pc_sync.pipeline import TrainingJobRegistry, run_six_stage_pipeline
from pc_sync.training_md import (
    append_or_update_training_files,
    ensure_training_workspace,
    rebuild_from_raw_directory,
)


def _sample_record(conv_id: str = "conv-1", *, user_id: str = "u-1", user_txt: str = "Hello LISA", consented: bool = True) -> dict:
    return {
        "schema_version": "1.0.1",
        "conversation_id": conv_id,
        "user_id": user_id,
        "platform": "windows",
        "app_version": "1.0.1",
        "model": "llama-3.3-70b-versatile",
        "provider": "groq",
        "consented": consented,
        "consent_policy_version": "2026-11-beta-v1",
        "created_at": "2026-11-30T10:00:00Z",
        "updated_at": "2026-11-30T10:01:00Z",
        "messages": [
            {"message_id": f"{conv_id}-u1", "role": "user", "content": user_txt, "timestamp": "2026-11-30T10:00:00Z"},
            {"message_id": f"{conv_id}-a1", "role": "assistant", "content": "Hey there!", "timestamp": "2026-11-30T10:01:00Z"},
        ],
    }


def test_training_md_incremental_backup_and_scrubbing(tmp_path: Path) -> None:
    root = tmp_path / "LISA-TRAINING"
    paths = ensure_training_workspace(root)
    assert paths["training_md"].is_file()
    assert paths["training_jsonl"].is_file()

    rec = _sample_record("conv-alpha", user_txt="My leaked token is sk-proj_1234567890abcdef")
    assert append_or_update_training_files(root, rec) is True
    # Duplicate update with identical content is skipped safely (returns False)
    assert append_or_update_training_files(root, rec) is False

    md_text = paths["training_md"].read_text(encoding="utf-8")
    assert "Conversation ID: conv-alpha" in md_text
    assert "sk-proj_1234567890abcdef" not in md_text
    assert "[REDACTED_SENSITIVE_MATERIAL]" in md_text

    # Second update triggers .bak safety backup
    rec2 = _sample_record("conv-beta", user_txt="How is the weather?")
    assert append_or_update_training_files(root, rec2) is True
    assert paths["training_md"].with_suffix(".md.bak").is_file()
    jsonl_lines = paths["training_jsonl"].read_text(encoding="utf-8").strip().splitlines()
    assert len(jsonl_lines) == 2

    # Save raw files and verify full atomic rebuild
    (paths["raw_conversations"] / "conv-beta.json").write_text(json.dumps(rec2), encoding="utf-8")
    rebuilt = rebuild_from_raw_directory(root)
    assert rebuilt["rebuilt_conversations"] == 1
    assert "conv-alpha" not in paths["training_md"].read_text(encoding="utf-8")
    assert "conv-beta" in paths["training_md"].read_text(encoding="utf-8")


def test_six_stage_pipeline_and_controlled_approval(tmp_path: Path) -> None:
    root = tmp_path / "LISA-TRAINING"
    paths = ensure_training_workspace(root)

    # Write 4 consented records + 1 unconsented + 1 incomplete + PII
    recs = [
        _sample_record("c1", user_txt="Reach me at test@example.com or 555-123-4567"),
        _sample_record("c2", user_txt="Explain desktop architecture"),
        _sample_record("c3", user_txt="Teach me Hinglish greetings"),
        _sample_record("c4", user_txt="What voice engine does LISA use?"),
        {
            **_sample_record("c5_unanswered"),
            "messages": [{"message_id": "m1", "role": "user", "content": "Unanswered?", "timestamp": "2026-11-30T10:00:00Z"}],
        },
        _sample_record("c6_unconsented", consented=False),
    ]
    for r in recs:
        (paths["raw_conversations"] / f"{r['conversation_id']}.json").write_text(json.dumps(r), encoding="utf-8")

    result = run_six_stage_pipeline(root, dataset_version="v-test-001")
    assert result["dataset_version"] == "v-test-001"
    assert result["analytics"]["total_collected"] == 5  # excluded unconsented c6
    assert result["analytics"]["incomplete_conversations"] == 1
    assert result["analytics"]["redaction_events"] >= 1
    assert result["eval_report"]["ready_for_admin_approval"] is True

    train_file = paths["datasets"] / "v-test-001.jsonl"
    assert train_file.is_file()
    train_text = train_file.read_text(encoding="utf-8")
    assert "test@example.com" not in train_text
    assert "[REDACTED_EMAIL]" in train_text

    # Stage 6 approval gate & rollback
    reg = TrainingJobRegistry(root)
    job = reg.create_controlled_job(dataset_version="v-test-001", target_model="llama-3.3-70b-versatile")
    assert job["status"] == "awaiting_approval"
    approved = reg.approve_job(job["job_id"], "virat")
    assert approved["status"] == "approved"
    rolled = reg.rollback_job(job["job_id"], "virat")
    assert rolled["status"] == "rolled_back"


def test_pc_sync_agent_and_tunnel_webhook_auth(tmp_path: Path) -> None:
    root = tmp_path / "LISA-TRAINING"
    rec = _sample_record("sync-conv-1", user_id="user-99")
    raw_good = json.dumps(rec, indent=2)
    sha_good = hashlib.sha256(raw_good.encode("utf-8")).hexdigest()
    acked: list[dict] = []
    heartbeats: list[dict] = []
    phase = {"step": 1}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("X-PC-Sync-Secret") == "pc-secret-abc"
        if request.url.path == "/api/v1/sync/pending":
            if phase["step"] == 1:
                return httpx.Response(
                    200,
                    json={
                        "jobs": [
                            {
                                "id": "j1",
                                "job_type": "ingest_sync",
                                "content_sha256": sha_good,
                                "raw_json": raw_good,
                                "integrity_ok": True,
                                "record": rec,
                            }
                        ]
                    },
                )
            if phase["step"] == 2:
                return httpx.Response(
                    200,
                    json={"jobs": [{"id": "j2", "job_type": "delete_propagate", "user_id": "user-99", "conversation_id": "*"}]},
                )
            if phase["step"] == 3:
                return httpx.Response(
                    200,
                    json={
                        "jobs": [
                            {
                                "id": "j3-corrupt",
                                "job_type": "ingest_sync",
                                "content_sha256": "0" * 64,
                                "raw_json": raw_good,
                                "integrity_ok": True,
                                "record": _sample_record("tampered-conv", user_id="user-99"),
                            }
                        ]
                    },
                )
            return httpx.Response(200, json={"jobs": []})
        if request.url.path == "/api/v1/sync/ack":
            acked.append(json.loads(request.content))
            return httpx.Response(200, json={"ok": True})
        if request.url.path == "/api/v1/sync/heartbeat":
            heartbeats.append(json.loads(request.content))
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404)

    agent = PcSyncAgent(
        backend_url="https://beta.lisa.local",
        sync_secret="pc-secret-abc",
        training_root=root,
        transport=httpx.MockTransport(handler),
    )
    try:
        res1 = agent.sync_once()
        assert res1 == {"synced": 1, "deleted": 0, "errors": 0}
        assert acked[0]["job_id"] == "j1"
        assert (root / "raw_conversations" / "sync-conv-1.json").is_file()

        # Verify deletion propagation deletes local copy and removes from training.md
        phase["step"] = 2
        res2 = agent.sync_once()
        assert res2 == {"synced": 0, "deleted": 1, "errors": 0}
        assert not (root / "raw_conversations" / "sync-conv-1.json").is_file()
        assert "sync-conv-1" not in (root / "training.md").read_text(encoding="utf-8")

        # Verify corrupt / SHA-mismatched archive is rejected and acked as failed
        phase["step"] = 3
        res3 = agent.sync_once()
        assert res3 == {"synced": 0, "deleted": 0, "errors": 1}
        assert acked[-1]["status"] == "failed"
        assert not (root / "raw_conversations" / "tampered-conv.json").is_file()

        # Verify Cloudflare Tunnel local listener rejects unauthenticated wakeups & accepts authorized /wake
        phase["step"] = 4
        srv = start_tunnel_webhook_server(agent, host="127.0.0.1", port=0)
        port = srv.server_address[1]
        try:
            with urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as r:
                assert r.status == 200
            with pytest.raises(Exception):
                urlopen(Request(f"http://127.0.0.1:{port}/wake", method="POST", data=b"{}"), timeout=3)
            with urlopen(
                Request(f"http://127.0.0.1:{port}/wake", method="POST", data=b"{}", headers={"X-PC-Sync-Secret": "pc-secret-abc"}),
                timeout=3,
            ) as r_ok:
                assert r_ok.status == 200
        finally:
            srv.shutdown()
            srv.server_close()
    finally:
        agent.close()


def test_beta_client_consent_offline_queue_and_version_gate(tmp_path: Path) -> None:
    online = {"up": True}
    consented_state = {"agreed": False}
    min_ver = {"v": "1.0.0"}

    def handler(request: httpx.Request) -> httpx.Response:
        ver = request.headers.get("X-LISA-App-Version", "1.0.1")
        if ver < min_ver["v"]:
            return httpx.Response(426, json={"error": "Update required", "code": "UPDATE_REQUIRED"})
        if not online["up"]:
            raise httpx.ConnectError("Offline", request=request)
        if request.url.path == "/api/v1/auth/session":
            return httpx.Response(200, json={"token": "tok-123", "consented": consented_state["agreed"], "policy_version": "2026-11-beta-v1"})
        if request.url.path == "/api/v1/beta/consent":
            body = json.loads(request.content)
            consented_state["agreed"] = body["action"] == "agree"
            return httpx.Response(200, json={"ok": True, "consented": consented_state["agreed"]})
        if request.url.path == "/api/v1/conversations":
            if not consented_state["agreed"]:
                return httpx.Response(403, json={"code": "CONSENT_REQUIRED"})
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404)

    client = BetaSyncClient(
        beta_url="https://beta.lisa.local",
        data_dir=tmp_path / "client",
        app_version="1.0.1",
        transport=httpx.MockTransport(handler),
    )
    try:
        # Must NOT queue before explicit consent
        assert client.queue_conversation_turn(conversation_id="c1", user_text="hi", assistant_text="hey") is False

        client.submit_consent("agree")
        online["up"] = False
        assert client.queue_conversation_turn(conversation_id="c1", user_text="hi", assistant_text="hey") is True

        # Offline flush retains item safely in queue
        res_off = client.flush_queue()
        assert res_off == {"uploaded": 0, "remaining": 1}

        # Comes back online -> flushes cleanly
        online["up"] = True
        res_on = client.flush_queue()
        assert res_on == {"uploaded": 1, "remaining": 0}

        # Version enforcement raises runtime update warning on 426
        min_ver["v"] = "2.0.0"
        with pytest.raises(RuntimeError, match="Update required"):
            client.ensure_session()
    finally:
        client.close()


def test_client_config_allows_clean_beta_url_and_blocks_embedded_creds() -> None:
    cfg = ClientConfig(beta_api_url="https://lisa-beta.example.workers.dev/")
    assert cfg.beta_api_url == "https://lisa-beta.example.workers.dev"

    with pytest.raises(ValueError, match="embedded user:pass"):
        ClientConfig(beta_api_url="https://admin:secret@lisa-beta.example.workers.dev")
