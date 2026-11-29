"""Shared fixtures and opaque-box contract helpers for LISA E2E tests."""

from __future__ import annotations

from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

_REPO_ROOT_PATH = Path(__file__).resolve().parents[2]
_REPO_ROOT = str(_REPO_ROOT_PATH)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import pytest

from tests.e2e.harness import (
    HttpClient,
    ManagedProcess,
    StageSession,
    StaticStageServer,
    VirtualEsp32Simulator,
    WsClient,
    alloc_port,
    create_stage_driver,
    make_isolated_env,
    spawn_process,
    wait_for_port,
)


LISA_ROOT = Path(os.environ.get("LISA_ROOT", str(_REPO_ROOT_PATH))).resolve()
LISA_REF_DIR = Path(os.environ.get("LISA_REF_DIR", r"C:\Users\HP\Downloads\LISA AI\assets\suite\references"))
DEFAULT_OWNER_SECRET = "LisaOwnerPass!2026"


def unmet(test_id: str, expected: str, observed: Any) -> None:
    """Fail cleanly with standardized opaque-box diagnostic formatting."""
    pytest.fail(f"[E2E][{test_id}] Contract unmet: {expected} | Observed: {observed}")


def ensure_exists(path: Path, test_id: str, label: str) -> Path:
    if not path.exists():
        unmet(test_id, f"{label} exists at {path}", f"Missing path {path}")
    return path


def _lisa_python(root: Path) -> str:
    """Use LISA/.venv if present, else the active test runner Python."""
    venv_py = root / ".venv" / "Scripts" / "python.exe"
    if venv_py.is_file():
        return str(venv_py)
    return sys.executable


def _check_package_dir_exists(root: Path, pkg_name: str, test_id: str) -> None:
    pkg_dir = root / pkg_name
    if not (pkg_dir / "__init__.py").is_file():
        unmet(
            test_id,
            f"Package {pkg_name} present at {pkg_dir}",
            f"{pkg_dir / '__init__.py'} does not exist",
        )


@dataclass
class ServerHandle:
    process: ManagedProcess
    port: int
    base_url: str
    ws_url: str
    vlm_ws_url: str
    data_dir: Path
    http: HttpClient

    def connect_ws(self, token: str, path: str = "/ws/v1/dialog", timeout: float = 5.0) -> WsClient:
        sep = "&" if "?" in path else "?"
        url = f"ws://127.0.0.1:{self.port}{path}{sep}token={token}"
        return WsClient.connect(url, timeout=timeout)


class MockLLMServer:
    """Local OpenAI-compatible `/v1/chat/completions` mock server."""

    def __init__(self) -> None:
        self.requests: List[Dict[str, Any]] = []
        self.reply_text: str = '[happy]"Mock provider says hi!"'
        self.status_code: int = 200
        self.delay_seconds: float = 0.0
        self._lock = threading.Lock()
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    payload = json.loads(raw.decode("utf-8", errors="replace"))
                except Exception:
                    payload = {"raw": raw.decode("utf-8", errors="replace")}

                with outer._lock:
                    outer.requests.append(
                        {
                            "path": self.path,
                            "headers": {k.lower(): v for k, v in self.headers.items()},
                            "body": payload,
                        }
                    )
                    status = outer.status_code
                    delay = outer.delay_seconds
                    reply = outer.reply_text

                if delay > 0:
                    time.sleep(delay)

                if status != 200:
                    body = json.dumps({"error": {"message": f"Mock HTTP {status}"}}).encode("utf-8")
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                resp_obj = {
                    "id": "chatcmpl-mock-1",
                    "object": "chat.completion",
                    "model": payload.get("model", "mock-model"),
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": reply},
                            "finish_reason": "stop",
                        }
                    ],
                }
                body = json.dumps(resp_obj).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def start(self) -> "MockLLMServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        try:
            self._server.shutdown()
            self._server.server_close()
        except Exception:
            pass


@pytest.fixture(scope="session")
def lisa_root() -> Path:
    return LISA_ROOT


@pytest.fixture(scope="session")
def lisa_ref_dir() -> Path:
    return LISA_REF_DIR


@pytest.fixture
def mock_llm_server() -> MockLLMServer:
    srv = MockLLMServer().start()
    try:
        yield srv
    finally:
        srv.stop()


@pytest.fixture
def esp32_sim() -> VirtualEsp32Simulator:
    sim = VirtualEsp32Simulator(python_executable=sys.executable).start()
    try:
        yield sim
    finally:
        sim.stop()


@pytest.fixture
def server_factory(tmp_path: Path):
    """Factory starting isolated `lisa_server` subprocesses with guaranteed cleanup."""
    started: List[ServerHandle] = []
    counter = {"n": 0}

    def _start(
        data_dir: Optional[Path] = None,
        port: Optional[int] = None,
        extra_env: Optional[Dict[str, str]] = None,
        cwd: Optional[Path] = None,
        timeout: float = 8.0,
        test_id: str = "SERVER",
    ) -> ServerHandle:
        _check_package_dir_exists(LISA_ROOT, "lisa_server", test_id)
        counter["n"] += 1
        idx = counter["n"]
        d_dir = Path(data_dir) if data_dir is not None else (tmp_path / f"server_data_{idx}")
        d_dir.mkdir(parents=True, exist_ok=True)
        srv_port = port or alloc_port()

        merged_env: Dict[str, str] = {
            "PYTHONPATH": str(LISA_ROOT),
            "LISA_HEADLESS": "1",
        }
        if extra_env:
            merged_env.update(extra_env)

        env = make_isolated_env(d_dir, port=srv_port, extra_env=merged_env)
        py_exe = _lisa_python(LISA_ROOT)
        cmd = [
            py_exe,
            "-m",
            "lisa_server",
            "--host",
            "127.0.0.1",
            "--port",
            str(srv_port),
            "--data-dir",
            str(d_dir),
        ]
        proc = spawn_process(
            cmd=cmd,
            cwd=cwd or LISA_ROOT,
            env=env,
            log_dir=tmp_path / f"logs_server_{idx}",
            name=f"lisa_server_{idx}",
        )

        base_url = f"http://127.0.0.1:{srv_port}"
        http = HttpClient(base_url, timeout=5.0)
        deadline = time.monotonic() + timeout
        ready = False
        last_err: Any = "timeout"
        while time.monotonic() < deadline:
            if not proc.is_alive():
                last_err = (
                    f"Server exited early code={proc.returncode} "
                    f"stderr={proc.stderr_text[-400:]}"
                )
                break
            try:
                resp = http.get("/api/v1/health", timeout=1.0)
                if resp.status == 200:
                    ready = True
                    break
                last_err = f"HTTP {resp.status}: {resp.text[:200]}"
            except Exception as exc:
                last_err = str(exc)
            time.sleep(0.1)

        if not ready:
            proc.terminate()
            unmet(
                test_id,
                "lisa_server starts and responds HTTP 200 on GET /api/v1/health",
                last_err,
            )

        handle = ServerHandle(
            process=proc,
            port=srv_port,
            base_url=base_url,
            ws_url=f"ws://127.0.0.1:{srv_port}/ws/v1/dialog",
            vlm_ws_url=f"ws://127.0.0.1:{srv_port}/ws/v1/vlm_feed",
            data_dir=d_dir,
            http=http,
        )
        started.append(handle)
        return handle

    yield _start

    for h in reversed(started):
        h.process.terminate()


@pytest.fixture
def server_instance(server_factory) -> ServerHandle:
    return server_factory()


def setup_and_login_owner(
    server: ServerHandle,
    passcode: str = DEFAULT_OWNER_SECRET,
    test_id: str = "AUTH",
) -> Tuple[HttpClient, str]:
    """Initialize owner (if needed) and return `(authenticated_http, token)`."""
    setup_resp = server.http.post("/api/v1/auth/setup", {"owner_passcode": passcode})
    if setup_resp.status not in (200, 201, 403, 409):
        unmet(test_id, "POST /api/v1/auth/setup succeeds", f"HTTP {setup_resp.status}: {setup_resp.text}")
    login_resp = server.http.post("/api/v1/auth/login", {"role": "owner", "secret": passcode})
    if login_resp.status != 200:
        unmet(test_id, "Owner login returns HTTP 200", f"HTTP {login_resp.status}: {login_resp.text}")
    data = login_resp.json()
    token = data.get("token")
    if not token:
        unmet(test_id, "Owner login returns token", data)
    return server.http.with_token(token), str(token)


def login_visitor(server: ServerHandle, test_id: str = "AUTH") -> Tuple[HttpClient, str]:
    resp = server.http.post("/api/v1/auth/login", {"role": "visitor"})
    if resp.status != 200:
        unmet(test_id, "Visitor login returns HTTP 200", f"HTTP {resp.status}: {resp.text}")
    data = resp.json()
    token = data.get("token")
    if not token:
        unmet(test_id, "Visitor login returns token", data)
    return server.http.with_token(token), str(token)


@pytest.fixture
def owner_client(server_instance: ServerHandle) -> Dict[str, Any]:
    client, token = setup_and_login_owner(server_instance)
    return {
        "http": client,
        "token": token,
        "passcode": DEFAULT_OWNER_SECRET,
        "server": server_instance,
    }


@pytest.fixture
def visitor_client(server_instance: ServerHandle) -> Dict[str, Any]:
    client, token = login_visitor(server_instance)
    return {
        "http": client,
        "token": token,
        "server": server_instance,
    }


@pytest.fixture
def stage_session(tmp_path: Path):
    """Factory creating headless CDP / QtWebEngine sessions serving `lisa_client/web`."""
    sessions: List[StageSession] = []

    def _open(
        width: int = 1440,
        height: int = 900,
        block_external: bool = False,
        init_script: Optional[str] = None,
        require_user_gesture_for_audio: bool = False,
        prefer_qt: bool = False,
        query: str = "",
        test_id: str = "STAGE",
    ) -> StageSession:
        web_root = LISA_ROOT / "lisa_client" / "web"
        index_file = web_root / "index.html"
        if not index_file.is_file():
            unmet(
                test_id,
                f"Stage entrypoint {index_file} exists",
                f"Missing {index_file}",
            )
        srv = StaticStageServer(web_root).start()
        try:
            driver = create_stage_driver(
                work_dir=tmp_path / f"stage_{len(sessions) + 1}",
                width=width,
                height=height,
                prefer_qt=prefer_qt,
                require_user_gesture_for_audio=require_user_gesture_for_audio,
            )
        except Exception as exc:
            srv.stop()
            unmet(test_id, "Stage browser driver initializes", repr(exc))

        try:
            if block_external and hasattr(driver, "enable_external_network_block"):
                driver.enable_external_network_block()
            if init_script and hasattr(driver, "add_init_script"):
                driver.add_init_script(init_script)
            sess = StageSession(web_root=web_root, driver=driver, server=srv)
            sess.open_page("index.html", query=query, timeout=10.0)
            sessions.append(sess)
            return sess
        except Exception as exc:
            driver.close()
            srv.stop()
            unmet(test_id, "Stage page loads cleanly", repr(exc))

    yield _open

    for s in reversed(sessions):
        s.close()


@pytest.fixture
def client_launcher(tmp_path: Path):
    """Factory launching isolated `lisa_client` subprocesses with guaranteed tree cleanup."""
    procs: List[ManagedProcess] = []
    counter = {"n": 0}

    def _launch(
        backend_url: str,
        data_dir: Optional[Path] = None,
        extra_args: Optional[List[str]] = None,
        extra_env: Optional[Dict[str, str]] = None,
        cwd: Optional[Path] = None,
        module_name: str = "lisa_client",
        test_id: str = "CLIENT",
    ) -> Tuple[ManagedProcess, Path]:
        _check_package_dir_exists(LISA_ROOT, module_name, test_id)
        counter["n"] += 1
        idx = counter["n"]
        c_dir = Path(data_dir) if data_dir is not None else (tmp_path / f"client_data_{idx}")
        c_dir.mkdir(parents=True, exist_ok=True)

        merged_env: Dict[str, str] = {
            "PYTHONPATH": str(LISA_ROOT),
            "LISA_BACKEND_URL": backend_url,
            "LISA_HEADLESS": "1",
        }
        if extra_env:
            merged_env.update(extra_env)

        env = make_isolated_env(c_dir, extra_env=merged_env)
        py_exe = _lisa_python(LISA_ROOT)
        cmd = [py_exe, "-m", module_name, "--backend-url", backend_url, "--data-dir", str(c_dir)]
        if extra_args:
            cmd.extend(extra_args)

        proc = spawn_process(
            cmd=cmd,
            cwd=cwd or LISA_ROOT,
            env=env,
            log_dir=tmp_path / f"logs_client_{idx}",
            name=f"{module_name}_{idx}",
        )
        procs.append(proc)
        return proc, c_dir

    yield _launch

    for p in reversed(procs):
        p.terminate()
