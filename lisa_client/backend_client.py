"""Background WebSocket/HTTPS backend bridge for LISA desktop client.

Handles:
- Automatic exponential-backoff reconnection without crashing when backend is offline
- Forwarding ESP32 proximity telemetry when connected
- Dispatching owner-authorized hardware commands to local ESP32SerialManager
- Strict zero-secret isolation (never reads/persists AI API keys)
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
from typing import Any
from urllib.parse import urlparse

from lisa_client import __version__
from lisa_client.auth_store import AuthSessionStore
from lisa_client.hardware.esp32_serial import ESP32SerialManager

logger = logging.getLogger(__name__)


def _to_ws_url(backend_url: str, token: str | None = None) -> str | None:
    try:
        parsed = urlparse((backend_url or "").strip())
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return None
        ws_scheme = "wss" if parsed.scheme == "https" else "ws"
        base = f"{ws_scheme}://{parsed.netloc}/ws/v1/dialog"
        if token:
            return f"{base}?token={token}"
        return base
    except Exception:
        return None


class BackendBridge:
    """Runs an async WS client on a daemon thread so desktop shell stays responsive offline."""

    def __init__(
        self,
        *,
        backend_url: str,
        auth_store: AuthSessionStore,
        esp32: ESP32SerialManager | None = None,
        reconnect_min_s: float = 0.5,
        reconnect_max_s: float = 15.0,
    ) -> None:
        self._backend_url = backend_url
        self._auth_store = auth_store
        self._esp32 = esp32
        self._reconnect_min_s = max(0.2, float(reconnect_min_s))
        self._reconnect_max_s = max(self._reconnect_min_s, float(reconnect_max_s))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ws: Any = None
        self.connected = False
        self.role = "visitor"

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run_thread, daemon=True, name="lisa-ws-bridge")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._loop and self._ws:
            try:
                asyncio.run_coroutine_threadsafe(self._ws.close(), self._loop)
            except Exception:
                pass

    def send_distance(self, distance_cm: float) -> None:
        logger.info("ESP32 distance_cm=%.1f -> esp32_telemetry", float(distance_cm))
        if not self.connected or not self._loop or not self._ws:
            return
        payload = json.dumps({"type": "esp32_telemetry", "distance_cm": float(distance_cm)})
        try:
            asyncio.run_coroutine_threadsafe(self._ws.send(payload), self._loop)
        except Exception:
            pass

    def _run_thread(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._connect_loop())
        except Exception as exc:
            logger.debug("Backend bridge exited: %s", exc)
        finally:
            loop.close()

    async def _connect_loop(self) -> None:
        import httpx
        import websockets

        backoff = self._reconnect_min_s
        while not self._stop.is_set():
            token = self._auth_store.token
            # Auto-obtain a restricted visitor session if no token yet & backend reachable
            ws_base = _to_ws_url(self._backend_url)
            if ws_base is None:
                logger.warning("Invalid backend_url %r; resting offline.", self._backend_url)
                await asyncio.sleep(2.0)
                continue

            if not token:
                try:
                    async with httpx.AsyncClient(timeout=2.0) as client:
                        resp = await client.post(
                            f"{self._backend_url.rstrip('/')}/api/v1/auth/login",
                            json={"role": "visitor"},
                        )
                        if resp.status_code == 200:
                            data = resp.json()
                            token = data.get("token")
                            if token:
                                self._auth_store.set_session(token, data.get("role", "visitor"))
                except Exception:
                    pass

            ws_url = _to_ws_url(self._backend_url, token)
            if not ws_url:
                await asyncio.sleep(backoff)
                continue

            try:
                async with websockets.connect(ws_url, open_timeout=3.0, close_timeout=2.0) as ws:
                    self._ws = ws
                    self.connected = True
                    backoff = self._reconnect_min_s
                    await ws.send(
                        json.dumps(
                            {
                                "type": "hello",
                                "client_version": __version__,
                                "capabilities": {
                                    "audio": True,
                                    "camera_consent": False,
                                    "esp32": bool(self._esp32 and self._esp32.connected),
                                },
                            }
                        )
                    )
                    logger.info("Connected to LISA backend WebSocket (%s)", self._backend_url)
                    while not self._stop.is_set():
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                        except asyncio.TimeoutError:
                            continue
                        if isinstance(raw, str):
                            self._handle_frame(raw)
            except Exception as exc:
                self.connected = False
                self._ws = None
                logger.debug("Backend unavailable (%s); retrying in %.1fs.", type(exc).__name__, backoff)
                await asyncio.sleep(backoff)
                backoff = min(self._reconnect_max_s, backoff * 1.8)
            finally:
                self.connected = False
                self._ws = None

    def _handle_frame(self, raw: str) -> None:
        try:
            msg = json.loads(raw)
        except Exception:
            return
        mtype = msg.get("type")
        if mtype == "ready":
            self.role = msg.get("role", "visitor")
            logger.info("Backend session ready (role=%s, mode=%s)", self.role, msg.get("server_mode"))
        elif mtype == "hardware_command":
            if self.role == "owner" and self._esp32 and self._esp32.connected:
                self._esp32.send_command(str(msg.get("command", "")))
