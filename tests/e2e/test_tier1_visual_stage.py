"""Tier 1 E2E Tests: Visual Stage (F3 Character Upgrade, F4 PixiJS Stage & Camera, F5 Audio Lip-Sync & UI)."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import time

from PIL import Image
import pytest

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from tests.e2e.conftest import unmet
from tests.e2e.harness import (
    check_chroma_fringe,
    check_dark_burgundy_stage,
    check_lisa_palette,
    compute_silhouette_bbox,
    generate_speech_burst_pcm16,
    image_diff_ratio,
    make_isolated_env,
    pcm16_to_b64,
    pcm16_to_wav_bytes,
    region_mean_rgb,
)
from tests.e2e.harness.e2e_helpers import resolve_lisa_python


pytestmark = [pytest.mark.tier1, pytest.mark.browser]


# ---------------------------------------------------------------------------
# Feature 3: LISA Character Visual Upgrade
# ---------------------------------------------------------------------------

def test_t1_f03_01_rig_manifest_and_articulated_part_completeness(lisa_root: Path) -> None:
    tid = "T1-F03-01"
    rig_path = lisa_root / "lisa_client" / "web" / "assets" / "lisa" / "rig.json"
    if not rig_path.is_file():
        unmet(tid, "rig.json exists at lisa_client/web/assets/lisa/rig.json", f"Missing {rig_path}")

    manifest = json.loads(rig_path.read_text(encoding="utf-8"))
    parts_blob = json.dumps(manifest).lower()
    for required_token in ("head", "hair", "eye", "mouth", "arm", "hand", "skirt", "neck", "ear"):
        assert required_token in parts_blob, f"[E2E][{tid}] rig.json missing articulated part token {required_token!r}"

    # Verify all referenced PNG paths exist on disk
    assets_dir = rig_path.parent
    png_refs: list[str] = []

    def _collect_pngs(node) -> None:
        if isinstance(node, str) and node.lower().endswith(".png"):
            png_refs.append(node)
        elif isinstance(node, dict):
            for v in node.values():
                _collect_pngs(v)
        elif isinstance(node, list):
            for v in node:
                _collect_pngs(v)

    _collect_pngs(manifest)
    assert png_refs, f"[E2E][{tid}] No PNG sprite paths found in rig.json"
    missing_pngs = [ref for ref in png_refs if not (assets_dir / ref).is_file() and not (lisa_root / "lisa_client" / "web" / ref).is_file()]
    assert not missing_pngs, f"[E2E][{tid}] Missing sprite files referenced in rig.json: {missing_pngs}"


def test_t1_f03_02_zero_green_cyan_chroma_fringe_on_sprites(lisa_root: Path) -> None:
    tid = "T1-F03-02"
    assets_dir = lisa_root / "lisa_client" / "web" / "assets" / "lisa"
    if not assets_dir.is_dir():
        unmet(tid, "Rig assets directory exists", f"Missing {assets_dir}")

    pngs = sorted(assets_dir.rglob("*.png"))
    if not pngs:
        unmet(tid, "RGBA PNG sprites present in assets/lisa", "0 PNG files found")

    failures = []
    for png in pngs:
        with Image.open(png) as im:
            assert im.mode == "RGBA", f"[E2E][{tid}] Sprite {png.name} must be RGBA, got {im.mode}"
            audit = check_chroma_fringe(im)
            if not audit["passed"]:
                failures.append((png.name, audit))
    assert not failures, f"[E2E][{tid}] Chroma fringe / opaque corner failures: {failures}"


def test_t1_f03_03_lisa_identity_color_palette_preservation(lisa_root: Path) -> None:
    tid = "T1-F03-03"
    assets_dir = lisa_root / "lisa_client" / "web" / "assets" / "lisa"
    if not assets_dir.is_dir():
        unmet(tid, "Rig assets directory exists", f"Missing {assets_dir}")

    pngs = sorted(assets_dir.rglob("*.png"))
    if not pngs:
        unmet(tid, "Sprites present for palette verification", "0 PNG files found")

    agg = {"burgundy_hair_pixels": 0, "dark_outfit_pixels": 0, "warm_skin_pixels": 0}
    for png in pngs:
        with Image.open(png) as im:
            pal = check_lisa_palette(im)
            for k in agg:
                agg[k] += pal[k]

    assert agg["burgundy_hair_pixels"] > 200, f"[E2E][{tid}] Missing burgundy/crimson hair pixels: {agg}"
    assert agg["dark_outfit_pixels"] > 200, f"[E2E][{tid}] Missing dark ribbed top/skirt pixels: {agg}"
    assert agg["warm_skin_pixels"] > 100, f"[E2E][{tid}] Missing warm skin tone pixels: {agg}"


def test_t1_f03_04_reproducible_rig_build_pipeline(lisa_root: Path, tmp_path: Path) -> None:
    tid = "T1-F03-04"
    script = lisa_root / "scripts" / "build_lisa_rig.py"
    if not script.is_file():
        unmet(tid, "scripts/build_lisa_rig.py exists", f"Missing {script}")

    out_dir = tmp_path / "built_rig"
    env = make_isolated_env(tmp_path / "rig_env", extra_env={"PYTHONPATH": str(lisa_root)})
    res = subprocess.run(
        [resolve_lisa_python(lisa_root), str(script), "--out", str(out_dir)],
        cwd=str(lisa_root),
        env=env,
        capture_output=True,
        text=True,
        timeout=30.0,
        check=False,
    )
    if res.returncode != 0:
        unmet(tid, "build_lisa_rig.py exits 0", f"rc={res.returncode}, stderr={res.stderr[-400:]}")
    assert (out_dir / "rig.json").is_file()
    assert list(out_dir.rglob("*.png")), f"[E2E][{tid}] build_lisa_rig.py produced zero PNGs in {out_dir}"


def test_t1_f03_05_clean_visual_render_in_composite(stage_session) -> None:
    tid = "T1-F03-05"
    sess = stage_session(width=1440, height=900, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 10", timeout=5.0)
    shot = sess.capture_screenshot()
    bbox = compute_silhouette_bbox(shot)
    assert not bbox["empty"], f"[E2E][{tid}] Rendered stage canvas is blank"
    assert 0.30 <= bbox["center_x_norm"] <= 0.70, f"[E2E][{tid}] Character not horizontally centered: {bbox}"
    assert bbox["top_norm"] >= 0.01, f"[E2E][{tid}] Character head clipped at top edge: {bbox}"
    assert bbox["bottom_norm"] >= 0.65, f"[E2E][{tid}] Framing too small / not thigh-up: {bbox}"


# ---------------------------------------------------------------------------
# Feature 4: PixiJS Articulated Avatar Stage & Camera
# ---------------------------------------------------------------------------

def test_t1_f04_01_dark_burgundy_ambience_and_thigh_up_idle(stage_session) -> None:
    tid = "T1-F04-01"
    sess = stage_session(width=1440, height=900, test_id=tid)
    ok = sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 10", timeout=5.0)
    if not ok:
        unmet(tid, "AvatarEngine initializes and renders >= 10 frames", sess.driver.js_exceptions)

    dbg = sess.get_debug_state()
    assert dbg["state"] == "idle"
    assert 0.85 <= float(dbg["zoom"]) <= 1.15, f"[E2E][{tid}] Unexpected idle thigh-up zoom: {dbg}"

    shot = sess.capture_screenshot()
    audit = check_dark_burgundy_stage(shot)
    assert audit["is_dark_base"], f"[E2E][{tid}] Corner background not dark #08060a: {audit}"
    assert audit["has_burgundy_ambience"], f"[E2E][{tid}] Missing subtle #6b1028 burgundy ambience: {audit}"


def test_t1_f04_02_automatic_blinking_and_idle_breathing(stage_session) -> None:
    tid = "T1-F04-02"
    sess = stage_session(width=1440, height=900, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)

    blinks: list[float] = []
    frames: list[int] = []
    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline:
        dbg = sess.get_debug_state()
        blinks.append(float(dbg["blinkPhase"]))
        frames.append(int(dbg["frameCount"]))
        time.sleep(0.05)

    assert not sess.driver.js_exceptions, f"[E2E][{tid}] JS exceptions during idle: {sess.driver.js_exceptions}"
    assert (frames[-1] - frames[0]) >= 60, f"[E2E][{tid}] Render loop stalled: frameCount delta={frames[-1] - frames[0]}"
    assert min(blinks) < 0.25 and max(blinks) > 0.65, (
        f"[E2E][{tid}] Expected full blink cycle over 6s (min<0.25, max>0.65), got min={min(blinks):.2f}, max={max(blinks):.2f}"
    )


def test_t1_f04_03_smooth_speaking_camera_zoom_toward_face_and_return(stage_session) -> None:
    tid = "T1-F04-03"
    sess = stage_session(width=1440, height=900, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)

    idle_zoom = float(sess.get_debug_state()["zoom"])
    sess.evaluate("window.AvatarEngine.setState('speaking')")
    samples_up: list[float] = []
    for _ in range(20):
        samples_up.append(float(sess.get_debug_state()["zoom"]))
        time.sleep(0.06)
    dbg_speaking = sess.get_debug_state()

    assert float(dbg_speaking["targetZoom"]) >= idle_zoom * 1.2, (
        f"[E2E][{tid}] Speaking targetZoom did not increase toward face: idle={idle_zoom}, speaking={dbg_speaking}"
    )
    assert samples_up[-1] > idle_zoom + 0.12

    sess.evaluate("window.AvatarEngine.setState('idle')")
    time.sleep(1.2)
    dbg_after = sess.get_debug_state()
    assert float(dbg_after["targetZoom"]) <= idle_zoom + 0.05
    assert float(dbg_after["zoom"]) < samples_up[-1]


def test_t1_f04_04_emotion_presets_and_blush_deepening(stage_session) -> None:
    tid = "T1-F04-04"
    sess = stage_session(width=1440, height=900, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)

    presets = [
        "neutral", "happy", "laughing", "tsundere", "flustered",
        "jealous", "angry", "sad", "surprised", "whisper",
        "casual_happy", "intimate_flustered",
    ]
    shots: dict[str, Image.Image] = {}
    for emo in presets:
        sess.evaluate(f"window.AvatarEngine.setEmotion({json.dumps(emo)})")
        time.sleep(0.15)
        dbg = sess.get_debug_state()
        assert dbg.get("emotion"), f"[E2E][{tid}] Empty emotion state after setEmotion({emo})"
        if emo in ("neutral", "happy", "angry", "surprised", "flustered"):
            shots[emo] = sess.capture_screenshot()

    assert not sess.driver.js_exceptions
    for emo in ("happy", "angry", "surprised", "flustered"):
        diff = image_diff_ratio(shots["neutral"], shots[emo], threshold=10)
        assert diff > 0.001, f"[E2E][{tid}] Emotion {emo} produced no visible canvas change vs neutral"

    # Check cheek/face region redness increases strictly on flustered vs neutral
    neutral_rgb = region_mean_rgb(shots["neutral"], (520, 140, 920, 460))
    flustered_rgb = region_mean_rgb(shots["flustered"], (520, 140, 920, 460))
    neutral_warmth = neutral_rgb[0] - neutral_rgb[1]
    flustered_warmth = flustered_rgb[0] - flustered_rgb[1]
    assert flustered_warmth > neutral_warmth, (
        f"[E2E][{tid}] Cheek blush warmth (R-G) did not increase on flustered vs neutral: "
        f"flustered={flustered_warmth:.3f}, neutral={neutral_warmth:.3f}"
    )


def test_t1_f04_05_cursor_head_tilt_and_eye_gaze_tracking(stage_session) -> None:
    tid = "T1-F04-05"
    sess = stage_session(width=1440, height=900, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)

    sess.evaluate("window.AvatarEngine.setPointerGaze(-0.9, 0.0)")
    time.sleep(0.35)
    left_tilt = float(sess.get_debug_state()["headTilt"])

    sess.evaluate("window.AvatarEngine.setPointerGaze(0.9, 0.0)")
    time.sleep(0.35)
    right_tilt = float(sess.get_debug_state()["headTilt"])

    assert left_tilt != right_tilt, f"[E2E][{tid}] headTilt did not shift between left and right gaze"
    assert abs(left_tilt - right_tilt) > 0.01


def test_t1_f04_06_face_head_gestures_zoom_controls_and_zero_cdn_offline(stage_session) -> None:
    tid = "T1-F04-06"
    sess = stage_session(width=1440, height=900, block_external=True, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)

    assert not sess.driver.external_requests, (
        f"[E2E][{tid}] External CDN requests attempted: {sess.driver.external_requests}"
    )

    # Verify blurred atmospheric background layer
    blur_style = sess.evaluate(
        """(() => {
            const bg = document.getElementById('stage-bg');
            return bg ? getComputedStyle(bg).filter : '';
        })()"""
    )
    assert "blur" in (blur_style or "").lower(), f"[E2E][{tid}] Expected blurred backdrop on #stage-bg, got {blur_style!r}"

    # Verify user zoom in / out / reset buttons work
    z0 = float(sess.get_debug_state()["userZoom"])
    assert 0.9 <= z0 <= 1.1, f"[E2E][{tid}] Unexpected default breast-up userZoom: {z0}"
    sess.evaluate("document.getElementById('zoom-in-btn').click()")
    time.sleep(0.35)
    z_in = float(sess.get_debug_state()["userZoom"])
    assert z_in > z0 + 0.08, f"[E2E][{tid}] Zoom-in button failed: before={z0}, after={z_in}"

    sess.evaluate("document.getElementById('zoom-out-btn').click(); document.getElementById('zoom-out-btn').click();")
    time.sleep(0.4)
    z_out = float(sess.get_debug_state()["userZoom"])
    assert z_out < z0 - 0.05, f"[E2E][{tid}] Zoom-out button failed: default={z0}, out={z_out}"

    sess.evaluate("document.getElementById('zoom-reset-btn').click()")
    time.sleep(0.35)
    assert abs(float(sess.get_debug_state()["userZoom"]) - 1.0) <= 0.06

    # Verify gesture cue triggers subtle face/head tilt response without arm/leg articulation
    sess.evaluate("window.AvatarEngine.triggerGesture('none')")
    time.sleep(0.25)
    base_tilt = float(sess.get_debug_state()["headTilt"])
    tilts: dict[str, float] = {}
    for g in ("wave", "shy", "think", "point_playful"):
        sess.evaluate(f"window.AvatarEngine.triggerGesture({json.dumps(g)})")
        time.sleep(0.25)
        dbg = sess.get_debug_state()
        assert dbg.get("gesture") == g, f"[E2E][{tid}] Gesture state mismatch: {dbg}"
        tilts[g] = float(dbg["headTilt"])

    assert any(abs(v - base_tilt) > 1.0 for v in tilts.values()), (
        f"[E2E][{tid}] Subtle head/face gesture cues did not respond: base={base_tilt}, tilts={tilts}"
    )


# ---------------------------------------------------------------------------
# Feature 5: Web Audio FFT Formant Lip-Sync & Subtitle UI
# ---------------------------------------------------------------------------

def test_t1_f05_01_mouth_metrics_modulation_and_lipsync(stage_session) -> None:
    tid = "T1-F05-01"
    sess = stage_session(width=1440, height=900, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)

    sess.evaluate("window.AvatarEngine.setMouthMetrics(0.85, 0.4)")
    time.sleep(0.15)
    dbg_open = sess.get_debug_state()
    open_shot = sess.capture_screenshot()
    assert float(dbg_open["mouthOpen"]) >= 0.6
    assert abs(float(dbg_open["mouthForm"]) - 0.4) < 0.2

    sess.evaluate("window.AvatarEngine.setMouthMetrics(0.0, 0.0)")
    time.sleep(0.15)
    dbg_closed = sess.get_debug_state()
    closed_shot = sess.capture_screenshot()
    assert float(dbg_closed["mouthOpen"]) <= 0.05
    assert image_diff_ratio(open_shot, closed_shot, threshold=10) > 0.0002


def test_t1_f05_02_ensure_audio_unlock_queue_and_flush_on_interrupt(stage_session) -> None:
    tid = "T1-F05-02"
    sess = stage_session(width=1440, height=900, require_user_gesture_for_audio=True, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)

    has_player = sess.evaluate("Boolean(window.AudioPlayer && typeof window.AudioPlayer.flush === 'function')")
    if not has_player:
        unmet(tid, "window.AudioPlayer with flush() exposed on stage", f"AudioPlayer={has_player}")

    wav_b64 = pcm16_to_b64(pcm16_to_wav_bytes(generate_speech_burst_pcm16(800), sample_rate=16000))
    sess.evaluate(
        f"""(() => {{
            const ap = window.AudioPlayer;
            if (typeof ap.enqueue === 'function') {{
                ap.enqueue({json.dumps(wav_b64)}, {{emotion: 'happy'}});
                ap.enqueue({json.dumps(wav_b64)}, {{emotion: 'happy'}});
            }}
        }})()"""
    )
    time.sleep(0.2)
    assert not sess.driver.js_exceptions, f"[E2E][{tid}] Uncaught audio autoplay error before gesture: {sess.driver.js_exceptions}"

    # User gesture unlock click on stage, then immediate flush()
    sess.driver.click_point(720, 450)
    time.sleep(0.2)
    sess.evaluate("window.AudioPlayer.flush()")
    time.sleep(0.15)
    dbg = sess.get_debug_state()
    assert float(dbg["mouthOpen"]) <= 0.05


def test_t1_f05_03_live_subtitle_pill_and_thinking_indicator(stage_session) -> None:
    tid = "T1-F05-03"
    sess = stage_session(width=1440, height=900, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)

    sess.evaluate("window.AvatarEngine.setState('thinking')")
    time.sleep(0.15)
    thinking_visible = sess.evaluate(
        """(() => {
            const el = document.querySelector('[data-testid="thinking-indicator"], .thinking-indicator, #thinking-indicator');
            return Boolean(el && getComputedStyle(el).display !== 'none' && getComputedStyle(el).visibility !== 'hidden');
        })()"""
    )
    assert thinking_visible, f"[E2E][{tid}] Thinking indicator not visible when state='thinking'"

    has_set_sub = sess.evaluate("Boolean(window.LisaUI && typeof window.LisaUI.setSubtitle === 'function')")
    if not has_set_sub:
        unmet(tid, "window.LisaUI.setSubtitle() exposed on stage", f"LisaUI.setSubtitle={has_set_sub}")

    sess.evaluate("window.LisaUI.setSubtitle('Streaming reply token check')")
    sub_info = sess.evaluate(
        """(() => {
            const sub = document.querySelector('[data-testid="subtitle-pill"], .subtitle-pill, #subtitle-pill');
            if (!sub) return null;
            const cs = getComputedStyle(sub);
            return {
                text: sub.textContent || '',
                visible: cs.display !== 'none' && cs.visibility !== 'hidden',
            };
        })()"""
    )
    assert sub_info and sub_info["visible"] and "Streaming reply token check" in sub_info["text"], (
        f"[E2E][{tid}] Subtitle pill missing, hidden, or empty: {sub_info!r}"
    )


def test_t1_f05_04_tap_to_talk_and_hold_ptt_mic_controls(stage_session) -> None:
    tid = "T1-F05-04"
    sess = stage_session(width=1440, height=900, test_id=tid)
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 5", timeout=5.0)

    mic_rect = sess.evaluate(
        """(() => {
            const el = document.querySelector('[data-testid="mic-btn"], #mic-btn, button[aria-label*="mic" i], button[title*="talk" i]');
            if (!el) return null;
            const r = el.getBoundingClientRect();
            return {x: r.left + r.width / 2, y: r.top + r.height / 2};
        })()"""
    )
    if not mic_rect:
        unmet(tid, "Mic Tap-to-talk / PTT button present in stage DOM", "Element not found")

    sess.driver.click_point(mic_rect["x"], mic_rect["y"])
    time.sleep(0.2)
    assert sess.get_debug_state()["state"] == "listening"

    sess.driver.click_point(mic_rect["x"], mic_rect["y"])
    time.sleep(0.2)
    assert sess.get_debug_state()["state"] in ("idle", "thinking")

    # Hold for PTT
    ptt_rect = sess.evaluate(
        """(() => {
            const el = document.querySelector('[data-testid="ptt-btn"], #ptt-btn, [data-testid="mic-btn"], #mic-btn');
            if (!el) return null;
            const r = el.getBoundingClientRect();
            return {x: r.left + r.width / 2, y: r.top + r.height / 2};
        })()"""
    )
    sess.driver.mouse_down(ptt_rect["x"], ptt_rect["y"])
    time.sleep(0.6)
    assert sess.get_debug_state()["state"] == "listening"
    sess.driver.mouse_up(ptt_rect["x"], ptt_rect["y"])
    time.sleep(0.2)
    assert sess.get_debug_state()["state"] != "listening"


def test_t1_f05_05_settings_drawer_controls_and_offline_state(stage_session) -> None:
    tid = "T1-F05-05"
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
    drawer_info = sess.evaluate(
        """(() => {
            const txt = (document.body.innerText || '').toLowerCase();
            return {
                hasVolume: txt.includes('volume') || Boolean(document.querySelector('input[type="range"]')),
                hasBlur: txt.includes('blur') && Boolean(document.getElementById('cfg-bg-blur')),
                hasCloudflare: txt.includes('cloudflare') && Boolean(document.getElementById('cfg-cf-api-key')),
                hasMultiApiAndTest: (
                    Boolean(document.getElementById('cfg-openai-key'))
                    && Boolean(document.getElementById('cfg-elevenlabs-key'))
                    && Boolean(document.getElementById('cfg-kitty-url'))
                    && Boolean(document.getElementById('kitty-login-btn'))
                    && Boolean(document.getElementById('cfg-unfiltered'))
                    && Boolean(document.getElementById('test-chat-btn'))
                    && Boolean(document.getElementById('test-voice-btn'))
                ),
                hasProactive: txt.includes('proactive') || txt.includes('rare'),
                hasProfile: txt.includes('name') && txt.includes('city'),
                hasMemory: txt.includes('memory'),
            };
        })()"""
    )
    assert all(drawer_info.values()), f"[E2E][{tid}] Settings drawer missing expected controls: {drawer_info}"

    sess.evaluate("window.AvatarEngine.setState('offline')")
    time.sleep(0.15)
    assert sess.get_debug_state()["state"] == "offline"
