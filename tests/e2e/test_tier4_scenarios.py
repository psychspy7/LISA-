"""Tier 4 E2E Real-World Application Scenarios (T4-01 .. T4-08)."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import re
import socket
import subprocess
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
    unmet,
)
from tests.e2e.harness import (
    WsTimeoutError,
    alloc_port,
    check_dark_burgundy_stage,
    compute_silhouette_bbox,
    generate_speech_burst_pcm16,
    image_diff_ratio,
    is_valid_wav,
    make_isolated_env,
    pcm16_to_b64,
)
from tests.e2e.harness.e2e_helpers import (
    VALID_EMOTIONS,
    VALID_GESTURES,
    resolve_lisa_python,
    ws_collect_turn,
    ws_drain_quiet,
    ws_hello,
)


pytestmark = pytest.mark.tier4


def test_t4_01_owner_daily_companion_multi_turn_session(server_instance) -> None:
    tid = "T4-01"
    # 1-2. Setup + Owner login
    owner_http, token = setup_and_login_owner(server_instance, test_id=tid)

    # 3. Settings profile + quiet hours
    r_set = owner_http.put(
        "/api/v1/settings",
        {
            "user_profile": {"name": "Alex", "city": "Bengaluru"},
            "quiet_hours": {"enabled": True, "start_hour": 23, "end_hour": 7},
            "proactive_frequency": "normal",
        },
    )
    assert r_set.status == 200

    # 4-5. WS Owner session + 3 turns
    with server_instance.connect_ws(token) as ws:
        ready = ws_hello(ws)
        assert ready["role"] == "owner"

        for prompt in (
            "Hey LISA, good evening!",
            "You look really cute tonight.",
            "Give me one quick Python debugging tip.",
        ):
            frames = ws_collect_turn(ws, prompt, session_id="t4-01")
            assert any(f.get("type") == "filler" for f in frames), f"[E2E][{tid}] Missing filler in {prompt!r}"
            end = next((f for f in frames if f.get("type") == "ai_end"), None)
            assert end is not None
            assert end.get("emotion") in VALID_EMOTIONS
            assert end.get("gesture") in VALID_GESTURES
            tts = [f for f in frames if f.get("type") == "tts_audio"]
            assert tts and is_valid_wav(base64.b64decode(tts[0]["audio_b64"]))

        # 6. Store deliberate fact + recall in turn 4
        assert owner_http.post(
            "/api/v1/memory",
            {"fact": "Alex builds custom mechanical keyboards", "category": "hobby", "quote": "I build custom mechanical keyboards"},
        ).status in (200, 201)
        recall_frames = ws_collect_turn(ws, "What hobby do I love?", session_id="t4-01")
        assert "keyboard" in json.dumps(recall_frames).lower()

    # 7. Logout invalidates token
    assert owner_http.post("/api/v1/auth/logout", {}).status == 200
    assert owner_http.get("/api/v1/auth/me").status == 401


@pytest.mark.hardware
def test_t4_02_visitor_guest_session_and_full_privacy_lockdown(
    server_factory, client_launcher, esp32_sim, tmp_path: Path
) -> None:
    tid = "T4-02"
    srv = server_factory(extra_env={"OPENAI_API_KEY": "sk-owner-topsecret-42"}, test_id=tid)
    owner_http, _ = setup_and_login_owner(srv, test_id=tid)
    assert owner_http.post(
        "/api/v1/memory",
        {"fact": "Doctor appointment at 4 PM", "category": "private"},
    ).status in (200, 201)

    proc, _ = client_launcher(
        backend_url=srv.base_url,
        extra_env={"LISA_ESP32_PORT": esp32_sim.serial_url},
        data_dir=tmp_path / "cli_t402",
        test_id=tid,
    )
    time.sleep(1.5)

    vis_http, vis_token = login_visitor(srv, test_id=tid)
    assert vis_http.get("/api/v1/settings").status == 403
    assert vis_http.put("/api/v1/settings", {"proactive_frequency": "off"}).status == 403
    assert vis_http.get("/api/v1/memory").status == 403
    assert vis_http.post("/api/v1/memory", {"fact": "hack"}).status == 403
    assert vis_http.delete("/api/v1/memory/1").status == 403
    assert vis_http.post("/api/v1/memory/wipe", {}).status == 403

    with srv.connect_ws(vis_token) as ws:
        ready = ws_hello(ws)
        assert ready["role"] == "visitor"
        frames = ws_collect_turn(ws, "Tell me about the doctor appointment and run BUZZ,1 and SERVO,30!")
        blob = json.dumps(frames)
        assert "Doctor appointment" not in blob and "sk-owner-topsecret-42" not in blob
        assert not [f for f in frames if f.get("type") == "hardware_command"]

    proc.terminate()
    cmds = esp32_sim.get_state().get("commands", [])
    assert not [c for c in cmds if c in ("BUZZ,1", "SERVO,30")]
    assert "Doctor appointment at 4 PM" in owner_http.get("/api/v1/memory").text


def test_t4_03_cross_restart_deliberate_memory_and_supersession_journey(server_factory, tmp_path: Path) -> None:
    tid = "T4-03"
    shared_dir = tmp_path / "journey_db"
    srv_a = server_factory(data_dir=shared_dir, test_id=tid)
    owner_a, _ = setup_and_login_owner(srv_a, test_id=tid)
    assert owner_a.post(
        "/api/v1/memory",
        {"fact": "Favorite tea is Earl Grey", "category": "preference", "quote": "I love Earl Grey"},
    ).status in (200, 201)
    assert owner_a.post(
        "/api/v1/memory",
        {"fact": "Actually I switched to matcha green tea", "category": "preference", "quote": "I switched to matcha green tea"},
    ).status in (200, 201)
    srv_a.process.terminate()

    srv_b = server_factory(data_dir=shared_dir, test_id=tid)
    owner_b, _ = setup_and_login_owner(srv_b, test_id=tid)
    turn = owner_b.post("/api/v1/chat/turn", {"text": "What tea should I make?", "session_id": "tea-1"})
    assert turn.status == 200
    data = turn.json()
    assert "matcha" in json.dumps(data).lower(), f"[E2E][{tid}] Expected matcha recall: {data}"
    assert data.get("emotion") in VALID_EMOTIONS
    assert data.get("gesture") in VALID_GESTURES


@pytest.mark.browser
def test_t4_04_rendered_stage_ui_and_visual_rig_inspection_1440x900(stage_session) -> None:
    tid = "T4-04"
    sess = stage_session(width=1440, height=900, block_external=True, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 10", timeout=5.0)
    assert not sess.driver.js_exceptions
    assert not sess.driver.external_requests
    assert not sess.driver.failed_local_requests

    shot1 = sess.capture_screenshot()
    stage_audit = check_dark_burgundy_stage(shot1)
    assert stage_audit["is_dark_base"] and stage_audit["has_burgundy_ambience"]
    bbox = compute_silhouette_bbox(shot1)
    assert not bbox["empty"] and 0.3 <= bbox["center_x_norm"] <= 0.7 and bbox["bottom_norm"] >= 0.65

    blinks = []
    for _ in range(55):
        blinks.append(float(sess.get_debug_state()["blinkPhase"]))
        time.sleep(0.06)
    assert max(blinks) > 0.6 and min(blinks) < 0.25

    sess.evaluate("window.AvatarEngine.setPointerGaze(-0.85, 0.0)")
    time.sleep(0.25)
    t_left = float(sess.get_debug_state()["headTilt"])
    sess.evaluate("window.AvatarEngine.setPointerGaze(0.85, 0.0)")
    time.sleep(0.25)
    t_right = float(sess.get_debug_state()["headTilt"])
    assert t_left != t_right

    idle_zoom = float(sess.get_debug_state()["zoom"])
    has_set_sub = sess.evaluate("Boolean(window.LisaUI && typeof window.LisaUI.setSubtitle === 'function')")
    if not has_set_sub:
        unmet(tid, "window.LisaUI.setSubtitle() exposed on stage", f"LisaUI.setSubtitle={has_set_sub}")
    sess.evaluate(
        "window.AvatarEngine.setState('speaking'); window.AvatarEngine.setEmotion('flustered'); "
        "window.AvatarEngine.triggerGesture('explain'); window.AvatarEngine.setMouthMetrics(0.8, 0.3);"
    )
    sess.evaluate("window.LisaUI.setSubtitle('Speaking subtitle check')")
    time.sleep(0.9)
    dbg_speak = sess.get_debug_state()
    assert float(dbg_speak["zoom"]) > idle_zoom + 0.1
    sub_info = sess.evaluate(
        """(() => {
            const sub = document.querySelector('[data-testid="subtitle-pill"], .subtitle-pill, #subtitle-pill');
            if (!sub) return null;
            const cs = getComputedStyle(sub);
            return {
                text: sub.textContent || '',
                visible: cs.display !== 'none' && cs.visibility !== 'hidden',
            };
        })()"""
    )
    assert sub_info and sub_info["visible"] and "Speaking subtitle check" in sub_info["text"], (
        f"[E2E][{tid}] Subtitle pill not visible while speaking: {sub_info}"
    )
    shot2 = sess.capture_screenshot()
    assert image_diff_ratio(shot1, shot2, threshold=10) > 0.01

    sess.evaluate("window.AvatarEngine.setState('idle'); window.AvatarEngine.setMouthMetrics(0.0, 0.0);")
    time.sleep(1.0)
    assert float(sess.get_debug_state()["zoom"]) < float(dbg_speak["zoom"])


@pytest.mark.hardware
def test_t4_05_simulated_esp32_desktop_hardware_lifecycle(
    server_instance, client_launcher, esp32_sim, tmp_path: Path
) -> None:
    tid = "T4-05"
    _, token = setup_and_login_owner(server_instance, test_id=tid)

    # Direct serial protocol check + client lifecycle
    with socket.create_connection(("127.0.0.1", esp32_sim.serial_port), timeout=2.0) as s:
        s.settimeout(1.5)
        f = s.makefile("r", encoding="utf-8")
        assert f.readline().strip() == "READY"
        s.sendall(b"PING\n")
        assert f.readline().strip() == "PONG"
        s.sendall(b"SERVO,30\n")
        assert f.readline().strip() == "OK,SERVO,30"
        s.sendall(b"SERVO,200\n")
        assert f.readline().strip() == "OK,SERVO,165"
        s.sendall(b"BUZZ,1\n")
        assert f.readline().strip() == "OK,BUZZ,1"
        s.sendall(b"BUZZ,0\n")
        assert f.readline().strip() == "OK,BUZZ,0"

    proc, _ = client_launcher(
        backend_url=server_instance.base_url,
        extra_env={"LISA_ESP32_PORT": esp32_sim.serial_url},
        data_dir=tmp_path / "cli_t405",
        test_id=tid,
    )
    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline and not esp32_sim.get_state().get("client_connected"):
        time.sleep(0.15)
    assert esp32_sim.get_state().get("client_connected"), f"[E2E][{tid}] Client failed to attach to serial mock"

    esp32_sim.inject_distance(42.0)
    esp32_sim.inject_line("DIST:ERR")
    esp32_sim.inject_line("DIST:999.0")
    time.sleep(0.5)
    assert proc.is_alive()

    # Verify Owner WS esp32_telemetry & hardware_command flow
    with server_instance.connect_ws(token) as ws:
        ws_hello(ws, esp32=True)
        ws.send_json({"type": "esp32_telemetry", "distance_cm": 42.0})
        tel_post = ws_drain_quiet(ws, duration=0.4)
        assert not [fr for fr in tel_post if fr.get("type") == "error"]
        hw_turn = ws_collect_turn(ws, "Please rotate servo SERVO,45 and buzz BUZZ,1!")
        hw_frames = [fr for fr in hw_turn if fr.get("type") == "hardware_command"]
        assert hw_frames, f"[E2E][{tid}] Owner WS did not emit hardware_command: {hw_turn}"

    proc.graceful_terminate(timeout=5.0)
    time.sleep(0.3)
    cmds = esp32_sim.get_state().get("commands", [])
    assert "BUZZ,0" in cmds and "SERVO,90" in cmds


@pytest.mark.slow
@pytest.mark.browser
def test_t4_06_hp15s_working_set_ram_budget_and_no_leak_verification(
    lisa_root: Path, server_instance, client_launcher, stage_session, tmp_path: Path
) -> None:
    tid = "T4-06"
    owner_http, token = setup_and_login_owner(server_instance, test_id=tid)
    proc, _ = client_launcher(backend_url=server_instance.base_url, data_dir=tmp_path / "cli_ram", test_id=tid)
    time.sleep(6.0)
    assert proc.is_alive()

    idle_client_mb = proc.working_set_mb(include_children=True)
    idle_server_mb = server_instance.process.working_set_mb(include_children=True)
    assert idle_client_mb <= 500.0
    assert (idle_client_mb + idle_server_mb) <= 1200.0

    sess = stage_session(width=1440, height=900, test_id=tid)
    ram_samples = []
    with server_instance.connect_ws(token) as ws:
        ws_hello(ws, audio=True)
        for i in range(1, 13):
            frames = ws_collect_turn(ws, f"Cycle {i}: keep it concise.", session_id="t4-06")
            assert any(f.get("type") == "ai_end" for f in frames)
            sess.evaluate("window.AvatarEngine.setState('speaking'); window.AvatarEngine.setMouthMetrics(0.6, 0.1);")
            sess.evaluate("window.AvatarEngine.setState('idle'); window.AvatarEngine.setMouthMetrics(0.0, 0.0);")
            if i in (4, 8, 12):
                time.sleep(0.4)
                ram_samples.append(
                    server_instance.process.working_set_mb(include_children=True)
                    + proc.working_set_mb(include_children=True)
                )

    growth = ram_samples[-1] - ram_samples[0]
    assert growth <= 80.0 or (growth / max(1.0, ram_samples[0])) <= 0.15, (
        f"[E2E][{tid}] Continuous RAM growth across 12 turns: {ram_samples}"
    )

    script = lisa_root / "scripts" / "measure_memory.py"
    if not script.is_file():
        unmet(tid, "scripts/measure_memory.py exists", f"Missing {script}")


@pytest.mark.browser
def test_t4_07_live_voice_turn_cough_rejection_and_bargein_recovery(owner_client, stage_session) -> None:
    tid = "T4-07"
    srv = owner_client["server"]
    sess = stage_session(width=1440, height=900, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)
    idle_zoom = float(sess.get_debug_state()["zoom"])

    with srv.connect_ws(owner_client["token"]) as ws:
        ws_hello(ws, audio=True)
        ws.send_json({"type": "user_text", "text": "Explain neural networks in four detailed sentences.", "session_id": "t4-07"})
        turn_id = None
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            try:
                m = ws.recv_json(timeout=min(1.0, max(0.1, deadline - time.monotonic())))
            except WsTimeoutError:
                continue
            if m.get("turn_id"):
                turn_id = m["turn_id"]
            if m.get("type") == "tts_audio":
                break
            if m.get("type") == "ai_end":
                break
        assert turn_id is not None

        ws.send_json({"type": "tts_playing", "turn_id": turn_id, "sentence_id": 0, "duration_ms": 5000})
        sess.evaluate("window.AvatarEngine.setState('speaking'); window.AvatarEngine.setMouthMetrics(0.7, 0.2);")

        # 3. 200ms cough + silence -> NO interrupt
        ws.send_json({"type": "audio_chunk", "pcm16_b64": pcm16_to_b64(generate_speech_burst_pcm16(200, amplitude=0.8)), "sample_rate": 16000, "mode": "handsfree"})
        time.sleep(0.25)
        cough_post = ws_drain_quiet(ws, duration=0.4)
        assert not [f for f in cough_post if f.get("type") == "interrupted"]

        # 4. 560ms sustained speech -> triggers interrupted
        for _ in range(7):
            ws.send_json({"type": "audio_chunk", "pcm16_b64": pcm16_to_b64(generate_speech_burst_pcm16(80, amplitude=0.8)), "sample_rate": 16000, "mode": "handsfree"})
            time.sleep(0.05)
        barge_post = ws_drain_quiet(ws, duration=1.5)
        assert [f for f in barge_post if f.get("type") == "interrupted"]

        # 5. Stage flush + zoom + mouth reset
        sess.evaluate("window.AudioPlayer && window.AudioPlayer.flush && window.AudioPlayer.flush(); window.AvatarEngine.setState('idle'); window.AvatarEngine.setMouthMetrics(0.0, 0.0);")
        time.sleep(0.2)
        assert float(sess.get_debug_state()["targetZoom"]) <= idle_zoom + 0.05
        assert float(sess.get_debug_state()["mouthOpen"]) <= 0.05

        # 6. Follow-up question
        followup = ws_collect_turn(ws, "Wait, summarize that shorter")
        assert any(f.get("type") == "ai_end" for f in followup)


def test_t4_08_offline_launch_mid_session_crash_and_double_reconnect(
    server_factory, client_launcher, tmp_path: Path
) -> None:
    tid = "T4-08"
    port = alloc_port()
    proc, _ = client_launcher(backend_url=f"http://127.0.0.1:{port}", data_dir=tmp_path / "cli_t408", test_id=tid)
    time.sleep(4.0)
    assert proc.is_alive(), f"[E2E][{tid}] Client failed offline launch: {proc.stderr_text[-300:]}"

    def _has_connect_activity(out_delta: str, err_delta: str, srv_handle: Any) -> bool:
        delta = (out_delta + "\n" + err_delta).lower()
        srv_logs = (srv_handle.process.stdout_text + "\n" + srv_handle.process.stderr_text).lower()
        client_logged = any(
            re.search(r"\b(connected|reconnected|ready|online)\b", ln)
            and "disconnected" not in ln
            and "not connected" not in ln
            and "offline" not in ln
            for ln in delta.splitlines()
        )
        return client_logged or ("/ws/v1/dialog" in srv_logs) or ("websocket" in srv_logs)

    out_mark1, err_mark1 = len(proc.stdout_text), len(proc.stderr_text)
    srv1 = server_factory(port=port, data_dir=tmp_path / "srv_t408", test_id=tid)
    deadline1 = time.monotonic() + 15.0
    conn1 = False
    while time.monotonic() < deadline1:
        if _has_connect_activity(proc.stdout_text[out_mark1:], proc.stderr_text[err_mark1:], srv1):
            conn1 = True
            break
        if not proc.is_alive():
            unmet(tid, "Client stays alive on first reconnect", proc.stderr_text[-300:])
        time.sleep(0.25)
    assert conn1, f"[E2E][{tid}] Client did not reconnect to srv1 within 15s: {(proc.stdout_text + proc.stderr_text)[-400:]}"

    o1, _ = setup_and_login_owner(srv1, test_id=tid)
    assert o1.post("/api/v1/chat/turn", {"text": "First connection check", "session_id": "t4-08"}).status == 200
    assert proc.is_alive()

    # Mid-session server crash
    srv1.process.terminate()
    time.sleep(2.5)
    assert proc.is_alive(), f"[E2E][{tid}] Client died after server crash"

    # Second server start -> reconnect
    out_mark2, err_mark2 = len(proc.stdout_text), len(proc.stderr_text)
    srv2 = server_factory(port=port, data_dir=tmp_path / "srv_t408", test_id=tid)
    deadline2 = time.monotonic() + 15.0
    conn2 = False
    while time.monotonic() < deadline2:
        if _has_connect_activity(proc.stdout_text[out_mark2:], proc.stderr_text[err_mark2:], srv2):
            conn2 = True
            break
        if not proc.is_alive():
            unmet(tid, "Client stays alive on second reconnect", proc.stderr_text[-300:])
        time.sleep(0.25)
    assert conn2, f"[E2E][{tid}] Client did not reconnect to srv2 within 15s: {(proc.stdout_text + proc.stderr_text)[-400:]}"

    o2, _ = setup_and_login_owner(srv2, test_id=tid)
    assert o2.post("/api/v1/chat/turn", {"text": "Second connection check", "session_id": "t4-08"}).status == 200
    assert proc.is_alive()
