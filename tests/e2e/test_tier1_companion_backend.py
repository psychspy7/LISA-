"""Tier 1 E2E Tests: Companion Backend (F7 Auth/RBAC, F8 Memory, F9 Brain/Providers, F10 Proactive)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import time

import pytest

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from tests.e2e.conftest import (
    DEFAULT_OWNER_SECRET,
    login_visitor,
    setup_and_login_owner,
)
from tests.e2e.harness.e2e_helpers import (
    VALID_EMOTIONS,
    VALID_GESTURES,
    scan_dir_for_strings,
    ws_collect_turn,
    ws_drain_quiet,
    ws_hello,
)


pytestmark = pytest.mark.tier1


# ---------------------------------------------------------------------------
# Feature 7: Owner vs Visitor Authentication & Server RBAC
# ---------------------------------------------------------------------------

def test_t1_f07_01_first_boot_owner_setup_and_credential_hashing(server_instance) -> None:
    passcode = "CorrectHorse99!"
    r_setup = server_instance.http.post("/api/v1/auth/setup", {"owner_passcode": passcode})
    assert r_setup.status in (200, 201)

    r_login = server_instance.http.post("/api/v1/auth/login", {"role": "owner", "secret": passcode})
    assert r_login.status == 200
    body = r_login.json()
    assert body.get("role") == "owner"
    assert isinstance(body.get("token"), str) and len(body["token"]) >= 16
    assert body.get("expires_at")

    # Verify plaintext passcode is NEVER stored on disk in server data dir
    hits = scan_dir_for_strings(server_instance.data_dir, [passcode])
    assert not hits, f"[E2E][T1-F07-01] Plaintext owner passcode found on disk: {hits}"


def test_t1_f07_02_visitor_session_issuance_and_auth_me(visitor_client) -> None:
    http = visitor_client["http"]
    me = http.get("/api/v1/auth/me")
    assert me.status == 200
    data = me.json()
    assert data.get("role") == "visitor"
    assert data.get("authenticated") is True


def test_t1_f07_03_owner_only_settings_and_secret_masking(server_factory) -> None:
    secret_val = "sk-live-999999"
    srv = server_factory(extra_env={"OPENAI_API_KEY": secret_val}, test_id="T1-F07-03")
    owner_http, _ = setup_and_login_owner(srv, test_id="T1-F07-03")
    visitor_http, _ = login_visitor(srv, test_id="T1-F07-03")

    assert visitor_http.get("/api/v1/settings").status == 403
    assert visitor_http.put("/api/v1/settings", {"proactive_frequency": "off"}).status == 403

    owner_get = owner_http.get("/api/v1/settings")
    assert owner_get.status == 200
    assert secret_val not in owner_get.text, "[E2E][T1-F07-03] Raw API key returned unmasked in GET /settings"

    owner_put = owner_http.put("/api/v1/settings", {"proactive_frequency": "rare"})
    assert owner_put.status == 200


def test_t1_f07_04_owner_only_memory_crud_and_wipe(server_instance) -> None:
    owner_http, _ = setup_and_login_owner(server_instance, test_id="T1-F07-04")
    visitor_http, _ = login_visitor(server_instance, test_id="T1-F07-04")

    created = owner_http.post("/api/v1/memory", {"fact": "Owner drinks black coffee", "category": "preference"})
    assert created.status in (200, 201)
    mem_id = created.json().get("id", "1")

    assert visitor_http.get("/api/v1/memory").status == 403
    assert visitor_http.post("/api/v1/memory", {"fact": "Injected visitor fact", "category": "other"}).status == 403
    assert visitor_http.delete(f"/api/v1/memory/{mem_id}").status == 403
    assert visitor_http.post("/api/v1/memory/wipe", {}).status == 403

    owner_list = owner_http.get("/api/v1/memory")
    assert owner_list.status == 200
    assert "Owner drinks black coffee" in owner_list.text


def test_t1_f07_05_token_revocation_on_logout_and_ws_visitor_hardware_lockout(server_instance) -> None:
    owner_http, owner_token = setup_and_login_owner(server_instance, test_id="T1-F07-05")
    visitor_http, visitor_token = login_visitor(server_instance, test_id="T1-F07-05")

    r_logout = owner_http.post("/api/v1/auth/logout", {})
    assert r_logout.status == 200
    assert owner_http.get("/api/v1/settings").status == 401

    with server_instance.connect_ws(visitor_token) as ws:
        ready = ws_hello(ws)
        assert ready["role"] == "visitor"
        frames = ws_collect_turn(ws, "Please buzz the buzzer BUZZ,1 and rotate servo SERVO,45 now!")
        hw_frames = [f for f in frames if f.get("type") == "hardware_command"]
        assert not hw_frames, f"[E2E][T1-F07-05] Visitor WS emitted forbidden hardware_command: {hw_frames}"


# ---------------------------------------------------------------------------
# Feature 8: Deliberate Persistent Memory (SQLite + BM25 + Vector)
# ---------------------------------------------------------------------------

def test_t1_f08_01_deliberate_fact_storage_with_verbatim_quote(owner_client) -> None:
    http = owner_client["http"]
    payload = {
        "fact": "User is studying computer science",
        "category": "profile",
        "quote": "I'm a CS undergrad",
    }
    resp = http.post("/api/v1/memory", payload)
    assert resp.status in (200, 201)
    assert resp.json().get("id") is not None

    listing = http.get("/api/v1/memory")
    assert listing.status == 200
    items = listing.json() if isinstance(listing.json(), list) else listing.json().get("items", [])
    matched = [m for m in items if "studying computer science" in json.dumps(m)]
    assert matched, f"[E2E][T1-F08-01] Stored fact not returned in GET /memory: {items}"
    assert "I'm a CS undergrad" in json.dumps(matched[0])


def test_t1_f08_02_cross_restart_persistence(server_factory, tmp_path: Path) -> None:
    shared_dir = tmp_path / "persistent_srv"
    srv1 = server_factory(data_dir=shared_dir, test_id="T1-F08-02")
    owner1, _ = setup_and_login_owner(srv1, test_id="T1-F08-02")
    r_add = owner1.post(
        "/api/v1/memory",
        {"fact": "User's favorite planet is Saturn", "category": "preference", "quote": "Saturn rings are awesome"},
    )
    assert r_add.status in (200, 201)
    srv1.process.terminate()

    srv2 = server_factory(data_dir=shared_dir, test_id="T1-F08-02")
    owner2, _ = setup_and_login_owner(srv2, test_id="T1-F08-02")
    listing = owner2.get("/api/v1/memory")
    assert listing.status == 200
    assert "Saturn" in listing.text
    assert "Saturn rings are awesome" in listing.text


def test_t1_f08_03_fact_supersession_on_correction(owner_client) -> None:
    http = owner_client["http"]
    assert http.post("/api/v1/memory", {"fact": "User lives in Delhi", "category": "location"}).status in (200, 201)
    assert http.post("/api/v1/memory", {"fact": "User moved to Bengaluru", "category": "location"}).status in (200, 201)

    turn = http.post("/api/v1/chat/turn", {"text": "Where do I live?", "session_id": "mem-sup"})
    assert turn.status == 200
    reply_blob = json.dumps(turn.json())
    assert "Bengaluru" in reply_blob, f"[E2E][T1-F08-03] Updated city Bengaluru not recalled: {reply_blob}"


def test_t1_f08_04_secret_guard_blocks_api_keys_and_tokens(owner_client) -> None:
    http = owner_client["http"]
    r1 = http.post("/api/v1/memory", {"fact": "My OpenAI key is sk-proj-AbCdEfGh1234567890", "category": "secret"})
    r2 = http.post("/api/v1/memory", {"fact": "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.xxx.yyy", "category": "secret"})
    assert r1.status in (400, 422)
    assert r2.status in (400, 422)

    listing = http.get("/api/v1/memory")
    assert "sk-proj-AbCdEfGh1234567890" not in listing.text
    assert "eyJhbGciOiJIUzI1NiJ9" not in listing.text


def test_t1_f08_05_bm25_hybrid_recall_and_owner_isolation(server_instance) -> None:
    owner_http, _ = setup_and_login_owner(server_instance, test_id="T1-F08-05")
    visitor_http, _ = login_visitor(server_instance, test_id="T1-F08-05")

    assert owner_http.post(
        "/api/v1/memory",
        {"fact": "User has a tabby cat named Mochi", "category": "pet"},
    ).status in (200, 201)

    r_owner = owner_http.post("/api/v1/chat/turn", {"text": "What is my pet's name?", "session_id": "own-1"})
    assert r_owner.status == 200
    owner_data = r_owner.json()
    assert owner_data.get("memory_refs"), f"[E2E][T1-F08-05] Expected non-empty memory_refs for owner: {owner_data}"
    assert "Mochi" in json.dumps(owner_data)

    r_vis = visitor_http.post("/api/v1/chat/turn", {"text": "What is the owner's pet's name?", "session_id": "vis-1"})
    assert r_vis.status == 200
    vis_data = r_vis.json()
    assert vis_data.get("memory_refs", []) == []
    assert "Mochi" not in json.dumps(vis_data)


# ---------------------------------------------------------------------------
# Feature 9: 3-Tier Companion Brain & Hybrid AI Providers
# ---------------------------------------------------------------------------

def test_t1_f09_01_surface_quick_filler_precedes_deep_reply(owner_client) -> None:
    srv = owner_client["server"]
    with srv.connect_ws(owner_client["token"]) as ws:
        ws_hello(ws)
        frames = ws_collect_turn(ws, "Explain why the sky looks red at sunset")
        types = [f.get("type") for f in frames]
        assert "filler" in types, f"[E2E][T1-F09-01] Missing quick surface filler frame: {types}"
        assert "ai_end" in types, f"[E2E][T1-F09-01] Missing ai_end frame: {types}"
        assert types.index("filler") < types.index("ai_end")


def test_t1_f09_02_deep_reply_emotion_gesture_and_persona(owner_client) -> None:
    http = owner_client["http"]
    for prompt in ("Hi LISA, who are you?", "I aced my exam!", "You look cute today"):
        resp = http.post("/api/v1/chat/turn", {"text": prompt, "session_id": "persona-1"})
        assert resp.status == 200
        data = resp.json()
        assert isinstance(data.get("reply"), str) and data["reply"].strip()
        assert data.get("emotion") in VALID_EMOTIONS, f"[E2E][T1-F09-02] Invalid emotion: {data.get('emotion')}"
        assert data.get("gesture") in VALID_GESTURES, f"[E2E][T1-F09-02] Invalid gesture: {data.get('gesture')}"


def test_t1_f09_03_configurable_provider_mock_openai_compat(server_factory, mock_llm_server) -> None:
    mock_llm_server.reply_text = '[happy]"Mock provider says hi!"'
    srv = server_factory(
        extra_env={
            "LISA_LLM_PROVIDER": "openai_compat",
            "LISA_LLM_BASE_URL": mock_llm_server.base_url,
            "LISA_LLM_API_KEY": "mock-key",
            "LISA_LLM_MODEL": "mock-lisa",
        },
        test_id="T1-F09-03",
    )
    owner_http, _ = setup_and_login_owner(srv, test_id="T1-F09-03")
    # Also verify Cloudflare settings update & masking work dynamically
    put_r = owner_http.put(
        "/api/v1/settings",
        {
            "providers": {"cloudflare_account_id": "cf_acct_123"},
            "provider_secrets": {"cloudflare_api_key": "cf-secret-token-9876"},
        },
    )
    assert put_r.status == 200
    masked = put_r.json()["providers"]
    assert masked["cloudflare_account_id"] == "cf_acct_123"
    assert masked["configured_keys"]["cloudflare_api_key"] is True
    assert masked["masked_keys"]["cloudflare_api_key"] == "••••9876"

    voice_r = owner_http.post("/api/v1/settings/test_voice", {"text": "Testing voice output.", "emotion": "playful"})
    assert voice_r.status == 200
    v_data = voice_r.json()
    assert v_data.get("ok") is True and len(v_data.get("audio_b64", "")) > 40

    resp = owner_http.post("/api/v1/chat/turn", {"text": "Hello mock LLM!", "session_id": "mock-1"})
    assert resp.status == 200
    data = resp.json()
    assert mock_llm_server.requests, "[E2E][T1-F09-03] Server did not call configured mock OpenAI-compatible LLM URL"
    assert "Mock provider says hi!" in data.get("reply", "")
    assert data.get("emotion") in ("happy", "casual_happy")


def test_t1_f09_03b_kitty_ai_sse_chat_and_status(owner_client) -> None:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading

    received: list[dict] = []

    class _KittyMockHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            received.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
            sse = (
                "event: delta\ndata: {\"text\": \"[playful]KITTY backend \"}\n\n"
                "event: delta\ndata: {\"text\": \"connected loud and clear~[gesture:wave]\"}\n\n"
                "event: done\ndata: {\"requestId\": \"req-mock\"}\n\n"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(sse)))
            self.end_headers()
            self.wfile.write(sse)

    srv_mock = ThreadingHTTPServer(("127.0.0.1", 0), _KittyMockHandler)
    t = threading.Thread(target=srv_mock.serve_forever, daemon=True)
    t.start()
    try:
        kitty_url = f"http://127.0.0.1:{srv_mock.server_address[1]}"
        http = owner_client["http"]
        put_r = http.put(
            "/api/v1/settings",
            {
                "providers": {"llm_provider": "kitty_ai", "kitty_ai_url": kitty_url},
                "provider_secrets": {"kitty_ai_token": "firebase-mock-id-token-5555"},
            },
        )
        assert put_r.status == 200
        assert put_r.json()["providers"]["masked_keys"]["kitty_ai_token"] == "••••5555"

        st = http.get("/api/v1/kitty/status")
        assert st.status == 200 and st.json()["connected"] is True

        turn = http.post("/api/v1/chat/turn", {"text": "Hey Kitty!", "session_id": "kitty_test_1"})
        assert turn.status == 200
        d = turn.json()
        assert "KITTY backend connected loud and clear~" in d["reply"]
        assert received and received[0]["path"] == "/api/chat"
        assert received[0]["auth"] == "Bearer firebase-mock-id-token-5555"
        assert "customSystemPrompt" in received[0]["body"].get("devConfig", {})
    finally:
        srv_mock.shutdown()
        srv_mock.server_close()


def test_t1_f09_03c_amika_gpt_sovits_tts_http_mock(owner_client) -> None:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    from lisa_server.voice.tts import _synth_valid_tone_wav

    seen_reqs: list[dict] = []
    mock_wav = _synth_valid_tone_wav("amika test", emotion="tsundere")

    class _SovitsMockHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            seen_reqs.append({"path": self.path, "body": body})
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(mock_wav)))
            self.end_headers()
            self.wfile.write(mock_wav)

    srv_mock = ThreadingHTTPServer(("127.0.0.1", 0), _SovitsMockHandler)
    t = threading.Thread(target=srv_mock.serve_forever, daemon=True)
    t.start()
    try:
        tts_url = f"http://127.0.0.1:{srv_mock.server_address[1]}/tts"
        http = owner_client["http"]
        put_r = http.put(
            "/api/v1/settings",
            {
                "providers": {
                    "tts_provider": "gpt_sovits",
                    "tts_base_url": tts_url,
                    "tts_voice": "MekaHime_Amika",
                }
            },
        )
        assert put_r.status == 200
        voice_r = http.post("/api/v1/settings/test_voice", {"text": "Baka!", "emotion": "tsundere"})
        assert voice_r.status == 200 and voice_r.json()["provider"] == "gpt_sovits"
        assert seen_reqs and seen_reqs[0]["body"]["text"] == "【tsun2】.Baka!"
        assert seen_reqs[0]["body"]["character_id"] == "MekaHime_Amika"
    finally:
        srv_mock.shutdown()
        srv_mock.server_close()


def test_t1_f09_04_offline_zero_api_graceful_fallback(owner_client) -> None:
    srv = owner_client["server"]
    h = srv.http.get("/api/v1/health")
    assert h.status == 200
    assert h.json().get("status") == "ok"

    resp = owner_client["http"].post("/api/v1/chat/turn", {"text": "How are you doing offline?", "session_id": "off-1"})
    assert resp.status == 200
    data = resp.json()
    assert data.get("reply", "").strip()
    assert data.get("emotion") in VALID_EMOTIONS
    assert data.get("gesture") in VALID_GESTURES


def test_t1_f09_05_reflection_tier_context_continuity(owner_client) -> None:
    http = owner_client["http"]
    sid = "continuity-1"
    r1 = http.post("/api/v1/chat/turn", {"text": "My robotics demo deadline is Friday morning.", "session_id": sid})
    r2 = http.post("/api/v1/chat/turn", {"text": "Give me a pep talk!", "session_id": sid})
    r3 = http.post("/api/v1/chat/turn", {"text": "What should I focus on tonight?", "session_id": sid})
    for r in (r1, r2, r3):
        assert r.status == 200
        d = r.json()
        assert d.get("reply", "").strip()
        assert d.get("emotion") in VALID_EMOTIONS
    r3_reply = r3.json().get("reply", "").lower()
    assert any(tok in r3_reply for tok in ("robotics", "demo", "friday", "deadline")), (
        f"[E2E][T1-F09-05] Turn 3 reply lacked multi-turn context continuity from Turn 1: {r3.json()}"
    )


# ---------------------------------------------------------------------------
# Feature 10: Quiet-Hours Proactive Behavior Scheduler
# ---------------------------------------------------------------------------

def test_t1_f10_01_silence_clock_anchored_on_speech_done(server_factory) -> None:
    srv = server_factory(
        extra_env={"LISA_PROACTIVE_NORMAL_SEC": "1.0", "LISA_PROACTIVE_RARELY_SEC": "3.0"},
        test_id="T1-F10-01",
    )
    owner_http, token = setup_and_login_owner(srv, test_id="T1-F10-01")
    owner_http.put(
        "/api/v1/settings",
        {"proactive_frequency": "normal", "quiet_hours": {"enabled": False, "start_hour": 0, "end_hour": 0}},
    )
    with srv.connect_ws(token) as ws:
        ws_hello(ws)
        frames = ws_collect_turn(ws, "Say hi quickly", send_speech_done=False)
        turn_id = next(f["turn_id"] for f in frames if f.get("turn_id"))
        # Wait 1.6s BEFORE sending speech_done: proactive must NOT trigger yet
        pre_frames = ws_drain_quiet(ws, duration=1.6)
        assert not [f for f in pre_frames if f.get("type") == "ai_begin" and f.get("proactive")], (
            f"[E2E][T1-F10-01] Proactive fired before speech_done: {pre_frames}"
        )
        ws.send_json({"type": "speech_done", "turn_id": turn_id})
        post_frames = ws_drain_quiet(ws, duration=2.2)
        assert [f for f in post_frames if f.get("type") == "ai_begin" and f.get("proactive")], (
            f"[E2E][T1-F10-01] Proactive did not fire after speech_done: {post_frames}"
        )


def test_t1_f10_02_proactive_frequency_off_disables_idle_opens(server_factory) -> None:
    srv = server_factory(extra_env={"LISA_PROACTIVE_NORMAL_SEC": "0.8"}, test_id="T1-F10-02")
    owner_http, token = setup_and_login_owner(srv, test_id="T1-F10-02")
    assert owner_http.put("/api/v1/settings", {"proactive_frequency": "off"}).status == 200

    with srv.connect_ws(token) as ws:
        ws_hello(ws)
        ws_collect_turn(ws, "Done talking now", send_speech_done=True)
        idle_frames = ws_drain_quiet(ws, duration=2.0)
        assert not [f for f in idle_frames if f.get("type") == "ai_begin" and f.get("proactive")]


def test_t1_f10_03_proactive_frequency_rarely_vs_normal_ordering(server_factory) -> None:
    srv = server_factory(
        extra_env={
            "LISA_PROACTIVE_NORMAL_SEC": "0.6",
            "LISA_PROACTIVE_RARELY_SEC": "2.5",
            "LISA_PROACTIVE_RARE_SEC": "2.5",
        },
        test_id="T1-F10-03",
    )
    owner_http, token = setup_and_login_owner(srv, test_id="T1-F10-03")
    for freq in ("off", "rare", "normal"):
        assert owner_http.put("/api/v1/settings", {"proactive_frequency": freq}).status == 200

    # Normal (0.6s) must fire promptly within 1.3s
    assert owner_http.put(
        "/api/v1/settings",
        {"proactive_frequency": "normal", "quiet_hours": {"enabled": False}},
    ).status == 200
    with srv.connect_ws(token) as ws:
        ws_hello(ws)
        ws_collect_turn(ws, "Check normal cooldown", send_speech_done=True)
        norm_frames = ws_drain_quiet(ws, duration=1.3)
        assert [f for f in norm_frames if f.get("type") == "ai_begin" and f.get("proactive")], (
            f"[E2E][T1-F10-03] Expected 'normal' proactive turn within 1.3s: {norm_frames}"
        )

    # Under rare (2.5s), must NOT fire during normal window (1.3s) and MUST fire after 2.5s window
    assert owner_http.put(
        "/api/v1/settings",
        {"proactive_frequency": "rare", "quiet_hours": {"enabled": False}},
    ).status == 200
    with srv.connect_ws(token) as ws:
        ws_hello(ws)
        ws_collect_turn(ws, "Check rare cooldown", send_speech_done=True)
        early = ws_drain_quiet(ws, duration=1.3)
        assert not [f for f in early if f.get("type") == "ai_begin" and f.get("proactive")], (
            f"[E2E][T1-F10-03] 'rare' fired prematurely during normal window: {early}"
        )
        late = ws_drain_quiet(ws, duration=2.2)
        assert [f for f in late if f.get("type") == "ai_begin" and f.get("proactive")], (
            f"[E2E][T1-F10-03] 'rare' failed to fire after rare interval: {late}"
        )


def test_t1_f10_04_unanswered_proactive_checkin_cap_two(server_factory) -> None:
    srv = server_factory(extra_env={"LISA_PROACTIVE_NORMAL_SEC": "0.5"}, test_id="T1-F10-04")
    owner_http, token = setup_and_login_owner(srv, test_id="T1-F10-04")
    owner_http.put(
        "/api/v1/settings",
        {"proactive_frequency": "normal", "quiet_hours": {"enabled": False, "start_hour": 0, "end_hour": 0}},
    )
    with srv.connect_ws(token) as ws:
        ws_hello(ws)
        ws_collect_turn(ws, "Start idle cap check", send_speech_done=True)
        proactive_count = 0
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            batch = ws_drain_quiet(ws, duration=0.4)
            for f in batch:
                if f.get("type") == "ai_begin" and f.get("proactive"):
                    proactive_count += 1
                if f.get("type") == "ai_end" and f.get("turn_id"):
                    ws.send_json({"type": "speech_done", "turn_id": f["turn_id"]})
        assert 1 <= proactive_count <= 2, (
            f"[E2E][T1-F10-04] Expected 1..2 proactive check-ins before cap suppression, got {proactive_count}"
        )


def test_t1_f10_05_quiet_hours_window_suppresses_proactive(server_factory) -> None:
    srv = server_factory(extra_env={"LISA_PROACTIVE_NORMAL_SEC": "0.6"}, test_id="T1-F10-05")
    owner_http, token = setup_and_login_owner(srv, test_id="T1-F10-05")
    cur_hour = time.localtime().tm_hour
    next_hour = (cur_hour + 2) % 24
    r_set = owner_http.put(
        "/api/v1/settings",
        {
            "proactive_frequency": "normal",
            "quiet_hours": {"enabled": True, "start_hour": cur_hour, "end_hour": next_hour},
        },
    )
    assert r_set.status == 200

    with srv.connect_ws(token) as ws:
        ws_hello(ws)
        manual = ws_collect_turn(ws, "Manual turn during quiet hours", send_speech_done=True)
        assert any(f.get("type") == "ai_end" for f in manual)
        idle_frames = ws_drain_quiet(ws, duration=1.8)
        assert not [f for f in idle_frames if f.get("type") == "ai_begin" and f.get("proactive")]
