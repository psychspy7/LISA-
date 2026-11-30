"""PySide6 main window & QWebEngineView host for LISA desktop companion."""
from __future__ import annotations

import functools
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from pathlib import Path
import threading
from typing import Any

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineScript, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QMainWindow

logger = logging.getLogger(__name__)


class _QuietHandler(SimpleHTTPRequestHandler):
    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        ".js": "application/javascript; charset=utf-8",
        ".mjs": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".png": "image/png",
        ".ico": "image/x-icon",
        ".mp4": "video/mp4",
        ".svg": "image/svg+xml",
    }

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


class _HighBacklogHTTPServer(ThreadingHTTPServer):
    request_queue_size = 64
    daemon_threads = True


class LocalStageHttpServer:
    """Serves lisa_client/web cleanly over localhost to avoid file:// CORS issues."""

    def __init__(self, web_dir: Path) -> None:
        self.web_dir = web_dir.resolve()
        handler = functools.partial(_QuietHandler, directory=str(self.web_dir))
        self._srv = _HighBacklogHTTPServer(("127.0.0.1", 0), handler)
        self.port = int(self._srv.server_address[1])
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/index.html"

    def start(self) -> LocalStageHttpServer:
        self._thread.start()
        return self

    def stop(self) -> None:
        try:
            self._srv.shutdown()
            self._srv.server_close()
        except Exception:
            pass


class LisaMainWindow(QMainWindow):
    """Lightweight PySide6 desktop shell hosting LISA's PixiJS WebView stage."""

    def __init__(
        self,
        *,
        backend_url: str,
        beta_url: str = "",
        pet_mode: bool = False,
        always_on_top: bool = False,
        fullscreen: bool = False,
        headless: bool = False,
        token: str | None = None,
    ) -> None:
        super().__init__()
        self.setWindowTitle("LISA V1.0.2 — KITTY CORP")

        ui_assets = Path(__file__).resolve().parent / "assets" / "lisa.ico"
        if ui_assets.is_file():
            self.setWindowIcon(QIcon(str(ui_assets)))

        if pet_mode:
            flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
            self.setWindowFlags(flags)
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
            self.resize(520, 740)
        else:
            if always_on_top:
                self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
            self.resize(1280, 800)

        web_dir = Path(__file__).resolve().parents[1] / "web"
        self._stage_server = LocalStageHttpServer(web_dir).start()

        self.view = QWebEngineView(self)
        settings = self.view.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.WebGLEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)
        self.setCentralWidget(self.view)

        ws_url = backend_url.replace("https://", "wss://").replace("http://", "ws://") + "/ws/v1/dialog"
        cfg_json = json.dumps({
            "backendUrl": backend_url,
            "wsUrl": ws_url,
            "token": token,
            "betaUrl": beta_url,
        })

        # Inject config at DocumentCreation so app.js reads exact backend URL/port before connecting
        cfg_script = QWebEngineScript()
        cfg_script.setName("lisa_runtime_config")
        cfg_script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        cfg_script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        cfg_script.setRunsOnSubFrames(False)
        cfg_script.setSourceCode(f"window.__LISA_CONFIG__ = {cfg_json};")
        self.view.page().scripts().insert(cfg_script)

        # Grant local stage WebView microphone access while keeping camera denied unless explicitly enabled
        def _on_perm_req(origin: QUrl, feature: QWebEnginePage.Feature) -> None:
            if feature == QWebEnginePage.Feature.MediaAudioCapture and origin.host() in ("127.0.0.1", "localhost"):
                policy = QWebEnginePage.PermissionPolicy.PermissionGrantedByUser
            else:
                policy = QWebEnginePage.PermissionPolicy.PermissionDeniedByUser
            self.view.page().setFeaturePermission(origin, feature, policy)

        self.view.page().featurePermissionRequested.connect(_on_perm_req)

        # Allow release/file downloads triggered inside desktop WebView cleanly into ~/Downloads
        def _on_download(dl_item: Any) -> None:
            try:
                dl_dir = Path.home() / "Downloads"
                dl_dir.mkdir(parents=True, exist_ok=True)
                dl_item.setDownloadDirectory(str(dl_dir))
                dl_item.accept()
            except Exception as exc:
                logger.warning("Download handler error: %s", exc)

        self.view.page().profile().downloadRequested.connect(_on_download)

        def _on_loaded(_ok: bool) -> None:
            self.view.page().runJavaScript(
                f"window.__LISA_CONFIG__ = {cfg_json};"
                "if (window.LisaUI && window.LisaUI.refreshConfig) window.LisaUI.refreshConfig(window.__LISA_CONFIG__);"
            )

        self.view.loadFinished.connect(_on_loaded)
        self.view.setUrl(QUrl(self._stage_server.url + ("?pet=1" if pet_mode else "")))

        if headless:
            self.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        elif fullscreen and not pet_mode:
            self.showFullScreen()
        else:
            self.show()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._stage_server.stop()
        super().closeEvent(event)
