"""Tier 1 E2E Test: Flagship LISA V1.0 Animated Boot Splash & Kitty Corp Video."""
from __future__ import annotations

import time

import pytest

from tests.e2e.harness import compute_silhouette_bbox

pytestmark = [pytest.mark.tier1, pytest.mark.browser]


def test_t5_flagship_boot_splash_video_and_dismiss(stage_session) -> None:
    sess = stage_session(width=1280, height=760, query="splash=hold", test_id="T5-SPLASH")
    sess.driver.wait_for("window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 4", timeout=10.0)

    splash_info = sess.driver.evaluate(
        """(() => {
            const sp = document.getElementById('boot-splash');
            const vid = document.getElementById('splash-video');
            const emb = document.getElementById('splash-emblem');
            const st = sp ? getComputedStyle(sp) : null;
            return {
                exists: Boolean(sp),
                display: st ? st.display : 'none',
                videoSrc: vid ? (vid.getAttribute('src') || vid.dataset.src || '') : '',
                emblemSrc: emb ? emb.getAttribute('src') : '',
                emblemComplete: Boolean(emb && emb.complete && emb.naturalWidth > 0),
            };
        })()"""
    )
    assert splash_info["exists"] is True
    assert splash_info["display"] != "none"
    assert splash_info["videoSrc"] == "assets/kitty-corp-intro.mp4"
    assert splash_info["emblemSrc"] == "assets/lisa-icon-256.png"
    assert splash_info["emblemComplete"] is True

    sess.driver.evaluate("document.querySelector('[data-testid=\"splash-skip-btn\"]').click()")
    sess.driver.wait_for("getComputedStyle(document.getElementById('boot-splash')).display === 'none'", timeout=4.0)
    time.sleep(0.15)

    shot = sess.capture_screenshot()
    bbox = compute_silhouette_bbox(shot)
    assert not bbox["empty"], "Stage should reveal LISA silhouette after splash dismiss"
