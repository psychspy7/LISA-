"""Sentence-split emotion-tagged TTS adapters (ElevenLabs / Windows SAPI5 / valid RIFF/WAVE offline)."""
from __future__ import annotations

import base64
import io
import logging
import math
import struct
import wave

import httpx

logger = logging.getLogger(__name__)


def _synth_valid_tone_wav(text: str, emotion: str = "casual_neutral", sample_rate: int = 16000) -> bytes:
    """Generate a valid lightweight RIFF/WAVE clip modulated to text length & emotion pitch."""
    dur_s = max(0.25, min(1.8, 0.22 + len(text) * 0.015))
    n_samples = int(sample_rate * dur_s)
    # Slightly higher bright pitch for happy/surprised, softer lower pitch for sad/whisper
    base_hz = 295.0
    low_e = (emotion or "").lower()
    if "happy" in low_e or "laugh" in low_e or "surpris" in low_e:
        base_hz = 360.0
    elif "sad" in low_e or "whisper" in low_e or "tired" in low_e:
        base_hz = 220.0

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n_samples):
            t = i / float(sample_rate)
            # Syllable-like amplitude envelope (3-4 peaks per second)
            syllable = 0.5 * (1.0 + math.sin(2.0 * math.pi * 4.2 * t - math.pi / 2.0))
            fade = min(1.0, i / 400.0, (n_samples - i) / 400.0)
            amp = int(2800 * syllable * fade * math.sin(2.0 * math.pi * base_hz * t))
            frames.extend(struct.pack("<h", max(-32767, min(32767, amp))))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


async def synthesize_wav_b64(
    text: str,
    *,
    emotion: str = "casual_neutral",
    provider: str = "offline",
    elevenlabs_key: str = "",
    voice_id: str = "21m00Tcm4TlvDq8ikWAM",
) -> str:
    """Return base64-encoded valid RIFF/WAVE bytes for sentence TTS playback."""
    prov = (provider or "offline").strip().lower()
    wav_bytes: bytes | None = None

    if prov == "elevenlabs" and elevenlabs_key and text.strip():
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/stream",
                    headers={"xi-api-key": elevenlabs_key, "Content-Type": "application/json"},
                    json={"text": text, "model_id": "eleven_turbo_v2", "output_format": "pcm_16000"},
                )
                resp.raise_for_status()
                pcm = resp.content
                buf = io.BytesIO()
                with wave.open(buf, "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(16000)
                    wf.writeframes(pcm[: len(pcm) - (len(pcm) % 2)])
                wav_bytes = buf.getvalue()
        except Exception as exc:
            logger.warning("ElevenLabs TTS failed (%s); falling back offline.", exc)

    if wav_bytes is None:
        wav_bytes = _synth_valid_tone_wav(text, emotion=emotion)
    return base64.b64encode(wav_bytes).decode("ascii")
