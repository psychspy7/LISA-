"""Tier 2 E2E Boundary Tests: Repo, Protocol, Character Rig, Stage, Audio UI & Desktop Client (F1-F6)."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time

from PIL import Image
import pytest

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from tests.e2e.conftest import setup_and_login_owner, unmet
from tests.e2e.harness import (
    OccupiedPort,
    WsClosedError,
    WsHandshakeError,
    WsTimeoutError,
    alloc_port,
    check_chroma_fringe,
    compute_silhouette_bbox,
    get_process_tree_working_set_bytes,
    list_child_pids,
    make_isolated_env,
    spawn_process,
)
from tests.e2e.harness.e2e_helpers import resolve_lisa_python, run_git, run_module_cli, ws_hello


pytestmark = pytest.mark.tier2


# ---------------------------------------------------------------------------
# Feature 1 Boundaries
# ---------------------------------------------------------------------------

def test_t2_f01_01_env_ignored_by_gitignore(lisa_root: Path) -> None:
    tid = "T2-F01-01"
    if not (lisa_root / ".git").exists():
        unmet(tid, ".git repo exists", f"Missing {lisa_root / '.git'}")
    res = run_git(lisa_root, "check-ignore", "-v", ".env")
    assert res.returncode == 0, f"[E2E][{tid}] .env is not ignored by .gitignore"
    status = run_git(lisa_root, "status", "--short", ".env").stdout.strip()
    assert status == "", f"[E2E][{tid}] .env appears in git status: {status!r}"


def test_t2_f01_02_headless_server_cli_without_gui_display(lisa_root: Path, tmp_path: Path) -> None:
    tid = "T2-F01-02"
    if not (lisa_root / "lisa_server" / "__init__.py").is_file():
        unmet(tid, "lisa_server package exists", f"Missing {lisa_root / 'lisa_server'}")
    res = run_module_cli(
        lisa_root,
        "lisa_server",
        ["--help"],
        data_dir=tmp_path / "srv_hl",
        extra_env={"LISA_HEADLESS": "1", "DISPLAY": ""},
    )
    assert res.returncode == 0, f"[E2E][{tid}] Headless lisa_server --help failed: {res.stderr[-300:]}"


def test_t2_f01_03_unknown_cli_flag_clean_usage_exit(lisa_root: Path, tmp_path: Path) -> None:
    tid = "T2-F01-03"
    for mod in ("lisa_server", "lisa_client"):
        if not (lisa_root / mod / "__init__.py").is_file():
            unmet(tid, f"{mod} exists", f"Missing {mod}/__init__.py")
        res = run_module_cli(lisa_root, mod, ["--unknown-flag-xyz"], data_dir=tmp_path / f"bad_{mod}")
        assert res.returncode != 0
        assert "traceback" not in res.stderr.lower(), f"[E2E][{tid}] {mod} dumped traceback on invalid flag"


def test_t2_f01_04_single_origin_remote_no_stray_remotes(lisa_root: Path) -> None:
    tid = "T2-F01-04"
    if not (lisa_root / ".git").exists():
        unmet(tid, ".git repo exists", f"Missing {lisa_root / '.git'}")
    remotes = [ln.strip() for ln in run_git(lisa_root, "remote").stdout.splitlines() if ln.strip()]
    assert remotes == ["origin"], f"[E2E][{tid}] Expected only ['origin'], got {remotes}"
    url = run_git(lisa_root, "remote", "get-url", "origin").stdout.strip().rstrip("/")
    if url.endswith(".git"):
        url = url[:-4]
    assert url == "https://github.com/psychspy7/LISA-"


def test_t2_f01_05_lisa_ico_header_and_multiresolution_integrity(lisa_root: Path) -> None:
    tid = "T2-F01-05"
    ico = lisa_root / "lisa_client" / "ui" / "assets" / "lisa.ico"
    if not ico.is_file():
        unmet(tid, "lisa.ico exists", f"Missing {ico}")
    raw = ico.read_bytes()
    assert raw[:4] == b"\x00\x00\x01\x00", f"[E2E][{tid}] Invalid ICO header bytes: {raw[:4]!r}"
    with Image.open(ico) as im:
        sizes = im.info.get("sizes", set())
        assert len(sizes) >= 5, f"[E2E][{tid}] Expected >= 5 icon resolutions, got {sizes}"


# ---------------------------------------------------------------------------
# Feature 2 Boundaries
# ---------------------------------------------------------------------------

def test_t2_f02_01_malformed_backend_url_client_stays_alive(client_launcher, tmp_path: Path) -> None:
    tid = "T2-F02-01"
    for idx, bad_url in enumerate(("", "not-a-url", "ftp://bad-host")):
        proc, _ = client_launcher(
            backend_url=bad_url,
            data_dir=tmp_path / f"bad_url_{idx}",
            test_id=tid,
        )
        time.sleep(2.0)
        assert proc.is_alive(), f"[E2E][{tid}] Client crashed on backend_url={bad_url!r}: {proc.stderr_text[-300:]}"
        proc.terminate()


def test_t2_f02_02_ws_missing_or_garbage_token_rejected_cleanly(server_instance) -> None:
    tid = "T2-F02-02"
    for q in ("", "?token=garbage-token-xyz"):
        try:
            with server_instance.connect_ws("", path=f"/ws/v1/dialog{q}", timeout=3.0) as ws:
                # If upgraded, server must close cleanly or assign restricted/error without 500
                ws.send_json({"type": "hello", "client_version": "1.0.0", "capabilities": {}})
                msg = ws.recv_json(timeout=2.0)
                assert msg.get("type") in ("error", "ready")
                if msg.get("type") == "ready":
                    assert msg.get("role") != "owner"
        except (WsHandshakeError, WsClosedError):
            pass
    assert server_instance.http.get("/api/v1/health").status == 200


def test_t2_f02_03_oversized_http_json_payload_on_chat_turn(owner_client) -> None:
    http = owner_client["http"]
    resp = http.post("/api/v1/chat/turn", {"text": "A" * 200_000, "session_id": "big-1"})
    assert resp.status in (400, 413, 422)
    assert owner_client["server"].http.get("/api/v1/health").status == 200


def test_t2_f02_04_corrupted_non_json_and_binary_garbage_ws_frame(owner_client) -> None:
    srv = owner_client["server"]
    token = owner_client["token"]
    msg = None
    try:
        with srv.connect_ws(token) as ws:
            ws.send_text("{{{not-json")
            try:
                ws.send_bytes(os.urandom(64))
                msg = ws.recv_json(timeout=1.5)
            except (WsClosedError, WsTimeoutError, ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                msg = None
    except (WsClosedError, ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
        pass
    if msg is not None:
        assert msg.get("type") == "error", (
            f"[E2E][T2-F02-04] Unexpected WS frame type after malformed input: {msg}"
        )
    # Server remains healthy for subsequent valid connection
    with srv.connect_ws(token) as ws2:
        assert ws_hello(ws2)["type"] == "ready"


def test_t2_f02_05_unknown_ws_message_type_handled_gracefully(owner_client) -> None:
    srv = owner_client["server"]
    with srv.connect_ws(owner_client["token"]) as ws:
        ws_hello(ws)
        ws.send_json({"type": "unknown_future_op", "foo": 123})
        time.sleep(0.3)
        # Session must stay alive for a normal turn
        ws.send_json({"type": "user_text", "text": "Still working?", "session_id": "unk-1"})
        frames = ws.collect_json_until(lambda acc, last: last.get("type") == "ai_end", timeout=8.0)
        assert any(f.get("type") == "ai_end" for f in frames)


# ---------------------------------------------------------------------------
# Feature 3 Boundaries
# ---------------------------------------------------------------------------

@pytest.mark.browser
def test_t2_f03_01_missing_sprite_manifest_graceful_fallback(stage_session) -> None:
    tid = "T2-F03-01"
    sess = stage_session(width=1440, height=900, test_id=tid)
    has_init = sess.evaluate("Boolean(window.AvatarEngine && typeof window.AvatarEngine.init === 'function')")
    if not has_init:
        unmet(tid, "window.AvatarEngine.init() exposed on stage", f"AvatarEngine.init={has_init}")

    req_mark = len(sess.server.requests)
    res = sess.evaluate(
        """(async () => {
            try {
                const out = await window.AvatarEngine.init(document.body, 'assets/lisa/nonexistent_manifest_xyz.json');
                const dbg = window.AvatarEngine.getDebugState ? window.AvatarEngine.getDebugState() : {};
                return {ok: true, out: out ?? null, dbg};
            } catch (e) {
                return {ok: false, err: String(e)};
            }
        })()"""
    )
    assert isinstance(res, dict)
    requested_paths = [path for _, path, _ in sess.server.requests[req_mark:]]
    assert any("nonexistent_manifest_xyz.json" in p for p in requested_paths), (
        f"[E2E][{tid}] AvatarEngine.init did not request nonexistent manifest (no-op): {requested_paths}"
    )
    if res.get("ok"):
        dbg = res.get("dbg") or {}
        assert (
            res.get("out") is False
            or bool(dbg.get("error") or dbg.get("fallback") or dbg.get("state") == "offline")
        ), f"[E2E][{tid}] Missing manifest did not reject or record fallback/error state: {res}"
    assert sess.evaluate("Boolean(document.body)") is True


@pytest.mark.browser
def test_t2_f03_02_extreme_viewport_aspect_ratios(stage_session) -> None:
    tid = "T2-F03-02"
    sess = stage_session(width=1440, height=900, test_id=tid)
    for w, h in ((800, 600), (1440, 900), (1920, 1080), (390, 844)):
        sess.driver.set_viewport(w, h)
        time.sleep(0.25)
        dbg = sess.get_debug_state()
        assert math.isfinite(float(dbg["zoom"])), f"[E2E][{tid}] NaN zoom at {w}x{h}"
        shot = sess.capture_screenshot()
        bbox = compute_silhouette_bbox(shot)
        assert not bbox["empty"], f"[E2E][{tid}] Blank canvas at {w}x{h}"


@pytest.mark.browser
def test_t2_f03_03_empty_or_corrupt_manifest_url_tolerance(stage_session) -> None:
    tid = "T2-F03-03"
    sess = stage_session(width=1440, height=900, test_id=tid)
    has_init = sess.evaluate("Boolean(window.AvatarEngine && typeof window.AvatarEngine.init === 'function')")
    if not has_init:
        unmet(tid, "window.AvatarEngine.init() exposed on stage", f"AvatarEngine.init={has_init}")

    res = sess.evaluate(
        """(async () => {
            try {
                const out = await window.AvatarEngine.init(document.body, '');
                const dbg = window.AvatarEngine.getDebugState ? window.AvatarEngine.getDebugState() : {};
                return {threw: false, out: out ?? null, dbg};
            } catch (e) {
                return {threw: true, err: String(e)};
            }
        })()"""
    )
    assert isinstance(res, dict)
    if not res.get("threw"):
        dbg = res.get("dbg") or {}
        out = res.get("out")
        assert (
            out is False
            or (isinstance(out, dict) and (out.get("ok") is False or out.get("error")))
            or bool(dbg.get("error") or dbg.get("fallback") or dbg.get("state") == "offline")
        ), f"[E2E][{tid}] AvatarEngine.init('') silently succeeded as no-op without error/fallback: {res}"
    assert sess.evaluate("Boolean(document.body)") is True


def test_t2_f03_04_build_lisa_rig_missing_references_fails_cleanly(lisa_root: Path, tmp_path: Path) -> None:
    tid = "T2-F03-04"
    script = lisa_root / "scripts" / "build_lisa_rig.py"
    if not script.is_file():
        unmet(tid, "scripts/build_lisa_rig.py exists", f"Missing {script}")

    empty_ref = tmp_path / "empty_refs"
    empty_ref.mkdir()
    out_dir = tmp_path / "out_rig"
    env = make_isolated_env(tmp_path / "rig_err", extra_env={"PYTHONPATH": str(lisa_root)})
    res = subprocess.run(
        [resolve_lisa_python(lisa_root), str(script), "--ref-dir", str(empty_ref), "--out", str(out_dir)],
        cwd=str(lisa_root),
        env=env,
        capture_output=True,
        text=True,
        timeout=15.0,
        check=False,
    )
    assert res.returncode != 0, f"[E2E][{tid}] Expected non-zero exit when ref-dir is empty"


def test_t2_f03_05_sprite_bounds_and_alpha_cleanliness_all_parts(lisa_root: Path) -> None:
    tid = "T2-F03-05"
    assets_dir = lisa_root / "lisa_client" / "web" / "assets" / "lisa"
    if not assets_dir.is_dir():
        unmet(tid, "assets/lisa directory exists", f"Missing {assets_dir}")

    pngs = sorted(assets_dir.rglob("*.png"))
    if not pngs:
        unmet(tid, "Rig PNG sprites present", "0 PNG files")

    for png in pngs:
        with Image.open(png) as im:
            rgba = im.convert("RGBA")
            alpha_bbox = rgba.getchannel("A").getbbox()
            assert alpha_bbox is not None, f"[E2E][{tid}] Fully transparent empty sprite: {png.name}"
            assert check_chroma_fringe(rgba)["passed"], f"[E2E][{tid}] Dirty alpha/chroma on {png.name}"


# ---------------------------------------------------------------------------
# Feature 4 Boundaries
# ---------------------------------------------------------------------------

@pytest.mark.browser
def test_t2_f04_01_low_memory_gpu_texture_cap_scaling(stage_session) -> None:
    tid = "T2-F04-01"
    init_js = "Object.defineProperty(navigator, 'deviceMemory', { get: () => 2, configurable: true });"
    sess = stage_session(width=1440, height=900, init_script=init_js, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)
    dbg = sess.get_debug_state()
    assert "maxTextureSize" in dbg, f"[E2E][{tid}] getDebugState() missing maxTextureSize: {dbg}"
    assert 0 < int(dbg["maxTextureSize"]) <= 2048, (
        f"[E2E][{tid}] Expected 0 < maxTextureSize <= 2048 for 2GB deviceMemory, got {dbg['maxTextureSize']}"
    )
    assert not sess.driver.js_exceptions


@pytest.mark.browser
def test_t2_f04_02_unknown_and_empty_emotion_key_fallback(stage_session) -> None:
    tid = "T2-F04-02"
    sess = stage_session(width=1440, height=900, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)
    sess.evaluate("window.AvatarEngine.setEmotion('nonexistent_mood_999')")
    assert "neutral" in str(sess.get_debug_state()["emotion"]).lower()
    sess.evaluate("window.AvatarEngine.setEmotion('')")
    assert "neutral" in str(sess.get_debug_state()["emotion"]).lower()
    assert not sess.driver.js_exceptions


@pytest.mark.browser
def test_t2_f04_03_out_of_bounds_and_nan_pointer_gaze_clamping(stage_session) -> None:
    tid = "T2-F04-03"
    sess = stage_session(width=1440, height=900, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)
    sess.evaluate("window.AvatarEngine.setPointerGaze(-99.0, 99.0)")
    time.sleep(0.15)
    dbg1 = sess.get_debug_state()
    assert math.isfinite(float(dbg1["headTilt"])) and abs(float(dbg1["headTilt"])) <= 30.0

    sess.evaluate("window.AvatarEngine.setPointerGaze(NaN, Infinity)")
    time.sleep(0.15)
    dbg2 = sess.get_debug_state()
    assert math.isfinite(float(dbg2["headTilt"]))
    assert not sess.driver.js_exceptions


@pytest.mark.browser
def test_t2_f04_04_unknown_gesture_and_invalid_state_fallback(stage_session) -> None:
    tid = "T2-F04-04"
    sess = stage_session(width=1440, height=900, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)
    sess.evaluate("window.AvatarEngine.triggerGesture('backflip_invalid')")
    sess.evaluate("window.AvatarEngine.setState('invalid_state_xyz')")
    dbg = sess.get_debug_state()
    assert dbg["gesture"] == "none"
    assert dbg["state"] in ("idle", "listening", "thinking", "speaking", "offline")


@pytest.mark.browser
def test_t2_f04_05_rapid_state_toggle_storm_stability(stage_session) -> None:
    tid = "T2-F04-05"
    sess = stage_session(width=1440, height=900, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)
    sess.evaluate(
        """(() => {
            for (let i = 0; i < 20; i++) {
                window.AvatarEngine.setState(i % 2 === 0 ? 'speaking' : 'idle');
            }
        })()"""
    )
    time.sleep(0.3)
    dbg = sess.get_debug_state()
    assert dbg["state"] == "idle"
    assert math.isfinite(float(dbg["zoom"])) and float(dbg["zoom"]) > 0.0
    assert not sess.driver.js_exceptions


# ---------------------------------------------------------------------------
# Feature 5 Boundaries
# ---------------------------------------------------------------------------

@pytest.mark.browser
def test_t2_f05_01_out_of_range_mouth_metrics_clamping(stage_session) -> None:
    tid = "T2-F05-01"
    sess = stage_session(width=1440, height=900, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)
    sess.evaluate("window.AvatarEngine.setMouthMetrics(-5.0, 10.0)")
    dbg = sess.get_debug_state()
    assert 0.0 <= float(dbg["mouthOpen"]) <= 1.0
    assert -1.0 <= float(dbg["mouthForm"]) <= 1.0

    sess.evaluate("window.AvatarEngine.setMouthMetrics(NaN, NaN)")
    dbg2 = sess.get_debug_state()
    assert math.isfinite(float(dbg2["mouthOpen"])) and math.isfinite(float(dbg2["mouthForm"]))


@pytest.mark.browser
def test_t2_f05_02_corrupt_base64_and_truncated_wav_in_audio_player(stage_session) -> None:
    tid = "T2-F05-02"
    sess = stage_session(width=1440, height=900, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)
    has_ap = sess.evaluate("Boolean(window.AudioPlayer && typeof window.AudioPlayer.enqueue === 'function')")
    if not has_ap:
        unmet(tid, "window.AudioPlayer.enqueue available", "AudioPlayer.enqueue missing")

    sess.evaluate(
        """(() => {
            window.AudioPlayer.enqueue('!!!not-base64!!!', {emotion: 'neutral'});
            window.AudioPlayer.enqueue('UklGRg==', {emotion: 'neutral'});
        })()"""
    )
    time.sleep(0.3)
    assert not sess.driver.js_exceptions, f"[E2E][{tid}] Corrupt audio threw uncaught JS exception: {sess.driver.js_exceptions}"


@pytest.mark.browser
def test_t2_f05_03_xss_html_injection_in_subtitle_pill(stage_session) -> None:
    tid = "T2-F05-03"
    sess = stage_session(width=1440, height=900, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)
    has_set_sub = sess.evaluate("Boolean(window.LisaUI && typeof window.LisaUI.setSubtitle === 'function')")
    if not has_set_sub:
        unmet(tid, "window.LisaUI.setSubtitle() exposed on stage", f"LisaUI.setSubtitle={has_set_sub}")
    payload = '<img src=x onerror="window.__xss=1">'
    sess.evaluate(f"window.LisaUI.setSubtitle({json.dumps(payload)})")
    time.sleep(0.15)
    assert sess.evaluate("window.__xss === undefined") is True
    sub_text = sess.evaluate(
        """(() => {
            const sub = document.querySelector('[data-testid="subtitle-pill"], .subtitle-pill, #subtitle-pill');
            return sub ? sub.textContent : '';
        })()"""
    )
    assert "<img" in (sub_text or ""), f"[E2E][{tid}] Literal payload missing from subtitle pill: {sub_text!r}"


@pytest.mark.browser
def test_t2_f05_04_voice_volume_slider_bounds(stage_session) -> None:
    tid = "T2-F05-04"
    sess = stage_session(width=1440, height=900, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)
    btn_rect = sess.evaluate(
        """(() => {
            const el = document.querySelector('[data-testid="settings-btn"], #settings-btn, button[aria-label*="setting" i]');
            if (!el) return null;
            const r = el.getBoundingClientRect();
            return {x: r.left + r.width / 2, y: r.top + r.height / 2};
        })()"""
    )
    if not btn_rect:
        unmet(tid, "Settings drawer button present in stage UI", "Settings button not found")
    sess.driver.click_point(btn_rect["x"], btn_rect["y"])
    time.sleep(0.2)

    res = sess.evaluate(
        """(() => {
            const slider = document.querySelector('[data-testid="volume-slider"], #volume-slider, input[type="range"]');
            if (!slider) return null;
            slider.value = -10; slider.dispatchEvent(new Event('input', {bubbles: true}));
            const low = Number(slider.value);
            slider.value = 200; slider.dispatchEvent(new Event('input', {bubbles: true}));
            const high = Number(slider.value);
            slider.value = 0; slider.dispatchEvent(new Event('input', {bubbles: true}));
            const zero = Number(slider.value);
            return {low, high, zero};
        })()"""
    )
    if res is None:
        unmet(tid, "Volume slider range input exists in Settings drawer", "Slider element missing")
    assert 0 <= res["low"] <= 100
    assert 0 <= res["high"] <= 100
    assert res["zero"] == 0


@pytest.mark.browser
def test_t2_f05_05_rapid_double_stop_and_ptt_micro_tap(stage_session) -> None:
    tid = "T2-F05-05"
    sess = stage_session(width=1440, height=900, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)
    stop_pt = sess.evaluate(
        """(() => {
            const el = document.querySelector('[data-testid="stop-btn"], #stop-btn, button[aria-label*="stop" i]');
            if (!el) return null;
            const r = el.getBoundingClientRect();
            return {x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height};
        })()"""
    )
    if stop_pt is None:
        unmet(tid, "Stop interrupt button present in stage DOM", "Stop button missing")

    if stop_pt["w"] > 0 and stop_pt["h"] > 0:
        sess.driver.click_point(stop_pt["x"], stop_pt["y"])
        sess.driver.click_point(stop_pt["x"], stop_pt["y"])
    else:
        sess.evaluate(
            """(() => {
                const el = document.querySelector('[data-testid="stop-btn"], #stop-btn, button[aria-label*="stop" i]');
                if (el) { el.click(); el.click(); }
            })()"""
        )
    time.sleep(0.1)

    ptt_pt = sess.evaluate(
        """(() => {
            const el = document.querySelector('[data-testid="ptt-btn"], #ptt-btn, [data-testid="mic-btn"], #mic-btn');
            if (!el) return null;
            const r = el.getBoundingClientRect();
            return {x: r.left + r.width / 2, y: r.top + r.height / 2};
        })()"""
    )
    if ptt_pt is None:
        unmet(tid, "PTT / Mic button present in stage DOM", "PTT button missing")

    sess.driver.mouse_down(ptt_pt["x"], ptt_pt["y"])
    time.sleep(0.05)
    sess.driver.mouse_up(ptt_pt["x"], ptt_pt["y"])
    time.sleep(0.2)
    assert not sess.driver.js_exceptions
    assert sess.get_debug_state()["state"] != "listening"


# ---------------------------------------------------------------------------
# Feature 6 Boundaries
# ---------------------------------------------------------------------------

def test_t2_f06_01_server_killed_mid_session_client_enters_offline(server_factory, client_launcher) -> None:
    tid = "T2-F06-01"
    srv = server_factory(test_id=tid)
    proc, _ = client_launcher(backend_url=srv.base_url, test_id=tid)
    time.sleep(2.5)
    assert proc.is_alive()

    srv.process.terminate()
    time.sleep(3.0)
    assert proc.is_alive(), f"[E2E][{tid}] Client crashed when server terminated mid-session: {proc.stderr_text[-300:]}"


def test_t2_f06_02_corrupt_client_config_json_recovery(server_instance, client_launcher, tmp_path: Path) -> None:
    tid = "T2-F06-02"
    c_dir = tmp_path / "corrupt_cfg"
    cfg_dir = c_dir / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "config.json").write_text("{corrupt-json", encoding="utf-8")
    (c_dir / "config.json").write_text("{corrupt-json", encoding="utf-8")

    proc, _ = client_launcher(backend_url=server_instance.base_url, data_dir=c_dir, test_id=tid)
    time.sleep(2.5)
    assert proc.is_alive(), f"[E2E][{tid}] Client crashed on corrupt config.json: {proc.stderr_text[-300:]}"
    assert "jsondecodeerror" not in proc.stderr_text.lower()


def test_t2_f06_03_port_conflict_on_local_server_launch(lisa_root: Path, tmp_path: Path) -> None:
    tid = "T2-F06-03"
    if not (lisa_root / "lisa_client" / "app.py").is_file():
        unmet(tid, "lisa_client/app.py exists", f"Missing {lisa_root / 'lisa_client' / 'app.py'}")

    with OccupiedPort("127.0.0.1") as occ:
        env = make_isolated_env(
            tmp_path / "conflict_data",
            port=occ.port,
            extra_env={"PYTHONPATH": str(lisa_root), "LISA_HEADLESS": "1"},
        )
        proc = spawn_process(
            [resolve_lisa_python(lisa_root), "-m", "lisa_client.app", "--port", str(occ.port)],
            cwd=lisa_root,
            env=env,
            log_dir=tmp_path / "conflict_logs",
            name="lisa_app_conflict",
        )
        try:
            time.sleep(3.0)
            # Either selected fallback port & stayed alive OR exited cleanly with diagnostic (never traceback crash/hang)
            if proc.is_alive():
                assert "traceback" not in proc.stderr_text.lower()
            else:
                combined = (proc.stdout_text + proc.stderr_text).lower()
                assert "port" in combined or "address" in combined or "in use" in combined
        finally:
            proc.terminate()


def test_t2_f06_04_multiple_sequential_client_shutdowns_no_orphans(server_instance, client_launcher, tmp_path: Path) -> None:
    tid = "T2-F06-04"
    for i in range(3):
        proc, _ = client_launcher(
            backend_url=server_instance.base_url,
            data_dir=tmp_path / f"seq_cli_{i}",
            test_id=tid,
        )
        time.sleep(1.8)
        assert proc.is_alive()
        children = list_child_pids(proc.pid)
        proc.terminate()
        time.sleep(0.3)
        assert not proc.is_alive()
        for cpid in children:
            assert get_process_tree_working_set_bytes(cpid) == 0, (
                f"[E2E][{tid}] Orphan child PID {cpid} remained after sequential shutdown {i}"
            )


def test_t2_f06_05_unreachable_https_remote_url_timeout_cleanly(client_launcher, tmp_path: Path) -> None:
    tid = "T2-F06-05"
    closed_port = alloc_port()
    proc, _ = client_launcher(
        backend_url=f"https://127.0.0.1:{closed_port}",
        data_dir=tmp_path / "https_dead",
        test_id=tid,
    )
    time.sleep(3.5)
    assert proc.is_alive(), f"[E2E][{tid}] Client crashed on unreachable HTTPS remote URL: {proc.stderr_text[-300:]}"
