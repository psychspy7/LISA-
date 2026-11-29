"""Browser (Edge/Chrome CDP) & QtWebEngine stage drivers plus Pillow/NumPy pixel inspection."""

from __future__ import annotations

import base64
from dataclasses import dataclass
import functools
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple
import urllib.parse

import numpy as np
from PIL import Image

from .http_ws_client import HttpClient, WsClient, WsTimeoutError
from .process_runner import ManagedProcess, make_isolated_env, terminate_process_tree


class _AuditedHTTPRequestHandler(SimpleHTTPRequestHandler):
    """Quiet static file handler that records every served path and status."""

    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        ".js": "application/javascript; charset=utf-8",
        ".mjs": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".svg": "image/svg+xml",
        ".png": "image/png",
        ".wav": "audio/wav",
        ".ico": "image/x-icon",
    }

    def __init__(self, *args: Any, audit_log: List[Tuple[str, str, int]], **kwargs: Any) -> None:
        self._audit_log = audit_log
        self._last_status = 200
        super().__init__(*args, **kwargs)

    def send_response(self, code: int, message: Optional[str] = None) -> None:
        self._last_status = int(code)
        super().send_response(code, message)

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        self._audit_log.append((self.command, self.path, self._last_status))


class _HighBacklogHTTPServer(ThreadingHTTPServer):
    request_queue_size = 64
    daemon_threads = True


class StaticStageServer:
    """Ephemeral localhost static HTTP server for `lisa_client/web` or test pages."""

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = Path(root_dir).resolve()
        self.requests: List[Tuple[str, str, int]] = []
        handler = functools.partial(
            _AuditedHTTPRequestHandler,
            directory=str(self.root_dir),
            audit_log=self.requests,
        )
        self._server = _HighBacklogHTTPServer(("127.0.0.1", 0), handler)
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> "StaticStageServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        try:
            self._server.shutdown()
            self._server.server_close()
        except Exception:
            pass

    def __enter__(self) -> "StaticStageServer":
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.stop()


def find_chromium_browser() -> Optional[Path]:
    """Locate Microsoft Edge or Google Chrome binary on Windows."""
    candidates = [
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    ]
    for c in candidates:
        if c.is_file():
            return c
    for exe in ("msedge", "chrome", "chromium"):
        found = shutil.which(exe)
        if found:
            return Path(found)
    return None


class EdgeCDPStageDriver:
    """Headless Edge/Chrome DevTools Protocol driver using pure-stdlib WebSocket."""

    def __init__(
        self,
        work_dir: Optional[Path] = None,
        width: int = 1440,
        height: int = 900,
        require_user_gesture_for_audio: bool = False,
        browser_path: Optional[Path] = None,
    ) -> None:
        self.browser_path = browser_path or find_chromium_browser()
        if self.browser_path is None:
            raise RuntimeError("Neither Microsoft Edge nor Google Chrome binary was found")

        self._owns_dir = work_dir is None
        self.work_dir = Path(work_dir) if work_dir else Path(tempfile.mkdtemp(prefix="lisa_cdp_"))
        self.user_data_dir = self.work_dir / "cdp_profile"
        self.log_dir = self.work_dir / "cdp_logs"
        self.user_data_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)

        self.width = int(width)
        self.height = int(height)
        self.require_user_gesture_for_audio = require_user_gesture_for_audio

        self._proc: Optional[ManagedProcess] = None
        self._ws: Optional[WsClient] = None
        self._cmd_id = 0

        self.js_exceptions: List[str] = []
        self.console_errors: List[str] = []
        self.network_requests: List[Dict[str, Any]] = []
        self.external_requests: List[str] = []
        self.failed_local_requests: List[Dict[str, Any]] = []
        self._block_external = False
        self._allowed_hosts = {"127.0.0.1", "localhost"}

    def start(self, timeout: float = 10.0) -> "EdgeCDPStageDriver":
        flags = [
            str(self.browser_path),
            "--headless=new",
            "--do-not-de-elevate",
            "--disable-gpu-sandbox",
            "--no-sandbox",
            "--enable-webgl",
            "--use-gl=angle",
            "--use-angle=swiftshader",
            "--remote-debugging-port=0",
            f"--user-data-dir={self.user_data_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-networking",
            f"--window-size={self.width},{self.height}",
        ]
        if not self.require_user_gesture_for_audio:
            flags.append("--autoplay-policy=no-user-gesture-required")
        flags.append("about:blank")

        env = make_isolated_env(self.work_dir / "browser_env")
        self._proc = ManagedProcess(flags, cwd=self.work_dir, env=env, log_dir=self.log_dir, name="cdp_browser")

        active_port_file = self.user_data_dir / "DevToolsActivePort"
        cdp_port: Optional[int] = None
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self._proc.is_alive():
                raise RuntimeError(
                    f"Headless browser exited early ({self._proc.returncode}): {self._proc.stderr_text[-500:]}"
                )
            if active_port_file.is_file():
                try:
                    lines = active_port_file.read_text(encoding="utf-8", errors="replace").splitlines()
                    if lines and lines[0].strip().isdigit():
                        cdp_port = int(lines[0].strip())
                        break
                except OSError:
                    pass
            time.sleep(0.05)

        if cdp_port is None:
            raise RuntimeError(
                f"Timed out waiting for DevToolsActivePort. stderr={self._proc.stderr_text[-500:]}"
            )

        http = HttpClient(f"http://127.0.0.1:{cdp_port}", timeout=3.0)
        ws_url: Optional[str] = None
        while time.monotonic() < deadline:
            try:
                resp = http.get("/json/list")
                if resp.status == 200:
                    targets = resp.json()
                    for t in targets:
                        if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                            ws_url = str(t["webSocketDebuggerUrl"])
                            break
                    if ws_url:
                        break
            except Exception:
                pass
            time.sleep(0.05)

        if not ws_url:
            raise RuntimeError("Could not acquire CDP page WebSocket target")

        self._ws = WsClient.connect(ws_url, timeout=10.0)
        self.send_cdp("Page.enable")
        self.send_cdp("Runtime.enable")
        self.send_cdp("Network.enable")
        self.set_viewport(self.width, self.height)
        return self

    def _record_event(self, event: Dict[str, Any]) -> None:
        method = event.get("method", "")
        params = event.get("params", {}) or {}
        if method == "Runtime.exceptionThrown":
            details = params.get("exceptionDetails", {}) or {}
            exc = details.get("exception", {}) or {}
            desc = exc.get("description") or details.get("text") or json.dumps(details)
            self.js_exceptions.append(str(desc))
        elif method == "Runtime.consoleAPICalled":
            if params.get("type") == "error":
                args = params.get("args", []) or []
                txt = " ".join(str(a.get("value", a.get("description", ""))) for a in args)
                self.console_errors.append(txt)
        elif method == "Network.requestWillBeSent":
            req = params.get("request", {}) or {}
            url = str(req.get("url", ""))
            self.network_requests.append({"requestId": params.get("requestId"), "url": url})
            parsed = urllib.parse.urlsplit(url)
            if parsed.scheme in ("http", "https", "ws", "wss") and (parsed.hostname or "").lower() not in self._allowed_hosts:
                self.external_requests.append(url)
        elif method == "Network.responseReceived":
            resp = params.get("response", {}) or {}
            url = str(resp.get("url", ""))
            status = int(resp.get("status", 0))
            parsed = urllib.parse.urlsplit(url)
            if status >= 400 and (parsed.hostname or "").lower() in self._allowed_hosts:
                self.failed_local_requests.append({"url": url, "status": status})
        elif method == "Network.loadingFailed":
            req_id = params.get("requestId")
            url = next((r["url"] for r in self.network_requests if r.get("requestId") == req_id), "")
            parsed = urllib.parse.urlsplit(url)
            if (parsed.hostname or "").lower() in self._allowed_hosts:
                self.failed_local_requests.append({"url": url, "error": params.get("errorText")})
        elif method == "Fetch.requestPaused" and self._ws is not None:
            req_id = params.get("requestId")
            req = params.get("request", {}) or {}
            url = str(req.get("url", ""))
            parsed = urllib.parse.urlsplit(url)
            host = (parsed.hostname or "").lower()
            is_local = parsed.scheme in ("data", "blob", "about") or host in self._allowed_hosts
            if self._block_external and not is_local:
                self.external_requests.append(url)
                self._cmd_id += 1
                self._ws.send_json(
                    {
                        "id": self._cmd_id,
                        "method": "Fetch.failRequest",
                        "params": {"requestId": req_id, "errorReason": "BlockedByClient"},
                    }
                )
            else:
                self._cmd_id += 1
                self._ws.send_json(
                    {
                        "id": self._cmd_id,
                        "method": "Fetch.continueRequest",
                        "params": {"requestId": req_id},
                    }
                )

    def send_cdp(self, method: str, params: Optional[Dict[str, Any]] = None, timeout: float = 10.0) -> Dict[str, Any]:
        if self._ws is None:
            raise RuntimeError("CDP driver is not connected")
        self._cmd_id += 1
        cid = self._cmd_id
        self._ws.send_json({"id": cid, "method": method, "params": params or {}})

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            remaining = max(0.1, deadline - time.monotonic())
            msg = self._ws.recv_json(timeout=remaining)
            if not isinstance(msg, dict):
                continue
            if msg.get("id") == cid:
                if "error" in msg:
                    raise RuntimeError(f"CDP error for {method}: {msg['error']}")
                return dict(msg.get("result", {}))
            if "method" in msg:
                self._record_event(msg)
        raise TimeoutError(f"CDP call {method} timed out after {timeout}s")

    def pump_events(self, duration: float = 0.05) -> None:
        if self._ws is None:
            return
        deadline = time.monotonic() + duration
        while time.monotonic() < deadline:
            try:
                msg = self._ws.recv_json(timeout=max(0.01, deadline - time.monotonic()))
                if isinstance(msg, dict) and "method" in msg:
                    self._record_event(msg)
            except WsTimeoutError:
                break

    def set_viewport(self, width: int, height: int) -> None:
        self.width = int(width)
        self.height = int(height)
        self.send_cdp(
            "Emulation.setDeviceMetricsOverride",
            {
                "width": self.width,
                "height": self.height,
                "deviceScaleFactor": 1,
                "mobile": False,
            },
        )

    def enable_external_network_block(self, allowed_hosts: Sequence[str] = ("127.0.0.1", "localhost")) -> None:
        self._allowed_hosts = {h.lower() for h in allowed_hosts}
        self._block_external = True
        self.send_cdp("Fetch.enable", {"patterns": [{"urlPattern": "*"}]})

    def add_init_script(self, script_source: str) -> None:
        self.send_cdp("Page.addScriptToEvaluateOnNewDocument", {"source": script_source})

    def navigate(self, url: str, timeout: float = 10.0) -> None:
        self.send_cdp("Page.navigate", {"url": url}, timeout=timeout)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.pump_events(0.05)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                state = self.evaluate("document.readyState", timeout=min(4.0, max(0.5, remaining)))
                if state == "complete":
                    return
            except WsTimeoutError:
                pass
        raise TimeoutError(f"Timed out waiting for page load: {url}")

    def evaluate(self, expression: str, timeout: float = 5.0, await_promise: bool = True) -> Any:
        res = self.send_cdp(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": await_promise,
            },
            timeout=timeout,
        )
        if "exceptionDetails" in res:
            details = res["exceptionDetails"]
            exc = details.get("exception", {}) or {}
            raise RuntimeError(f"JS evaluation error: {exc.get('description') or details}")
        return res.get("result", {}).get("value")

    def wait_for(self, js_predicate: str, timeout: float = 5.0, interval: float = 0.05) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if bool(self.evaluate(js_predicate, timeout=1.5)):
                    return True
            except Exception:
                pass
            self.pump_events(interval)
        return False

    def capture_screenshot(self, out_path: Optional[Path] = None) -> Image.Image:
        res = self.send_cdp("Page.captureScreenshot", {"format": "png"})
        png_bytes = base64.b64decode(res["data"])
        if out_path is not None:
            Path(out_path).write_bytes(png_bytes)
        return Image.open(io.BytesIO(png_bytes)).convert("RGBA")

    def mouse_move(self, x: float, y: float) -> None:
        self.send_cdp(
            "Input.dispatchMouseEvent",
            {"type": "mouseMoved", "x": float(x), "y": float(y)},
        )

    def mouse_down(self, x: float, y: float, button: str = "left") -> None:
        self.send_cdp(
            "Input.dispatchMouseEvent",
            {"type": "mousePressed", "x": float(x), "y": float(y), "button": button, "clickCount": 1},
        )

    def mouse_up(self, x: float, y: float, button: str = "left") -> None:
        self.send_cdp(
            "Input.dispatchMouseEvent",
            {"type": "mouseReleased", "x": float(x), "y": float(y), "button": button, "clickCount": 1},
        )

    def click_point(self, x: float, y: float, button: str = "left") -> None:
        self.mouse_move(x, y)
        self.mouse_down(x, y, button=button)
        self.mouse_up(x, y, button=button)

    def close(self) -> None:
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                pass
            self._ws = None
        if self._proc is not None:
            self._proc.terminate()
            self._proc = None
        if self._owns_dir and self.work_dir.exists():
            shutil.rmtree(self.work_dir, ignore_errors=True)

    def __enter__(self) -> "EdgeCDPStageDriver":
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


class QtWebEngineStageDriver:
    """Fallback/desktop-shell stage driver using PySide6 `WA_DontShowOnScreen`."""

    def __init__(
        self,
        work_dir: Optional[Path] = None,
        width: int = 1440,
        height: int = 900,
        require_user_gesture_for_audio: bool = False,
        browser_path: Optional[Path] = None,
    ) -> None:
        os.environ.setdefault("QT_SCALE_FACTOR", "1")
        from PySide6.QtCore import Qt, QUrl
        from PySide6.QtWebEngineCore import (
            QWebEnginePage,
            QWebEngineProfile,
            QWebEngineScript,
            QWebEngineSettings,
            QWebEngineUrlRequestInterceptor,
        )
        from PySide6.QtWebEngineWidgets import QWebEngineView
        from PySide6.QtWidgets import QApplication

        self._Qt = Qt
        self._QUrl = QUrl
        self._QWebEngineScript = QWebEngineScript
        self._app = QApplication.instance() or QApplication([])
        self._owns_dir = work_dir is None
        self.work_dir = Path(work_dir) if work_dir else None
        self.browser_path = browser_path
        self.width = int(width)
        self.height = int(height)
        self.require_user_gesture_for_audio = require_user_gesture_for_audio
        self.js_exceptions: List[str] = []
        self.console_errors: List[str] = []
        self.external_requests: List[str] = []
        self.failed_local_requests: List[Dict[str, Any]] = []
        self._block_external = False
        self._allowed_hosts = {"127.0.0.1", "localhost"}
        self._interceptor: Any = None
        self._init_script_counter = 0
        self._eval_seq = 0

        driver_ref = self

        class _ExternalBlockInterceptor(QWebEngineUrlRequestInterceptor):
            def interceptRequest(self, info: Any) -> None:  # noqa: N802
                url_str = info.requestUrl().toString()
                parsed = urllib.parse.urlsplit(url_str)
                host = (parsed.hostname or "").lower()
                is_local = parsed.scheme in ("data", "blob", "about", "qrc") or host in driver_ref._allowed_hosts
                if parsed.scheme in ("http", "https", "ws", "wss") and host not in driver_ref._allowed_hosts:
                    driver_ref.external_requests.append(url_str)
                if driver_ref._block_external and not is_local:
                    info.block(True)

        class _LoggingPage(QWebEnginePage):
            def __init__(self, profile: Any, errors: List[str], js_excs: List[str], parent: Any = None) -> None:
                super().__init__(profile, parent)
                self._errors = errors
                self._js_excs = js_excs

            def javaScriptConsoleMessage(self, level: Any, msg: str, line: int, source: str) -> None:
                level_str = str(level)
                if "Error" in level_str or "error" in msg.lower():
                    entry = f"{source}:{line} {msg}"
                    self._errors.append(entry)
                    if "uncaught" in msg.lower() or "ErrorMessageLevel" in level_str:
                        self._js_excs.append(entry)

        self._view = QWebEngineView()
        self._profile = QWebEngineProfile(self._view)
        self._interceptor = _ExternalBlockInterceptor(self._profile)
        try:
            self._profile.setUrlRequestInterceptor(self._interceptor)
        except Exception:
            pass
        self._page = _LoggingPage(self._profile, self.console_errors, self.js_exceptions, self._view)
        self._view.setPage(self._page)
        self._view.settings().setAttribute(QWebEngineSettings.WebAttribute.WebGLEnabled, True)
        self._view.settings().setAttribute(
            QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture,
            bool(self.require_user_gesture_for_audio),
        )
        self._view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        self._view.resize(self.width, self.height)
        self._view.show()

    def start(self, timeout: float = 10.0) -> "QtWebEngineStageDriver":  # noqa: ARG002
        self._view.resize(self.width, self.height)
        self._view.show()
        self.pump_events(0.05)
        return self

    def pump_events(self, duration: float = 0.05) -> None:
        deadline = time.monotonic() + duration
        while time.monotonic() < deadline:
            self._app.processEvents()
            time.sleep(0.01)

    def set_viewport(self, width: int, height: int) -> None:
        self.width = int(width)
        self.height = int(height)
        self._view.resize(self.width, self.height)
        self.pump_events(0.05)

    def enable_external_network_block(self, allowed_hosts: Sequence[str] = ("127.0.0.1", "localhost")) -> None:
        self._allowed_hosts = {h.lower() for h in allowed_hosts}
        self._block_external = True

    def add_init_script(self, script_source: str) -> None:
        self._init_script_counter += 1
        script = self._QWebEngineScript()
        script.setName(f"lisa_e2e_init_{self._init_script_counter}")
        script.setSourceCode(script_source)
        script.setInjectionPoint(self._QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(self._QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(True)
        self._page.scripts().insert(script)

    def navigate(self, url: str, timeout: float = 10.0) -> None:
        done = {"ok": False, "finished": False}

        def _on_load(ok: bool) -> None:
            done["ok"] = bool(ok)
            done["finished"] = True

        self._view.loadFinished.connect(_on_load)
        try:
            self._view.setUrl(self._QUrl(url))
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline and not done["finished"]:
                self._app.processEvents()
                time.sleep(0.02)
            if not done["finished"] or not done["ok"]:
                raise TimeoutError(f"QtWebEngine failed to load {url}")
            self.pump_events(0.1)
        finally:
            try:
                self._view.loadFinished.disconnect(_on_load)
            except Exception:
                pass

    def evaluate(self, expression: str, timeout: float = 5.0, await_promise: bool = True) -> Any:
        self._eval_seq += 1
        slot = f"__lisa_eval_{self._eval_seq}"
        slot_js = json.dumps(slot)
        expr_js = json.dumps(expression)
        await_js = "true" if await_promise else "false"
        launcher_js = f"""(() => {{
            const __slot = {slot_js};
            window[__slot] = {{ done: false, payload: null }};
            const __finish = (ok, valOrErr) => {{
                try {{
                    if (ok) {{
                        const isUndef = (valOrErr === undefined);
                        const payload = JSON.stringify({{
                            ok: true,
                            undef: isUndef,
                            val: isUndef ? null : valOrErr,
                        }});
                        window[__slot] = {{
                            done: true,
                            payload: payload || '{{"ok":true,"undef":true,"val":null}}',
                        }};
                    }} else {{
                        const msg = (valOrErr && valOrErr.stack) ? String(valOrErr.stack) : String(valOrErr);
                        window[__slot] = {{ done: true, payload: JSON.stringify({{ ok: false, err: msg }}) }};
                    }}
                }} catch (serErr) {{
                    window[__slot] = {{ done: true, payload: JSON.stringify({{ ok: false, err: String(serErr) }}) }};
                }}
            }};
            try {{
                const __res = (0, eval)({expr_js});
                if ({await_js} && __res && typeof __res.then === 'function') {{
                    __res.then(
                        (v) => __finish(true, v),
                        (e) => __finish(false, e)
                    );
                }} else {{
                    __finish(true, __res);
                }}
            }} catch (err) {{
                __finish(false, err);
            }}
            return true;
        }})()"""

        start_box: Dict[str, Any] = {"done": False}
        self._page.runJavaScript(launcher_js, lambda _v: start_box.__setitem__("done", True))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not start_box["done"]:
            self._app.processEvents()
            time.sleep(0.005)
        if not start_box["done"]:
            raise TimeoutError(f"QtWebEngine runJavaScript timed out: {expression[:80]}")

        poll_js = (
            f"(() => {{ const s = window[{slot_js}]; "
            f"return (s && s.done) ? s.payload : null; }})()"
        )
        payload_str: Optional[str] = None
        while time.monotonic() < deadline:
            poll_box: Dict[str, Any] = {"done": False, "val": None}

            def _on_poll(val: Any) -> None:
                poll_box["val"] = val
                poll_box["done"] = True

            self._page.runJavaScript(poll_js, _on_poll)
            while time.monotonic() < deadline and not poll_box["done"]:
                self._app.processEvents()
                time.sleep(0.005)
            if poll_box["done"] and isinstance(poll_box["val"], str) and poll_box["val"]:
                payload_str = poll_box["val"]
                break
            self._app.processEvents()
            time.sleep(0.01)

        try:
            self._page.runJavaScript(f"try {{ delete window[{slot_js}]; }} catch (_e) {{}}")
        except Exception:
            pass

        if payload_str is None:
            raise TimeoutError(f"QtWebEngine runJavaScript timed out: {expression[:80]}")
        parsed = json.loads(payload_str)
        if not parsed.get("ok"):
            raise RuntimeError(f"JS evaluation error: {parsed.get('err')}")
        if parsed.get("undef"):
            return None
        return parsed.get("val")

    def wait_for(self, js_predicate: str, timeout: float = 5.0, interval: float = 0.05) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if bool(self.evaluate(js_predicate, timeout=1.5)):
                    return True
            except Exception:
                pass
            self.pump_events(interval)
        return False

    def _dispatch_mouse_js(self, event_names: Sequence[str], x: float, y: float, button: str = "left") -> None:
        btn_code = {"left": 0, "middle": 1, "right": 2}.get(button, 0)
        names_json = json.dumps(list(event_names))
        self.evaluate(
            f"""(() => {{
                const x = {float(x)};
                const y = {float(y)};
                const target = document.elementFromPoint(x, y) || document.body || document.documentElement;
                if (!target) return false;
                for (const evName of {names_json}) {{
                    const init = {{
                        bubbles: true,
                        cancelable: true,
                        view: window,
                        clientX: x,
                        clientY: y,
                        screenX: x,
                        screenY: y,
                        button: {btn_code},
                        buttons: evName.includes('up') || evName === 'click' ? 0 : 1,
                        pointerId: 1,
                        pointerType: 'mouse',
                        isPrimary: true,
                    }};
                    const ev = evName.startsWith('pointer') && typeof PointerEvent !== 'undefined'
                        ? new PointerEvent(evName, init)
                        : new MouseEvent(evName, init);
                    target.dispatchEvent(ev);
                }}
                return true;
            }})()"""
        )
        self.pump_events(0.02)

    def mouse_move(self, x: float, y: float) -> None:
        self._dispatch_mouse_js(("pointermove", "mousemove"), x, y)

    def mouse_down(self, x: float, y: float, button: str = "left") -> None:
        self._dispatch_mouse_js(("pointerdown", "mousedown"), x, y, button=button)

    def mouse_up(self, x: float, y: float, button: str = "left") -> None:
        self._dispatch_mouse_js(("pointerup", "mouseup"), x, y, button=button)

    def click_point(self, x: float, y: float, button: str = "left") -> None:
        self.mouse_move(x, y)
        self.mouse_down(x, y, button=button)
        self.mouse_up(x, y, button=button)
        self._dispatch_mouse_js(("click",), x, y, button=button)

    def capture_screenshot(self, out_path: Optional[Path] = None) -> Image.Image:
        self.pump_events(0.05)
        pixmap = self._view.grab()
        from PySide6.QtCore import QBuffer, QIODevice

        qbuf = QBuffer()
        qbuf.open(QIODevice.OpenModeFlag.WriteOnly)
        pixmap.save(qbuf, "PNG")
        png_bytes = bytes(qbuf.data())
        img = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
        if img.size != (self.width, self.height):
            img = img.resize((self.width, self.height), Image.Resampling.LANCZOS)
        if out_path is not None:
            img.save(Path(out_path), format="PNG")
        return img

    def close(self) -> None:
        try:
            self._view.close()
            self._view.deleteLater()
            self._app.processEvents()
        except Exception:
            pass

    def __enter__(self) -> "QtWebEngineStageDriver":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


class StageSession:
    """High-level wrapper combining a local `StaticStageServer` with a browser/WebEngine driver."""

    def __init__(
        self,
        web_root: Path,
        driver: Any,
        server: StaticStageServer,
    ) -> None:
        self.web_root = Path(web_root)
        self.driver = driver
        self.server = server

    def open_page(self, rel_path: str = "index.html", query: str = "", timeout: float = 10.0) -> None:
        rel = rel_path.lstrip("/")
        url = f"{self.server.base_url}/{rel}"
        if query:
            url = f"{url}?{query}"
        self.driver.navigate(url, timeout=timeout)

    def evaluate(self, expr: str, timeout: float = 5.0, await_promise: bool = True) -> Any:
        return self.driver.evaluate(expr, timeout=timeout, await_promise=await_promise)

    def get_debug_state(self) -> Dict[str, Any]:
        return dict(self.evaluate("window.AvatarEngine && window.AvatarEngine.getDebugState()"))

    def capture_screenshot(self, out_path: Optional[Path] = None) -> Image.Image:
        return self.driver.capture_screenshot(out_path=out_path)

    def close(self) -> None:
        try:
            self.driver.close()
        finally:
            self.server.stop()

    def __enter__(self) -> "StageSession":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


def create_stage_driver(
    work_dir: Optional[Path] = None,
    width: int = 1440,
    height: int = 900,
    prefer_qt: bool = False,
    require_user_gesture_for_audio: bool = False,
) -> Any:
    """Instantiate `EdgeCDPStageDriver` (primary) or `QtWebEngineStageDriver` (fallback)."""
    if not prefer_qt and find_chromium_browser() is not None:
        return EdgeCDPStageDriver(
            work_dir=work_dir,
            width=width,
            height=height,
            require_user_gesture_for_audio=require_user_gesture_for_audio,
        ).start()
    return QtWebEngineStageDriver(
        work_dir=work_dir,
        width=width,
        height=height,
        require_user_gesture_for_audio=require_user_gesture_for_audio,
    ).start()


# ---------------------------------------------------------------------------
# Pillow / NumPy Visual Inspection Helpers
# ---------------------------------------------------------------------------

def region_mean_rgb(img: Image.Image, box: Tuple[int, int, int, int]) -> Tuple[float, float, float]:
    """Return `(mean_R, mean_G, mean_B)` in `box = (x0, y0, x1, y1)`."""
    crop = img.convert("RGB").crop(box)
    arr = np.asarray(crop, dtype=np.float32)
    return float(arr[:, :, 0].mean()), float(arr[:, :, 1].mean()), float(arr[:, :, 2].mean())


def check_dark_burgundy_stage(img: Image.Image) -> Dict[str, Any]:
    """Verify dark `#08060a` outer background and subtle `#6b1028` burgundy ambience."""
    rgb = np.asarray(img.convert("RGB"), dtype=np.float32)
    h, w, _ = rgb.shape
    patch = max(12, min(40, w // 25, h // 25))
    corners = np.concatenate(
        [
            rgb[:patch, :patch].reshape(-1, 3),
            rgb[:patch, -patch:].reshape(-1, 3),
            rgb[-patch:, :patch].reshape(-1, 3),
            rgb[-patch:, -patch:].reshape(-1, 3),
        ],
        axis=0,
    )
    corner_mean = corners.mean(axis=0)
    corner_luma = float(0.2126 * corner_mean[0] + 0.7152 * corner_mean[1] + 0.0722 * corner_mean[2])

    # Check outer band + lower/side ambient glow for burgundy hue (R > G and R > B)
    ambient_mask = (rgb[:, :, 0] > rgb[:, :, 1] + 8) & (rgb[:, :, 0] > rgb[:, :, 2] + 4) & (rgb[:, :, 0] < 160)
    burgundy_ratio = float(ambient_mask.mean())

    return {
        "corner_rgb": (float(corner_mean[0]), float(corner_mean[1]), float(corner_mean[2])),
        "corner_luma": corner_luma,
        "burgundy_ratio": burgundy_ratio,
        "is_dark_base": corner_luma < 32.0,
        "has_burgundy_ambience": burgundy_ratio > 0.01,
    }


def check_chroma_fringe(img: Image.Image) -> Dict[str, Any]:
    """Audit RGBA sprite for transparent margins and zero green/cyan chroma fringe."""
    rgba = np.asarray(img.convert("RGBA"), dtype=np.int16)
    r, g, b, a = rgba[:, :, 0], rgba[:, :, 1], rgba[:, :, 2], rgba[:, :, 3]
    corners = np.array([a[0, 0], a[0, -1], a[-1, 0], a[-1, -1]])
    corners_transparent = bool(np.all(corners <= 5))

    edge_mask = (a >= 1) & (a <= 240)
    edge_count = int(edge_mask.sum())
    if edge_count == 0:
        fringe_ratio = 0.0
    else:
        green_spill = (g > r + 35) & (g > b + 20)
        cyan_spill = (b > r + 35) & (g > r + 25)
        fringe_count = int((edge_mask & (green_spill | cyan_spill)).sum())
        fringe_ratio = fringe_count / float(edge_count)

    return {
        "corners_transparent": corners_transparent,
        "edge_pixel_count": edge_count,
        "fringe_ratio": fringe_ratio,
        "passed": corners_transparent and fringe_ratio < 0.02,
    }


def check_lisa_palette(img: Image.Image) -> Dict[str, Any]:
    """Verify presence of LISA's established palette (burgundy hair, dark outfit, warm skin)."""
    rgba = np.asarray(img.convert("RGBA"), dtype=np.int16)
    r, g, b, a = rgba[:, :, 0], rgba[:, :, 1], rgba[:, :, 2], rgba[:, :, 3]
    opaque = a > 128

    burgundy_hair = opaque & (r > g + 25) & (r > b + 15) & (r >= 55) & (r <= 215)
    dark_outfit = opaque & (r < 85) & (g < 85) & (b < 95) & ((r + g + b) > 12)
    warm_skin = opaque & (r > 180) & (g > 135) & (b > 115) & (r > g) & (g >= b - 10)

    total = max(1, int(opaque.sum()))
    return {
        "burgundy_hair_pixels": int(burgundy_hair.sum()),
        "dark_outfit_pixels": int(dark_outfit.sum()),
        "warm_skin_pixels": int(warm_skin.sum()),
        "burgundy_ratio": int(burgundy_hair.sum()) / float(total),
        "dark_outfit_ratio": int(dark_outfit.sum()) / float(total),
        "warm_skin_ratio": int(warm_skin.sum()) / float(total),
    }


def compute_silhouette_bbox(img: Image.Image, bg_dist_threshold: float = 22.0) -> Dict[str, Any]:
    """Compute foreground bounding box against stage background."""
    rgb = np.asarray(img.convert("RGB"), dtype=np.float32)
    h, w, _ = rgb.shape
    bg_samples = np.concatenate(
        [
            rgb[:16, :16].reshape(-1, 3),
            rgb[:16, -16:].reshape(-1, 3),
        ],
        axis=0,
    )
    bg_color = np.median(bg_samples, axis=0)
    dist = np.linalg.norm(rgb - bg_color[None, None, :], axis=2)
    fg = dist > bg_dist_threshold
    ys, xs = np.where(fg)
    if len(xs) == 0:
        return {"empty": True, "bbox": None, "coverage": 0.0, "width": w, "height": h}
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    return {
        "empty": False,
        "bbox": (x0, y0, x1, y1),
        "coverage": float(fg.mean()),
        "center_x_norm": ((x0 + x1) / 2.0) / float(w),
        "top_norm": y0 / float(h),
        "bottom_norm": y1 / float(h),
        "width": w,
        "height": h,
    }


def image_diff_ratio(img_a: Image.Image, img_b: Image.Image, threshold: int = 12) -> float:
    """Return fraction of pixels differing by > `threshold` per-channel max norm."""
    a = np.asarray(img_a.convert("RGB"), dtype=np.int16)
    b = np.asarray(img_b.convert("RGB"), dtype=np.int16)
    if a.shape != b.shape:
        b = np.asarray(img_b.convert("RGB").resize((a.shape[1], a.shape[0])), dtype=np.int16)
    diff = np.abs(a - b).max(axis=2)
    return float((diff > threshold).mean())
