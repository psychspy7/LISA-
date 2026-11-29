"""Static ESP32 .ino inspector and out-of-process TCP virtual ESP32 simulator.

Can also be invoked directly as a subprocess:
    python esp32_sim.py --serial-port <p1> --ctrl-port <p2>
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional

if __package__ in (None, ""):
    _repo_root = str(Path(__file__).resolve().parents[3])
    if _repo_root not in sys.path:
        sys.path.insert(0, _repo_root)


def _ports_helpers():
    from tests.e2e.harness.ports import alloc_ports, is_port_open, wait_for_port

    return alloc_ports, is_port_open, wait_for_port


_CPP_COMMENT_RE = re.compile(r'("(?:\\.|[^"\\])*")|/\*[\s\S]*?\*/|//[^\r\n]*')


def _strip_cpp_comments(src: str) -> str:
    """Strip C/C++ `//` and `/* */` comments while preserving string literals."""
    return _CPP_COMMENT_RE.sub(lambda m: m.group(1) if m.group(1) is not None else " ", src)


@dataclass
class Esp32InoReport:
    path: Path
    exists: bool
    trig_pin: Optional[int] = None
    echo_pin: Optional[int] = None
    servo_pin: Optional[int] = None
    buzzer_pin: Optional[int] = None
    baud_rate: Optional[int] = None
    has_ready: bool = False
    has_ping_pong: bool = False
    has_servo_cmd: bool = False
    has_servo_clamp_15_165: bool = False
    has_buzz_on_off: bool = False
    has_dist_telemetry: bool = False
    errors: List[str] = field(default_factory=list)


def _extract_pin(src: str, names: List[str]) -> Optional[int]:
    for name in names:
        patterns = [
            rf"#\s*define\s+{name}\w*\s+(\d+)",
            rf"(?:const\s+|constexpr\s+)?(?:int|uint8_t|byte)\s+{name}\w*\s*=\s*(\d+)\s*;",
        ]
        for pat in patterns:
            m = re.search(pat, src, re.IGNORECASE)
            if m:
                return int(m.group(1))
    return None


def inspect_ino_firmware(ino_path: Path) -> Esp32InoReport:
    """Statically parse an Arduino `.ino` sketch for LISA ESP32 DevKit V1 contracts."""
    ino_path = Path(ino_path)
    if not ino_path.is_file():
        return Esp32InoReport(
            path=ino_path,
            exists=False,
            errors=[f"Firmware file missing: {ino_path}"],
        )

    src = ino_path.read_text(encoding="utf-8", errors="replace")
    code = _strip_cpp_comments(src)
    report = Esp32InoReport(path=ino_path, exists=True)
    report.trig_pin = _extract_pin(code, ["TRIG", "ULTRASONIC_TRIG", "PIN_TRIG"])
    report.echo_pin = _extract_pin(code, ["ECHO", "ULTRASONIC_ECHO", "PIN_ECHO"])
    report.servo_pin = _extract_pin(code, ["SERVO", "PIN_SERVO"])
    report.buzzer_pin = _extract_pin(code, ["BUZZER", "BUZZ", "PIN_BUZZER"])

    baud_m = re.search(r"Serial\.begin\s*\(\s*(\d+)\s*\)", code)
    report.baud_rate = int(baud_m.group(1)) if baud_m else None

    report.has_ready = "READY" in code
    report.has_ping_pong = ("PING" in code) and ("PONG" in code)
    report.has_servo_cmd = ("SERVO," in code) and ("OK,SERVO," in code)
    has_constrain_call = bool(re.search(r"\bconstrain\s*\([^,]+,\s*15\s*,\s*165\s*\)", code))
    has_bound_15 = bool(re.search(r"(?<![.\w])15(?:\.0+)?(?![.\w])", code))
    has_bound_165 = bool(re.search(r"(?<![.\w])165(?:\.0+)?(?![.\w])", code))
    has_clamp_op = bool(re.search(r"\b(?:constrain|min|max)\b|[<>]=?", code))
    report.has_servo_clamp_15_165 = has_constrain_call or (has_bound_15 and has_bound_165 and has_clamp_op)
    report.has_buzz_on_off = ("BUZZ,1" in code) and ("BUZZ,0" in code) and ("OK,BUZZ," in code)
    report.has_dist_telemetry = "DIST:" in code

    if report.trig_pin != 25:
        report.errors.append(f"Expected TRIG pin 25, got {report.trig_pin}")
    if report.echo_pin != 26:
        report.errors.append(f"Expected ECHO pin 26, got {report.echo_pin}")
    if report.servo_pin != 18:
        report.errors.append(f"Expected SERVO pin 18, got {report.servo_pin}")
    if report.buzzer_pin != 23:
        report.errors.append(f"Expected BUZZER pin 23, got {report.buzzer_pin}")
    if report.baud_rate != 115200:
        report.errors.append(f"Expected Serial.begin(115200), got {report.baud_rate}")
    if not report.has_ready:
        report.errors.append("Missing READY boot banner")
    if not report.has_ping_pong:
        report.errors.append("Missing PING/PONG handler")
    if not report.has_servo_cmd:
        report.errors.append("Missing SERVO,/OK,SERVO, handler")
    if not report.has_servo_clamp_15_165:
        report.errors.append("Missing [15, 165] servo angle clamp")
    if not report.has_buzz_on_off:
        report.errors.append("Missing BUZZ,1 / BUZZ,0 / OK,BUZZ, handlers")
    if not report.has_dist_telemetry:
        report.errors.append("Missing DIST: ultrasonic telemetry output")
    return report


def _run_esp32_sim_server(serial_port: int, ctrl_port: int) -> None:
    """Out-of-process virtual ESP32 TCP serial + control RPC daemon."""
    state_lock = threading.Lock()
    state: Dict[str, Any] = {
        "servo_angle": 90,
        "buzzer": False,
        "commands": [],
        "sent_lines": [],
        "client_connected": False,
        "running": True,
    }
    active_serial_clients: List[socket.socket] = []

    def send_serial_line(line: str, target_conn: Optional[socket.socket] = None) -> None:
        data = (line.rstrip("\r\n") + "\n").encode("ascii")
        with state_lock:
            state["sent_lines"].append(line.rstrip("\r\n"))
            targets = [target_conn] if target_conn is not None else list(active_serial_clients)
        for cs in targets:
            try:
                cs.sendall(data)
            except OSError:
                pass

    def handle_command(cmd_line: str) -> str:
        raw = cmd_line.strip()
        with state_lock:
            state["commands"].append(raw)
        if raw == "PING":
            return "PONG"
        if raw.startswith("SERVO,"):
            arg = raw.split(",", 1)[1].strip()
            try:
                val = float(arg)
            except ValueError:
                return "ERR,BAD_SERVO"
            if not math.isfinite(val):
                return "ERR,BAD_SERVO"
            clamped = int(round(max(15.0, min(165.0, val))))
            with state_lock:
                state["servo_angle"] = clamped
            return f"OK,SERVO,{clamped}"
        if raw == "BUZZ,1":
            with state_lock:
                state["buzzer"] = True
            return "OK,BUZZ,1"
        if raw == "BUZZ,0":
            with state_lock:
                state["buzzer"] = False
            return "OK,BUZZ,0"
        if raw.startswith("BUZZ,"):
            return "ERR,BAD_BUZZ"
        return "ERR,UNKNOWN_CMD"

    def serial_client_loop(conn: socket.socket) -> None:
        with state_lock:
            active_serial_clients.append(conn)
            state["client_connected"] = True
        try:
            conn.settimeout(0.25)
            # Emulate ESP32 boot delay after port open so pyserial's
            # SocketSerial.open() -> reset_input_buffer() finishes before READY arrives.
            time.sleep(0.05)
            if not state["running"]:
                return
            send_serial_line("READY", target_conn=conn)
            buf = b""
            while state["running"]:
                try:
                    chunk = conn.recv(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line_bytes, buf = buf.split(b"\n", 1)
                    line = line_bytes.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    reply = handle_command(line)
                    send_serial_line(reply, target_conn=conn)
        finally:
            with state_lock:
                if conn in active_serial_clients:
                    active_serial_clients.remove(conn)
                state["client_connected"] = len(active_serial_clients) > 0
            try:
                conn.close()
            except OSError:
                pass

    serial_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    serial_srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    serial_srv.bind(("127.0.0.1", serial_port))
    serial_srv.listen(8)
    serial_srv.settimeout(0.25)

    def accept_serial() -> None:
        while state["running"]:
            try:
                conn, _ = serial_srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            t = threading.Thread(target=serial_client_loop, args=(conn,), daemon=True)
            t.start()

    serial_thread = threading.Thread(target=accept_serial, daemon=True)
    serial_thread.start()

    # Bind ctrl_srv after serial_srv + accept thread are live so readiness on ctrl_port implies serial_port is ready.
    ctrl_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    ctrl_srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    ctrl_srv.bind(("127.0.0.1", ctrl_port))
    ctrl_srv.listen(8)
    ctrl_srv.settimeout(0.25)

    try:
        while state["running"]:
            try:
                cconn, _ = ctrl_srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with cconn:
                cconn.settimeout(2.0)
                raw = b""
                while b"\n" not in raw:
                    part = cconn.recv(4096)
                    if not part:
                        break
                    raw += part
                if not raw:
                    continue
                req = json.loads(raw.decode("utf-8").strip())
                op = req.get("op")
                resp: Dict[str, Any] = {"ok": True}
                if op == "state":
                    with state_lock:
                        resp["state"] = {
                            "servo_angle": state["servo_angle"],
                            "buzzer": state["buzzer"],
                            "commands": list(state["commands"]),
                            "sent_lines": list(state["sent_lines"]),
                            "client_connected": state["client_connected"],
                        }
                elif op == "inject":
                    line = str(req.get("line", ""))
                    send_serial_line(line)
                elif op == "drop":
                    with state_lock:
                        targets = list(active_serial_clients)
                        active_serial_clients.clear()
                        state["client_connected"] = False
                    for cs in targets:
                        try:
                            cs.close()
                        except OSError:
                            pass
                elif op == "shutdown":
                    state["running"] = False
                cconn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
    finally:
        state["running"] = False
        for cs in list(active_serial_clients):
            try:
                cs.close()
            except OSError:
                pass
        for s in (serial_srv, ctrl_srv):
            try:
                s.close()
            except OSError:
                pass


class VirtualEsp32Simulator:
    """Out-of-process virtual ESP32 TCP serial simulator (`socket://127.0.0.1:<port>`)."""

    def __init__(self, python_executable: Optional[str] = None) -> None:
        alloc_ports, _, _ = _ports_helpers()
        self.python_executable = python_executable or sys.executable
        self.serial_port, self.ctrl_port = alloc_ports(2)
        self._proc: Optional[subprocess.Popen[bytes]] = None

    @property
    def serial_url(self) -> str:
        return f"socket://127.0.0.1:{self.serial_port}"

    def start(self, timeout: float = 12.0) -> "VirtualEsp32Simulator":
        _, is_port_open, _ = _ports_helpers()
        cmd = [
            self.python_executable,
            str(Path(__file__).resolve()),
            "--serial-port",
            str(self.serial_port),
            "--ctrl-port",
            str(self.ctrl_port),
        ]
        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        deadline = time.monotonic() + timeout
        ctrl_ready = False
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                break
            if is_port_open("127.0.0.1", self.ctrl_port, timeout=0.15):
                ctrl_ready = True
                break
            time.sleep(0.05)

        if not ctrl_ready:
            polled = self._proc.poll()
            if polled is None:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            err_msg = ""
            try:
                _, err_bytes = self._proc.communicate(timeout=2.0)
                err_msg = err_bytes.decode("utf-8", errors="replace").strip()
            except Exception:
                if self._proc.stderr is not None:
                    try:
                        err_msg = self._proc.stderr.read().decode("utf-8", errors="replace").strip()
                    except Exception:
                        pass
            self.stop()
            raise RuntimeError(
                f"VirtualEsp32Simulator failed to bind TCP ports "
                f"(serial_port={self.serial_port}, ctrl_port={self.ctrl_port}, "
                f"ctrl_ready={ctrl_ready}, returncode={polled}): {err_msg}"
            )
        return self

    def _rpc(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        with socket.create_connection(("127.0.0.1", self.ctrl_port), timeout=2.0) as sock:
            sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
            buf = b""
            while b"\n" not in buf:
                part = sock.recv(4096)
                if not part:
                    break
                buf += part
            return json.loads(buf.decode("utf-8").strip()) if buf else {}

    def get_state(self) -> Dict[str, Any]:
        return dict(self._rpc({"op": "state"}).get("state", {}))

    def inject_line(self, line: str) -> None:
        self._rpc({"op": "inject", "line": line})

    def inject_distance(self, cm: float) -> None:
        self.inject_line(f"DIST:{cm}")

    def drop_clients(self) -> None:
        self._rpc({"op": "drop"})

    def stop(self) -> None:
        if self._proc is not None:
            if self._proc.poll() is None:
                try:
                    self._rpc({"op": "shutdown"})
                except Exception:
                    pass
                try:
                    self._proc.wait(timeout=2.0)
                except Exception:
                    self._proc.kill()
                    self._proc.wait(timeout=2.0)
            for pipe in (self._proc.stdout, self._proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except Exception:
                        pass
            self._proc = None

    def __enter__(self) -> "VirtualEsp32Simulator":
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--serial-port", type=int, required=True)
    parser.add_argument("--ctrl-port", type=int, required=True)
    args = parser.parse_args()
    _run_esp32_sim_server(args.serial_port, args.ctrl_port)
