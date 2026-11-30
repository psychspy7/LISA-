"""LISA Desktop Client entrypoint (`lisa-client` / `lisa-app` / `python -m lisa_client`).

Supports both:
- Thin client mode (`--backend-url <url>`): connects to local or remote LISA server
- Supervised local mode (`python -m lisa_client.app --port <p>`): launches bundled
  `lisa_server` as a Job-Object-bound child process (zero orphan processes on exit)
  while serving the lightweight PySide6 + PixiJS desktop companion UI.
"""
from __future__ import annotations

import argparse
from collections.abc import Sequence
import logging
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
from typing import Any

from lisa_client import __version__
from lisa_client.auth_store import AuthSessionStore
from lisa_client.backend_client import BackendBridge
from lisa_client.config import load_client_config
from lisa_client.hardware.esp32_serial import ESP32SerialManager

logger = logging.getLogger(__name__)


def _bind_child_to_job(proc: subprocess.Popen[Any]) -> Any:
    """Attach subprocess to a Windows Job Object with KILL_ON_JOB_CLOSE (no orphans)."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [(f"f{i}", ctypes.c_uint64) for i in range(6)]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = 0x00002000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
        kernel32.AssignProcessToJobObject(job, int(proc._handle))
        return job
    except Exception:
        return None


def _is_port_available(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def _start_supervised_server(port: int, data_dir: Path, *, interactive: bool = False) -> tuple[subprocess.Popen[Any], Any]:
    """Start local `python -m lisa_server` child process and wait for /api/v1/health."""
    if not _is_port_available("127.0.0.1", port):
        raise RuntimeError(f"Port {port} is already in use on 127.0.0.1")

    srv_data = data_dir / "server_data"
    srv_data.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        "-m",
        "lisa_server",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--data-dir",
        str(srv_data),
    ]
    child_env = dict(os.environ)
    if interactive and sys.platform == "win32":
        child_env.setdefault("LISA_TTS_PROVIDER", "sapi5")
    proc = subprocess.Popen(
        cmd,
        env=child_env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    job = _bind_child_to_job(proc)

    import httpx

    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            err_txt = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
            raise RuntimeError(f"Supervised lisa_server exited ({proc.returncode}): {err_txt[-300:]}")
        try:
            r = httpx.get(f"http://127.0.0.1:{port}/api/v1/health", timeout=0.6)
            if r.status_code == 200:
                return proc, job
        except Exception:
            pass
        time.sleep(0.15)
    return proc, job


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lisa-client",
        description="LISA (Kitty Corp) Windows desktop companion client.",
    )
    parser.add_argument("--version", action="version", version=f"lisa-client {__version__}")
    parser.add_argument("--backend-url", default="", help="Remote or local LISA backend URL")
    parser.add_argument("--data-dir", default="", help="Client non-secret config/cache directory")
    parser.add_argument("--port", type=int, default=0, help="Launch bundled local server on port")
    parser.add_argument("--pet", action="store_true", help="Run in desktop-pet frameless always-on-top mode")
    parser.add_argument("--fullscreen", action="store_true", help="Launch fullscreen stage")
    parser.add_argument("--debug", action="store_true", help="Verbose logging")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        stream=sys.stdout,
    )

    headless = os.environ.get("LISA_HEADLESS", "") == "1"
    data_dir = Path(args.data_dir or os.environ.get("LISA_DATA_DIR") or (Path.home() / ".lisa_client"))
    data_dir.mkdir(parents=True, exist_ok=True)

    url_override = args.backend_url or os.environ.get("LISA_BACKEND_URL") or ""
    srv_proc: subprocess.Popen[Any] | None = None
    _srv_job: Any = None

    # Supervised local server mode (`lisa-app` / `--port`)
    if args.port and not url_override:
        try:
            srv_proc, _srv_job = _start_supervised_server(args.port, data_dir, interactive=not headless)
            url_override = f"http://127.0.0.1:{args.port}"
        except Exception as exc:
            sys.stderr.write(f"Could not start local server on port {args.port}: {exc}\n")
            return 1

    cfg = load_client_config(data_dir, backend_url_override=url_override or None)
    auth_store = AuthSessionStore(data_dir)

    bridge_ref: list[BackendBridge | None] = [None]
    esp32 = ESP32SerialManager(
        on_distance=lambda cm: bridge_ref[0].send_distance(cm) if bridge_ref[0] else None
    )
    esp32_port = os.environ.get("LISA_ESP32_PORT") or cfg.esp32_port
    if esp32_port:
        esp32.connect(esp32_port, baud=cfg.esp32_baud)

    bridge = BackendBridge(
        backend_url=url_override or cfg.backend_url,
        auth_store=auth_store,
        esp32=esp32,
        reconnect_min_s=cfg.ws_reconnect_min_s,
        reconnect_max_s=cfg.ws_reconnect_max_s,
    )
    bridge_ref[0] = bridge
    bridge.start()

    def _cleanup() -> None:
        esp32.disconnect()
        bridge.stop()
        if srv_proc and srv_proc.poll() is None:
            srv_proc.terminate()
            try:
                srv_proc.wait(timeout=3.0)
            except Exception:
                srv_proc.kill()

    def _sig_handler(_signum: int, _frame: Any) -> None:
        _cleanup()
        raise SystemExit(0)

    import atexit

    atexit.register(_cleanup)
    signal.signal(signal.SIGTERM, _sig_handler)
    signal.signal(signal.SIGINT, _sig_handler)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, _sig_handler)

    try:
        if headless:
            # Lightweight headless desktop runtime for E2E & CI (avoids spawning heavyweight GPU renderer)
            logger.info("LISA client running in headless mode (backend=%s)", url_override or cfg.backend_url)
            while True:
                time.sleep(0.2)
        else:
            from PySide6.QtWidgets import QApplication
            from lisa_client.ui.main_window import LisaMainWindow

            qt_app = QApplication.instance() or QApplication(sys.argv)
            win = LisaMainWindow(
                backend_url=url_override or cfg.backend_url,
                beta_url=os.environ.get("LISA_BETA_API_URL") or cfg.beta_api_url,
                pet_mode=bool(args.pet or cfg.pet_mode),
                always_on_top=bool(cfg.always_on_top),
                fullscreen=bool(args.fullscreen or cfg.fullscreen),
                headless=False,
                token=auth_store.token,
            )
            _ = win
            return int(qt_app.exec())
    except KeyboardInterrupt:
        return 0
    finally:
        _cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
