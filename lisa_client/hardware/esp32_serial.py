"""Thread-safe pyserial bridge for ESP32 DevKit V1 (hardware + socket:// mock).

Enforces:
- Windows CP210x DTR/RTS reset guard (`rtscts=False`, `dsrdtr=False`, `dtr=False`, `rts=False`)
- Strict `DIST:<cm>` parsing (`[2.0, 400.0]`), ignoring echoed ACKs (`OK,SERVO,...`, `OK,BUZZ,...`)
- Bounded command validation via `validate_esp32_command()`
- Safe failsafe shutdown (`BUZZ,0` + `SERVO,90` home) on disconnect
"""
from __future__ import annotations

from collections.abc import Callable
import logging
import math
import re
import threading
import time
from typing import Any

from lisa_protocol.config import (
    DIST_MAX_CM,
    DIST_MIN_CM,
    ESP32_BAUD,
    SERVO_HOME_ANGLE,
    validate_esp32_command,
)

try:
    import serial
except ImportError:  # pragma: no cover
    serial = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

_STRICT_DIST_RE = re.compile(r"^DIST\s*:\s*(-?\d+(?:\.\d+)?)$", re.IGNORECASE)


def parse_distance_line(line: str) -> float | None:
    """Strictly parse `DIST:<cm>` lines; reject ACKs, errors, and out-of-range values."""
    if not isinstance(line, str):
        return None
    text = line.strip()
    if not text or len(text) > 64:
        return None
    upper = text.upper()
    if upper.startswith(("OK", "ERR", "SERVO", "BUZZ", "READY", "PONG")):
        return None
    match = _STRICT_DIST_RE.match(text)
    if not match:
        return None
    try:
        cm = float(match.group(1))
    except ValueError:
        return None
    if not math.isfinite(cm) or cm < DIST_MIN_CM or cm > DIST_MAX_CM:
        return None
    return round(cm, 1)


class ESP32SerialManager:
    """Manages connection to a physical ESP32 COM port or socket:// virtual serial port."""

    def __init__(
        self,
        *,
        on_distance: Callable[[float], None] | None = None,
        transport_factory: Callable[[str, int], Any] | None = None,
    ) -> None:
        self._on_distance = on_distance
        self._transport_factory = transport_factory
        self._lock = threading.RLock()
        self._conn: Any = None
        self._stop = threading.Event()
        self._reader: threading.Thread | None = None
        self._port = ""
        self._baud = ESP32_BAUD
        self.connected = False

    def _open_transport(self, port: str, baud: int) -> Any:
        if self._transport_factory is not None:
            return self._transport_factory(port, baud)
        if serial is None:
            raise RuntimeError("pyserial is not installed")
        if "://" in port:
            conn = serial.serial_for_url(port, do_not_open=True)
            conn.baudrate = baud
            conn.timeout = 0.25
            conn.write_timeout = 1.0
            conn.open()
            try:
                conn.reset_input_buffer()
            except Exception:
                pass
            return conn
        conn = serial.Serial(
            port=None,
            baudrate=baud,
            timeout=0.25,
            write_timeout=1.0,
            rtscts=False,
            dsrdtr=False,
            xonxoff=False,
        )
        conn.port = port
        conn.dtr = False
        conn.rts = False
        conn.open()
        return conn

    def connect(self, port: str, baud: int = ESP32_BAUD) -> bool:
        clean_port = (port or "").strip()
        if not clean_port:
            return False
        self.disconnect()
        with self._lock:
            self._port = clean_port
            self._baud = int(baud)
            self._stop.clear()
            try:
                self._conn = self._open_transport(clean_port, self._baud)
                self.connected = True
                self._reader = threading.Thread(target=self._read_loop, daemon=True, name="lisa-esp32-rx")
                self._reader.start()
                logger.info("ESP32 connected on %s", clean_port)
                return True
            except Exception as exc:
                self._conn = None
                self.connected = False
                logger.warning("ESP32 connection to %s failed: %s", clean_port, exc)
                return False

    def send_command(self, cmd: str) -> bool:
        try:
            clean = validate_esp32_command(cmd, allow_ping=True)
        except ValueError as exc:
            logger.warning("Rejected invalid ESP32 command %r: %s", cmd, exc)
            return False
        with self._lock:
            if not self._conn or not self.connected:
                return False
            try:
                self._conn.write((clean + "\n").encode("ascii"))
                self._conn.flush()
                return True
            except Exception as exc:
                logger.warning("ESP32 write error: %s", exc)
                self._close_conn_unsafe()
                return False

    def _close_conn_unsafe(self) -> None:
        self.connected = False
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def _read_loop(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                conn = self._conn
            if conn is None:
                break
            try:
                raw = conn.readline()
                if not raw:
                    # Handle EOF on socket:// if peer closed cleanly
                    if "://" in self._port:
                        sock = getattr(conn, "_socket", None)
                        if sock is None:
                            break
                    time.sleep(0.02)
                    continue
                line = raw.decode("utf-8", errors="ignore").strip()
                if not line:
                    continue
                cm = parse_distance_line(line)
                if cm is not None and self._on_distance is not None:
                    self._on_distance(cm)
            except Exception as exc:
                if not self._stop.is_set():
                    logger.warning("ESP32 serial stream interrupted: %s", exc)
                with self._lock:
                    self._close_conn_unsafe()
                break

    def disconnect(self) -> None:
        """Send failsafe BUZZ,0 + SERVO,90 home before closing port cleanly."""
        self._stop.set()
        with self._lock:
            conn = self._conn
            if conn is not None:
                for cmd in ("BUZZ,0\n", f"SERVO,{SERVO_HOME_ANGLE}\n"):
                    try:
                        conn.write(cmd.encode("ascii"))
                    except Exception:
                        break
                try:
                    conn.flush()
                    time.sleep(0.05)
                except Exception:
                    pass
                self._close_conn_unsafe()
            else:
                self.connected = False
