"""Expressive emotion-tagged TTS adapters (Amika GPT-SoVITS / Fish Audio / OpenAI / ElevenLabs / Cloudflare / SAPI5 / Offline)."""
from __future__ import annotations

import asyncio
import base64
from html import escape as xml_escape
import io
import json
import logging
import math
import os
import re
import struct
import subprocess
import sys
import tempfile
import uuid
import wave

import httpx

from lisa_server.voice.amika_voice import DEFAULT_GPT_SOVITS_CHARACTER, format_amika_tts_text

logger = logging.getLogger(__name__)

_TAG_STRIP_RE = re.compile(r"\[[^\]]+\]")
_STAGE_ACTION_RE = re.compile(r"\*[^*]+\*")


def _clean_speech_text(text: str) -> str:
    """Remove emotion tags and markdown/stage-action formatting before spoken TTS."""
    s = _TAG_STRIP_RE.sub("", text or "")
    s = _STAGE_ACTION_RE.sub("", s)
    s = s.replace("~", "... ").strip()
    return re.sub(r"\s+", " ", s).strip()


def _sapi_prosody_for_emotion(emotion: str) -> tuple[str, str, str]:
    """Return SSML (rate, pitch, volume) tailored to express emotion in SAPI5."""
    low = (emotion or "").lower()
    if any(k in low for k in ("laugh", "happy", "celebrate", "surpris")):
        return ("+10%", "+7%", "100")
    if any(k in low for k in ("playful", "cheeky", "tsundere")):
        return ("+7%", "+5%", "98")
    if any(k in low for k in ("flustered", "shy", "intimate", "whisper")):
        return ("-6%", "+3%", "88")
    if any(k in low for k in ("angry", "frustrated", "jealous")):
        return ("+6%", "-2%", "100")
    if any(k in low for k in ("sad", "worried", "tearful")):
        return ("-10%", "-4%", "90")
    return ("+4%", "+3%", "96")


def _synth_sapi5_wav(text: str, emotion: str = "casual_neutral") -> bytes | None:
    """Synthesize expressive female Windows SAPI5 WAV bytes using SSML prosody."""
    clean = _clean_speech_text(text)
    if sys.platform != "win32" or not clean:
        return None
    rate_ssml, pitch_ssml, vol_ssml = _sapi_prosody_for_emotion(emotion)
    ssml = (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-US">'
        f'<prosody rate="{rate_ssml}" pitch="{pitch_ssml}" volume="{vol_ssml}">'
        f"{xml_escape(clean[:600])}"
        "</prosody></speak>"
    )

    fd, out_path = tempfile.mkstemp(prefix="lisa_tts_", suffix=".wav")
    os.close(fd)
    try:
        ps_script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$voices = $s.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Gender -eq 'Female' }; "
            "$pref = $voices | Where-Object { $_.VoiceInfo.Name -match 'Jenny|Aria|Ava|Hazel|Zira' } | Select-Object -First 1; "
            "if (-not $pref) { $pref = $voices | Select-Object -First 1 }; "
            "if ($pref) { $s.SelectVoice($pref.VoiceInfo.Name) }; "
            "$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo("
            "22050, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, "
            "[System.Speech.AudioFormat.AudioChannel]::Mono); "
            "$s.SetOutputToWaveFile($env:LISA_TTS_OUT, $fmt); "
            "$s.SpeakSsml($env:LISA_TTS_SSML); "
            "$s.Dispose()"
        )
        env = dict(os.environ, LISA_TTS_SSML=ssml, LISA_TTS_OUT=out_path)
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            env=env,
            capture_output=True,
            timeout=10.0,
            check=False,
        )
        if res.returncode == 0 and os.path.isfile(out_path) and os.path.getsize(out_path) > 44:
            with open(out_path, "rb") as f:
                return f.read()
    except Exception as exc:
        logger.debug("SAPI5 SSML TTS fallback (%s)", exc)
    finally:
        try:
            os.remove(out_path)
        except OSError:
            pass
    return None


def _synth_valid_tone_wav(text: str, emotion: str = "casual_neutral", sample_rate: int = 16000) -> bytes:
    """Generate a valid lightweight RIFF/WAVE clip modulated to text length & emotion pitch."""
    dur_s = max(0.25, min(1.8, 0.22 + len(text) * 0.015))
    n_samples = int(sample_rate * dur_s)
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
            syllable = 0.5 * (1.0 + math.sin(2.0 * math.pi * 4.2 * t - math.pi / 2.0))
            fade = min(1.0, i / 400.0, (n_samples - i) / 400.0)
            amp = int(2800 * syllable * fade * math.sin(2.0 * math.pi * base_hz * t))
            frames.extend(struct.pack("<h", max(-32767, min(32767, amp))))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


async def _synth_gpt_sovits_wav(
    clean_text: str,
    *,
    emotion: str,
    base_url: str,
    character_id: str,
) -> bytes | None:
    """Call OpenAmika Socket.IO (`:8002`) or standard GPT-SoVITS HTTP `/tts` (`:9880`)."""
    url = (base_url or "http://127.0.0.1:8002").strip().rstrip("/")
    tagged = format_amika_tts_text(clean_text, emotion)
    char = (character_id or "").strip() or DEFAULT_GPT_SOVITS_CHARACTER

    # 1. Try OpenAmika Socket.IO / Engine.IO v4 gateway first
    if url.startswith(("http://", "https://", "ws://", "wss://")):
        try:
            import websockets

            ws_base = url.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
            ws_url = f"{ws_base}/socket.io/?EIO=4&transport=websocket"
            task_id = uuid.uuid4().hex
            async with websockets.connect(ws_url, open_timeout=2.0, close_timeout=1.0, max_size=16 * 1024 * 1024) as ws:
                await asyncio.wait_for(ws.recv(), timeout=2.0)  # EIO open packet
                await ws.send("40")
                await asyncio.wait_for(ws.recv(), timeout=2.0)  # SIO connect ack
                req_payload = {
                    "task_id": task_id,
                    "turn_id": f"lisa-{task_id[:8]}",
                    "text": tagged,
                    "character_id": char,
                    "language": "English",
                    "audio_format": "wav",
                }
                await ws.send("42" + json.dumps(["tts_request_gateway", req_payload], ensure_ascii=False))
                pending_binary = False
                for _ in range(30):
                    frame = await asyncio.wait_for(ws.recv(), timeout=15.0)
                    if isinstance(frame, (bytes, bytearray)) and pending_binary:
                        raw = bytes(frame)
                        if len(raw) > 44:
                            return raw
                        pending_binary = False
                    elif isinstance(frame, str):
                        if frame == "2":
                            await ws.send("3")
                            continue
                        if frame.startswith("451-") or frame.startswith("45"):
                            if f'"{task_id}"' in frame and '"audio_ready"' in frame:
                                pending_binary = True
                        elif frame.startswith("42"):
                            try:
                                ev_name, ev_body = json.loads(frame[2:])
                            except Exception:
                                continue
                            if ev_name == "audio_ready" and isinstance(ev_body, dict) and ev_body.get("task_id") == task_id:
                                audio_val = ev_body.get("audio")
                                if isinstance(audio_val, str) and audio_val:
                                    return base64.b64decode(audio_val)
                            elif ev_name == "error" and isinstance(ev_body, dict) and ev_body.get("task_id") == task_id:
                                break
        except Exception as exc:
            logger.debug("GPT-SoVITS Socket.IO path unavailable (%s); trying HTTP /tts", exc)

    # 2. Try standard GPT-SoVITS HTTP API (`/tts` or custom URL)
    http_url = url if url.endswith("/tts") else f"{url}/tts"
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                http_url,
                json={
                    "text": tagged,
                    "text_lang": "en",
                    "character_id": char,
                    "media_type": "wav",
                },
            )
            resp.raise_for_status()
            if len(resp.content) > 44:
                return resp.content
    except Exception as exc:
        logger.warning("Amika GPT-SoVITS endpoint %s unreachable (%s); falling back to expressive SAPI5.", http_url, exc)
    return None


async def synthesize_audio_b64(
    text: str,
    *,
    emotion: str = "casual_neutral",
    provider: str = "offline",
    api_key: str = "",
    elevenlabs_key: str = "",
    fish_key: str = "",
    cloudflare_account_id: str = "",
    cloudflare_key: str = "",
    voice_id: str = "",
    tts_model: str = "",
    base_url: str = "",
) -> tuple[str, str]:
    """Synthesize spoken audio and return `(base64_payload, format)` ('wav' or 'mp3')."""
    prov = (provider or "offline").strip().lower()
    clean = _clean_speech_text(text)
    audio_bytes: bytes | None = None
    audio_fmt = "wav"

    # 0. Amika GPT-SoVITS (local OpenAmika Socket.IO :8002 or GPT-SoVITS HTTP :9880)
    if prov in ("gpt_sovits", "amika", "sovits") and clean:
        audio_bytes = await _synth_gpt_sovits_wav(
            clean,
            emotion=emotion,
            base_url=base_url,
            character_id=voice_id,
        )
        if audio_bytes is not None:
            audio_fmt = "wav" if audio_bytes[:4] == b"RIFF" else "mp3"
        elif sys.platform == "win32":
            # Smooth local fallback so voice still plays cleanly if GPT-SoVITS server isn't booted
            audio_bytes = await asyncio.to_thread(_synth_sapi5_wav, clean, emotion)
            audio_fmt = "wav"

    # 0b. Fish Audio anime companion TTS
    f_tok = fish_key or api_key
    if audio_bytes is None and prov == "fish" and f_tok and clean:
        payload_fish: dict[str, object] = {"text": clean[:2000], "format": "wav"}
        if (voice_id or "").strip():
            payload_fish["reference_id"] = voice_id.strip()
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    "https://api.fish.audio/v1/tts",
                    headers={"Authorization": f"Bearer {f_tok}", "Content-Type": "application/json"},
                    json=payload_fish,
                )
                resp.raise_for_status()
                if len(resp.content) > 44:
                    audio_bytes = resp.content
                    audio_fmt = "wav" if audio_bytes[:4] == b"RIFF" else "mp3"
        except Exception as exc:
            logger.warning("Fish Audio TTS failed (%s); falling back.", exc)

    # 1. OpenAI / Custom OpenAI-compatible TTS (/audio/speech -> crisp WAV)
    if prov in ("openai", "openai_compat", "custom") and (api_key or base_url) and clean:
        url = (base_url or "https://api.openai.com/v1").strip().rstrip("/")
        endpoint = url if url.endswith("/audio/speech") else f"{url}/audio/speech"
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload = {
            "model": (tts_model or "").strip() or "tts-1",
            "input": clean[:2000],
            "voice": (voice_id or "").strip() or "nova",
            "response_format": "wav",
        }
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(endpoint, headers=headers, json=payload)
                resp.raise_for_status()
                if len(resp.content) > 44:
                    audio_bytes = resp.content
                    audio_fmt = "wav" if audio_bytes[:4] == b"RIFF" else "mp3"
        except Exception as exc:
            logger.warning("OpenAI/compat TTS failed (%s); falling back.", exc)

    # 2. ElevenLabs Streaming PCM -> WAV
    el_tok = elevenlabs_key or api_key
    if audio_bytes is None and prov == "elevenlabs" and el_tok and clean:
        vid = (voice_id or "").strip() or "21m00Tcm4TlvDq8ikWAM"
        mid = (tts_model or "").strip() or "eleven_turbo_v2_5"
        try:
            async with httpx.AsyncClient(timeout=18.0) as client:
                resp = await client.post(
                    f"https://api.elevenlabs.io/v1/text-to-speech/{vid}/stream",
                    headers={"xi-api-key": el_tok, "Content-Type": "application/json"},
                    json={"text": clean, "model_id": mid, "output_format": "pcm_16000"},
                )
                resp.raise_for_status()
                pcm = resp.content
                buf = io.BytesIO()
                with wave.open(buf, "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(16000)
                    wf.writeframes(pcm[: len(pcm) - (len(pcm) % 2)])
                audio_bytes = buf.getvalue()
                audio_fmt = "wav"
        except Exception as exc:
            logger.warning("ElevenLabs TTS failed (%s); falling back.", exc)

    # 3. Cloudflare Workers AI MeloTTS (@cf/myshell-ai/melotts)
    cf_tok = cloudflare_key or api_key
    if audio_bytes is None and prov == "cloudflare" and cf_tok and cloudflare_account_id and clean:
        cf_model = (tts_model or "").strip() or "@cf/myshell-ai/melotts"
        endpoint = f"https://api.cloudflare.com/client/v4/accounts/{cloudflare_account_id.strip()}/ai/run/{cf_model}"
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    endpoint,
                    headers={"Authorization": f"Bearer {cf_tok}", "Accept": "application/json"},
                    json={"prompt": clean[:1500], "lang": "en"},
                )
                resp.raise_for_status()
                ctype = (resp.headers.get("content-type") or "").lower()
                if "application/json" in ctype:
                    data = resp.json()
                    b64_raw = ""
                    if isinstance(data, dict):
                        res_obj = data.get("result")
                        if isinstance(res_obj, dict) and res_obj.get("audio"):
                            b64_raw = str(res_obj["audio"])
                        elif data.get("audio"):
                            b64_raw = str(data["audio"])
                    if b64_raw:
                        audio_bytes = base64.b64decode(b64_raw)
                elif len(resp.content) > 64:
                    audio_bytes = resp.content
                if audio_bytes:
                    audio_fmt = "wav" if audio_bytes[:4] == b"RIFF" else "mp3"
        except Exception as exc:
            logger.warning("Cloudflare MeloTTS failed (%s); falling back.", exc)

    # 4. Expressive Windows SAPI5 SSML fallback (for sapi5/windows or cloud failure)
    if audio_bytes is None and prov in ("sapi5", "windows"):
        audio_bytes = await asyncio.to_thread(_synth_sapi5_wav, clean, emotion)
        audio_fmt = "wav"

    # 5. Deterministic valid RIFF/WAVE tone fallback
    if audio_bytes is None:
        audio_bytes = _synth_valid_tone_wav(clean or text, emotion=emotion)
        audio_fmt = "wav"

    return base64.b64encode(audio_bytes).decode("ascii"), audio_fmt


async def synthesize_wav_b64(
    text: str,
    *,
    emotion: str = "casual_neutral",
    provider: str = "offline",
    elevenlabs_key: str = "",
    voice_id: str = "21m00Tcm4TlvDq8ikWAM",
) -> str:
    """Backward-compatible wrapper returning base64 audio payload."""
    b64, _fmt = await synthesize_audio_b64(
        text,
        emotion=emotion,
        provider=provider,
        elevenlabs_key=elevenlabs_key,
        voice_id=voice_id,
    )
    return b64
