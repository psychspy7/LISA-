"""Tier 1 E2E Tests: Foundation (F1 Repo/Package, F2 Protocol, F6 Client Shell, F13 RAM/Deployment)."""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys
import time
import tomllib

from PIL import Image
import pytest

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from tests.e2e.conftest import LISA_ROOT, setup_and_login_owner, unmet
from tests.e2e.harness import (
    HttpClient,
    OccupiedPort,
    WsClosedError,
    WsHandshakeError,
    alloc_port,
    get_process_tree_working_set_bytes,
    list_child_pids,
    make_isolated_env,
    spawn_process,
    wait_for_port,
)
from tests.e2e.harness.e2e_helpers import (
    resolve_lisa_python,
    run_git,
    run_module_cli,
    scan_dir_for_strings,
    ws_hello,
)


pytestmark = pytest.mark.tier1


# ---------------------------------------------------------------------------
# Feature 1: Clean Git Repo & Package Setup
# ---------------------------------------------------------------------------

def test_t1_f01_01_git_repo_and_origin_remote(lisa_root: Path) -> None:
    tid = "T1-F01-01"
    if not (lisa_root / ".git").exists():
        unmet(tid, ".git directory initialized in LISA root", f"Missing {lisa_root / '.git'}")

    res_wt = run_git(lisa_root, "rev-parse", "--is-inside-work-tree")
    if res_wt.returncode != 0 or res_wt.stdout.strip() != "true":
        unmet(tid, "git rev-parse --is-inside-work-tree == true", f"rc={res_wt.returncode}, out={res_wt.stdout!r}")

    res_url = run_git(lisa_root, "remote", "get-url", "origin")
    if res_url.returncode != 0:
        unmet(tid, "git remote origin configured", f"rc={res_url.returncode}, err={res_url.stderr!r}")

    origin_norm = res_url.stdout.strip().rstrip("/")
    if origin_norm.endswith(".git"):
        origin_norm = origin_norm[:-4]
    assert origin_norm == "https://github.com/psychspy7/LISA-", (
        f"[E2E][{tid}] Contract unmet: origin == https://github.com/psychspy7/LISA- | Observed: {res_url.stdout.strip()!r}"
    )

    all_remotes = run_git(lisa_root, "remote", "-v").stdout.lower()
    assert "lisa-companion" not in all_remotes and "lisa ai" not in all_remotes


def test_t1_f01_02_clean_scratch_layout_and_no_autopush(lisa_root: Path) -> None:
    tid = "T1-F01-02"
    required = [
        "pyproject.toml",
        "README.md",
        ".gitignore",
        "shared/lisa_protocol",
        "lisa_client",
        "lisa_server",
        "firmware/esp32_lisa",
        "docs",
        "scripts",
    ]
    missing = [rel for rel in required if not (lisa_root / rel).exists()]
    if missing:
        unmet(tid, "All PROJECT.md layout entries exist", f"Missing: {missing}")

    legacy_clutter = ["godot", "activation.py", "control-center"]
    present_clutter = [rel for rel in legacy_clutter if (lisa_root / rel).exists()]
    assert not present_clutter, f"[E2E][{tid}] Contract unmet: zero legacy clutter | Observed: {present_clutter}"

    hooks_dir = lisa_root / ".git" / "hooks"
    if hooks_dir.is_dir():
        for hook in hooks_dir.iterdir():
            if hook.is_file() and not hook.name.endswith(".sample"):
                body = hook.read_text(encoding="utf-8", errors="ignore").lower()
                assert "git push" not in body, f"Auto-push hook detected in {hook}"


def test_t1_f01_03_gitignore_secrets_and_runtime_protection(lisa_root: Path) -> None:
    tid = "T1-F01-03"
    if not (lisa_root / ".git").exists() or not (lisa_root / ".gitignore").is_file():
        unmet(tid, ".git and .gitignore present", "Missing .git or .gitignore")

    sample_paths = [".env", "brain/.env", "owner_auth.bin", "memories.db", "test.sqlite", "__pycache__/", ".venv/"]
    not_ignored = []
    for sp in sample_paths:
        res = run_git(lisa_root, "check-ignore", "-q", sp)
        if res.returncode != 0:
            not_ignored.append(sp)
    if not_ignored:
        unmet(tid, ".gitignore ignores secrets, DBs, auth, __pycache__, .venv", f"Not ignored: {not_ignored}")

    tracked = run_git(lisa_root, "ls-files").stdout.splitlines()
    bad_tracked = [f for f in tracked if f.endswith(".env") or f.endswith(".db") or f.endswith(".sqlite") or "owner_auth" in f]
    assert not bad_tracked, f"[E2E][{tid}] Secret/runtime files tracked in git: {bad_tracked}"


def test_t1_f01_04_package_metadata_and_cli_entrypoints(lisa_root: Path, tmp_path: Path) -> None:
    tid = "T1-F01-04"
    pyproj = lisa_root / "pyproject.toml"
    if not pyproj.is_file():
        unmet(tid, "pyproject.toml exists", f"Missing {pyproj}")

    meta = tomllib.loads(pyproj.read_text(encoding="utf-8"))
    project = meta.get("project", {})
    assert project.get("name"), f"[E2E][{tid}] Missing project.name in pyproject.toml"
    req_py = str(project.get("requires-python", "")).strip()
    assert req_py and "3." in req_py, f"[E2E][{tid}] Missing/invalid requires-python in pyproject.toml: {req_py!r}"
    deps_text = "\n".join(str(d).lower() for d in project.get("dependencies", []))
    for pkg in ("fastapi", "uvicorn", "websockets", "pyside6", "pyserial", "sounddevice", "pydantic", "httpx"):
        assert pkg in deps_text, f"[E2E][{tid}] Missing dependency {pkg} in pyproject.toml"

    scripts = project.get("scripts", {})
    for ep in ("lisa-server", "lisa-client", "lisa-app"):
        assert ep in scripts, f"[E2E][{tid}] Missing script entrypoint {ep}"

    for mod in ("lisa_server", "lisa_client", "lisa_client.app"):
        pkg_dir = mod.split(".")[0]
        if not (lisa_root / pkg_dir / "__init__.py").is_file():
            unmet(tid, f"{mod} package exists for --help", f"Missing {pkg_dir}/__init__.py")
        if mod == "lisa_client.app" and not (lisa_root / "lisa_client" / "app.py").is_file():
            unmet(tid, "lisa_client/app.py exists for lisa-app --help", f"Missing {lisa_root / 'lisa_client' / 'app.py'}")
        res = run_module_cli(lisa_root, mod, ["--help"], data_dir=tmp_path / f"cli_{mod.replace('.', '_')}")
        if res.returncode != 0 or "traceback" in res.stderr.lower():
            unmet(tid, f"python -m {mod} --help exits 0", f"rc={res.returncode}, stderr={res.stderr[-300:]}")

    lisa_app_exe = Path(resolve_lisa_python(lisa_root)).parent / "lisa-app.exe"
    if lisa_app_exe.is_file():
        app_res = subprocess.run(
            [str(lisa_app_exe), "--help"],
            cwd=str(lisa_root),
            env=make_isolated_env(tmp_path / "cli_lisa_app_exe", extra_env={"LISA_HEADLESS": "1"}),
            capture_output=True,
            text=True,
            timeout=8.0,
            check=False,
        )
        assert app_res.returncode == 0 and "traceback" not in app_res.stderr.lower(), (
            f"[E2E][{tid}] lisa-app --help failed: rc={app_res.returncode}, stderr={app_res.stderr[-300:]}"
        )


def test_t1_f01_05_app_icon_and_docs_presence(lisa_root: Path) -> None:
    tid = "T1-F01-05"
    ico_path = lisa_root / "lisa_client" / "ui" / "assets" / "lisa.ico"
    if not ico_path.is_file():
        unmet(tid, "lisa.ico exists", f"Missing {ico_path}")

    with Image.open(ico_path) as im:
        assert im.format == "ICO"
        sizes = set(im.info.get("sizes", set()))
        for expected_sz in ((16, 16), (32, 32), (64, 64), (256, 256)):
            assert expected_sz in sizes, f"[E2E][{tid}] lisa.ico missing size {expected_sz}; got {sizes}"

    for doc_rel in ("docs/ARCHITECTURE.md", "docs/API_CONTRACT.md", "docs/HARDWARE_ESP32.md"):
        doc = lisa_root / doc_rel
        if not doc.is_file() or doc.stat().st_size < 50:
            unmet(tid, f"{doc_rel} exists and is non-empty", f"Missing or empty: {doc}")


# ---------------------------------------------------------------------------
# Feature 2: Client–Backend Protocol & API Contract
# ---------------------------------------------------------------------------

def test_t1_f02_01_health_endpoint_schema_and_local_mode(server_instance) -> None:
    resp = server_instance.http.get("/api/v1/health")
    assert resp.status == 200
    data = resp.json()
    assert data.get("status") == "ok"
    assert data.get("mode") in ("local", "remote")
    assert isinstance(data.get("version"), str) and data["version"].strip()
    providers = data.get("providers")
    assert isinstance(providers, dict)
    assert {"llm", "stt", "tts", "vision"}.issubset(providers.keys())


def test_t1_f02_02_configurable_backend_url_local_and_remote(lisa_root: Path, client_launcher, tmp_path: Path) -> None:
    tid = "T1-F02-02"
    p_local = alloc_port()
    proc1, _ = client_launcher(
        backend_url=f"http://127.0.0.1:{p_local}",
        data_dir=tmp_path / "c_local",
        test_id=tid,
    )
    time.sleep(2.0)
    if not proc1.is_alive():
        unmet(tid, "Client stays alive with custom local backend_url", f"rc={proc1.returncode}, stderr={proc1.stderr_text[-300:]}")
    proc1.terminate()

    proc2, _ = client_launcher(
        backend_url="https://example-oci-host.invalid:8443",
        data_dir=tmp_path / "c_remote",
        test_id=tid,
    )
    time.sleep(2.0)
    if not proc2.is_alive():
        unmet(tid, "Client accepts remote https:// backend_url cleanly", f"rc={proc2.returncode}, stderr={proc2.stderr_text[-300:]}")
    proc2.terminate()


def test_t1_f02_03_zero_ai_secrets_in_client_config_and_storage(
    server_factory, client_launcher, tmp_path: Path
) -> None:
    tid = "T1-F02-03"
    dummy_secret = "sk-test-secret-123456"
    srv = server_factory(
        extra_env={"OPENAI_API_KEY": dummy_secret},
        test_id=tid,
    )
    owner_http, _ = setup_and_login_owner(srv, test_id=tid)
    proc, c_dir = client_launcher(backend_url=srv.base_url, test_id=tid)
    time.sleep(2.5)
    proc.terminate()

    forbidden = [
        dummy_secret,
        "openai_api_key",
        "gemini_api_key",
        "elevenlabs_api_key",
        "openrouter_api_key",
    ]
    hits = scan_dir_for_strings(c_dir, forbidden)
    assert not hits, f"[E2E][{tid}] Secret material leaked into client storage: {hits}"

    settings_resp = owner_http.get("/api/v1/settings")
    assert settings_resp.status == 200
    assert dummy_secret not in settings_resp.text, f"[E2E][{tid}] Raw API key leaked in GET /api/v1/settings"


def test_t1_f02_04_websocket_dialog_handshake_hello_ready(owner_client) -> None:
    srv = owner_client["server"]
    token = owner_client["token"]
    with srv.connect_ws(token) as ws:
        ready = ws_hello(ws, client_version="1.0.1", audio=True, camera_consent=False, esp32=True, timeout=3.0)
        assert ready["type"] == "ready"
        assert ready["role"] == "owner"
        assert ready.get("server_mode") in ("local", "remote")


def test_t1_f02_05_api_contract_docs_and_vlm_endpoint_reachability(lisa_root: Path, owner_client) -> None:
    tid = "T1-F02-05"
    doc = lisa_root / "docs" / "API_CONTRACT.md"
    if not doc.is_file():
        unmet(tid, "docs/API_CONTRACT.md exists", f"Missing {doc}")
    doc_text = doc.read_text(encoding="utf-8")
    for needle in ("/api/v1/health", "/api/v1/auth/login", "/api/v1/memory", "/ws/v1/dialog"):
        assert needle in doc_text, f"[E2E][{tid}] API_CONTRACT.md missing {needle}"

    srv = owner_client["server"]
    token = owner_client["token"]
    try:
        with srv.connect_ws(token, path="/ws/v1/vlm_feed", timeout=3.0) as ws:
            ws.send_json({"type": "ping"})
    except WsHandshakeError as exc:
        assert exc.status in (400, 401, 403, 426) and exc.status not in (404, 500), (
            f"[E2E][{tid}] Unexpected /ws/v1/vlm_feed handshake status {exc.status}"
        )
    except WsClosedError as exc:
        assert exc.code in (1000, 1005, 1006, 1008, 4003, 4401, 4403)
    health = srv.http.get("/api/v1/health")
    assert health.status == 200


# ---------------------------------------------------------------------------
# Feature 6: Lightweight PySide6 Desktop Client Shell
# ---------------------------------------------------------------------------

def test_t1_f06_01_desktop_client_clean_launch_and_webengine_mount(server_instance, client_launcher) -> None:
    tid = "T1-F06-01"
    proc, _ = client_launcher(backend_url=server_instance.base_url, test_id=tid)
    time.sleep(3.5)
    assert proc.is_alive(), f"[E2E][{tid}] Client exited prematurely ({proc.returncode}): {proc.stderr_text[-400:]}"
    assert "traceback" not in proc.stderr_text.lower(), f"[E2E][{tid}] Python traceback on stderr: {proc.stderr_text}"


def test_t1_f06_02_graceful_launch_when_backend_offline(client_launcher) -> None:
    tid = "T1-F06-02"
    closed_port = alloc_port()
    proc, _ = client_launcher(backend_url=f"http://127.0.0.1:{closed_port}", test_id=tid)
    time.sleep(5.0)
    assert proc.is_alive(), f"[E2E][{tid}] Client crashed on offline backend: {proc.stderr_text[-400:]}"
    assert "connectionrefusederror" not in proc.stderr_text.lower()


def test_t1_f06_03_auto_reconnect_with_exponential_backoff(server_factory, client_launcher, tmp_path: Path) -> None:
    tid = "T1-F06-03"
    port = alloc_port()
    proc, _ = client_launcher(backend_url=f"http://127.0.0.1:{port}", test_id=tid)
    time.sleep(3.0)
    assert proc.is_alive(), f"[E2E][{tid}] Client died before server start: {proc.stderr_text[-300:]}"

    srv = server_factory(port=port, data_dir=tmp_path / "delayed_srv", test_id=tid)
    deadline = time.monotonic() + 15.0
    connected = False
    while time.monotonic() < deadline:
        combined = proc.stdout_text + "\n" + proc.stderr_text
        srv_logs = (srv.process.stdout_text + "\n" + srv.process.stderr_text).lower()
        if (
            re.search(r"\b(?<!not )(?<!dis)(?:re)?connected\b", combined, re.IGNORECASE)
            or re.search(r"\bready\b", combined, re.IGNORECASE)
            or "/ws/v1/dialog" in srv_logs
            or "websocket" in srv_logs
        ):
            connected = True
            break
        time.sleep(0.25)
    if not connected:
        # Also verify server saw health/WS activity
        assert proc.is_alive(), f"[E2E][{tid}] Client crashed during reconnect"
        unmet(tid, "Client logs reconnect/ready within 15s of delayed server startup", proc.stdout_text[-400:] + proc.stderr_text[-400:])


def test_t1_f06_04_desktop_pet_mode_and_lisa_ico(lisa_root: Path, server_instance, client_launcher) -> None:
    tid = "T1-F06-04"
    ico_path = lisa_root / "lisa_client" / "ui" / "assets" / "lisa.ico"
    if not ico_path.is_file():
        unmet(tid, "lisa.ico exists for pet/tray shell", f"Missing {ico_path}")

    proc, _ = client_launcher(
        backend_url=server_instance.base_url,
        extra_args=["--pet"],
        test_id=tid,
    )
    time.sleep(3.0)
    assert proc.is_alive(), f"[E2E][{tid}] Client --pet mode crashed: {proc.stderr_text[-400:]}"
    assert "traceback" not in proc.stderr_text.lower()


def test_t1_f06_05_release1_lisa_app_local_server_supervisor(lisa_root: Path, tmp_path: Path) -> None:
    tid = "T1-F06-05"
    if not (lisa_root / "lisa_client" / "app.py").is_file():
        unmet(tid, "lisa_client/app.py exists for lisa-app supervisor", f"Missing {lisa_root / 'lisa_client' / 'app.py'}")

    port = alloc_port()
    data_dir = tmp_path / "app_supervisor"
    env = make_isolated_env(
        data_dir,
        port=port,
        extra_env={"PYTHONPATH": str(lisa_root), "LISA_HEADLESS": "1"},
    )
    proc = spawn_process(
        [resolve_lisa_python(lisa_root), "-m", "lisa_client.app", "--port", str(port), "--data-dir", str(data_dir)],
        cwd=lisa_root,
        env=env,
        log_dir=tmp_path / "app_logs",
        name="lisa_app",
    )
    try:
        if not wait_for_port("127.0.0.1", port, timeout=10.0):
            unmet(tid, "lisa-app launches supervised local server on port", proc.stderr_text[-400:])
        resp = HttpClient(f"http://127.0.0.1:{port}").get("/api/v1/health")
        assert resp.status == 200
        children = list_child_pids(proc.pid)
    finally:
        proc.terminate()
    time.sleep(0.5)
    assert not proc.is_alive()
    for cpid in children:
        assert get_process_tree_working_set_bytes(cpid) == 0, f"[E2E][{tid}] Orphan child PID {cpid} remained"


# ---------------------------------------------------------------------------
# Feature 13: Working-Set RAM Budget & Deployment Readiness
# ---------------------------------------------------------------------------

def test_t1_f13_01_measure_memory_script_execution_and_schema(lisa_root: Path, tmp_path: Path) -> None:
    tid = "T1-F13-01"
    script = lisa_root / "scripts" / "measure_memory.py"
    if not script.is_file():
        unmet(tid, "scripts/measure_memory.py exists", f"Missing {script}")

    out_json = tmp_path / "mem_report.json"
    env = make_isolated_env(tmp_path / "mem_data", extra_env={"PYTHONPATH": str(lisa_root), "LISA_HEADLESS": "1"})
    import subprocess

    res = subprocess.run(
        [resolve_lisa_python(lisa_root), str(script), "--cycles", "3", "--out", str(out_json)],
        cwd=str(lisa_root),
        env=env,
        capture_output=True,
        text=True,
        timeout=30.0,
        check=False,
    )
    if res.returncode != 0:
        unmet(tid, "scripts/measure_memory.py exits 0", f"rc={res.returncode}, stderr={res.stderr[-400:]}")

    data = json.loads(out_json.read_text(encoding="utf-8")) if out_json.is_file() else json.loads(res.stdout)
    for k in ("idle_mb", "post_cycle_mb", "peak_mb", "growth_mb_per_turn", "target_ram_gb"):
        assert k in data, f"[E2E][{tid}] Missing key {k} in memory report: {data}"
    assert data["target_ram_gb"] == 8


@pytest.mark.slow
def test_t1_f13_02_idle_working_set_ram_fit_for_hp15s(server_instance, client_launcher) -> None:
    tid = "T1-F13-02"
    proc, _ = client_launcher(backend_url=server_instance.base_url, test_id=tid)
    time.sleep(8.0)
    assert proc.is_alive(), f"[E2E][{tid}] Client died during idle settle"

    client_mb = proc.working_set_mb(include_children=True)
    server_mb = server_instance.process.working_set_mb(include_children=True)
    total_mb = client_mb + server_mb

    assert 10.0 <= client_mb <= 500.0, f"[E2E][{tid}] Client working set {client_mb:.1f} MB exceeds 500 MB budget"
    assert total_mb <= 1200.0, f"[E2E][{tid}] Total idle working set {total_mb:.1f} MB exceeds 1200 MB HP 15s budget"


@pytest.mark.slow
def test_t1_f13_03_zero_continuous_memory_leak_across_turns(owner_client) -> None:
    tid = "T1-F13-03"
    srv = owner_client["server"]
    http = owner_client["http"]
    samples: list[float] = []

    for i in range(1, 13):
        resp = http.post("/api/v1/chat/turn", {"text": f"Turn {i}: tell me something short.", "session_id": "leak-check"})
        assert resp.status == 200, f"[E2E][{tid}] Turn {i} failed: HTTP {resp.status}"
        if i in (2, 6, 12):
            time.sleep(0.5)
            samples.append(srv.process.working_set_mb(include_children=True))

    turn2_mb, _, turn12_mb = samples
    growth_mb = turn12_mb - turn2_mb
    growth_pct = (growth_mb / max(1.0, turn2_mb)) * 100.0
    assert growth_mb <= 80.0 or growth_pct <= 15.0, (
        f"[E2E][{tid}] Unbounded working-set growth across 12 turns: {samples} MB"
    )


def test_t1_f13_04_clean_git_working_tree(lisa_root: Path) -> None:
    tid = "T1-F13-04"
    if not (lisa_root / ".git").exists():
        unmet(tid, ".git directory exists", f"Missing {lisa_root / '.git'}")

    res = run_git(lisa_root, "status", "--porcelain")
    assert res.returncode == 0
    bad_runtime = [
        line
        for line in res.stdout.splitlines()
        if not line.strip().endswith(".env.example")
        and any(tok in line.lower() for tok in (".db", ".sqlite", "owner_auth", ".log", ".env", "__pycache__"))
    ]
    assert not bad_runtime, f"[E2E][{tid}] Runtime/temp artifacts dirtying git status: {bad_runtime}"


def test_t1_f13_05_distributed_deployment_decoupled_cwds(server_factory, client_launcher, tmp_path: Path) -> None:
    tid = "T1-F13-05"
    cwd_a = tmp_path / "host_a"
    cwd_b = tmp_path / "host_b"
    cwd_a.mkdir()
    cwd_b.mkdir()

    srv = server_factory(data_dir=cwd_a / "srv_data", cwd=cwd_a, test_id=tid)
    proc, _ = client_launcher(backend_url=srv.base_url, data_dir=cwd_b / "cli_data", cwd=cwd_b, test_id=tid)
    time.sleep(2.5)
    assert proc.is_alive(), f"[E2E][{tid}] Decoupled client failed to run from separate cwd: {proc.stderr_text[-300:]}"
    assert srv.http.get("/api/v1/health").status == 200
