"""Tier 1 E2E Tests: Voice Turn-Taking/Barge-In/Vision (F11) & ESP32 Firmware/Mock (F12)."""

from __future__ import annotations

import base64
from pathlib import Path
import socket
import sys
import time

import pytest

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from tests.e2e.conftest import setup_and_login_owner, unmet
from tests.e2e.harness import (
    WsClosedError,
    WsHandshakeError,
    WsTimeoutError,
    generate_speech_burst_pcm16,
    inspect_ino_firmware,
    is_valid_wav,
    pcm16_to_b64,
)
from tests.e2e.harness.e2e_helpers import ws_collect_turn, ws_drain_quiet, ws_hello


pytestmark = pytest.mark.tier1


# ---------------------------------------------------------------------------
# Feature 11: Voice Turn-Taking, Barge-In & Hybrid STT/TTS + Vision Consent
# ---------------------------------------------------------------------------

def test_t1_f11_01_streaming_pcm16_audio_chunk_and_commit(owner_client) -> None:
    srv = owner_client["server"]
    with srv.connect_ws(owner_client["token"]) as ws:
        ws_hello(ws, audio=True)
        pcm = generate_speech_burst_pcm16(duration_ms=480)
        ws.send_json(
            {
                "type": "audio_chunk",
                "pcm16_b64": pcm16_to_b64(pcm),
                "sample_rate": 16000,
                "mode": "ptt",
            }
        )
        ws.send_json({"type": "audio_commit"})
        frames = ws.collect_json_until(
            lambda acc, last: last.get("type") in ("ai_end", "error"),
            timeout=10.0,
        )
        assert any(f.get("type") == "ai_begin" for f in frames), f"[E2E][T1-F11-01] Missing ai_begin: {frames}"
        assert any(f.get("type") == "ai_end" for f in frames), f"[E2E][T1-F11-01] Missing ai_end: {frames}"


def test_t1_f11_02_sentence_split_emotion_tagged_tts_wav(owner_client) -> None:
    srv = owner_client["server"]
    with srv.connect_ws(owner_client["token"]) as ws:
        ws_hello(ws, audio=True)
        frames = ws_collect_turn(ws, "Tell me two things about stars.")
        tts_frames = [f for f in frames if f.get("type") == "tts_audio"]
        assert tts_frames, f"[E2E][T1-F11-02] Expected >= 1 tts_audio WAV frame: {frames}"
        for tf in tts_frames:
            assert tf.get("format") == "wav"
            assert tf.get("emotion")
            wav_bytes = base64.b64decode(tf["audio_b64"])
            assert is_valid_wav(wav_bytes), "[E2E][T1-F11-02] tts_audio payload is not valid RIFF/WAVE"


def test_t1_f11_03_explicit_interrupt_and_tts_playing_tracking(owner_client) -> None:
    srv = owner_client["server"]
    with srv.connect_ws(owner_client["token"]) as ws:
        ws_hello(ws, audio=True)
        ws.send_json({"type": "user_text", "text": "Tell me a very long story about galaxies.", "session_id": "int-1"})
        turn_id = None
        sentence_id = 0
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
                break
            if msg.get("type") == "ai_end":
                break
        assert turn_id is not None
        ws.send_json({"type": "tts_playing", "turn_id": turn_id, "sentence_id": sentence_id, "duration_ms": 4000})
        time.sleep(0.55)
        ws.send_json({"type": "interrupt"})
        post = ws_drain_quiet(ws, duration=1.5)
        interrupted = [f for f in post if f.get("type") == "interrupted"]
        assert interrupted, f"[E2E][T1-F11-03] Expected interrupted frame, got {post}"
        partial = interrupted[0].get("my_partial")
        assert isinstance(partial, str) and len(partial.strip()) > 0, (
            f"[E2E][T1-F11-03] Expected non-empty my_partial after >=500ms playback, got {interrupted[0]}"
        )


def test_t1_f11_04_sustained_speech_barge_in_and_my_partial_context(owner_client) -> None:
    srv = owner_client["server"]
    with srv.connect_ws(owner_client["token"]) as ws:
        ws_hello(ws, audio=True)
        ws.send_json({"type": "user_text", "text": "Give me a detailed five sentence explanation of black holes.", "session_id": "barge-1"})
        turn_id = None
        sentence_id = 0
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
                break
            if msg.get("type") == "ai_end":
                break
        assert turn_id is not None
        ws.send_json({"type": "tts_playing", "turn_id": turn_id, "sentence_id": sentence_id, "duration_ms": 4000})
        time.sleep(0.25)

        # Stream 560ms of high-energy voiced audio in 80ms chunks (>= 500ms total active playback elapsed)
        for _ in range(7):
            chunk = generate_speech_burst_pcm16(duration_ms=80, amplitude=0.75)
            ws.send_json(
                {
                    "type": "audio_chunk",
                    "pcm16_b64": pcm16_to_b64(chunk),
                    "sample_rate": 16000,
                    "mode": "handsfree",
                }
            )
            time.sleep(0.06)

        post = ws_drain_quiet(ws, duration=1.5)
        interrupted = [f for f in post if f.get("type") == "interrupted"]
        assert interrupted, f"[E2E][T1-F11-04] Sustained >=400ms speech did not trigger barge-in interrupted: {post}"
        partial = interrupted[0].get("my_partial")
        assert isinstance(partial, str) and len(partial.strip()) > 0, (
            f"[E2E][T1-F11-04] Expected non-empty my_partial after >=500ms playback, got {interrupted[0]}"
        )

        followup = ws_collect_turn(ws, "Wait, summarize that shorter.")
        assert any(f.get("type") == "ai_end" for f in followup)


def test_t1_f11_05_consent_gated_camera_and_vlm_privacy(owner_client) -> None:
    srv = owner_client["server"]
    token = owner_client["token"]
    fake_jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9"

    try:
        with srv.connect_ws(token, path="/ws/v1/vlm_feed", timeout=3.0) as vws:
            vws.send_bytes(fake_jpeg)
            resp = ws_drain_quiet(vws, duration=0.8)
            assert not [f for f in resp if f.get("type") in ("vision_description", "vlm_description")], (
                f"[E2E][T1-F11-05] VLM processed frame while camera_consent=false: {resp}"
            )
    except WsHandshakeError as exc:
        assert exc.status in (400, 401, 403) and exc.status not in (404, 500), (
            f"[E2E][T1-F11-05] Unexpected /ws/v1/vlm_feed handshake status {exc.status}"
        )
    except WsClosedError as exc:
        assert exc.code in (1000, 1005, 1006, 1008, 4003, 4401, 4403)

    # Zero raw webcam files persisted in server data dir
    raw_imgs = list(srv.data_dir.rglob("*.jpg")) + list(srv.data_dir.rglob("*.jpeg"))
    assert not raw_imgs, f"[E2E][T1-F11-05] Raw webcam frames persisted on disk: {raw_imgs}"


# ---------------------------------------------------------------------------
# Feature 12: ESP32 DevKit V1 Firmware & Serial Mock Integration
# ---------------------------------------------------------------------------

@pytest.mark.hardware
def test_t1_f12_01_esp32_ino_firmware_pinout_and_protocol(lisa_root: Path) -> None:
    tid = "T1-F12-01"
    ino = lisa_root / "firmware" / "esp32_lisa" / "esp32_lisa.ino"
    report = inspect_ino_firmware(ino)
    if not report.exists:
        unmet(tid, f"ESP32 firmware sketch exists at {ino}", f"Missing {ino}")
    assert not report.errors, f"[E2E][{tid}] Firmware contract errors: {report.errors}"


@pytest.mark.hardware
def test_t1_f12_02_serial_mock_handshake_ready_and_ping_pong(esp32_sim) -> None:
    with socket.create_connection(("127.0.0.1", esp32_sim.serial_port), timeout=2.0) as sock:
        sock.settimeout(1.5)
        f = sock.makefile("r", encoding="utf-8")
        assert f.readline().strip() == "READY"
        sock.sendall(b"PING\n")
        assert f.readline().strip() == "PONG"


@pytest.mark.hardware
def test_t1_f12_03_bidirectional_actuator_commands_servo_and_buzz(
    server_instance, client_launcher, esp32_sim, tmp_path: Path
) -> None:
    tid = "T1-F12-03"
    # 1. Direct virtual serial actuator protocol verification
    with socket.create_connection(("127.0.0.1", esp32_sim.serial_port), timeout=2.0) as sock:
        sock.settimeout(1.5)
        f = sock.makefile("r", encoding="utf-8")
        assert f.readline().strip() == "READY"

        sock.sendall(b"SERVO,45\n")
        assert f.readline().strip() == "OK,SERVO,45"
        sock.sendall(b"BUZZ,1\n")
        assert f.readline().strip() == "OK,BUZZ,1"
        sock.sendall(b"BUZZ,0\n")
        assert f.readline().strip() == "OK,BUZZ,0"

        st = esp32_sim.get_state()
        assert st["servo_angle"] == 45
        assert st["buzzer"] is False

    # 2. Owner WS hardware_command flow + client serial bridge attachment
    _, owner_token = setup_and_login_owner(server_instance, test_id=tid)
    proc, _ = client_launcher(
        backend_url=server_instance.base_url,
        extra_env={"LISA_ESP32_PORT": esp32_sim.serial_url},
        data_dir=tmp_path / "cli_hw_cmd",
        test_id=tid,
    )
    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline and not esp32_sim.get_state().get("client_connected"):
        if not proc.is_alive():
            unmet(tid, "Client connects to LISA_ESP32_PORT serial mock", proc.stderr_text[-300:])
        time.sleep(0.15)
    assert esp32_sim.get_state().get("client_connected"), (
        f"[E2E][{tid}] Client did not connect to virtual serial {esp32_sim.serial_url}"
    )

    with server_instance.connect_ws(owner_token) as ws:
        ready = ws_hello(ws, esp32=True)
        assert ready["role"] == "owner"
        frames = ws_collect_turn(ws, "Please rotate servo SERVO,120 and buzz BUZZ,1 now!")
        hw_frames = [f for f in frames if f.get("type") == "hardware_command"]
        assert hw_frames, f"[E2E][{tid}] Owner WS did not emit hardware_command frames: {frames}"
        for hf in hw_frames:
            cmd = str(hf.get("command", ""))
            assert cmd.startswith("SERVO,") or cmd in ("BUZZ,0", "BUZZ,1"), (
                f"[E2E][{tid}] Unexpected hardware_command payload: {hf}"
            )
    assert proc.is_alive()


@pytest.mark.hardware
def test_t1_f12_04_ultrasonic_proximity_dist_inbound_telemetry(
    server_instance, client_launcher, esp32_sim, tmp_path: Path
) -> None:
    tid = "T1-F12-04"
    owner_http, token = setup_and_login_owner(server_instance, test_id=tid)
    proc, _ = client_launcher(
        backend_url=server_instance.base_url,
        extra_env={"LISA_ESP32_PORT": esp32_sim.serial_url},
        data_dir=tmp_path / "cli_esp32",
        test_id=tid,
    )
    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline and not esp32_sim.get_state().get("client_connected"):
        if not proc.is_alive():
            unmet(tid, "Client connects to LISA_ESP32_PORT serial mock", proc.stderr_text[-300:])
        time.sleep(0.15)
    assert esp32_sim.get_state().get("client_connected"), (
        f"[E2E][{tid}] Client did not connect to virtual serial {esp32_sim.serial_url}"
    )

    cli_out_mark = len(proc.stdout_text)
    cli_err_mark = len(proc.stderr_text)
    srv_out_mark = len(server_instance.process.stdout_text)
    srv_err_mark = len(server_instance.process.stderr_text)

    esp32_sim.inject_distance(35.5)

    telemetry_observed = False
    tel_deadline = time.monotonic() + 3.0
    while time.monotonic() < tel_deadline:
        delta = (
            proc.stdout_text[cli_out_mark:]
            + "\n"
            + proc.stderr_text[cli_err_mark:]
            + "\n"
            + server_instance.process.stdout_text[srv_out_mark:]
            + "\n"
            + server_instance.process.stderr_text[srv_err_mark:]
        )
        low = delta.lower()
        if ("35.5" in delta and any(tok in low for tok in ("distance", "dist", "telemetry"))) or (
            "esp32_telemetry" in low
        ):
            telemetry_observed = True
            break
        if not proc.is_alive():
            unmet(tid, "Client stays alive while forwarding DIST telemetry", proc.stderr_text[-300:])
        time.sleep(0.15)

    sent_lines = esp32_sim.get_state().get("sent_lines", [])
    assert "DIST:35.5" in sent_lines, f"[E2E][{tid}] esp32_sim did not emit DIST:35.5: {sent_lines}"
    assert telemetry_observed, (
        f"[E2E][{tid}] Client did not read/forward DIST:35.5 telemetry from serial mock to server/logs: "
        f"client={(proc.stdout_text[cli_out_mark:] + proc.stderr_text[cli_err_mark:])[-300:]} "
        f"server={(server_instance.process.stdout_text[srv_out_mark:] + server_instance.process.stderr_text[srv_err_mark:])[-300:]}"
    )
    assert proc.is_alive()
    assert server_instance.http.get("/api/v1/health").status == 200


@pytest.mark.hardware
def test_t1_f12_05_safe_disconnect_buzz_zero_and_servo_home(
    server_instance, client_launcher, esp32_sim, tmp_path: Path
) -> None:
    tid = "T1-F12-05"
    setup_and_login_owner(server_instance, test_id=tid)
    proc, _ = client_launcher(
        backend_url=server_instance.base_url,
        extra_env={"LISA_ESP32_PORT": esp32_sim.serial_url},
        data_dir=tmp_path / "cli_esp32_safe",
        test_id=tid,
    )
    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline and not esp32_sim.get_state().get("client_connected"):
        time.sleep(0.15)
    assert esp32_sim.get_state().get("client_connected"), (
        f"[E2E][{tid}] Client did not attach to LISA_ESP32_PORT={esp32_sim.serial_url}"
    )

    proc.graceful_terminate(timeout=5.0)
    time.sleep(0.3)
    cmds = esp32_sim.get_state().get("commands", [])
    assert "BUZZ,0" in cmds and "SERVO,90" in cmds, (
        f"[E2E][{tid}] Safe disconnect did not send BUZZ,0 and SERVO,90 home: {cmds}"
    )
