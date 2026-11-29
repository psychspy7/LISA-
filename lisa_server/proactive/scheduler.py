"""Quiet-hours & speech_done anchored proactive scheduler for LISA."""
from __future__ import annotations

import logging
import random
import time

from lisa_protocol.config import IDLE_MAX_UNANSWERED_OPENS, in_quiet_hours
from lisa_server.config import ServerStateConfig

logger = logging.getLogger(__name__)

_PROACTIVE_REMARKS: tuple[tuple[str, str, str], ...] = (
    ("Hey, you still there? It got weirdly quiet over here~", "playful", "wave"),
    ("Just checking in on you! Taking a breather, or zoned into work?", "casual_happy", "open_hands"),
    ("Psst. Don't forget I'm hanging out right here if you need me.", "warm_caring", "shy"),
)


class ProactiveScheduler:
    """Tracks per-connection silence clock anchored strictly on speech_done."""

    def __init__(self, cfg: ServerStateConfig) -> None:
        self._cfg = cfg
        self.silence_anchor: float | None = None
        self.unanswered_count: int = 0
        self.busy: bool = False

    def note_user_interaction(self) -> None:
        """Reset unanswered counter and pause clock while user turn is in-flight."""
        self.unanswered_count = 0
        self.silence_anchor = None
        self.busy = True

    def note_tts_playing(self) -> None:
        self.busy = True
        self.silence_anchor = None

    def note_speech_done(self) -> None:
        """Anchor the proactive silence countdown AFTER playback completes."""
        self.busy = False
        self.silence_anchor = time.monotonic()

    def _cooldown_seconds(self) -> float | None:
        freq = self._cfg.proactive_frequency_wire.strip().lower()
        if freq == "off":
            return None
        if freq in ("rare", "rarely"):
            return self._cfg.proactive_rarely_sec
        return self._cfg.proactive_normal_sec

    def _is_quiet_now(self) -> bool:
        qh = self._cfg.server.quiet_hours
        if not qh.enabled:
            return False
        cur_hour = time.localtime().tm_hour
        return in_quiet_hours(cur_hour, qh.start_hour, qh.end_hour)

    def check_due(self, *, proximity_trigger: bool = False) -> tuple[str, str, str] | None:
        """Return `(text, emotion, gesture)` if proactive speech should trigger right now."""
        if self.busy:
            return None
        cooldown = self._cooldown_seconds()
        if cooldown is None:
            return None
        if self.unanswered_count >= IDLE_MAX_UNANSWERED_OPENS:
            return None
        if self._is_quiet_now():
            return None

        if self.silence_anchor is None:
            return None
        elapsed = time.monotonic() - self.silence_anchor
        threshold = min(cooldown, 0.3) if proximity_trigger else cooldown
        if elapsed < threshold:
            return None

        self.unanswered_count += 1
        self.silence_anchor = None
        self.busy = True
        if proximity_trigger:
            return ("Hey! Welcome back to your desk~ Ready when you are!", "casual_happy", "wave")
        return random.choice(_PROACTIVE_REMARKS)
