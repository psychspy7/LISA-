"""Server configuration & persisted runtime settings for LISA AI backend."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from lisa_protocol.config import QuietHoursConfig, ServerConfig

logger = logging.getLogger(__name__)


def normalize_proactive_freq(raw: str | None) -> str:
    """Accept both 'rare' and 'rarely' across API versions while storing canonical key."""
    val = (raw or "normal").strip().lower()
    if val in ("off", "rare", "rarely", "normal"):
        return "rarely" if val == "rarely" else val
    raise ValueError(f"Invalid proactive_frequency: {raw!r}")


class ServerStateConfig:
    """Combines immutable env ServerConfig + persisted non-secret runtime settings."""

    def __init__(self, data_dir: Path, overrides: dict[str, Any] | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.settings_path = self.data_dir / "server_settings.json"

        env_cfg: dict[str, Any] = {"data_dir": str(self.data_dir)}
        mapping = {
            "LISA_HOST": "host",
            "LISA_PORT": "port",
            "LISA_MODE": "mode",
            "LISA_LLM_PROVIDER": "llm_provider",
            "LISA_LLM_MODEL": "llm_model",
            "LISA_LLM_BASE_URL": "llm_base_url",
            "KITTY_AI_URL": "kitty_ai_url",
            "KITTY_AI_TOKEN": "kitty_ai_token",
            "LISA_OLLAMA_URL": "ollama_base_url",
            "LISA_STT_PROVIDER": "stt_provider",
            "LISA_TTS_PROVIDER": "tts_provider",
            "LISA_TTS_MODEL": "tts_model",
            "LISA_TTS_VOICE": "tts_voice",
            "LISA_TTS_BASE_URL": "tts_base_url",
            "LISA_VISION_ENABLED": "vision_enabled",
            "OPENROUTER_API_KEY": "openrouter_api_key",
            "OPENAI_API_KEY": "openai_api_key",
            "GEMINI_API_KEY": "gemini_api_key",
            "GROQ_API_KEY": "groq_api_key",
            "ELEVENLABS_API_KEY": "elevenlabs_api_key",
            "FISH_API_KEY": "fish_api_key",
            "ANTHROPIC_API_KEY": "anthropic_api_key",
            "CLOUDFLARE_API_KEY": "cloudflare_api_key",
            "CF_API_TOKEN": "cloudflare_api_key",
            "CLOUDFLARE_ACCOUNT_ID": "cloudflare_account_id",
            "CF_ACCOUNT_ID": "cloudflare_account_id",
        }
        for env_key, cfg_key in mapping.items():
            val = os.environ.get(env_key)
            if val is not None and val != "":
                if cfg_key == "port":
                    env_cfg[cfg_key] = int(val)
                elif cfg_key == "vision_enabled":
                    env_cfg[cfg_key] = val.lower() in ("1", "true", "yes")
                else:
                    env_cfg[cfg_key] = val

        # Fallback key env alias used by openai_compat provider tests
        if "LISA_LLM_API_KEY" in os.environ and os.environ["LISA_LLM_API_KEY"] and "openai_api_key" not in env_cfg:
            env_cfg["openai_api_key"] = os.environ["LISA_LLM_API_KEY"]

        if overrides:
            for k, v in overrides.items():
                if v is not None:
                    env_cfg[k] = v

        self.llm_base_url: str = os.environ.get("LISA_LLM_BASE_URL", "").strip()
        self.llm_api_key: str = (
            os.environ.get("LISA_LLM_API_KEY")
            or os.environ.get("OPENAI_API_KEY")
            or os.environ.get("OPENROUTER_API_KEY")
            or ""
        ).strip()

        self.server = ServerConfig(**env_cfg)
        self.persona: dict[str, Any] = {
            "name": "LISA",
            "language": "en",
            "unfiltered_mode": True,
            "style_notes": "",
        }
        self.user_profile: dict[str, Any] = {"name": "Owner", "city": ""}
        self.voice: dict[str, Any] = {"tts_provider": self.server.tts_provider, "volume": 0.8}
        self.hardware: dict[str, Any] = {"esp32_enabled": False}
        self.proactive_frequency_wire: str = "normal"

        # Fast test-friendly interval env overrides
        self.proactive_normal_sec: float = float(os.environ.get("LISA_PROACTIVE_NORMAL_SEC", "30.0"))
        self.proactive_rarely_sec: float = float(os.environ.get("LISA_PROACTIVE_RARELY_SEC", "90.0"))

        self._load_persisted()

    def _load_persisted(self) -> None:
        if not self.settings_path.is_file():
            return
        try:
            data = json.loads(self.settings_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            if isinstance(data.get("persona"), dict):
                self.persona.update(data["persona"])
            if isinstance(data.get("user_profile"), dict):
                self.user_profile.update(data["user_profile"])
            if isinstance(data.get("voice"), dict):
                self.voice.update(data["voice"])
            if isinstance(data.get("hardware"), dict):
                self.hardware.update(data["hardware"])
            if isinstance(data.get("providers"), dict):
                p = data["providers"]
                for k in (
                    "llm_provider",
                    "llm_model",
                    "llm_base_url",
                    "kitty_ai_url",
                    "ollama_base_url",
                    "stt_provider",
                    "tts_provider",
                    "tts_model",
                    "tts_voice",
                    "tts_base_url",
                    "cloudflare_account_id",
                ):
                    if isinstance(p.get(k), str) and p[k] != "":
                        setattr(self.server, k, p[k])
            if isinstance(data.get("quiet_hours"), dict):
                self.server.quiet_hours = QuietHoursConfig(**data["quiet_hours"])
            if isinstance(data.get("proactive_frequency"), str):
                freq = data["proactive_frequency"]
                self.proactive_frequency_wire = freq
                self.server.proactive_frequency = "rare" if freq == "rarely" else freq  # type: ignore[assignment]
        except Exception as exc:
            logger.warning("Failed to load persisted server settings: %s", exc)

    def save_persisted(self) -> None:
        payload = {
            "persona": self.persona,
            "user_profile": self.user_profile,
            "voice": self.voice,
            "hardware": self.hardware,
            "providers": {
                "llm_provider": self.server.llm_provider,
                "llm_model": self.server.llm_model,
                "llm_base_url": self.server.llm_base_url,
                "kitty_ai_url": self.server.kitty_ai_url,
                "ollama_base_url": self.server.ollama_base_url,
                "stt_provider": self.server.stt_provider,
                "tts_provider": self.server.tts_provider,
                "tts_model": self.server.tts_model,
                "tts_voice": self.server.tts_voice,
                "tts_base_url": self.server.tts_base_url,
                "cloudflare_account_id": self.server.cloudflare_account_id,
            },
            "quiet_hours": self.server.quiet_hours.model_dump(),
            "proactive_frequency": self.proactive_frequency_wire,
        }
        tmp = self.settings_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self.settings_path)

    def apply_update(self, body: dict[str, Any]) -> None:
        if "proactive_frequency" in body and body["proactive_frequency"] is not None:
            raw_f = str(body["proactive_frequency"]).strip().lower()
            if raw_f not in ("off", "rare", "rarely", "normal"):
                raise ValueError(f"Invalid proactive_frequency: {raw_f!r}")
            self.proactive_frequency_wire = raw_f
            self.server.proactive_frequency = "rare" if raw_f == "rarely" else raw_f  # type: ignore[assignment]

        if "quiet_hours" in body and body["quiet_hours"] is not None:
            self.server.quiet_hours = QuietHoursConfig(**body["quiet_hours"])

        if isinstance(body.get("persona"), dict):
            self.persona.update(body["persona"])
        if isinstance(body.get("user_profile"), dict):
            self.user_profile.update(body["user_profile"])
        if isinstance(body.get("voice"), dict):
            self.voice.update(body["voice"])
        if isinstance(body.get("hardware"), dict):
            self.hardware.update(body["hardware"])

        if isinstance(body.get("providers"), dict):
            p = body["providers"]
            for k in (
                "llm_provider",
                "llm_model",
                "llm_base_url",
                "kitty_ai_url",
                "ollama_base_url",
                "stt_provider",
                "tts_provider",
                "tts_model",
                "tts_voice",
                "tts_base_url",
                "cloudflare_account_id",
            ):
                if k in p and isinstance(p[k], str):
                    setattr(self.server, k, p[k].strip())
            if isinstance(p.get("vision_enabled"), bool):
                self.server.vision_enabled = p["vision_enabled"]

        if isinstance(body.get("provider_secrets"), dict):
            for k, v in body["provider_secrets"].items():
                if hasattr(self.server, k) and isinstance(v, str) and v.strip():
                    setattr(self.server, k, SecretStr(v.strip()))

        self.save_persisted()

    def to_settings_dict(self) -> dict[str, Any]:
        return {
            "persona": dict(self.persona),
            "user_profile": dict(self.user_profile),
            "quiet_hours": self.server.quiet_hours.model_dump(),
            "proactive_frequency": self.proactive_frequency_wire,
            "providers": self.server.to_masked_settings(),
            "voice": dict(self.voice),
            "hardware": dict(self.hardware),
        }
