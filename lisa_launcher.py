"""Unified single-click launcher for LISA V1.0.2 Desktop (.exe / macOS .app).

Automatically boots the unified FastAPI + WebSocket + KITTY AI backend in-process
(zero terminal setup required for end users) and opens the Qt/PixiJS flagship stage.
Hardware (ESP32) remains disabled/optional unless explicitly configured via env/settings.
"""
from __future__ import annotations

import argparse
from collections.abc import Sequence
import json
import os
from pathlib import Path
import socket
import sys
import threading
import time
import urllib.request

import uvicorn

# Ensure bundled root is importable cleanly inside PyInstaller frozen builds
_BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
if str(_BASE_DIR) not in sys.path:
    sys.path.insert(0, str(_BASE_DIR))
_SHARED_DIR = _BASE_DIR / "shared"
if _SHARED_DIR.is_dir() and str(_SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(_SHARED_DIR))

from lisa_client import __version__  # noqa: E402
from lisa_client.auth_store import AuthSessionStore  # noqa: E402
from lisa_client.backend_client import BackendBridge  # noqa: E402
from lisa_client.config import load_client_config  # noqa: E402
from lisa_client.hardware.esp32_serial import ESP32SerialManager  # noqa: E402
from lisa_server.main import create_app  # noqa: E402


def _pick_port(preferred: int = 8765) -> int:
    for candidate in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", candidate))
                return int(s.getsockname()[1])
            except OSError:
                continue
    raise RuntimeError("No free localhost TCP port available for LISA backend.")


def _wait_health(base_url: str, timeout_s: float = 10.0) -> dict | None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/api/v1/health", timeout=1.0) as resp:
                if resp.status == 200:
                    return json.loads(resp.read().decode("utf-8"))
        except Exception:
            time.sleep(0.03)
    return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LISA V1.0.2 — KITTY CORP Desktop Companion")
    parser.add_argument("--backend-url", default=None, help="Connect to remote/existing backend URL instead of starting embedded backend")
    parser.add_argument("--port", type=int, default=8765, help="Preferred local backend port")
    parser.add_argument("--data-dir", default=None, help="Override LISA data directory")
    parser.add_argument("--pet", action="store_true", help="Compact floating companion mode")
    parser.add_argument("--fullscreen", action="store_true", help="Fullscreen immersive mode")
    parser.add_argument("--smoke-test", action="store_true", help="Boot unified backend + verify /api/v1/health + exit 0 (CI/packaging check)")
    args = parser.parse_args(argv)

    data_dir = Path(args.data_dir or os.environ.get("LISA_DATA_DIR") or (Path.home() / ".lisa_v1"))
    data_dir.mkdir(parents=True, exist_ok=True)
    server_data_dir = data_dir / "server_data"
    server_data_dir.mkdir(parents=True, exist_ok=True)

    backend_url = (args.backend_url or os.environ.get("LISA_BACKEND_URL") or "").strip().rstrip("/")
    embedded_server: uvicorn.Server | None = None

    if not backend_url:
        port = _pick_port(args.port)
        fastapi_app = create_app(data_dir=server_data_dir)
        uv_cfg = uvicorn.Config(fastapi_app, host="127.0.0.1", port=port, log_level="warning")
        embedded_server = uvicorn.Server(uv_cfg)
        srv_thread = threading.Thread(target=embedded_server.run, daemon=True)
        srv_thread.start()
        backend_url = f"http://127.0.0.1:{port}"
        health = _wait_health(backend_url, timeout_s=12.0)
        if not health or health.get("status") != "ok":
            sys.stderr.write(f"Failed to start embedded LISA V1.0.2 backend on {backend_url}\n")
            return 1
        if args.smoke_test:
            print(json.dumps({"ok": True, "version": __version__, "backend_url": backend_url, "health": health}))
            embedded_server.should_exit = True
            return 0
    elif args.smoke_test:
        health = _wait_health(backend_url, timeout_s=5.0)
        print(json.dumps({"ok": bool(health), "version": __version__, "backend_url": backend_url, "health": health}))
        return 0 if health else 1

    cfg = load_client_config(data_dir, backend_url_override=backend_url)
    auth_store = AuthSessionStore(data_dir)

    bridge_ref: list[BackendBridge | None] = [None]
    esp32 = ESP32SerialManager(
        on_distance=lambda cm: bridge_ref[0].send_distance(cm) if bridge_ref[0] else None
    )
    esp32_port = os.environ.get("LISA_ESP32_PORT") or cfg.esp32_port
    if esp32_port:
        esp32.connect(esp32_port, baud=cfg.esp32_baud)

    bridge = BackendBridge(
        backend_url=backend_url,
        auth_store=auth_store,
        esp32=esp32,
        reconnect_min_s=cfg.ws_reconnect_min_s,
        reconnect_max_s=cfg.ws_reconnect_max_s,
    )
    bridge_ref[0] = bridge
    bridge.start()

    try:
        from PySide6.QtWidgets import QApplication
        from lisa_client.ui.main_window import LisaMainWindow

        qt_app = QApplication.instance() or QApplication(sys.argv)
        win = LisaMainWindow(
            backend_url=backend_url,
            beta_url=os.environ.get("LISA_BETA_API_URL") or cfg.beta_api_url,
            pet_mode=bool(args.pet or cfg.pet_mode),
            always_on_top=bool(cfg.always_on_top),
            fullscreen=bool(args.fullscreen or cfg.fullscreen),
            headless=False,
            token=auth_store.token,
        )
        _ = win
        return int(qt_app.exec())
    finally:
        esp32.disconnect()
        bridge.stop()
        if embedded_server is not None:
            embedded_server.should_exit = True


if __name__ == "__main__":
    raise SystemExit(main())
