"""Pure-stdlib emotion, preset, SFX, and gesture contract for LISA.

Aligned with OpenAmika's 69-key emotion contract (po-3) while exposing LISA's
10 AvatarEngine core presets, 8 expression-sheet tiles, and 8 stage gestures.
"""
from __future__ import annotations

import re
from typing import Any

CONTRACT_VERSION = "lisa-po-3"
OPENAMIKA_CONTRACT_VERSION = "po-3"

REGISTERS: tuple[str, ...] = ("polite", "casual", "serious", "intimate", "whisper")

EMOTION_SETS: dict[str, tuple[str, ...]] = {
    "polite": (
        "neutral",
        "smile",
        "happy",
        "caring",
        "sad",
        "worried",
        "cold",
        "angry",
        "embarrassed",
        "surprise",
        "fear",
    ),
    "casual": (
        "neutral",
        "smile",
        "happy",
        "very_happy",
        "playful",
        "laughing",
        "relieved",
        "shy",
        "embarrassed",
        "mumbling",
        "jealous",
        "caring",
        "surprise",
        "angry",
        "frustrated",
        "sad",
        "tired",
        "fear",
        "worried",
    ),
    "serious": (
        "neutral",
        "cold",
        "disappointed",
        "surprise",
        "angry",
        "very_angry",
        "protective",
        "worried",
        "anxious",
        "sad",
        "fear",
    ),
    "intimate": (
        "neutral",
        "happy",
        "very_happy",
        "smile",
        "playful",
        "shy",
        "very_shy",
        "caring",
        "very_caring",
        "jealous",
        "mumbling",
        "relieved",
        "tearful",
        "sad",
        "very_sad",
        "sleepy",
        "tired",
        "worried",
    ),
    "whisper": (
        "neutral",
        "happy",
        "smile",
        "caring",
        "relieved",
        "shy",
        "sad",
        "worried",
        "tearful",
        "sleepy",
    ),
}

VALID_EMOTIONS: frozenset[str] = frozenset(
    f"{register}_{emotion}"
    for register, emotions in EMOTION_SETS.items()
    for emotion in emotions
)

DEFAULT_REGISTER = "casual"
DEFAULT_EMOTION = "casual_neutral"

EMOTION_ALIASES: dict[str, str] = {
    # OpenAmika emotion aliases
    "curious": "smile",
    "teasing": "playful",
    "flustered": "embarrassed",
    "surprised": "surprise",
    "scared": "fear",
    "afraid": "fear",
    "frightened": "fear",
    "terrified": "fear",
    "nervous": "anxious",
    "annoyed": "frustrated",
    "irritated": "frustrated",
    "mad": "angry",
    "furious": "very_angry",
    "upset": "sad",
    "down": "sad",
    "gloomy": "sad",
    "lonely": "sad",
    "heartbroken": "tearful",
    "crying": "tearful",
    "sobbing": "tearful",
    "weeping": "tearful",
    "joyful": "happy",
    "cheerful": "happy",
    "delighted": "very_happy",
    "excited": "very_happy",
    "thrilled": "very_happy",
    "ecstatic": "very_happy",
    "amused": "laughing",
    "giggling": "laughing",
    "chuckling": "laughing",
    "grinning": "smile",
    "warm": "caring",
    "gentle": "caring",
    "affectionate": "very_caring",
    "loving": "very_caring",
    "tender": "caring",
    "fond": "caring",
    "bashful": "shy",
    "timid": "shy",
    "blushing": "embarrassed",
    "awkward": "embarrassed",
    "confused": "surprise",
    "shocked": "surprise",
    "startled": "surprise",
    "amazed": "surprise",
    "calm": "relieved",
    "relaxed": "relieved",
    "relived": "relieved",
    "content": "relieved",
    "peaceful": "relieved",
    "exhausted": "tired",
    "drowsy": "sleepy",
    "yawning": "sleepy",
    "bored": "tired",
    "envious": "jealous",
    "possessive": "jealous",
    "sulking": "mumbling",
    "pouting": "mumbling",
    "stern": "cold",
    "distant": "cold",
    "aloof": "cold",
    "hurt": "disappointed",
    "let_down": "disappointed",
    "concerned": "worried",
    "troubled": "worried",
    "defensive": "protective",
    "watchful": "protective",
    # LISA preset / expression tile aliases
    "tsundere": "mumbling",
    "warm_smile": "smile",
    "playful_wink": "playful",
    "sad_worried": "worried",
    "laugh": "laughing",
    "wink": "playful",
}

REGISTER_ALIASES: dict[str, str] = {
    "formal": "polite",
    "courteous": "polite",
    "respectful": "polite",
    "normal": "casual",
    "everyday": "casual",
    "friendly": "casual",
    "relaxed": "casual",
    "stern": "serious",
    "grave": "serious",
    "firm": "serious",
    "close": "intimate",
    "affectionate": "intimate",
    "whispering": "whisper",
    "quiet": "whisper",
    "hushed": "whisper",
    "soft": "whisper",
}

REGISTER_FALLBACK: dict[str, dict[str, str]] = {
    "polite": {
        "very_happy": "happy",
        "playful": "smile",
        "laughing": "smile",
        "relieved": "smile",
        "shy": "embarrassed",
        "very_shy": "embarrassed",
        "mumbling": "embarrassed",
        "jealous": "cold",
        "very_caring": "caring",
        "very_angry": "angry",
        "frustrated": "angry",
        "disappointed": "sad",
        "protective": "caring",
        "anxious": "worried",
        "tearful": "sad",
        "very_sad": "sad",
        "sleepy": "neutral",
        "tired": "neutral",
    },
    "casual": {
        "cold": "frustrated",
        "disappointed": "sad",
        "very_angry": "angry",
        "protective": "caring",
        "anxious": "worried",
        "very_shy": "shy",
        "very_caring": "caring",
        "tearful": "sad",
        "very_sad": "sad",
        "sleepy": "tired",
    },
    "serious": {
        "smile": "neutral",
        "happy": "neutral",
        "very_happy": "neutral",
        "playful": "neutral",
        "laughing": "neutral",
        "relieved": "neutral",
        "shy": "neutral",
        "very_shy": "neutral",
        "embarrassed": "cold",
        "mumbling": "cold",
        "jealous": "cold",
        "caring": "protective",
        "very_caring": "protective",
        "frustrated": "angry",
        "tearful": "sad",
        "very_sad": "sad",
        "sleepy": "neutral",
        "tired": "neutral",
    },
    "intimate": {
        "cold": "jealous",
        "angry": "jealous",
        "very_angry": "jealous",
        "frustrated": "mumbling",
        "embarrassed": "shy",
        "surprise": "happy",
        "fear": "worried",
        "anxious": "worried",
        "disappointed": "sad",
        "protective": "caring",
    },
    "whisper": {
        "very_happy": "happy",
        "playful": "smile",
        "laughing": "smile",
        "embarrassed": "shy",
        "very_shy": "shy",
        "very_caring": "caring",
        "mumbling": "shy",
        "jealous": "worried",
        "cold": "neutral",
        "angry": "worried",
        "very_angry": "worried",
        "frustrated": "worried",
        "disappointed": "sad",
        "protective": "caring",
        "anxious": "worried",
        "surprise": "smile",
        "fear": "worried",
        "very_sad": "sad",
        "tired": "sleepy",
    },
}

SFX_NAMES: tuple[str, ...] = (
    "Laugh",
    "Can_t_help_laughing",
    "Soft_hmph",
    "Sigh",
    "Deep_breath",
    "Yawn",
    "Sniff",
    "Light_cough",
    "Throat_clear",
)

SFX_ALIAS: dict[str, str] = {
    "laugh": "Laugh",
    "giggle": "Laugh",
    "chuckle": "Laugh",
    "can_t_help_laughing": "Can_t_help_laughing",
    "cant_help_laughing": "Can_t_help_laughing",
    "soft_hmph": "Soft_hmph",
    "hmph": "Soft_hmph",
    "sigh": "Sigh",
    "deep_breath": "Deep_breath",
    "breath": "Deep_breath",
    "yawn": "Yawn",
    "sniff": "Sniff",
    "sniffle": "Sniff",
    "light_cough": "Light_cough",
    "cough": "Light_cough",
    "throat_clear": "Throat_clear",
    "ahem": "Throat_clear",
}

LISA_CORE_PRESETS: tuple[str, ...] = (
    "neutral",
    "happy",
    "laughing",
    "tsundere",
    "flustered",
    "jealous",
    "angry",
    "sad",
    "surprised",
    "whisper",
)

LISA_GESTURES: tuple[str, ...] = (
    "none",
    "explain",
    "open_hands",
    "wave",
    "shy",
    "think",
    "celebrate",
    "point_playful",
)

GESTURE_ALIASES: dict[str, str] = {
    "relaxed": "none",
    "idle": "none",
    "open_explain": "explain",
    "two_hand_explain": "open_hands",
    "near_face": "shy",
    "crossed_arms": "shy",
    "thoughtful": "think",
    "thinking": "think",
    "point": "point_playful",
    "tease": "point_playful",
}

PRESET_TO_EXPRESSION_TILE: dict[str, dict[str, Any]] = {
    "neutral": {
        "tile": "neutral",
        "tile_col": 0,
        "tile_row": 0,
        "blush": 0.10,
        "head_tilt_deg": 0.0,
    },
    "happy": {
        "tile": "warm_smile",
        "tile_col": 1,
        "tile_row": 0,
        "blush": 0.25,
        "head_tilt_deg": 2.0,
    },
    "laughing": {
        "tile": "laugh",
        "tile_col": 2,
        "tile_row": 0,
        "blush": 0.45,
        "head_tilt_deg": 3.0,
    },
    "tsundere": {
        "tile": "playful_wink",
        "tile_col": 3,
        "tile_row": 1,
        "blush": 0.40,
        "head_tilt_deg": -6.0,
    },
    "flustered": {
        "tile": "warm_smile",
        "tile_col": 1,
        "tile_row": 0,
        "blush": 0.85,
        "eye_avert": True,
        "head_tilt_deg": 5.0,
    },
    "jealous": {
        "tile": "serious",
        "tile_col": 3,
        "tile_row": 0,
        "blush": 0.35,
        "brow_furrow": 0.50,
        "head_tilt_deg": -3.0,
    },
    "angry": {
        "tile": "angry",
        "tile_col": 0,
        "tile_row": 1,
        "blush": 0.15,
        "head_tilt_deg": -2.0,
    },
    "sad": {
        "tile": "sad_worried",
        "tile_col": 1,
        "tile_row": 1,
        "blush": 0.20,
        "head_tilt_deg": -4.0,
    },
    "surprised": {
        "tile": "surprised",
        "tile_col": 2,
        "tile_row": 1,
        "blush": 0.30,
        "head_tilt_deg": 2.0,
    },
    "whisper": {
        "tile": "warm_smile",
        "tile_col": 1,
        "tile_row": 0,
        "blush": 0.50,
        "zoom_bias": 0.08,
        "head_tilt_deg": 4.0,
    },
}

_BRACKETS_RE = re.compile(r"^[\[\(\{<\"\'\s]+|[\]\)\}>\"\'\s]+$")
_SEP_RE = re.compile(r"[-\s:/]+")
_MULTI_UNDERSCORE_RE = re.compile(r"_+")
_TRAILING_INTENSITY_RE = re.compile(r"(?:_?\d+(?:\.\d+)?)$")


def normalize_tag(raw: str | None) -> str:
    """Normalize a raw emotion, register, or gesture tag into lowercase snake_case."""
    if not isinstance(raw, str):
        return ""
    cleaned = _BRACKETS_RE.sub("", raw.strip())
    if not cleaned:
        return ""
    cleaned = cleaned.lower()
    cleaned = _SEP_RE.sub("_", cleaned)
    cleaned = re.sub(r"[^a-z0-9_]", "", cleaned)
    cleaned = _MULTI_UNDERSCORE_RE.sub("_", cleaned).strip("_")
    cleaned = _TRAILING_INTENSITY_RE.sub("", cleaned).strip("_")
    return cleaned


def _split_register(norm: str) -> tuple[str, str, bool]:
    """Split a normalized tag into (register, emotion_part, explicit_register)."""
    if norm in REGISTERS:
        return norm, "neutral", True
    if norm in REGISTER_ALIASES:
        return REGISTER_ALIASES[norm], "neutral", True

    if "_" in norm:
        prefix, rest = norm.split("_", 1)
        if prefix in REGISTERS:
            return prefix, rest or "neutral", True
        if prefix in REGISTER_ALIASES:
            return REGISTER_ALIASES[prefix], rest or "neutral", True

    return DEFAULT_REGISTER, norm, False


def _canonicalize_emotion_part(emo: str) -> str:
    if emo in EMOTION_ALIASES:
        return EMOTION_ALIASES[emo]
    if emo.startswith("very_"):
        base = emo[5:]
        if base in EMOTION_ALIASES:
            return f"very_{EMOTION_ALIASES[base]}"
    return emo


def resolve_emotion(tag: str | None, default: str = DEFAULT_EMOTION) -> str:
    """Resolve any emotion tag or alias to one of the 69 canonical VALID_EMOTIONS."""
    safe_default = default if default in VALID_EMOTIONS else DEFAULT_EMOTION
    norm = normalize_tag(tag)
    if not norm:
        return safe_default

    if norm in VALID_EMOTIONS:
        return norm

    register, emo_part, explicit_register = _split_register(norm)
    emo = _canonicalize_emotion_part(emo_part)

    allowed = EMOTION_SETS[register]
    if emo in allowed:
        return f"{register}_{emo}"

    if emo.startswith("very_") and emo[5:] in allowed:
        return f"{register}_{emo[5:]}"

    fallback_map = REGISTER_FALLBACK.get(register, {})
    mapped = fallback_map.get(emo)
    if mapped and mapped in allowed:
        return f"{register}_{mapped}"

    if emo.startswith("very_"):
        mapped_base = fallback_map.get(emo[5:])
        if mapped_base and mapped_base in allowed:
            return f"{register}_{mapped_base}"

    if explicit_register:
        return f"{register}_neutral"
    return safe_default


def canonical_sfx(name: str | None) -> str | None:
    """Resolve an SFX tag/alias to one of SFX_NAMES, or None if unrecognized."""
    norm = normalize_tag(name)
    if not norm:
        return None
    for sfx in SFX_NAMES:
        if sfx.lower() == norm:
            return sfx
    return SFX_ALIAS.get(norm)


def resolve_gesture(raw: str | None) -> str:
    """Resolve a stage gesture name or alias to one of the 8 LISA_GESTURES."""
    norm = normalize_tag(raw)
    if not norm:
        return "none"
    if norm in LISA_GESTURES:
        return norm
    return GESTURE_ALIASES.get(norm, "none")


def emotion_to_lisa_preset(emotion_key: str | None) -> str:
    """Map any 69-key emotion or alias to one of LISA's 10 AvatarEngine presets."""
    resolved = resolve_emotion(emotion_key)
    register, emo = resolved.split("_", 1)

    if register == "whisper":
        return "whisper"

    if emo in ("neutral", "tired", "sleepy"):
        return "neutral"
    if emo in ("smile", "happy", "very_happy", "caring", "very_caring", "relieved"):
        return "happy"
    if emo == "laughing":
        return "laughing"
    if emo in ("playful", "cold", "mumbling", "protective"):
        return "tsundere"
    if emo in ("shy", "very_shy", "embarrassed"):
        return "flustered"
    if emo == "jealous":
        return "jealous"
    if emo in ("angry", "very_angry", "frustrated"):
        return "angry"
    if emo in ("sad", "very_sad", "tearful", "worried", "anxious", "disappointed", "fear"):
        return "sad"
    if emo == "surprise":
        return "surprised"
    return "neutral"


def preset_to_expression_tile(
    preset: str | None,
    emotion_key: str | None = None,
) -> dict[str, Any]:
    """Return the expression-sheet tile and procedural modifiers for a LISA preset."""
    norm = normalize_tag(preset)
    if norm not in PRESET_TO_EXPRESSION_TILE:
        norm = emotion_to_lisa_preset(preset or emotion_key)
    meta = dict(PRESET_TO_EXPRESSION_TILE[norm])
    if norm == "tsundere" and emotion_key:
        resolved = resolve_emotion(emotion_key)
        if resolved.endswith(("_cold", "_mumbling", "_protective")):
            meta["tile"] = "serious"
            meta["tile_col"] = 3
            meta["tile_row"] = 0
    return meta
