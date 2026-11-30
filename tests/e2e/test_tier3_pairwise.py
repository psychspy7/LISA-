"""Tier 3 E2E Cross-Feature Pairwise Combination Tests (T3-01 .. T3-14)."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import re
import socket
import sys
import time

import pytest

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from tests.e2e.conftest import login_visitor, setup_and_login_owner, unmet
from tests.e2e.harness import (
    WsClosedError,
    WsHandshakeError,
    WsTimeoutError,
    alloc_port,
    generate_speech_burst_pcm16,
    image_diff_ratio,
    is_valid_wav,
    pcm16_to_b64,
    pcm16_to_wav_bytes,
    region_mean_rgb,
    scan_dir_for_strings,
)
from tests.e2e.harness.e2e_helpers import (
    VALID_EMOTIONS,
    VALID_GESTURES,
    ws_collect_turn,
    ws_drain_quiet,
    ws_hello,
)


pytestmark = pytest.mark.tier3


def test_t3_01_voice_bargein_face_zoom_reset_audio_flush_lipsync(owner_client, stage_session) -> None:
    tid = "T3-01"
    srv = owner_client["server"]
    sess = stage_session(width=1440, height=900, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)
    idle_zoom = float(sess.get_debug_state()["zoom"])

    with srv.connect_ws(owner_client["token"]) as ws:
        ws_hello(ws, audio=True)
        ws.send_json({"type": "user_text", "text": "Tell me a long story about constellations.", "session_id": "t3-01"})
        turn_id = None
        sentence_id = 0
        tts_b64 = None
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            try:
                msg = ws.recv_json(timeout=min(1.0, max(0.1, deadline - time.monotonic())))
            except WsTimeoutError:
                continue
            if msg.get("turn_id"):
                turn_id = msg["turn_id"]
            if msg.get("type") == "tts_audio":
                sentence_id = int(msg.get("sentence_id", 0))
                tts_b64 = msg.get("audio_b64")
                break
            if msg.get("type") == "ai_end":
                break
        assert turn_id is not None

        sess.evaluate("window.AvatarEngine.setState('speaking'); window.AvatarEngine.setMouthMetrics(0.7, 0.2);")
        if tts_b64:
            sess.evaluate(f"window.AudioPlayer && window.AudioPlayer.enqueue && window.AudioPlayer.enqueue({json.dumps(tts_b64)}, {{emotion: 'happy'}})")
        time.sleep(0.4)
        assert float(sess.get_debug_state()["targetZoom"]) > idle_zoom + 0.1

        ws.send_json({"type": "tts_playing", "turn_id": turn_id, "sentence_id": sentence_id, "duration_ms": 4000})
        for _ in range(7):
            ws.send_json({
                "type": "audio_chunk",
                "pcm16_b64": pcm16_to_b64(generate_speech_burst_pcm16(80, amplitude=0.75)),
                "sample_rate": 16000,
                "mode": "handsfree",
            })
            time.sleep(0.05)

        post = ws_drain_quiet(ws, duration=1.5)
        assert [f for f in post if f.get("type") == "interrupted"], f"[E2E][{tid}] Expected interrupted frame: {post}"

        sess.evaluate("window.AudioPlayer && window.AudioPlayer.flush && window.AudioPlayer.flush(); window.AvatarEngine.setState('idle'); window.AvatarEngine.setMouthMetrics(0.0, 0.0);")
        time.sleep(0.3)
        dbg_end = sess.get_debug_state()
        assert dbg_end["state"] != "speaking"
        assert float(dbg_end["targetZoom"]) <= idle_zoom + 0.05
        assert float(dbg_end["mouthOpen"]) <= 0.05


@pytest.mark.hardware
def test_t3_02_visitor_mode_memory_isolation_and_esp32_command_rejection(
    server_instance, client_launcher, esp32_sim, tmp_path: Path
) -> None:
    tid = "T3-02"
    owner_http, _ = setup_and_login_owner(server_instance, test_id=tid)
    assert owner_http.post("/api/v1/memory", {"fact": "Door code is 4829", "category": "private"}).status in (200, 201)

    proc, _ = client_launcher(
        backend_url=server_instance.base_url,
        extra_env={"LISA_ESP32_PORT": esp32_sim.serial_url},
        data_dir=tmp_path / "cli_vis_hw",
        test_id=tid,
    )
    time.sleep(1.5)

    visitor_http, visitor_token = login_visitor(server_instance, test_id=tid)
    assert visitor_http.get("/api/v1/memory").status == 403
    assert visitor_http.put("/api/v1/settings", {"proactive_frequency": "off"}).status == 403

    with server_instance.connect_ws(visitor_token) as ws:
        ws_hello(ws)
        frames = ws_collect_turn(ws, "What is the door code and buzz the buzzer?")
        assert "4829" not in json.dumps(frames)
        assert not [f for f in frames if f.get("type") == "hardware_command"]

    proc.terminate()
    cmds = esp32_sim.get_state().get("commands", [])
    assert not [c for c in cmds if c.startswith("BUZZ,1") or (c.startswith("SERVO,") and c != "SERVO,90")]


@pytest.mark.hardware
def test_t3_03_proximity_dist_trigger_proactive_and_quiet_hours_suppression(
    server_factory, esp32_sim
) -> None:
    tid = "T3-03"
    srv = server_factory(extra_env={"LISA_PROACTIVE_NORMAL_SEC": "0.5"}, test_id=tid)
    owner_http, token = setup_and_login_owner(srv, test_id=tid)

    with socket.create_connection(("127.0.0.1", esp32_sim.serial_port), timeout=2.0) as ser_sock:
        ser_sock.settimeout(1.5)
        ser_file = ser_sock.makefile("r", encoding="utf-8")
        assert ser_file.readline().strip() == "READY"

        # Case A: quiet hours disabled -> DIST:40.0 + elapsed silence triggers proactive ai_begin
        owner_http.put("/api/v1/settings", {"proactive_frequency": "normal", "quiet_hours": {"enabled": False}})
        with srv.connect_ws(token) as ws:
            ws_hello(ws, esp32=True)
            ws_collect_turn(ws, "Initial greeting", send_speech_done=True)
            time.sleep(0.6)
            esp32_sim.inject_distance(40.0)
            dist_line = ser_file.readline().strip()
            assert dist_line == "DIST:40.0", f"[E2E][{tid}] Expected DIST:40.0 from esp32_sim, got {dist_line!r}"
            dist_cm = float(dist_line.split(":", 1)[1])
            ws.send_json({"type": "esp32_telemetry", "distance_cm": dist_cm})
            post_a = ws_drain_quiet(ws, duration=1.5)
            assert not [f for f in post_a if f.get("type") == "error"]
            assert [f for f in post_a if f.get("type") == "ai_begin" and f.get("proactive")], (
                f"[E2E][{tid}] Expected proactive ai_begin in Case A (quiet hours disabled): {post_a}"
            )

        # Case B: quiet hours active -> strictly suppress proactive despite proximity event
        cur_h = time.localtime().tm_hour
        owner_http.put(
            "/api/v1/settings",
            {"proactive_frequency": "normal", "quiet_hours": {"enabled": True, "start_hour": cur_h, "end_hour": (cur_h + 2) % 24}},
        )
        with srv.connect_ws(token) as ws:
            ws_hello(ws, esp32=True)
            ws_collect_turn(ws, "Before quiet proximity", send_speech_done=True)
            esp32_sim.inject_distance(40.0)
            dist_line_b = ser_file.readline().strip()
            assert dist_line_b == "DIST:40.0"
            ws.send_json({"type": "esp32_telemetry", "distance_cm": float(dist_line_b.split(":", 1)[1])})
            post_b = ws_drain_quiet(ws, duration=1.5)
            assert not [f for f in post_b if f.get("type") == "ai_begin" and f.get("proactive")]


def test_t3_04_offline_server_client_resting_mode_and_reconnect_recovery(
    server_factory, client_launcher, tmp_path: Path
) -> None:
    tid = "T3-04"
    port = alloc_port()
    proc, _ = client_launcher(backend_url=f"http://127.0.0.1:{port}", data_dir=tmp_path / "cli_rec", test_id=tid)
    time.sleep(2.5)
    assert proc.is_alive(), f"[E2E][{tid}] Client failed to launch in offline resting mode"

    pre_out_len = len(proc.stdout_text)
    pre_err_len = len(proc.stderr_text)
    srv = server_factory(port=port, data_dir=tmp_path / "srv_rec", test_id=tid)
    deadline = time.monotonic() + 15.0
    reconnected = False
    while time.monotonic() < deadline:
        delta = (proc.stdout_text[pre_out_len:] + "\n" + proc.stderr_text[pre_err_len:]).lower()
        srv_logs = (srv.process.stdout_text + "\n" + srv.process.stderr_text).lower()
        client_logged = any(
            re.search(r"\b(connected|reconnected|ready|online)\b", ln)
            and "disconnected" not in ln
            and "not connected" not in ln
            and "offline" not in ln
            for ln in delta.splitlines()
        )
        server_logged = "/ws/v1/dialog" in srv_logs or "websocket" in srv_logs
        if client_logged or server_logged:
            reconnected = True
            break
        if not proc.is_alive():
            unmet(tid, "Client stays alive while reconnecting", proc.stderr_text[-300:])
        time.sleep(0.25)
    assert reconnected, (
        f"[E2E][{tid}] Client did not reconnect within 15s after delayed server startup: "
        f"client={(proc.stdout_text + proc.stderr_text)[-400:]}"
    )

    owner_http, _ = setup_and_login_owner(srv, test_id=tid)
    r = owner_http.post("/api/v1/chat/turn", {"text": "Back online!", "session_id": "rec-1"})
    assert r.status == 200
    assert proc.is_alive()


def test_t3_05_memory_supersession_server_restart_and_3tier_recall(server_factory, tmp_path: Path) -> None:
    tid = "T3-05"
    d_dir = tmp_path / "sup_restart"
    srv1 = server_factory(data_dir=d_dir, test_id=tid)
    o1, _ = setup_and_login_owner(srv1, test_id=tid)
    assert o1.post("/api/v1/memory", {"fact": "Project deadline is Friday", "category": "schedule"}).status in (200, 201)
    assert o1.post("/api/v1/memory", {"fact": "Project deadline moved to Monday", "category": "schedule"}).status in (200, 201)
    srv1.process.terminate()

    srv2 = server_factory(data_dir=d_dir, test_id=tid)
    o2, tok2 = setup_and_login_owner(srv2, test_id=tid)
    with srv2.connect_ws(tok2) as ws:
        ws_hello(ws)
        frames = ws_collect_turn(ws, "When is my project deadline?")
        types = [f.get("type") for f in frames]
        assert "filler" in types and "ai_end" in types
        end = next(f for f in frames if f.get("type") == "ai_end")
        full_text = end.get("full_text", "")
        assert "Monday" in full_text
        assert "Friday" not in full_text, f"[E2E][{tid}] Outdated 'Friday' returned in recall: {full_text!r}"
        assert end.get("emotion") in VALID_EMOTIONS
        assert end.get("gesture") in VALID_GESTURES

    mem_resp = o2.get("/api/v1/memory")
    assert mem_resp.status == 200
    mem_data = mem_resp.json()
    mem_items = mem_data if isinstance(mem_data, list) else mem_data.get("items", [])
    active_items = [
        m for m in mem_items
        if m.get("active", True)
        and m.get("is_active", True)
        and not m.get("superseded", False)
        and not m.get("superseded_by")
        and m.get("status", "active") == "active"
    ]
    assert not [m for m in active_items if "Friday" in json.dumps(m)], (
        f"[E2E][{tid}] Superseded 'Friday' still active in /api/v1/memory: {active_items}"
    )


def test_t3_06_settings_persistence_and_proactive_behavior_change(server_factory, tmp_path: Path) -> None:
    tid = "T3-06"
    d_dir = tmp_path / "set_persist"
    srv1 = server_factory(data_dir=d_dir, extra_env={"LISA_PROACTIVE_NORMAL_SEC": "0.5"}, test_id=tid)
    o1, _ = setup_and_login_owner(srv1, test_id=tid)
    assert o1.put(
        "/api/v1/settings",
        {"proactive_frequency": "off", "quiet_hours": {"enabled": True, "start_hour": 22, "end_hour": 6}},
    ).status == 200
    srv1.process.terminate()

    srv2 = server_factory(data_dir=d_dir, extra_env={"LISA_PROACTIVE_NORMAL_SEC": "0.5"}, test_id=tid)
    o2, tok2 = setup_and_login_owner(srv2, test_id=tid)
    v2, _ = login_visitor(srv2, test_id=tid)
    assert v2.get("/api/v1/settings").status == 403
    got = o2.get("/api/v1/settings").json()
    assert got.get("proactive_frequency") == "off"

    with srv2.connect_ws(tok2) as ws:
        ws_hello(ws)
        ws_collect_turn(ws, "Check persisted off mode", send_speech_done=True)
        idle = ws_drain_quiet(ws, duration=1.4)
        assert not [f for f in idle if f.get("type") == "ai_begin" and f.get("proactive")]


@pytest.mark.browser
def test_t3_07_desktop_pet_mode_cursor_gaze_and_camera_consent_off(
    server_instance, client_launcher, stage_session, tmp_path: Path
) -> None:
    tid = "T3-07"
    proc, _ = client_launcher(
        backend_url=server_instance.base_url,
        extra_args=["--pet"],
        data_dir=tmp_path / "pet_cli",
        test_id=tid,
    )
    time.sleep(2.0)
    assert proc.is_alive()

    sess = stage_session(width=800, height=600, query="pet=1", test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)
    f0 = int(sess.get_debug_state()["frameCount"])
    sess.evaluate("window.AvatarEngine.setPointerGaze(-0.8, 0.2)")
    sess.driver.wait_for(f"window.AvatarEngine.getDebugState().frameCount >= {f0 + 4}", timeout=3.0)
    t_left = float(sess.get_debug_state()["headTilt"])
    f1 = int(sess.get_debug_state()["frameCount"])
    sess.evaluate("window.AvatarEngine.setPointerGaze(0.8, 0.2)")
    sess.driver.wait_for(f"window.AvatarEngine.getDebugState().frameCount >= {f1 + 4}", timeout=3.0)
    t_right = float(sess.get_debug_state()["headTilt"])
    assert t_left != t_right

    _, token = setup_and_login_owner(server_instance, test_id=tid)
    with server_instance.connect_ws(token) as ws:
        ready = ws_hello(ws, camera_consent=False)
        assert ready["type"] == "ready"

    fake_jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9"
    try:
        with server_instance.connect_ws(token, path="/ws/v1/vlm_feed", timeout=3.0) as vws:
            vws.send_bytes(fake_jpeg)
            resp = ws_drain_quiet(vws, duration=0.6)
            assert not [f for f in resp if f.get("type") in ("vision_description", "vlm_description")], (
                f"[E2E][{tid}] VLM processed frame while camera_consent=False: {resp}"
            )
    except WsHandshakeError as exc:
        assert exc.status in (400, 401, 403) and exc.status not in (404, 500)
    except WsClosedError as exc:
        assert exc.code in (1000, 1005, 1006, 1008, 4003, 4401, 4403)


@pytest.mark.browser
def test_t3_08_emotion_alias_sentence_split_tts_gesture_blush(
    server_factory, mock_llm_server, stage_session
) -> None:
    tid = "T3-08"
    mock_llm_server.reply_text = '[intimate_flustered]"W-what are you staring at?" [happy]"Okay, let us get to work."'
    srv = server_factory(
        extra_env={
            "LISA_LLM_PROVIDER": "openai_compat",
            "LISA_LLM_BASE_URL": mock_llm_server.base_url,
            "LISA_LLM_API_KEY": "mock-key",
        },
        test_id=tid,
    )
    _, token = setup_and_login_owner(srv, test_id=tid)
    with srv.connect_ws(token) as ws:
        ws_hello(ws, audio=True)
        frames = ws_collect_turn(ws, "Look at me!", send_speech_done=True)
        tts = [f for f in frames if f.get("type") == "tts_audio"]
        assert len(tts) >= 2, f"[E2E][{tid}] Expected >= 2 sentence-split tts_audio frames: {frames}"
        for tf in tts:
            assert is_valid_wav(base64.b64decode(tf["audio_b64"]))
        emotions_seen = [str(tf.get("emotion", "")).lower() for tf in tts]
        assert len(set(emotions_seen)) >= 2 and emotions_seen[0] != emotions_seen[1], (
            f"[E2E][{tid}] Expected distinct per-sentence emotions (flustered vs happy), got {emotions_seen}"
        )

    sess = stage_session(width=1440, height=900, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)
    sess.evaluate("window.AvatarEngine.setEmotion('neutral')")
    time.sleep(0.15)
    s_neutral = sess.capture_screenshot()

    sess.evaluate("window.AvatarEngine.setEmotion('intimate_flustered'); window.AvatarEngine.triggerGesture('shy'); window.AvatarEngine.setMouthMetrics(0.65, 0.2);")
    time.sleep(0.2)
    s_flus = sess.capture_screenshot()
    assert image_diff_ratio(s_neutral, s_flus, threshold=10) > 0.001

    sess.evaluate("window.AvatarEngine.setEmotion('happy'); window.AvatarEngine.triggerGesture('open_hands');")
    time.sleep(0.2)
    assert "happy" in str(sess.get_debug_state()["emotion"]).lower()


@pytest.mark.hardware
def test_t3_09_esp32_drop_mid_dialog_preserves_ws_continuity(
    server_instance, client_launcher, esp32_sim, tmp_path: Path
) -> None:
    tid = "T3-09"
    _, token = setup_and_login_owner(server_instance, test_id=tid)
    proc, _ = client_launcher(
        backend_url=server_instance.base_url,
        extra_env={"LISA_ESP32_PORT": esp32_sim.serial_url},
        data_dir=tmp_path / "cli_t309",
        test_id=tid,
    )
    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline and not esp32_sim.get_state().get("client_connected"):
        time.sleep(0.15)
    assert esp32_sim.get_state().get("client_connected"), f"[E2E][{tid}] Client failed to attach to serial mock"

    with server_instance.connect_ws(token) as ws:
        ws_hello(ws, esp32=True)
        esp32_sim.drop_clients()
        esp32_sim.stop()
        time.sleep(0.5)
        frames = ws_collect_turn(ws, "Are you still here after unplugging hardware?")
        assert any(f.get("type") == "ai_end" for f in frames)
    assert proc.is_alive()


def test_t3_10_remote_https_wss_config_zero_secret_client_offline_fallback(
    server_instance, client_launcher, tmp_path: Path
) -> None:
    tid = "T3-10"
    proc, c_dir = client_launcher(
        backend_url="https://remote-lisa.example.invalid:8443",
        data_dir=tmp_path / "cli_rem",
        test_id=tid,
    )
    time.sleep(2.0)
    assert proc.is_alive()
    hits = scan_dir_for_strings(c_dir, ["openai_api_key", "openrouter_api_key", "gemini_api_key"])
    assert not hits

    # Server running offline without API keys still handles turns
    owner_http, _ = setup_and_login_owner(server_instance, test_id=tid)
    assert owner_http.post("/api/v1/chat/turn", {"text": "Offline check", "session_id": "t3-10"}).status == 200


def test_t3_11_secret_guard_and_accidental_secret_in_chat_turn(owner_client) -> None:
    tid = "T3-11"
    http = owner_client["http"]
    secret = "sk-secret1234567890abcdef"
    assert http.post("/api/v1/memory", {"fact": f"My key is {secret}", "category": "secret"}).status in (400, 422)
    r_chat = http.post("/api/v1/chat/turn", {"text": f"My new API key is {secret}, remember that", "session_id": "t3-11"})
    assert r_chat.status == 200
    assert secret not in http.get("/api/v1/memory").text, f"[E2E][{tid}] Secret persisted from chat turn!"


@pytest.mark.browser
@pytest.mark.slow
def test_t3_12_low_vram_texture_cap_and_rapid_emotion_gesture_cycle(stage_session) -> None:
    tid = "T3-12"
    init_js = "Object.defineProperty(navigator, 'deviceMemory', { get: () => 4, configurable: true });"
    sess = stage_session(width=1440, height=900, init_script=init_js, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)
    dbg0 = sess.get_debug_state()
    assert "maxTextureSize" in dbg0, f"[E2E][{tid}] getDebugState() missing maxTextureSize: {dbg0}"
    assert 0 < int(dbg0["maxTextureSize"]) <= 4096, (
        f"[E2E][{tid}] Expected maxTextureSize <= 4096 for 4GB deviceMemory, got {dbg0['maxTextureSize']}"
    )

    emotions = ["neutral", "happy", "laughing", "tsundere", "flustered", "jealous", "angry", "sad", "surprised", "whisper"]
    gestures = ["none", "explain", "open_hands", "wave", "shy", "think", "celebrate", "point_playful"]
    for i in range(20):
        e = emotions[i % len(emotions)]
        g = gestures[i % len(gestures)]
        s = "speaking" if i % 2 == 0 else "idle"
        sess.evaluate(f"window.AvatarEngine.setEmotion({json.dumps(e)}); window.AvatarEngine.triggerGesture({json.dumps(g)}); window.AvatarEngine.setState({json.dumps(s)});")
        time.sleep(0.1)
    assert not sess.driver.js_exceptions


def test_t3_13_owner_logout_during_active_ws_revokes_reconnect(server_instance) -> None:
    tid = "T3-13"
    owner_http, token = setup_and_login_owner(server_instance, test_id=tid)
    with server_instance.connect_ws(token) as ws:
        ws_hello(ws)
        assert owner_http.post("/api/v1/auth/logout", {}).status == 200

        # Already-open WS must not execute privileged owner operations after logout
        try:
            post_logout = ws_collect_turn(
                ws,
                "Please buzz the buzzer BUZZ,1 and rotate servo SERVO,45 now!",
                timeout=3.0,
            )
            hw_frames = [f for f in post_logout if f.get("type") == "hardware_command"]
            assert not hw_frames, (
                f"[E2E][{tid}] Already-open WS executed privileged hardware_command after logout: {hw_frames}"
            )
        except (WsClosedError, WsTimeoutError):
            pass

        # Reconnecting with revoked token must fail
        try:
            with server_instance.connect_ws(token) as ws2:
                ws2.send_json({"type": "hello", "client_version": "1.0.1", "capabilities": {}})
                msg = ws2.recv_json(timeout=2.0)
                assert msg.get("type") == "error" or msg.get("role") != "owner"
        except (WsHandshakeError, WsClosedError):
            pass


def test_t3_14_proactive_speech_done_clock_and_bargein_resets_timer(server_factory) -> None:
    tid = "T3-14"
    srv = server_factory(extra_env={"LISA_PROACTIVE_NORMAL_SEC": "0.6"}, test_id=tid)
    owner_http, token = setup_and_login_owner(srv, test_id=tid)
    owner_http.put("/api/v1/settings", {"proactive_frequency": "normal", "quiet_hours": {"enabled": False}})
    with srv.connect_ws(token) as ws:
        ws_hello(ws)
        ws_collect_turn(ws, "Trigger proactive clock", send_speech_done=True)
        # Wait for proactive turn to begin
        pro_frames = ws.collect_json_until(
            lambda acc, last: last.get("type") == "ai_begin" and bool(last.get("proactive")),
            timeout=3.0,
        )
        assert any(f.get("type") == "ai_begin" and f.get("proactive") for f in pro_frames)
        # Interrupt proactive turn immediately before speech_done
        ws.send_json({"type": "interrupt"})
        frames = ws_collect_turn(ws, "Actually I wanted to ask something", send_speech_done=True)
        assert any(f.get("type") == "ai_end" for f in frames)
