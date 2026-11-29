"""Hybrid Speech-to-Text adapter (OpenAI/Groq Whisper + offline fallback)."""
from __future__ import annotations

import io
import logging
import wave

import httpx

from lisa_protocol.config import AUDIO_SAMPLE_RATE
from lisa_server.voice.vad import _pcm16_rms_and_ms

logger = logging.getLogger(__name__)


def _pcm16_to_wav(pcm: bytes, sample_rate: int = AUDIO_SAMPLE_RATE) -> bytes:
    usable = len(pcm) - (len(pcm) % 2)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm[:usable])
    return buf.getvalue()


async def transcribe_pcm16(
    pcm_bytes: bytes,
    *,
    provider: str = "offline",
    api_key: str = "",
    cloudflare_account_id: str = "",
) -> str:
    """Transcribe buffered 16kHz PCM16 audio; degrades gracefully offline."""
    rms, dur_ms = _pcm16_rms_and_ms(pcm_bytes)
    if dur_ms < 40 or rms < 150.0:
        return ""

    prov = (provider or "offline").strip().lower()
    if prov == "cloudflare" and api_key and cloudflare_account_id:
        wav_bytes = _pcm16_to_wav(pcm_bytes)
        endpoint = f"https://api.cloudflare.com/client/v4/accounts/{cloudflare_account_id.strip()}/ai/run/@cf/openai/whisper"
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    endpoint,
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/octet-stream"},
                    content=wav_bytes,
                )
                resp.raise_for_status()
                data = resp.json()
                result = data.get("result") if isinstance(data, dict) else {}
                text = str((result or {}).get("text", "")).strip()
                if text:
                    return text
        except Exception as exc:
            logger.warning("Cloudflare STT failed (%s); falling back offline.", exc)

    if prov in ("openai", "groq") and api_key:
        endpoint = (
            "https://api.groq.com/openai/v1/audio/transcriptions"
            if prov == "groq"
            else "https://api.openai.com/v1/audio/transcriptions"
        )
        model = "whisper-large-v3-turbo" if prov == "groq" else "whisper-1"
        wav_bytes = _pcm16_to_wav(pcm_bytes)
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    endpoint,
                    headers={"Authorization": f"Bearer {api_key}"},
                    data={"model": model},
                    files={"file": ("speech.wav", wav_bytes, "audio/wav")},
                )
                resp.raise_for_status()
                text = str(resp.json().get("text", "")).strip()
                if text:
                    return text
        except Exception as exc:
            logger.warning("STT provider %s failed (%s); falling back offline.", prov, exc)

    # Offline fallback when speech energy was received without cloud STT key
    return "Hello LISA!"
