"""Canonical Pydantic v2 schemas for LISA Beta Consent, Conversation Archive & Multi-Provider Routing."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


PlatformType = Literal["android", "windows", "macos", "web"]
ConsentActionType = Literal["agree", "cancel", "withdraw", "delete_request"]


class BetaMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    message_id: str = Field(min_length=1, max_length=128)
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=24000)
    timestamp: str
    feedback: str | None = None


class BetaConversationRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: str = "1.0.1"
    conversation_id: str = Field(min_length=1, max_length=128)
    platform: PlatformType
    app_version: str = "1.0.1"
    model: str = "unknown"
    provider: str = "unknown"
    metadata: dict[str, Any] = Field(default_factory=dict)
    messages: list[BetaMessage] = Field(min_length=1)


class BetaConsentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: ConsentActionType
    platform: PlatformType = "windows"


class BetaSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_ref: str = Field(min_length=1, max_length=128)
    device_fingerprint: str = Field(min_length=1, max_length=128)
    platform: PlatformType
    app_version: str = "1.0.1"
    display_name: str = "Beta Tester"
