"""Unit & integration tests for LISA V1.0.1 unified KITTY AI backend, registry, icons, and PDF."""
from __future__ import annotations

import json
from pathlib import Path
import struct

from fastapi.testclient import TestClient

from lisa_server.brain.kitty_corp import CORP_FACTS, corp_prompt, is_corp_question
from lisa_server.brain.registry import get_model_catalog
from lisa_server.main import create_app

ROOT = Path(__file__).resolve().parents[2]


def test_model_registry_and_custom_models(tmp_path: Path) -> None:
    base = get_model_catalog(tmp_path)
    assert any(m["provider"] == "kitty_ai" for m in base["llm"])
    assert any(m["provider"] == "cloudflare" for m in base["llm"])
    assert any(m["id"] == "amika_v1" for m in base["tts"])
    assert any(m["provider"] == "groq" for m in base["stt"])

    (tmp_path / "custom_models.json").write_text(
        json.dumps([{"id": "custom/v2-brain", "provider": "openrouter", "kind": "llm", "label": "V2 Brain"}]),
        encoding="utf-8",
    )
    extended = get_model_catalog(tmp_path)
    assert any(m["id"] == "custom/v2-brain" for m in extended["llm"])


def test_kitty_corp_context_helper() -> None:
    assert is_corp_question("Tell me about KITTY AI and LISA")
    assert not is_corp_question("What is 2 + 2?")
    prompt = corp_prompt()
    assert "kittycorp.vercel.app" in prompt
    assert CORP_FACTS["noticeRef"] == "KC-NOT-2026-003"
    assert CORP_FACTS["supportEmail"] == "support@thekittycorp.com"
    assert any(l["name"] == "Virat Anand" for l in CORP_FACTS["leadership"])
    assert any(l["name"] == "Aman" for l in CORP_FACTS["leadership"])


def test_unified_server_routes_and_kitty_sse(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("LISA_PROACTIVE_NORMAL_SEC", "0.2")
    app = create_app(data_dir=tmp_path)
    with TestClient(app) as client:
        h = client.get("/api/health")
        assert h.status_code == 200
        assert h.json()["version"] == "1.0.2"

        h1 = client.get("/api/v1/health")
        assert h1.status_code == 200
        assert h1.json()["version"] == "1.0.2"

        models = client.get("/api/v1/models")
        assert models.status_code == 200
        assert models.json()["version"] == "1.0.2"
        assert len(models.json()["llm"]) >= 8

        corp = client.get("/api/v1/corp")
        assert corp.status_code == 200
        assert corp.json()["company"].startswith("KITTY CORP")

        sse = client.post("/api/chat", json={"message": "Hey LISA tell me about KITTY CORP"})
        assert sse.status_code == 200
        assert "text/event-stream" in sse.headers.get("content-type", "")
        assert '"type": "token"' in sse.text
        assert '"type": "done"' in sse.text

        # Verify proactive loop emits full ai_begin + tts_audio + ai_end without error
        tok = client.post("/api/v1/auth/login", json={"role": "visitor"}).json()["token"]
        with client.websocket_connect(f"/ws/v1/dialog?token={tok}") as ws:
            ws.send_json({"type": "hello", "client_version": "1.0.2", "capabilities": {}})
            assert ws.receive_json()["type"] == "ready"
            ws.send_json({"type": "speech_done", "turn_id": "seed"})
            pro_types: list[str] = []
            for _ in range(6):
                msg = ws.receive_json()
                pro_types.append(msg["type"])
                if msg["type"] == "ai_end":
                    break
            assert "ai_begin" in pro_types
            assert "tts_audio" in pro_types
            assert "ai_end" in pro_types


def test_flagship_v1_icons_pdf_and_worker_assets() -> None:
    assert (ROOT / "assets" / "icon" / "lisa-v1-master.png").is_file()
    assert (ROOT / "lisa_client" / "ui" / "assets" / "lisa.ico").is_file()
    assert (ROOT / "lisa_client" / "web" / "assets" / "kitty-corp-intro.mp4").stat().st_size > 100_000
    assert (ROOT / "lisa_client" / "web" / "assets" / "lisa-icon-256.png").is_file()

    icns = ROOT / "assets" / "icon" / "lisa.icns"
    assert icns.is_file()
    raw_icns = icns.read_bytes()
    assert raw_icns[:4] == b"icns"
    assert struct.unpack(">I", raw_icns[4:8])[0] == len(raw_icns)

    pdf = ROOT / "docs" / "LISA-V1.0-Architecture.pdf"
    assert pdf.is_file()
    assert pdf.read_bytes()[:4] == b"%PDF"

    assert (ROOT / "deploy" / "cloudflare_worker" / "worker.js").is_file()
    assert (ROOT / "deploy" / "cloudflare_worker" / "wrangler.toml").is_file()
    assert (ROOT / "packaging" / "macos" / "Info.plist").is_file()


def test_no_cost_ai_catalog_endpoint_and_think_strip(tmp_path: Path, monkeypatch) -> None:
    from unittest.mock import AsyncMock, MagicMock, patch
    import asyncio
    from lisa_server.brain.providers import _strip_reasoning_tags, call_llm_provider

    assert _strip_reasoning_tags("<think>internal plan</think>\nHey cutie~") == "Hey cutie~"
    assert (ROOT / "no-cost-ai" / "README.md").is_file()

    app = create_app(data_dir=tmp_path)
    with TestClient(app) as client:
        resp = client.get("/api/v1/free-ai")
        assert resp.status_code == 200
        data = resp.json()
        assert data["license"] == "MIT"
        assert data["total_indexed"] >= 20
        assert any(p["provider"] == "pollinations" and p["requires_key"] is False for p in data["presets"])
        assert all(s["url"].startswith(("https://", "http://")) for s in data["services"])

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = {
        "choices": [{"message": {"content": "<think>plan</think>Hi darling~"}}]
    }
    fake_resp.raise_for_status = MagicMock()
    fake_client = MagicMock()
    fake_client.post = AsyncMock(return_value=fake_resp)

    with patch("lisa_server.brain.providers.get_http_client", return_value=fake_client):
        out = asyncio.run(
            call_llm_provider(
                provider="pollinations",
                model="openai-fast",
                messages=[{"role": "user", "content": "hi"}],
                api_key="",
            )
        )
    assert out == "Hi darling~"
    assert "text.pollinations.ai" in fake_client.post.call_args.args[0]
