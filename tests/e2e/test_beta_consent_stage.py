"""Tier 1 E2E Test: Mandatory LISA Beta Consent Screen (Agree & Cancel) & Secret Isolation."""
from __future__ import annotations

import pytest

from lisa_protocol.config import contains_secret_value


def test_beta_consent_screen_cancel_and_agree_flow(stage_session) -> None:
    sess = stage_session(width=1280, height=760, query="beta=1", test_id="BETA-CONSENT")
    sess.driver.wait_for("window.LisaUI && window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 4", timeout=10.0)

    # 1. Verify mandatory consent overlay is displayed on first launch
    overlay_state = sess.driver.evaluate(
        """(() => {
            const ov = document.getElementById('beta-consent-overlay');
            const st = ov ? getComputedStyle(ov) : null;
            return {
                visible: Boolean(ov && st && st.display !== 'none'),
                title: (document.getElementById('beta-consent-title')?.textContent || '').trim(),
                agreeText: (document.querySelector('[data-testid="beta-agree-btn"]')?.textContent || '').trim(),
                cancelText: (document.querySelector('[data-testid="beta-cancel-btn"]')?.textContent || '').trim(),
            };
        })()"""
    )
    assert overlay_state["visible"] is True
    assert overlay_state["title"] == "Welcome to LISA Beta"
    assert overlay_state["agreeText"] == "AGREE & ENTER"
    assert overlay_state["cancelText"] == "CANCEL"

    # 2. Clicking CANCEL blocks entry and shows paused notice
    sess.driver.evaluate("document.querySelector('[data-testid=\"beta-cancel-btn\"]').click()")
    sess.driver.wait_for(
        "getComputedStyle(document.getElementById('beta-cancelled-screen')).display !== 'none'",
        timeout=3.0,
    )
    saved_after_cancel = sess.driver.evaluate("JSON.parse(localStorage.getItem('lisa_beta_state_v1') || '{}')")
    assert saved_after_cancel.get("status") == "cancelled"

    # 3. Re-open consent review -> Agree & Enter -> unlocks companion stage cleanly
    sess.driver.evaluate("document.querySelector('[data-testid=\"beta-review-again-btn\"]').click()")
    sess.driver.wait_for(
        "getComputedStyle(document.getElementById('beta-consent-overlay')).display !== 'none'",
        timeout=3.0,
    )
    sess.driver.evaluate("document.querySelector('[data-testid=\"beta-agree-btn\"]').click()")
    sess.driver.wait_for(
        "getComputedStyle(document.getElementById('beta-consent-overlay')).display === 'none'",
        timeout=3.0,
    )
    saved_after_agree = sess.driver.evaluate("JSON.parse(localStorage.getItem('lisa_beta_state_v1') || '{}')")
    assert saved_after_agree.get("status") == "agreed"
    assert saved_after_agree.get("policyVersion") == "2026-11-30.v1"

    # 4. Verify App Updates UI controls render & highlight when update info arrives
    sess.driver.evaluate("document.getElementById('settings-btn').click()")
    update_ui = sess.driver.evaluate(
        """(() => {
            LisaUI._applyUpdateUiState({
                current_version: '1.0.2',
                latest_version: '1.0.9',
                update_available: true,
                platform: 'windows',
                asset_name: 'LISA-V1.0.9-win64.exe',
                download_url: 'https://github.com/psychspy7/LISA-/releases/download/v1.0.9/LISA-V1.0.9-win64.exe'
            }, true);
            const hudBtn = document.getElementById('update-hud-btn');
            const instBtn = document.getElementById('install-update-btn');
            const banner = document.getElementById('update-required-banner');
            return {
                hudText: hudBtn ? hudBtn.textContent.trim() : '',
                hudHidden: hudBtn ? hudBtn.classList.contains('is-hidden') : true,
                installEnabled: instBtn ? !instBtn.disabled : false,
                installText: instBtn ? instBtn.textContent.trim() : '',
                bannerHidden: banner ? banner.classList.contains('is-hidden') : true,
            };
        })()"""
    )
    assert update_ui["hudHidden"] is False
    assert "1.0.9" in update_ui["hudText"]
    assert update_ui["installEnabled"] is True
    assert "1.0.9" in update_ui["installText"]
    assert update_ui["bannerHidden"] is False

    # 5. Zero provider secrets exposed in client storage or DOM
    dom_dump = sess.driver.evaluate("document.documentElement.outerHTML + JSON.stringify(localStorage)")
    assert "SUPABASE_SERVICE_ROLE" not in dom_dump
    assert "VAULT_MASTER_KEY" not in dom_dump
    assert contains_secret_value(dom_dump) is False


@pytest.mark.parametrize("width,height", [(390, 844), (1280, 800), (1920, 1080)])
def test_beta_responsive_layouts_and_withdrawal_reset(stage_session, width: int, height: int) -> None:
    sess = stage_session(width=width, height=height, query="beta=1", test_id=f"BETA-RESP-{width}x{height}")
    sess.driver.wait_for("window.LisaUI && window.AvatarEngine && window.AvatarEngine.getDebugState().frameCount >= 4", timeout=10.0)

    # Verify consent overlay buttons fit within viewport and do not overflow horizontally
    layout = sess.driver.evaluate(
        """(() => {
            const card = document.querySelector('#beta-consent-overlay .beta-card');
            const r = card ? card.getBoundingClientRect() : null;
            return {
                docOverflowX: document.documentElement.scrollWidth > window.innerWidth + 2,
                cardWidth: r ? r.width : 0,
                winWidth: window.innerWidth,
                cardFitsHeight: r ? r.height <= window.innerHeight : false,
            };
        })()"""
    )
    assert layout["docOverflowX"] is False
    assert 100 <= layout["cardWidth"] <= layout["winWidth"]
    assert layout["cardFitsHeight"] is True

    # Agree, verify settings drawer fits viewport, then withdraw consent -> overlay reappears
    sess.driver.evaluate("document.querySelector('[data-testid=\"beta-agree-btn\"]').click()")
    sess.driver.wait_for("getComputedStyle(document.getElementById('beta-consent-overlay')).display === 'none'", timeout=3.0)
    sess.driver.evaluate("document.getElementById('settings-btn').click()")
    drawer_fit = sess.driver.evaluate(
        """(() => {
            const d = document.getElementById('settings-drawer');
            const r = d ? d.getBoundingClientRect() : null;
            return { open: Boolean(d && d.classList.contains('open')), right: r ? r.right : 0, left: r ? r.left : -1, winWidth: window.innerWidth };
        })()"""
    )
    assert drawer_fit["open"] is True
    assert drawer_fit["left"] >= 0 and drawer_fit["right"] <= drawer_fit["winWidth"] + 2

    # Verify quick outfit switcher toggles dress <-> classic cleanly and Free AI modal opens
    outfit_before = sess.driver.evaluate("window.AvatarEngine.getDebugState().outfit")
    sess.driver.evaluate("document.getElementById('quick-outfit-btn').click()")
    outfit_after = sess.driver.evaluate("window.AvatarEngine.getDebugState().outfit")
    assert outfit_after != outfit_before
    sess.driver.evaluate("document.getElementById('quick-outfit-btn').click()")
    assert sess.driver.evaluate("window.AvatarEngine.getDebugState().outfit") == outfit_before

    chips_fit = sess.driver.evaluate(
        """(() => {
            const c = document.getElementById('quick-chips');
            const r = c ? c.getBoundingClientRect() : null;
            return {
                count: document.querySelectorAll('#quick-chips .quick-chip').length,
                left: r ? r.left : -1,
                right: r ? r.right : 0,
                winWidth: window.innerWidth,
            };
        })()"""
    )
    assert chips_fit["count"] == 3
    assert chips_fit["left"] >= 0 and chips_fit["right"] <= chips_fit["winWidth"] + 2

    sess.driver.evaluate("document.getElementById('open-free-ai-btn').click()")
    sess.driver.wait_for("!document.getElementById('free-ai-modal').classList.contains('is-hidden')", timeout=3.0)
    sess.driver.wait_for("document.querySelectorAll('#free-ai-presets .free-ai-preset-card').length >= 3", timeout=3.0)
    sess.driver.evaluate("document.getElementById('free-ai-close-btn').click()")

    sess.driver.evaluate("document.querySelector('[data-testid=\"beta-withdraw-btn\"]').click()")
    sess.driver.wait_for("getComputedStyle(document.getElementById('beta-consent-overlay')).display !== 'none'", timeout=3.0)
    state_after_withdraw = sess.driver.evaluate("JSON.parse(localStorage.getItem('lisa_beta_state_v1') || '{}')")
    assert state_after_withdraw.get("status") == "withdrawn"
    assert not sess.driver.console_errors
