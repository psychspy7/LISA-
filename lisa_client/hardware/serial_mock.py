"""Deterministic in-process virtual ESP32 DevKit V1 serial stream."""
from __future__ import annotations

from collections import deque
import math
import threading

from lisa_protocol.config import clamp_servo_angle


class VirtualSerialTransport:
    """In-memory file-like serial mock matching the real esp32_lisa.ino contract."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rx_lines: deque[bytes] = deque([b"READY\n"])
        self._closed = False
        self.servo_angle = 90
        self.buzzer_on = False
        self.command_log: list[str] = []
        self.is_open = True

    def write(self, data: bytes) -> int:
        if self._closed:
            raise OSError("Virtual serial port closed")
        text = data.decode("utf-8", errors="replace")
        for line in text.splitlines():
            cmd = line.strip()
            if not cmd:
                continue
            with self._lock:
                self.command_log.append(cmd)
                if cmd == "PING":
                    self._rx_lines.append(b"PONG\n")
                elif cmd.startswith("SERVO,"):
                    raw = cmd.split(",", 1)[1].strip()
                    try:
                        val = float(raw)
                        if not math.isfinite(val):
                            raise ValueError("non-finite")
                        clamped = clamp_servo_angle(val)
                        self.servo_angle = clamped
                        self._rx_lines.append(f"OK,SERVO,{clamped}\n".encode("ascii"))
                    except ValueError:
                        self._rx_lines.append(b"ERR,BAD_SERVO\n")
                elif cmd == "BUZZ,1":
                    self.buzzer_on = True
                    self._rx_lines.append(b"OK,BUZZ,1\n")
                elif cmd == "BUZZ,0":
                    self.buzzer_on = False
                    self._rx_lines.append(b"OK,BUZZ,0\n")
                elif cmd.startswith("BUZZ,"):
                    self._rx_lines.append(b"ERR,BAD_BUZZ\n")
                else:
                    self._rx_lines.append(b"ERR,UNKNOWN_CMD\n")
        return len(data)

    def inject_distance(self, cm: float) -> None:
        with self._lock:
            self._rx_lines.append(f"DIST:{cm:.1f}\n".encode("ascii"))

    def inject_line(self, line: str) -> None:
        with self._lock:
            self._rx_lines.append((line.rstrip("\r\n") + "\n").encode("ascii"))

    def readline(self) -> bytes:
        with self._lock:
            if self._rx_lines:
                return self._rx_lines.popleft()
        return b""

    def flush(self) -> None:
        return None

    def reset_input_buffer(self) -> None:
        return None

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self.is_open = False
