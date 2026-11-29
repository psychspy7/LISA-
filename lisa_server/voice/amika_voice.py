"""OpenAmika GPT-SoVITS voice adapter — maps LISA's emotions to Amika's 67 V1 GPT-SoVITS tags."""
from __future__ import annotations

DEFAULT_GPT_SOVITS_CHARACTER = "MekaHime_Amika"

# Complete 69 -> 67 emotion remap ported from zeekk0/OpenAmika `speech/voice_adapter.py`
V2_TO_V1_EMOTION_MAP: dict[str, str] = {
    # polite
    "polite_neutral": "neutral1",
    "polite_smile": "happy1",
    "polite_happy": "happy1",
    "polite_caring": "caring1",
    "polite_sad": "sad1",
    "polite_worried": "worried1",
    "polite_cold": "cold1",
    "polite_angry": "annoyed1",
    "polite_embarrassed": "embarrassed1",
    "polite_surprise": "surprise1",
    "polite_fear": "fear1",
    # casual
    "casual_neutral": "neutral1",
    "casual_smile": "happy1",
    "casual_happy": "happy2",
    "casual_very_happy": "happy3",
    "casual_laughing": "playful3",
    "casual_playful": "playful2",
    "casual_caring": "caring2",
    "casual_relieved": "relieved1",
    "casual_shy": "shy2",
    "casual_sad": "sad2",
    "casual_worried": "worried1",
    "casual_frustrated": "frustrated1",
    "casual_angry": "angry2",
    "casual_jealous": "jealous2",
    "casual_embarrassed": "embarrassed1",
    "casual_surprise": "surprise1",
    "casual_fear": "fear2",
    "casual_tired": "tired1",
    "casual_mumbling": "mumbling1",
    # serious
    "serious_neutral": "firm1",
    "serious_protective": "protective1",
    "serious_cold": "cold3",
    "serious_worried": "worried2",
    "serious_anxious": "anxiety1",
    "serious_disappointed": "disappointed1",
    "serious_sad": "sad2",
    "serious_angry": "angry3",
    "serious_very_angry": "angry4",
    "serious_fear": "fear3",
    "serious_surprise": "surprise2",
    # intimate
    "intimate_neutral": "neutral1",
    "intimate_smile": "happy1",
    "intimate_happy": "happy2",
    "intimate_very_happy": "happy3",
    "intimate_caring": "caring3",
    "intimate_very_caring": "caring3",
    "intimate_playful": "playful1",
    "intimate_shy": "shy2",
    "intimate_very_shy": "shy3",
    "intimate_relieved": "relieved2",
    "intimate_sad": "sad2",
    "intimate_very_sad": "sad3",
    "intimate_tearful": "sad3",
    "intimate_worried": "worried1",
    "intimate_jealous": "jealous1",
    "intimate_tired": "tired2",
    "intimate_sleepy": "sleepy1",
    "intimate_mumbling": "mumbling1",
    # whisper
    "whisper_neutral": "whisper1",
    "whisper_smile": "whisper2",
    "whisper_happy": "happy1",
    "whisper_caring": "caring1",
    "whisper_relieved": "relieved2",
    "whisper_shy": "shy1",
    "whisper_sad": "sad1",
    "whisper_tearful": "sad1",
    "whisper_worried": "worried1",
    "whisper_sleepy": "sleepy1",
    # LISA short aliases
    "neutral": "neutral1",
    "happy": "happy2",
    "laughing": "playful3",
    "playful": "playful2",
    "casual_cheeky": "playful2",
    "tsundere": "tsun2",
    "flustered": "shy2",
    "intimate_flustered": "shy3",
    "jealous": "jealous2",
    "angry": "angry2",
    "sad": "sad2",
    "surprised": "surprise1",
    "whisper": "whisper1",
    "warm_caring": "caring2",
}


def map_emotion_to_v1(emotion: str) -> str:
    """Resolve any LISA / OpenAmika emotion key into an Amika GPT-SoVITS V1 clip tag."""
    cleaned = (emotion or "casual_neutral").strip().lower().replace("-", "_").replace(" ", "_")
    if cleaned in V2_TO_V1_EMOTION_MAP:
        return V2_TO_V1_EMOTION_MAP[cleaned]
    for prefix in ("casual_", "intimate_", "serious_", "polite_", "whisper_"):
        candidate = prefix + cleaned
        if candidate in V2_TO_V1_EMOTION_MAP:
            return V2_TO_V1_EMOTION_MAP[candidate]
    return "neutral1"


def format_amika_tts_text(clean_text: str, emotion: str = "casual_neutral") -> str:
    """Format spoken text using OpenAmika's `【v1_tag】.Sentence` start-anchor convention."""
    v1_tag = map_emotion_to_v1(emotion)
    body = (clean_text or "").strip()
    if not body:
        return f"【{v1_tag}】."
    return f"【{v1_tag}】.{body}"
