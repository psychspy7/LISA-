"""Self-verification tests for the E2E harness (must pass 100% immediately)."""

from __future__ import annotations

import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import struct
import sys
import threading
import time

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import pytest

from tests.e2e.harness import (
    EdgeCDPStageDriver,
    HttpClient,
    OccupiedPort,
    StaticStageServer,
    VirtualEsp32Simulator,
    WsClient,
    WsHandshakeError,
    alloc_port,
    alloc_ports,
    check_chroma_fringe,
    check_dark_burgundy_stage,
    generate_silence_pcm16,
    generate_speech_burst_pcm16,
    inspect_ino_firmware,
    is_port_open,
    is_valid_wav,
    make_isolated_env,
    pcm16_to_wav_bytes,
    spawn_process,
    wait_for_port,
    wav_duration_ms,
)


pytestmark = pytest.mark.selfcheck


def test_selfcheck_ports_allocator_and_occupied_port() -> None:
    p = alloc_port()
    assert 1024 <= p <= 65535
    assert not is_port_open("127.0.0.1", p, timeout=0.1)

    p1, p2, p3 = alloc_ports(3)
    assert len({p1, p2, p3}) == 3

    with OccupiedPort("127.0.0.1") as occ:
        assert wait_for_port("127.0.0.1", occ.port, timeout=2.0)
        assert is_port_open("127.0.0.1", occ.port, timeout=0.2)


def test_selfcheck_process_runner_working_set_and_cleanup(tmp_path: Path) -> None:
    env = make_isolated_env(tmp_path / "iso", port=18999)
    assert env["QT_SCALE_FACTOR"] == "1"
    assert env["LISA_PORT"] == "18999"

    proc = spawn_process(
        [sys.executable, "-c", "import time; print('alive', flush=True); time.sleep(10)"],
        cwd=tmp_path,
        env=env,
        log_dir=tmp_path / "logs",
        name="sleeper",
    )
    try:
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and "alive" not in proc.stdout_text:
            time.sleep(0.05)
        assert proc.is_alive()
        rss_bytes = proc.working_set_bytes(include_children=True)
        assert rss_bytes > 1_000_000, f"Expected positive OS working set bytes, got {rss_bytes}"
        assert "alive" in proc.stdout_text
    finally:
        proc.terminate()
    assert not proc.is_alive()


def test_selfcheck_http_and_rfc6455_ws_client() -> None:
    # 1. Local HTTP echo/status server
    class _HttpHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            body = json.dumps({"ok": True, "path": self.path}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            data = self.rfile.read(length)
            self.send_response(403)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

    http_srv = ThreadingHTTPServer(("127.0.0.1", 0), _HttpHandler)
    http_port = http_srv.server_address[1]
    t_http = threading.Thread(target=http_srv.serve_forever, daemon=True)
    t_http.start()

    # 2. Local pure-stdlib RFC6455 echo server
    ws_port = alloc_port()
    ws_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    ws_sock.bind(("127.0.0.1", ws_port))
    ws_sock.listen(4)
    ws_stop = threading.Event()

    def _ws_server_loop() -> None:
        ws_guid = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
        while not ws_stop.is_set():
            ws_sock.settimeout(0.2)
            try:
                conn, _ = ws_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                raw = b""
                while b"\r\n\r\n" not in raw:
                    c = conn.recv(4096)
                    if not c:
                        break
                    raw += c
                head = raw.decode("latin-1")
                if "reject=1" in head:
                    conn.sendall(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 4\r\n\r\nNope")
                    continue
                key = ""
                for line in head.split("\r\n"):
                    if line.lower().startswith("sec-websocket-key:"):
                        key = line.split(":", 1)[1].strip()
                accept = base64.b64encode(hashlib.sha1((key + ws_guid).encode("ascii")).digest()).decode("ascii")
                conn.sendall(
                    (
                        "HTTP/1.1 101 Switching Protocols\r\n"
                        "Upgrade: websocket\r\n"
                        "Connection: Upgrade\r\n"
                        f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                    ).encode("ascii")
                )
                # Read one client frame and echo it back
                b1, b2 = conn.recv(2)
                opcode = b1 & 0x0F
                masked = bool(b2 & 0x80)
                ln = b2 & 0x7F
                mask = conn.recv(4) if masked else b""
                data = conn.recv(ln)
                if masked:
                    data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
                out = bytes([0x80 | opcode, len(data)]) + data
                conn.sendall(out)

    t_ws = threading.Thread(target=_ws_server_loop, daemon=True)
    t_ws.start()

    try:
        hc = HttpClient(f"http://127.0.0.1:{http_port}")
        r_get = hc.get("/api/v1/ping")
        assert r_get.status == 200
        assert r_get.json() == {"ok": True, "path": "/api/v1/ping"}

        r_post = hc.post("/api/v1/deny", {"secret": "x"})
        assert r_post.status == 403
        assert r_post.json() == {"secret": "x"}

        with WsClient.connect(f"ws://127.0.0.1:{ws_port}/ws") as ws:
            ws.send_json({"hello": "lisa"})
            echo = ws.recv_json(timeout=2.0)
            assert echo == {"hello": "lisa"}

        with pytest.raises(WsHandshakeError) as exc_info:
            WsClient.connect(f"ws://127.0.0.1:{ws_port}/ws?reject=1")
        assert exc_info.value.status == 401
    finally:
        ws_stop.set()
        ws_sock.close()
        http_srv.shutdown()
        http_srv.server_close()


def test_selfcheck_stage_driver_webgl_and_pixels(tmp_path: Path) -> None:
    web_dir = tmp_path / "web"
    web_dir.mkdir(parents=True, exist_ok=True)
    html = """<!doctype html>
<html>
<head><meta charset="utf-8"><style>
html, body {
  margin: 0; padding: 0; width: 100%; height: 100%; overflow: hidden;
  background: radial-gradient(circle at 50% 45%, #6b1028 0%, #08060a 65%);
}
canvas { display: block; width: 400px; height: 400px; margin: 250px auto 0 auto; }
</style></head>
<body>
<canvas id="glc" width="400" height="400"></canvas>
<script>
const canvas = document.getElementById('glc');
const gl = canvas.getContext('webgl2') || canvas.getContext('webgl');
let glOk = false;
if (gl) {
  gl.clearColor(0.42, 0.06, 0.16, 1.0);
  gl.clear(gl.COLOR_BUFFER_BIT);
  glOk = true;
}
window.AvatarEngine = {
  getDebugState() {
    return {
      glOk,
      zoom: 1.0,
      targetZoom: 1.0,
      blinkPhase: 0.0,
      mouthOpen: 0.0,
      mouthForm: 0.0,
      emotion: 'neutral',
      gesture: 'none',
      headTilt: 0.0,
      state: 'idle',
      frameCount: 12
    };
  }
};
</script>
</body>
</html>"""
    (web_dir / "index.html").write_text(html, encoding="utf-8")

    with StaticStageServer(web_dir) as srv:
        with EdgeCDPStageDriver(work_dir=tmp_path / "cdp", width=1440, height=900) as drv:
            drv.enable_external_network_block()
            drv.navigate(f"{srv.base_url}/index.html")
            dbg = drv.evaluate("window.AvatarEngine.getDebugState()")
            assert dbg["glOk"] is True
            assert dbg["state"] == "idle"
            assert drv.external_requests == []
            assert drv.js_exceptions == []

            shot = drv.capture_screenshot()
            assert shot.size == (1440, 900)
            stage_audit = check_dark_burgundy_stage(shot)
            assert stage_audit["is_dark_base"], f"Expected dark #08060a corners, got {stage_audit}"
            assert stage_audit["has_burgundy_ambience"], f"Expected burgundy ambience, got {stage_audit}"

    # Verify chroma fringe check passes on clean sprite and flags green halo sprite
    from PIL import Image

    clean_img = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
    for x in range(8, 24):
        for y in range(8, 24):
            clean_img.putpixel((x, y), (140, 24, 52, 255))
    assert check_chroma_fringe(clean_img)["passed"] is True

    fringe_img = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
    for x in range(8, 24):
        for y in range(8, 24):
            fringe_img.putpixel((x, y), (20, 220, 40, 128))
    assert check_chroma_fringe(fringe_img)["passed"] is False


def test_selfcheck_esp32_simulator_and_ino_parser(tmp_path: Path) -> None:
    # 1. Synthetic valid .ino parser check
    ino_file = tmp_path / "esp32_test.ino"
    ino_file.write_text(
        """
#define TRIG_PIN 25
#define ECHO_PIN 26
#define SERVO_PIN 18
#define BUZZER_PIN 23
void setup() {
  Serial.begin(115200);
  Serial.println("READY");
}
void loop() {
  String cmd = Serial.readStringUntil('\n');
  if (cmd == "PING") Serial.println("PONG");
  if (cmd.startsWith("SERVO,")) {
    int angle = constrain(cmd.substring(6).toInt(), 15, 165);
    Serial.print("OK,SERVO,");
    Serial.println(angle);
  }
  if (cmd == "BUZZ,1") Serial.println("OK,BUZZ,1");
  if (cmd == "BUZZ,0") Serial.println("OK,BUZZ,0");
  Serial.print("DIST:");
  Serial.println(50.0);
}
""",
        encoding="utf-8",
    )
    report = inspect_ino_firmware(ino_file)
    assert report.exists and not report.errors, f"Unexpected ino errors: {report.errors}"

    # 2. Out-of-process virtual ESP32 TCP simulator
    with VirtualEsp32Simulator(python_executable=sys.executable) as sim:
        with socket.create_connection(("127.0.0.1", sim.serial_port), timeout=2.0) as sock:
            sock.settimeout(2.0)
            f = sock.makefile("r", encoding="utf-8")
            assert f.readline().strip() == "READY"

            sock.sendall(b"PING\n")
            assert f.readline().strip() == "PONG"

            sock.sendall(b"SERVO,200\n")
            assert f.readline().strip() == "OK,SERVO,165"

            sock.sendall(b"SERVO,3\n")
            assert f.readline().strip() == "OK,SERVO,15"

            sock.sendall(b"BUZZ,1\n")
            assert f.readline().strip() == "OK,BUZZ,1"

            sock.sendall(b"BUZZ,0\n")
            assert f.readline().strip() == "OK,BUZZ,0"

            sim.inject_distance(42.5)
            assert f.readline().strip() == "DIST:42.5"

            st = sim.get_state()
            assert st["servo_angle"] == 15
            assert st["buzzer"] is False
            assert "PING" in st["commands"]

        # Optional pyserial serial_for_url verification
        serial = pytest.importorskip("serial")
        ser = serial.serial_for_url(sim.serial_url, baudrate=115200, timeout=2.0)
        try:
            assert ser.readline().decode("utf-8").strip() == "READY"
            ser.write(b"PING\n")
            assert ser.readline().decode("utf-8").strip() == "PONG"
            ser.write(b"SERVO,90\n")
            assert ser.readline().decode("utf-8").strip() == "OK,SERVO,90"
        finally:
            ser.close()


def test_selfcheck_audio_gen_cough_vs_bargein() -> None:
    cough = generate_speech_burst_pcm16(duration_ms=200)
    silence = generate_silence_pcm16(duration_ms=200)
    barge_in = generate_speech_burst_pcm16(duration_ms=550)

    assert len(cough) == 16000 * 0.2 * 2
    assert len(silence) == 16000 * 0.2 * 2
    assert len(barge_in) == 16000 * 0.55 * 2

    wav_bytes = pcm16_to_wav_bytes(barge_in, sample_rate=16000)
    assert is_valid_wav(wav_bytes)
    assert abs(wav_duration_ms(wav_bytes) - 550.0) < 2.0
