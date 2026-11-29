"""Pure-stdlib PCM16 & WAV audio generators for VAD, barge-in, and lip-sync tests."""

from __future__ import annotations

import base64
import io
import math
import struct
import wave


def generate_silence_pcm16(duration_ms: int, sample_rate: int = 16000) -> bytes:
    """Generate mono 16-bit signed little-endian silence."""
    num_samples = max(0, int(sample_rate * duration_ms / 1000.0))
    return b"\x00\x00" * num_samples


def generate_tone_pcm16(
    duration_ms: int,
    freq_hz: float = 440.0,
    amplitude: float = 0.55,
    sample_rate: int = 16000,
) -> bytes:
    """Generate a mono PCM16 sine tone at `freq_hz` (`amplitude` in [0.0, 1.0])."""
    num_samples = max(0, int(sample_rate * duration_ms / 1000.0))
    amp = max(0.0, min(1.0, float(amplitude))) * 32767.0
    buf = bytearray(num_samples * 2)
    two_pi_f = 2.0 * math.pi * float(freq_hz)
    for i in range(num_samples):
        sample = int(amp * math.sin(two_pi_f * (i / sample_rate)))
        struct.pack_into("<h", buf, i * 2, max(-32768, min(32767, sample)))
    return bytes(buf)


def generate_speech_burst_pcm16(
    duration_ms: int,
    sample_rate: int = 16000,
    amplitude: float = 0.65,
) -> bytes:
    """Generate a multi-formant voiced PCM16 burst (> -20 dBFS) for VAD/barge-in testing."""
    num_samples = max(0, int(sample_rate * duration_ms / 1000.0))
    amp = max(0.0, min(1.0, float(amplitude))) * 32767.0
    buf = bytearray(num_samples * 2)
    # Mix fundamental (~180 Hz) + first formant (~440 Hz) + second formant (~800 Hz)
    for i in range(num_samples):
        t = i / sample_rate
        val = (
            0.45 * math.sin(2.0 * math.pi * 180.0 * t)
            + 0.35 * math.sin(2.0 * math.pi * 440.0 * t)
            + 0.20 * math.sin(2.0 * math.pi * 800.0 * t)
        )
        sample = int(amp * val)
        struct.pack_into("<h", buf, i * 2, max(-32768, min(32767, sample)))
    return bytes(buf)


def pcm16_to_wav_bytes(
    pcm16: bytes,
    sample_rate: int = 16000,
    channels: int = 1,
) -> bytes:
    """Wrap raw PCM16 bytes in a standard RIFF/WAVE header."""
    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16)
    return bio.getvalue()


def pcm16_to_b64(pcm16: bytes) -> str:
    """Encode PCM16 or WAV bytes as standard ASCII base64 string."""
    return base64.b64encode(pcm16).decode("ascii")


def is_valid_wav(data: bytes) -> bool:
    """Verify `data` begins with RIFF/WAVE and parses cleanly via stdlib `wave`."""
    if len(data) < 44 or not data.startswith(b"RIFF") or data[8:12] != b"WAVE":
        return False
    try:
        with wave.open(io.BytesIO(data), "rb") as wf:
            return wf.getnchannels() >= 1 and wf.getsampwidth() in (1, 2, 4) and wf.getframerate() > 0
    except Exception:
        return False


def wav_duration_ms(data: bytes) -> float:
    """Return duration in milliseconds of a valid WAV buffer."""
    with wave.open(io.BytesIO(data), "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate()
        return (frames / float(rate)) * 1000.0 if rate else 0.0
