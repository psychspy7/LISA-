"""Client, server, voice, proactive, and ESP32 configuration schemas and bounds."""
from __future__ import annotations

import math
import re
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

# ---------------------------------------------------------------------------
# ESP32 DevKit V1 hardware constants & validators
# ---------------------------------------------------------------------------
ESP32_TRIG_PIN = 25
ESP32_ECHO_PIN = 26
ESP32_SERVO_PIN = 18
ESP32_BUZZER_PIN = 23
ESP32_BAUD = 115200

SERVO_MIN_ANGLE = 15
SERVO_MAX_ANGLE = 165
SERVO_HOME_ANGLE = 90

DIST_MIN_CM = 2.0
DIST_MAX_CM = 400.0

ESP32_HW_COMMAND_RE = re.compile(
    r"\A(?:SERVO,(?:1[5-9]|[2-9][0-9]|1[0-5][0-9]|16[0-5])|BUZZ,[01])\Z",
    re.ASCII,
)
ESP32_SERIAL_COMMAND_RE = re.compile(
    r"\A(?:SERVO,(?:1[5-9]|[2-9][0-9]|1[0-5][0-9]|16[0-5])|BUZZ,[01]|PING)\Z",
    re.ASCII,
)


def clamp_servo_angle(angle: int | float) -> int:
    """Validate and clamp an SG90 servo angle to mechanical bounds [15, 165]."""
    if isinstance(angle, bool) or not isinstance(angle, (int, float)) or not math.isfinite(angle):
        raise ValueError("Servo angle must be a finite number.")
    return max(SERVO_MIN_ANGLE, min(SERVO_MAX_ANGLE, int(round(angle))))


def validate_esp32_command(command: str, *, allow_ping: bool = True) -> str:
    """Validate an outbound ESP32 ASCII serial command against the strict grammar."""
    if not isinstance(command, str):
        raise ValueError("ESP32 command must be a string.")
    cleaned = command.strip()
    pattern = ESP32_SERIAL_COMMAND_RE if allow_ping else ESP32_HW_COMMAND_RE
    if not pattern.match(cleaned):
        raise ValueError(f"Invalid or out-of-bounds ESP32 command: {command!r}")
    return cleaned


# ---------------------------------------------------------------------------
# Voice, VAD, Barge-In & Proactive scheduling constants
# ---------------------------------------------------------------------------
AUDIO_SAMPLE_RATE = 16000
AUDIO_FRAME_SAMPLES = 512
AUDIO_FRAME_MS = 32

VAD_POS_THRESHOLD = 0.60
VAD_NEG_THRESHOLD = 0.45
PRE_SPEECH_PAD_MS = 200
LONG_PAUSE_MS = 500
OFFLINE_PAUSE_MS = 900
MAX_UTTERANCE_SEC = 30

INTERRUPT_GATE_LOCK_MS = 400
INTERRUPT_GATE_UNLOCK_END_MS = 600

IDLE_TRIGGER_SECONDS = 30
SILENCE_REMARK_FACTORS: dict[str, int | None] = {
    "off": None,
    "rare": 3,
    "normal": 1,
}
IDLE_MAX_UNANSWERED_OPENS = 2


class QuietHoursConfig(BaseModel):
    """Quiet-hours suppression window (supports midnight wrap-around, e.g. 23 -> 7)."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    start_hour: int = Field(default=23, ge=0, le=23)
    end_hour: int = Field(default=7, ge=0, le=23)


def in_quiet_hours(hour: int, start_hour: int, end_hour: int) -> bool:
    """Return True if `hour` falls inside [start_hour, end_hour) (wrap-around aware)."""
    if isinstance(hour, bool) or isinstance(start_hour, bool) or isinstance(end_hour, bool):
        raise ValueError("Hours must be integers, not booleans.")
    h = int(hour) % 24
    s = int(start_hour) % 24
    e = int(end_hour) % 24
    if s == e:
        return False
    if s < e:
        return s <= h < e
    return h >= s or h < e


# ---------------------------------------------------------------------------
# Client vs Server Secret Isolation
# ---------------------------------------------------------------------------
FORBIDDEN_CLIENT_SECRET_KEYS: frozenset[str] = frozenset(
    {
        "api_key",
        "apikey",
        "secret",
        "secret_key",
        "password",
        "passphrase",
        "private_key",
        "access_token",
        "refresh_token",
        "client_secret",
        "auth_secret",
        "openai_api_key",
        "openrouter_api_key",
        "gemini_api_key",
        "groq_api_key",
        "elevenlabs_api_key",
        "fish_api_key",
        "anthropic_api_key",
        "cloudflare_api_key",
        "kitty_ai_token",
        "hf_token",
    }
)

_FORBIDDEN_KEY_SUBSTRINGS: tuple[str, ...] = (
    "api_key",
    "apikey",
    "secret",
    "password",
    "passphrase",
    "private_key",
)

FORBIDDEN_SECRET_VALUE_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_-])(?:"
    r"sk-[A-Za-z0-9_-]{12,}"
    r"|gsk_[A-Za-z0-9_-]{12,}"
    r"|AIza[A-Za-z0-9_-]{20,}"
    r"|xai-[A-Za-z0-9_-]{12,}"
    r"|hf_[A-Za-z0-9_-]{12,}"
    r"|gh[pousr]_[A-Za-z0-9_]{12,}"
    r"|github_pat_[A-Za-z0-9_]{12,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|(?i:bearer)\s+[A-Za-z0-9._+/=-]{8,}"
    r")|(?i:api[_ -]?key\s*[:=]))",
)


def contains_secret_value(text: str | None) -> bool:
    """Return True if text matches a known API key, bearer token, or key-assignment pattern."""
    if not isinstance(text, str) or not text:
        return False
    return bool(FORBIDDEN_SECRET_VALUE_RE.search(text))


def _is_forbidden_key_name(key: str) -> bool:
    lowered = key.strip().lower()
    if lowered in FORBIDDEN_CLIENT_SECRET_KEYS:
        return True
    return any(sub in lowered for sub in _FORBIDDEN_KEY_SUBSTRINGS)


def _scan_keys_recursive(obj: Any, path: str = "") -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            key_str = str(k)
            cur_path = f"{path}.{key_str}" if path else key_str
            if _is_forbidden_key_name(key_str):
                raise ValueError(
                    f"Forbidden secret/credential key {cur_path!r} is not allowed in ClientConfig."
                )
            _scan_keys_recursive(v, cur_path)
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            _scan_keys_recursive(item, f"{path}[{idx}]")


def _scan_values_recursive(obj: Any, path: str = "") -> None:
    if isinstance(obj, str):
        if contains_secret_value(obj):
            raise ValueError(
                f"Forbidden secret-shaped value detected in ClientConfig field {path!r}."
            )
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _scan_values_recursive(v, f"{path}.{k}" if path else str(k))
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            _scan_values_recursive(item, f"{path}[{idx}]")
    elif isinstance(obj, BaseModel):
        for field_name in type(obj).model_fields:
            _scan_values_recursive(getattr(obj, field_name), f"{path}.{field_name}" if path else field_name)


class ClientConfig(BaseModel):
    """Lightweight desktop client configuration.

    Strictly forbids AI API keys, passwords, secret key names, secret-shaped string
    values, and URLs containing embedded credentials (`user:pass@host`).
    """

    model_config = ConfigDict(extra="forbid")

    backend_url: str = "http://127.0.0.1:8765"
    ws_reconnect_min_s: float = Field(default=1.0, ge=0.2, le=30.0)
    ws_reconnect_max_s: float = Field(default=30.0, ge=1.0, le=300.0)

    audio_input_device: str = ""
    audio_output_device: str = ""
    output_volume: float = Field(default=0.8, ge=0.0, le=1.0)
    voice_output_enabled: bool = True
    mic_mode: Literal["tap", "ptt"] = "tap"

    camera_consent: bool = False

    esp32_enabled: bool = False
    esp32_port: str = ""
    esp32_baud: int = Field(default=ESP32_BAUD, ge=9600, le=921600)

    pet_mode: bool = False
    always_on_top: bool = False
    fullscreen: bool = False
    camera_zoom_enabled: bool = True
    beta_api_url: str = ""

    @model_validator(mode="before")
    @classmethod
    def _reject_forbidden_keys(cls, data: Any) -> Any:
        if isinstance(data, dict):
            _scan_keys_recursive(data)
        return data

    @field_validator("beta_api_url")
    @classmethod
    def _validate_beta_api_url(cls, value: str) -> str:
        raw = str(value or "").strip()
        if not raw:
            return ""
        parsed = urlparse(raw)
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https") or not parsed.netloc or not parsed.hostname:
            raise ValueError("beta_api_url must be a valid http:// or https:// URL when set.")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("beta_api_url must not contain embedded user:pass credentials.")
        return raw.rstrip("/")

    @field_validator("backend_url")
    @classmethod
    def _validate_backend_url(cls, value: str) -> str:
        raw = value.strip()
        parsed = urlparse(raw)
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https") or not parsed.netloc or not parsed.hostname:
            raise ValueError("backend_url must be a valid http:// or https:// URL with a hostname.")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("backend_url must not contain embedded user:pass credentials.")
        try:
            port = parsed.port
        except ValueError as exc:
            raise ValueError("backend_url contains an invalid port.") from exc
        if port is not None and not (1 <= port <= 65535):
            raise ValueError("backend_url port must be between 1 and 65535.")
        cleaned = raw.rstrip("/")
        if cleaned.lower().startswith(f"{scheme}://"):
            return f"{scheme}{cleaned[len(scheme):]}"
        return parsed._replace(scheme=scheme).geturl().rstrip("/")

    @model_validator(mode="after")
    def _validate_client_invariants(self) -> ClientConfig:
        if self.ws_reconnect_max_s < self.ws_reconnect_min_s:
            raise ValueError("ws_reconnect_max_s must be >= ws_reconnect_min_s.")
        _scan_values_recursive(self)
        return self


_SERVER_SECRET_FIELDS: tuple[str, ...] = (
    "openai_api_key",
    "openrouter_api_key",
    "gemini_api_key",
    "groq_api_key",
    "elevenlabs_api_key",
    "fish_api_key",
    "anthropic_api_key",
    "cloudflare_api_key",
    "kitty_ai_token",
)


def _mask_secret(secret: SecretStr | None) -> str | None:
    if secret is None:
        return None
    raw = secret.get_secret_value().strip()
    if not raw:
        return None
    if len(raw) >= 8:
        return f"••••{raw[-4:]}"
    return "••••"


class ServerConfig(BaseModel):
    """Server-side configuration holding provider settings and SecretStr API keys."""

    model_config = ConfigDict(extra="ignore")

    mode: Literal["local", "remote"] = "local"
    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1024, le=65535)
    data_dir: str = ""
    token_ttl_s: int = Field(default=86400, ge=300)

    llm_provider: str = "offline"
    llm_model: str = ""
    llm_base_url: str = ""
    kitty_ai_url: str = "https://kitty-ai-v2.kitty-ai.workers.dev"
    ollama_base_url: str = "http://127.0.0.1:11434"
    cloudflare_account_id: str = ""
    stt_provider: str = "offline"
    tts_provider: str = "offline"
    tts_model: str = ""
    tts_voice: str = "nova"
    tts_base_url: str = ""
    vision_enabled: bool = False
    vlm_url: str = ""

    quiet_hours: QuietHoursConfig = Field(default_factory=QuietHoursConfig)
    proactive_frequency: Literal["off", "rare", "normal"] = "normal"

    openai_api_key: SecretStr | None = None
    openrouter_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None
    elevenlabs_api_key: SecretStr | None = None
    fish_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    cloudflare_api_key: SecretStr | None = None
    kitty_ai_token: SecretStr | None = None

    def to_masked_settings(self) -> dict[str, Any]:
        """Return a safe, owner-viewable projection with all provider keys masked."""
        configured_keys: dict[str, bool] = {}
        masked_keys: dict[str, str | None] = {}
        for field_name in _SERVER_SECRET_FIELDS:
            secret_val: SecretStr | None = getattr(self, field_name)
            raw = secret_val.get_secret_value().strip() if secret_val is not None else ""
            is_set = bool(raw)
            configured_keys[field_name] = is_set
            masked_keys[field_name] = _mask_secret(secret_val) if is_set else None

        return {
            "llm_provider": self.llm_provider,
            "llm_model": self.llm_model,
            "llm_base_url": self.llm_base_url,
            "kitty_ai_url": self.kitty_ai_url,
            "cloudflare_account_id": self.cloudflare_account_id,
            "stt_provider": self.stt_provider,
            "tts_provider": self.tts_provider,
            "tts_model": self.tts_model,
            "tts_voice": self.tts_voice,
            "tts_base_url": self.tts_base_url,
            "vision_enabled": self.vision_enabled,
            "configured_keys": configured_keys,
            "masked_keys": masked_keys,
        }
