"""Pydantic v2 REST & WebSocket DTOs for the LISA client–backend contract."""
from __future__ import annotations

from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator, model_validator

from lisa_protocol.config import (
    DIST_MAX_CM,
    DIST_MIN_CM,
    ESP32_HW_COMMAND_RE,
    QuietHoursConfig,
    contains_secret_value,
)


# ---------------------------------------------------------------------------
# REST API DTOs (/api/v1/*)
# ---------------------------------------------------------------------------
class ProviderSummary(BaseModel):
    model_config = ConfigDict(extra="ignore")

    llm: str
    stt: str
    tts: str
    vision: str


class HealthResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: Literal["ok", "degraded"] = "ok"
    mode: Literal["local", "remote"] = "local"
    version: str
    providers: ProviderSummary


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["owner", "visitor"]
    secret: str | None = None


class LoginResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    token: str
    role: Literal["owner", "visitor"]
    expires_at: str


class AuthSetupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    owner_passcode: str = Field(min_length=6, max_length=256)

    @field_validator("owner_passcode")
    @classmethod
    def _validate_owner_passcode(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 6:
            raise ValueError("owner_passcode must be at least 6 non-whitespace characters.")
        return cleaned


class AuthSetupResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ok: bool = True
    role: Literal["owner"] = "owner"
    configured: bool = True


class AuthMeResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    role: Literal["owner", "visitor"]
    authenticated: bool


class LogoutResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ok: bool = True


class MaskedProviderSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    llm_provider: str
    llm_model: str
    stt_provider: str
    tts_provider: str
    vision_enabled: bool
    configured_keys: dict[str, bool]
    masked_keys: dict[str, str | None] = Field(default_factory=dict)


class ServerSettingsResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    persona: dict[str, Any]
    quiet_hours: QuietHoursConfig
    proactive_frequency: Literal["off", "rare", "normal"]
    providers: MaskedProviderSettings
    voice: dict[str, Any]
    hardware: dict[str, Any]


class ServerSettingsUpdate(BaseModel):
    """Write-only settings update payload; provider_secrets are never echoed on GET."""

    model_config = ConfigDict(extra="forbid")

    persona: dict[str, Any] | None = None
    quiet_hours: QuietHoursConfig | None = None
    proactive_frequency: Literal["off", "rare", "normal"] | None = None
    providers: dict[str, Any] | None = None
    voice: dict[str, Any] | None = None
    hardware: dict[str, Any] | None = None
    provider_secrets: dict[str, str] | None = None


class MemoryItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    fact: str
    category: str
    quote: str | None = None
    created_at: str
    superseded_by: str | None = None


class MemoryCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fact: str = Field(min_length=1, max_length=1000)
    category: str = Field(default="general", min_length=1, max_length=64)
    quote: str | None = Field(default=None, max_length=1000)

    @field_validator("fact")
    @classmethod
    def _validate_non_empty_fact(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Memory fact must not be empty or whitespace-only.")
        return cleaned

    @field_validator("category")
    @classmethod
    def _validate_non_empty_category(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Memory category must not be empty or whitespace-only.")
        return cleaned

    @model_validator(mode="after")
    def _reject_secret_values(self) -> MemoryCreateRequest:
        if contains_secret_value(self.fact) or contains_secret_value(self.quote):
            raise ValueError("Memory entries must not store API keys or secret tokens.")
        return self


class MemoryListResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    items: list[MemoryItem]
    total: int


class MemoryDeleteResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ok: bool = True
    deleted_id: str


class MemoryWipeResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ok: bool = True
    wiped_count: int


class ChatTurnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=12000)
    session_id: str = Field(default="default", min_length=1, max_length=128)

    @field_validator("text")
    @classmethod
    def _validate_non_empty_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("ChatTurnRequest text must not be empty or whitespace-only.")
        return cleaned


class ChatTurnResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    turn_id: str
    filler: str | None = None
    reply: str
    emotion: str
    gesture: str
    memory_refs: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# WebSocket /ws/v1/dialog DTOs (Client -> Server)
# ---------------------------------------------------------------------------
class ClientCapabilities(BaseModel):
    model_config = ConfigDict(extra="forbid")

    audio: bool = True
    camera_consent: bool = False
    esp32: bool = False


class WsHello(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["hello"] = "hello"
    client_version: str = Field(min_length=1, max_length=64)
    capabilities: ClientCapabilities = Field(default_factory=ClientCapabilities)


class WsUserText(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["user_text"] = "user_text"
    text: str = Field(min_length=1, max_length=12000)
    session_id: str = Field(default="default", min_length=1, max_length=128)

    @field_validator("text")
    @classmethod
    def _validate_non_empty_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("WsUserText text must not be empty or whitespace-only.")
        return cleaned


class WsAudioChunk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["audio_chunk"] = "audio_chunk"
    pcm16_b64: str = Field(min_length=1)
    sample_rate: Literal[16000] = 16000
    mode: Literal["ptt", "handsfree"] = "handsfree"


class WsAudioCommit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["audio_commit"] = "audio_commit"


class WsInterrupt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["interrupt"] = "interrupt"


class WsTtsPlaying(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["tts_playing"] = "tts_playing"
    turn_id: str = Field(min_length=1)
    sentence_id: int = Field(ge=0)
    duration_ms: int = Field(ge=0)


class WsTtsFinished(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["tts_finished"] = "tts_finished"
    turn_id: str = Field(min_length=1)
    sentence_id: int = Field(ge=0)


class WsSpeechDone(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["speech_done"] = "speech_done"
    turn_id: str = Field(min_length=1)


class WsEsp32Telemetry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["esp32_telemetry"] = "esp32_telemetry"
    distance_cm: float = Field(ge=DIST_MIN_CM, le=DIST_MAX_CM)


ClientWsMessage = Annotated[
    Union[
        WsHello,
        WsUserText,
        WsAudioChunk,
        WsAudioCommit,
        WsInterrupt,
        WsTtsPlaying,
        WsTtsFinished,
        WsSpeechDone,
        WsEsp32Telemetry,
    ],
    Field(discriminator="type"),
]
CLIENT_WS_ADAPTER: TypeAdapter[ClientWsMessage] = TypeAdapter(ClientWsMessage)


# ---------------------------------------------------------------------------
# WebSocket /ws/v1/dialog DTOs (Server -> Client)
# ---------------------------------------------------------------------------
class WsReady(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["ready"] = "ready"
    role: Literal["owner", "visitor"]
    server_mode: Literal["local", "remote"]


class WsFiller(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["filler"] = "filler"
    turn_id: str = Field(min_length=1)
    text: str
    emotion: str


class WsAiBegin(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["ai_begin"] = "ai_begin"
    turn_id: str = Field(min_length=1)
    proactive: bool = False


class WsAiChunk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["ai_chunk"] = "ai_chunk"
    turn_id: str = Field(min_length=1)
    text: str
    emotion: str
    gesture: str = "none"


class WsAiEnd(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["ai_end"] = "ai_end"
    turn_id: str = Field(min_length=1)
    full_text: str
    emotion: str
    gesture: str = "none"
    interrupted: bool = False


class WsTtsAudio(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["tts_audio"] = "tts_audio"
    turn_id: str = Field(min_length=1)
    sentence_id: int = Field(ge=0)
    audio_b64: str
    format: Literal["wav", "mp3"] = "wav"
    emotion: str
    pause_after_ms: int = Field(default=200, ge=0, le=5000)
    sfx: str | None = None


class WsInterrupted(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["interrupted"] = "interrupted"
    turn_id: str = Field(min_length=1)
    my_partial: str


class WsProactiveSuppressed(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["proactive_suppressed"] = "proactive_suppressed"
    reason: Literal["quiet_hours", "unanswered_cap", "busy"]


class WsHardwareCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["hardware_command"] = "hardware_command"
    command: str

    @field_validator("command")
    @classmethod
    def _validate_hardware_command(cls, value: str) -> str:
        cleaned = value.strip()
        if not ESP32_HW_COMMAND_RE.match(cleaned):
            raise ValueError(
                "hardware_command must match SERVO,<15..165> or BUZZ,<0|1>."
            )
        return cleaned


class WsError(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["error"] = "error"
    code: str = Field(min_length=1)
    message: str


ServerWsMessage = Annotated[
    Union[
        WsReady,
        WsFiller,
        WsAiBegin,
        WsAiChunk,
        WsAiEnd,
        WsTtsAudio,
        WsInterrupted,
        WsProactiveSuppressed,
        WsHardwareCommand,
        WsError,
    ],
    Field(discriminator="type"),
]
SERVER_WS_ADAPTER: TypeAdapter[ServerWsMessage] = TypeAdapter(ServerWsMessage)


# ---------------------------------------------------------------------------
# WebSocket /ws/v1/vlm_feed DTOs
# ---------------------------------------------------------------------------
class WsVlmPromptUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["prompt_update"] = "prompt_update"
    prompt: str
    language: Literal["zh", "en", "ja"] = "en"


class WsVlmDescription(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["vlm_description"] = "vlm_description"
    description: str
    ok: bool = True


VlmWsMessage = Annotated[
    Union[WsVlmPromptUpdate, WsVlmDescription],
    Field(discriminator="type"),
]
VLM_WS_ADAPTER: TypeAdapter[VlmWsMessage] = TypeAdapter(VlmWsMessage)
