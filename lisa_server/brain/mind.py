"""3-Tier Companion Mind (Surface -> Deep -> Reflection), sentence splitting & offline brain."""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any
import uuid

from lisa_protocol.emotions import resolve_emotion, resolve_gesture
from lisa_protocol.config import contains_secret_value, validate_esp32_command
from lisa_server.brain.persona import LISA_SYSTEM_PROMPT, pick_surface_filler
from lisa_server.brain.providers import call_llm_provider
from lisa_server.config import ServerStateConfig
from lisa_server.memory.store import MemoryStore

_TAGGED_SEG_RE = re.compile(r"\[([A-Za-z0-9_:\-\s]+)\]([^\[]*)")
_GESTURE_TAG_RE = re.compile(r"\[gesture\s*:\s*([A-Za-z0-9_-]+)\]", re.IGNORECASE)
_ANY_TAG_RE = re.compile(r"\[[^\]]+\]")
_HW_CMD_FIND_RE = re.compile(r"\b(SERVO\s*,\s*-?\d+|BUZZ\s*,\s*[01])\b", re.IGNORECASE)


@dataclass
class SentenceSegment:
    text: str
    emotion: str
    gesture: str


@dataclass
class CompanionTurnResult:
    turn_id: str
    filler_text: str
    filler_emotion: str
    reply_text: str
    emotion: str
    gesture: str
    segments: list[SentenceSegment]
    memory_refs: list[str]
    hardware_commands: list[str]


_EXPLICIT_ALLOWED = frozenset(
    {
        "neutral", "happy", "laughing", "tsundere", "flustered", "jealous",
        "angry", "sad", "surprised", "whisper", "heartbroken", "scared",
        "casual_neutral", "casual_happy", "casual_cheeky", "intimate_flustered",
        "intimate_whisper", "warm_caring", "playful", "relieved",
    }
)


def _norm_wire_emotion(tag: str) -> str:
    cleaned = (tag or "").strip().lower().replace("-", "_").replace(" ", "_")
    if cleaned in _EXPLICIT_ALLOWED:
        return cleaned
    canonical = resolve_emotion(tag)
    if canonical in _EXPLICIT_ALLOWED:
        return canonical
    # Map e.g. casual_playful -> playful, casual_smile -> happy, polite_caring -> warm_caring
    _, part = canonical.split("_", 1)
    if part in _EXPLICIT_ALLOWED:
        return part
    return "happy" if part == "smile" else "casual_happy"


def _parse_tagged_segments(raw_reply: str) -> tuple[str, str, str, list[SentenceSegment]]:
    """Parse OpenAmika/LISA tagged replies into sentence segments + canonical emotion/gesture."""
    text = (raw_reply or "").strip()
    gesture = "none"
    g_match = _GESTURE_TAG_RE.search(text)
    if g_match:
        gesture = resolve_gesture(g_match.group(1))
        text = _GESTURE_TAG_RE.sub("", text).strip()

    segments: list[SentenceSegment] = []
    matches = list(_TAGGED_SEG_RE.finditer(text))
    if matches:
        for m in matches:
            tag = m.group(1).strip()
            if tag.lower().startswith("gesture:"):
                continue
            body = m.group(2).strip().strip('"').strip()
            emo = _norm_wire_emotion(tag)
            if body:
                segments.append(SentenceSegment(text=body, emotion=emo, gesture=gesture))
        prefix = text[: matches[0].start()].strip()
        if prefix:
            segments.insert(0, SentenceSegment(text=prefix, emotion=segments[0].emotion if segments else "happy", gesture=gesture))

    clean_full = " ".join(seg.text for seg in segments).strip() if segments else _ANY_TAG_RE.sub("", text).strip().strip('"')
    if not segments and clean_full:
        # Split sentences cleanly for streaming TTS
        parts = [p.strip() for p in re.split(r"(?<=[.!?~])\s+", clean_full) if p.strip()]
        if not parts:
            parts = [clean_full]
        segments = [SentenceSegment(text=p, emotion="happy", gesture=gesture) for p in parts]

    final_emotion = segments[-1].emotion if segments else "happy"
    return clean_full or "Okay~", final_emotion, gesture, segments


class CompanionMind:
    """Orchestrates LISA's 3-tier brain with strict owner memory isolation and offline fallback."""

    def __init__(self, cfg: ServerStateConfig, memory: MemoryStore) -> None:
        self._cfg = cfg
        self._memory = memory
        self._histories: dict[str, list[dict[str, str]]] = {}

    def _offline_reply(
        self,
        *,
        user_text: str,
        role: str,
        memory_hits: list[dict[str, Any]],
        history: list[dict[str, str]],
    ) -> tuple[str, list[str]]:
        """Craft a smart, in-character LISA response without upstream AI keys."""
        low = (user_text or "").lower()
        hw_cmds: list[str] = []

        # Owner hardware command intent extraction (visitors are blocked!)
        if role == "owner":
            for m in _HW_CMD_FIND_RE.finditer(user_text):
                raw_cmd = re.sub(r"\s+", "", m.group(1)).upper()
                try:
                    hw_cmds.append(validate_esp32_command(raw_cmd, allow_ping=False))
                except ValueError:
                    pass

        # Explicit visitor refusal for private requests
        if role != "owner" and any(k in low for k in ("pin", "door code", "secret", "memory", "doctor", "buzz", "servo", "api key")):
            return (
                "[tsundere]Nice try, guest! Only my Owner gets access to private memories or desk hardware.[gesture:point_playful]",
                [],
            )

        # Memory-grounded answer for owner
        if role == "owner" and memory_hits:
            facts = "; ".join(m["fact"] for m in memory_hits[:2])
            if "?" in low or any(w in low for w in ("what", "where", "when", "who", "tea", "hobby", "pet", "deadline", "code", "live")):
                return (
                    f"[happy]Easy! You told me: {facts}. Good thing I actually pay attention, huh?[gesture:explain]",
                    hw_cmds,
                )

        if hw_cmds and role == "owner":
            cmd_str = " and ".join(hw_cmds)
            return (f"[casual_playful]Got it, Owner! Sending {cmd_str} to your desk rig right now~[gesture:point_playful]", hw_cmds)

        # Conversational memory / reflection from current session history (Tier 3 continuity)
        prior_users = [
            m["content"].strip()
            for m in history
            if m.get("role") == "user" and len(m.get("content", "").strip()) > 8
        ]

        # Personality-rich conversational fallbacks
        if any(w in low for w in ("cute", "pretty", "beautiful", "love")):
            return (
                "[intimate_flustered]W-what are you saying out of nowhere?! "
                "[tsundere]N-not that I mind hearing it from you, okay?[gesture:shy]",
                hw_cmds,
            )
        if any(w in low for w in ("aced", "won", "passed", "good news", "excited")):
            return (
                "[laughing]Ehh, you actually pulled it off! "
                "[happy]I knew you had it in you—let's celebrate a little![gesture:celebrate]",
                hw_cmds,
            )
        if any(w in low for w in ("pep talk", "motivate", "cheer me", "encourage")):
            ctx_note = f" You've got this—especially with \"{prior_users[-1]}\" ahead of you!" if prior_users else ""
            return (
                f"[happy]Hey, eyes up! Take a steady breath and trust your preparation.{ctx_note} "
                "[playful]I'm cheering for you the whole way—don't doubt yourself now![gesture:celebrate]",
                hw_cmds,
            )
        if any(w in low for w in ("sad", "tired", "stressed", "worried", "bad day", "hard")):
            return (
                "[warm_caring]Hey, take a breath for a second. "
                "[happy]I'm right here with you, so let's take it one step at a time.[gesture:open_hands]",
                hw_cmds,
            )
        if re.search(r"\b(hi|hello|hey|good evening|good morning)\b", low):
            return (
                "[happy]Hey there! I was just waiting for you to say hi. "
                "[playful]So, what are we getting into today?[gesture:wave]",
                hw_cmds,
            )
        if any(w in low for w in ("python", "tip", "debug", "code", "explain", "stars", "sky", "galaxies", "black holes", "neural")):
            return (
                "[happy]Ooh, good topic—let's break it down cleanly without the fluff! "
                "[playful]Start small, check your assumptions first, and watch every step carefully.[gesture:explain]",
                hw_cmds,
            )
        if any(w in low for w in ("shorter", "summarize")) and history:
            return (
                "[playful]Okay, short version: keep it focused and simple! "
                "[happy]Did that make more sense?[gesture:open_hands]",
                hw_cmds,
            )
        if prior_users and ("?" in low or any(w in low for w in ("focus", "should", "tonight", "today", "tomorrow", "next", "earlier", "remember"))):
            # Pick the most informative recent user turn (longest among last 4, preferring earlier goal statements)
            anchor = max(prior_users[-4:], key=lambda s: (any(k in s.lower() for k in ("deadline", "exam", "demo", "project", "need", "goal", "my ")), len(s)))
            return (
                f"[warm_caring]Since you told me \"{anchor}\", let's keep your energy locked on that tonight! "
                "[happy]Knock out the highest-impact piece first and get some rest once it's solid.[gesture:explain]",
                hw_cmds,
            )

        return (
            "[happy]Mmm, I hear you! "
            "[playful]Tell me a bit more about what you've got on your mind.[gesture:open_hands]",
            hw_cmds,
        )

    async def run_turn(self, *, text: str, session_id: str, role: str) -> CompanionTurnResult:
        turn_id = uuid.uuid4().hex[:12]
        filler_text, filler_emo = pick_surface_filler(text)
        hist = self._histories.setdefault(session_id, [])

        # Strictly owner-isolated memory search
        memory_hits: list[dict[str, Any]] = []
        memory_refs: list[str] = []
        if role == "owner":
            memory_hits = self._memory.search(text, top_k=4)
            memory_refs = [m["id"] for m in memory_hits]

        # Build LLM messages
        sys_parts = [LISA_SYSTEM_PROMPT]
        profile = self._cfg.user_profile
        if role == "owner" and profile.get("name"):
            sys_parts.append(f"Owner profile: name={profile.get('name')}, city={profile.get('city', '')}.")
        if role == "owner" and memory_hits:
            mem_lines = "\n".join(f"- {m['fact']}" for m in memory_hits)
            sys_parts.append(f"Owner verified memories:\n{mem_lines}")
        else:
            sys_parts.append("Session role: visitor (strictly do NOT share owner memories or secrets).")

        messages = [{"role": "system", "content": "\n\n".join(sys_parts)}]
        messages.extend(hist[-12:])
        messages.append({"role": "user", "content": text})

        raw_reply = await call_llm_provider(
            provider=self._cfg.server.llm_provider,
            model=self._cfg.server.llm_model,
            messages=messages,
            base_url=self._cfg.llm_base_url,
            api_key=self._cfg.llm_api_key,
            ollama_url=self._cfg.server.ollama_base_url,
        )

        hw_cmds: list[str] = []
        if not raw_reply:
            raw_reply, hw_cmds = self._offline_reply(
                user_text=text, role=role, memory_hits=memory_hits, history=hist
            )
        elif role == "owner":
            for m in _HW_CMD_FIND_RE.finditer(text):
                raw_cmd = re.sub(r"\s+", "", m.group(1)).upper()
                try:
                    hw_cmds.append(validate_esp32_command(raw_cmd, allow_ping=False))
                except ValueError:
                    pass

        reply_text, emotion, gesture, segments = _parse_tagged_segments(raw_reply)

        # Ensure secrets are never echoed into conversation history
        if not contains_secret_value(text):
            hist.append({"role": "user", "content": text[:1500]})
        hist.append({"role": "assistant", "content": reply_text[:1500]})
        if len(hist) > 24:
            del hist[:-24]

        return CompanionTurnResult(
            turn_id=turn_id,
            filler_text=filler_text,
            filler_emotion=filler_emo,
            reply_text=reply_text,
            emotion=emotion,
            gesture=gesture,
            segments=segments,
            memory_refs=memory_refs,
            hardware_commands=hw_cmds,
        )
