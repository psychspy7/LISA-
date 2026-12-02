"""Extensible AI Model & Provider Registry for LISA V1.0.2.

Allows both built-in providers (KITTY AI, Cloudflare, Groq, OpenAI, OpenRouter,
Gemini, Ollama, GPT-SoVITS Amika V1, Fish Audio, ElevenLabs) and user-supplied
future models via `<data_dir>/custom_models.json` without modifying server core.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import logging
from pathlib import Path
from typing import Any

from lisa_server import __version__

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModelEntry:
    id: str
    provider: str
    kind: str  # "llm" | "tts" | "stt"
    label: str
    tier: str = "cloud"  # "free" | "cloud" | "local" | "edge"
    streaming: bool = True
    notes: str = ""


DEFAULT_LLM_MODELS: tuple[ModelEntry, ...] = (
    ModelEntry("kitty-cloud-auto", "kitty_ai", "llm", "KITTY AI Auto-Router", "edge", True, "Uses linked KITTY AI Google session / cloud worker"),
    ModelEntry("openai-fast", "pollinations", "llm", "Pollinations OpenAI-Fast (No Key)", "free", True, "Zero-key anonymous AI endpoint from no-cost-ai"),
    ModelEntry("Qwen3.8-Flash", "llm7", "llm", "llm7.io Qwen 3.8 Flash", "free", True, "Free tier OpenAI-compatible API via llm7.io"),
    ModelEntry("meta-llama/llama-3.3-70b-instruct", "anyapi", "llm", "AnyAPI Llama 3.3 70B", "free", True, "Free 200 req/day open-source model gateway"),
    ModelEntry("@cf/meta/llama-3.1-8b-instruct-fp8", "cloudflare", "llm", "Cloudflare Llama 3.1 8B (Free)", "free", True, "Cloudflare Workers AI fast edge inference"),
    ModelEntry("@cf/meta/llama-3.3-70b-instruct-fp8-fast", "cloudflare", "llm", "Cloudflare Llama 3.3 70B Fast", "free", True, "Higher nuance on Workers AI"),
    ModelEntry("llama-3.3-70b-versatile", "groq", "llm", "Groq Llama 3.3 70B Versatile", "cloud", True, "Ultra-low latency conversational replies"),
    ModelEntry("openai/gpt-oss-120b", "groq", "llm", "Groq GPT-OSS 120B", "cloud", True, "High-reasoning flagship open model"),
    ModelEntry("openai/gpt-4o-mini", "openrouter", "llm", "OpenRouter GPT-4o Mini", "cloud", True, "Balanced fast companion dialogue"),
    ModelEntry("gpt-4o-mini", "openai", "llm", "OpenAI GPT-4o Mini", "cloud", True, "Direct OpenAI chat endpoint"),
    ModelEntry("gemini-2.5-flash", "gemini", "llm", "Google Gemini 2.5 Flash", "cloud", True, "Fast multimodal-ready dialogue"),
    ModelEntry("llama3.2", "ollama", "llm", "Ollama Local Llama 3.2", "local", True, "100% private offline LAN/localhost inference"),
    ModelEntry("offline-persona", "offline", "llm", "Built-in LISA Offline Persona", "local", False, "Zero-dependency built-in companion fallback"),
)

DEFAULT_TTS_MODELS: tuple[ModelEntry, ...] = (
    ModelEntry("amika_v1", "amika_v1", "tts", "Amika GPT-SoVITS V1 (67-Emotion)", "local", False, "Lightweight V1 emotion remap via Socket.IO/HTTP"),
    ModelEntry("s2.1-pro-free", "fish", "tts", "Fish Audio S2.1 Pro", "cloud", False, "Expressive anime voice synthesis"),
    ModelEntry("eleven_multilingual_v2", "elevenlabs", "tts", "ElevenLabs Multilingual V2", "cloud", False, "Rich emotional vocal delivery"),
    ModelEntry("tts-1", "openai_tts", "tts", "OpenAI TTS-1", "cloud", False, "Natural studio neural speech"),
    ModelEntry("@cf/myshell-ai/melotts", "cloudflare", "tts", "Cloudflare MeloTTS", "free", False, "Workers AI synthesized speech"),
    ModelEntry("windows-sapi5", "offline", "tts", "Windows SAPI5 / Expressive Synth", "local", False, "Zero-config local speech fallback"),
)

DEFAULT_STT_MODELS: tuple[ModelEntry, ...] = (
    ModelEntry("whisper-large-v3-turbo", "groq", "stt", "Groq Whisper Large v3 Turbo", "cloud", False, "Sub-second cloud speech transcription"),
    ModelEntry("whisper-1", "openai", "stt", "OpenAI Whisper-1", "cloud", False, "High-accuracy multilingual transcription"),
    ModelEntry("@cf/openai/whisper-tiny-en", "cloudflare", "stt", "Cloudflare Whisper Tiny EN", "free", False, "Workers AI edge speech recognition"),
    ModelEntry("offline", "offline", "stt", "Built-in VAD + Offline Stub", "local", False, "Zero-network fallback"),
)


def load_custom_models(data_dir: Path | None) -> list[ModelEntry]:
    """Load optional user-defined future models from `<data_dir>/custom_models.json`."""
    if not data_dir:
        return []
    path = Path(data_dir) / "custom_models.json"
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        entries = raw if isinstance(raw, list) else raw.get("models", [])
        out: list[ModelEntry] = []
        for item in entries:
            if not isinstance(item, dict):
                continue
            mid = str(item.get("id") or "").strip()
            prov = str(item.get("provider") or "").strip().lower()
            kind = str(item.get("kind") or "llm").strip().lower()
            if mid and prov and kind in ("llm", "tts", "stt"):
                out.append(
                    ModelEntry(
                        id=mid,
                        provider=prov,
                        kind=kind,
                        label=str(item.get("label") or mid),
                        tier=str(item.get("tier") or "custom"),
                        streaming=bool(item.get("streaming", True)),
                        notes=str(item.get("notes") or "Custom registered model"),
                    )
                )
        return out
    except Exception as exc:
        logger.warning("Ignoring invalid custom_models.json (%s): %s", path, exc)
        return []


def get_model_catalog(data_dir: Path | None = None) -> dict[str, Any]:
    """Return structured, extensible catalog of all LLM, TTS, and STT models."""
    custom = load_custom_models(data_dir)
    all_entries = [*DEFAULT_LLM_MODELS, *DEFAULT_TTS_MODELS, *DEFAULT_STT_MODELS, *custom]
    return {
        "version": __version__,
        "extensible_via": "custom_models.json",
        "llm": [asdict(m) for m in all_entries if m.kind == "llm"],
        "tts": [asdict(m) for m in all_entries if m.kind == "tts"],
        "stt": [asdict(m) for m in all_entries if m.kind == "stt"],
    }
