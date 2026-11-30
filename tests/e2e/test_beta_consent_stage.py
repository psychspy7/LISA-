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
    assert saved_after_agree.get("policyVersion") == "2026-11-beta-v1"

    # 4. Zero provider secrets exposed in client storage or DOM
    dom_dump = sess.driver.evaluate("document.documentElement.outerHTML + JSON.stringify(localStorage)")
    assert "SUPABASE_SERVICE_ROLE" not in dom_dump
    assert "VAULT_MASTER_KEY" not in dom_dump
    assert contains_secret_value(dom_dump) is False
