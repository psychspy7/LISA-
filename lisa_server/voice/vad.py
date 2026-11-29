"""Voice Activity Detection & 400-600ms continuous speech barge-in gate."""
from __future__ import annotations

import logging
import math
import struct

from lisa_protocol.config import AUDIO_SAMPLE_RATE, INTERRUPT_GATE_LOCK_MS, MAX_UTTERANCE_SEC

logger = logging.getLogger(__name__)

# Normalized RMS amplitude above which PCM16 audio counts as speech (~ -28 dBFS)
SPEECH_RMS_THRESHOLD = 900.0
MAX_BUFFER_BYTES = AUDIO_SAMPLE_RATE * 2 * MAX_UTTERANCE_SEC


def _pcm16_rms_and_ms(pcm_bytes: bytes, sample_rate: int = AUDIO_SAMPLE_RATE) -> tuple[float, float]:
    """Safely compute RMS and duration in ms; truncates trailing odd byte without crashing."""
    if not pcm_bytes:
        return 0.0, 0.0
    usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
    if usable <= 0:
        return 0.0, 0.0
    samples = struct.unpack(f"<{usable // 2}h", pcm_bytes[:usable])
    sq_sum = sum(s * s for s in samples)
    rms = math.sqrt(sq_sum / max(1, len(samples)))
    duration_ms = (usable / 2.0) * 1000.0 / float(max(8000, sample_rate))
    return rms, duration_ms


class BargeInVadGate:
    """Tracks continuous voiced audio to prevent short coughs (<400ms) from interrupting TTS."""

    def __init__(self, lock_ms: int = INTERRUPT_GATE_LOCK_MS) -> None:
        self._lock_ms = float(lock_ms)
        self._continuous_voiced_ms: float = 0.0
        self._audio_buf = bytearray()

    def reset_bargein(self) -> None:
        self._continuous_voiced_ms = 0.0

    def clear_buffer(self) -> None:
        self._audio_buf.clear()

    def take_audio_buffer(self) -> bytes:
        data = bytes(self._audio_buf)
        self._audio_buf.clear()
        return data

    def feed_chunk(self, pcm_bytes: bytes, *, tts_active: bool, sample_rate: int = AUDIO_SAMPLE_RATE) -> bool:
        """Process incoming PCM16 audio chunk; return True iff sustained barge-in is triggered."""
        usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
        if usable <= 0:
            return False

        # Append to bounded STT buffer
        room = MAX_BUFFER_BYTES - len(self._audio_buf)
        if room > 0:
            self._audio_buf.extend(pcm_bytes[: min(usable, room)])

        rms, chunk_ms = _pcm16_rms_and_ms(pcm_bytes[:usable], sample_rate=sample_rate)
        if not tts_active:
            self._continuous_voiced_ms = 0.0
            return False

        if rms >= SPEECH_RMS_THRESHOLD:
            self._continuous_voiced_ms += chunk_ms
            if self._continuous_voiced_ms >= self._lock_ms:
                self._continuous_voiced_ms = 0.0
                return True
        else:
            # Silence gap resets continuous speech clock so coughs + gaps never falsely interrupt
            self._continuous_voiced_ms = 0.0
        return False
