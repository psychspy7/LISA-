"""Unit tests for shared lisa_protocol (emotions, messages, config, ESP32 bounds)."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from lisa_protocol import (
    AUDIO_FRAME_MS,
    AUDIO_FRAME_SAMPLES,
    AUDIO_SAMPLE_RATE,
    CLIENT_WS_ADAPTER,
    CONTRACT_VERSION,
    DEFAULT_EMOTION,
    DIST_MAX_CM,
    DIST_MIN_CM,
    EMOTION_SETS,
    ESP32_BAUD,
    ESP32_BUZZER_PIN,
    ESP32_ECHO_PIN,
    ESP32_HW_COMMAND_RE,
    ESP32_SERIAL_COMMAND_RE,
    ESP32_SERVO_PIN,
    ESP32_TRIG_PIN,
    IDLE_MAX_UNANSWERED_OPENS,
    IDLE_TRIGGER_SECONDS,
    INTERRUPT_GATE_LOCK_MS,
    INTERRUPT_GATE_UNLOCK_END_MS,
    LISA_CORE_PRESETS,
    LISA_GESTURES,
    PRESET_TO_EXPRESSION_TILE,
    REGISTER_FALLBACK,
    REGISTERS,
    SERVER_WS_ADAPTER,
    SERVO_HOME_ANGLE,
    SERVO_MAX_ANGLE,
    SERVO_MIN_ANGLE,
    SFX_NAMES,
    SILENCE_REMARK_FACTORS,
    VALID_EMOTIONS,
    VLM_WS_ADAPTER,
    AuthMeResponse,
    AuthSetupRequest,
    ChatTurnRequest,
    ChatTurnResponse,
    ClientCapabilities,
    ClientConfig,
    HealthResponse,
    LoginRequest,
    LoginResponse,
    MaskedProviderSettings,
    MemoryCreateRequest,
    MemoryItem,
    MemoryListResponse,
    ProviderSummary,
    QuietHoursConfig,
    ServerConfig,
    ServerSettingsResponse,
    ServerSettingsUpdate,
    WsAiBegin,
    WsAiChunk,
    WsAiEnd,
    WsAudioChunk,
    WsAudioCommit,
    WsError,
    WsEsp32Telemetry,
    WsFiller,
    WsHardwareCommand,
    WsHello,
    WsInterrupt,
    WsInterrupted,
    WsProactiveSuppressed,
    WsReady,
    WsSpeechDone,
    WsTtsAudio,
    WsTtsFinished,
    WsTtsPlaying,
    WsUserText,
    WsVlmDescription,
    WsVlmPromptUpdate,
    canonical_sfx,
    clamp_servo_angle,
    contains_secret_value,
    emotion_to_lisa_preset,
    in_quiet_hours,
    normalize_tag,
    preset_to_expression_tile,
    resolve_emotion,
    resolve_gesture,
    validate_esp32_command,
)


# ---------------------------------------------------------------------------
# Emotion, Preset, SFX & Gesture Tests
# ---------------------------------------------------------------------------
def test_emotion_vocabulary_has_exact_69_keys() -> None:
    assert CONTRACT_VERSION == "lisa-po-3"
    assert len(REGISTERS) == 5
    assert len(VALID_EMOTIONS) == 69
    assert DEFAULT_EMOTION in VALID_EMOTIONS
    for reg, emos in EMOTION_SETS.items():
        for emo in emos:
            assert f"{reg}_{emo}" in VALID_EMOTIONS


def test_register_fallback_targets_are_all_valid() -> None:
    for reg, mapping in REGISTER_FALLBACK.items():
        allowed = EMOTION_SETS[reg]
        for src, dst in mapping.items():
            assert dst in allowed, f"{reg}: fallback {src}->{dst} not in {allowed}"


def test_resolve_emotion_handles_canonical_aliases_registers_and_garbage() -> None:
    # Exact canonical keys round-trip unchanged
    for key in VALID_EMOTIONS:
        assert resolve_emotion(key) == key

    # Brackets, uppercase, spaces, hyphens, intensity numbers
    assert resolve_emotion("[CASUAL-HAPPY_2]") == "casual_happy"
    assert resolve_emotion("  (Whisper_Shy1) ") == "whisper_shy"

    # Bare registers & register aliases
    assert resolve_emotion("whisper") == "whisper_neutral"
    assert resolve_emotion("whispering") == "whisper_neutral"
    assert resolve_emotion("stern") == "serious_neutral"
    assert resolve_emotion("close") == "intimate_neutral"

    # Emotion aliases & LISA core presets
    assert resolve_emotion("curious") == "casual_smile"
    assert resolve_emotion("teasing") == "casual_playful"
    assert resolve_emotion("flustered") == "casual_embarrassed"
    assert resolve_emotion("surprised") == "casual_surprise"
    assert resolve_emotion("scared") == "casual_fear"
    assert resolve_emotion("heartbroken") == "casual_sad"
    assert resolve_emotion("intimate_heartbroken") == "intimate_tearful"
    assert resolve_emotion("tsundere") == "casual_mumbling"
    assert resolve_emotion("very_flustered") == "casual_embarrassed"

    # Register fallback when emotion absent in target register
    assert resolve_emotion("serious_happy") == "serious_neutral"
    assert resolve_emotion("whisper_angry") == "whisper_worried"
    assert resolve_emotion("polite_very_happy") == "polite_happy"

    # Unknown emotion with explicit valid register vs completely malformed/None
    assert resolve_emotion("serious_nonexistent") == "serious_neutral"
    assert resolve_emotion(None) == DEFAULT_EMOTION
    assert resolve_emotion("") == DEFAULT_EMOTION
    assert resolve_emotion("???###") == DEFAULT_EMOTION
    assert resolve_emotion("not_a_real_emotion") == DEFAULT_EMOTION


def test_lisa_presets_and_expression_tiles() -> None:
    assert len(LISA_CORE_PRESETS) == 10
    for preset in LISA_CORE_PRESETS:
        assert emotion_to_lisa_preset(preset) == preset
        tile_meta = preset_to_expression_tile(preset)
        assert "tile" in tile_meta
        assert 0 <= tile_meta["tile_col"] <= 3
        assert 0 <= tile_meta["tile_row"] <= 1

    # Every one of the 69 canonical emotions maps to a valid LISA preset & tile
    for key in VALID_EMOTIONS:
        preset = emotion_to_lisa_preset(key)
        assert preset in LISA_CORE_PRESETS
        tile_meta = preset_to_expression_tile(preset, key)
        assert tile_meta["tile"] in {
            "neutral",
            "warm_smile",
            "laugh",
            "serious",
            "angry",
            "sad_worried",
            "surprised",
            "playful_wink",
        }
    # Check tsundere playful vs cold tile nuance
    assert preset_to_expression_tile("tsundere", "casual_playful")["tile"] == "playful_wink"
    assert preset_to_expression_tile("tsundere", "serious_cold")["tile"] == "serious"
    assert set(PRESET_TO_EXPRESSION_TILE.keys()) == set(LISA_CORE_PRESETS)


def test_gestures_and_sfx_resolution() -> None:
    assert len(LISA_GESTURES) == 8
    for g in LISA_GESTURES:
        assert resolve_gesture(g) == g
    assert resolve_gesture("relaxed") == "none"
    assert resolve_gesture("open_explain") == "explain"
    assert resolve_gesture("two_hand_explain") == "open_hands"
    assert resolve_gesture("near_face") == "shy"
    assert resolve_gesture("thoughtful") == "think"
    assert resolve_gesture(None) == "none"
    assert resolve_gesture("unknown_gesture") == "none"

    assert len(SFX_NAMES) == 9
    assert canonical_sfx("sigh") == "Sigh"
    assert canonical_sfx("hmph") == "Soft_hmph"
    assert canonical_sfx("cant_help_laughing") == "Can_t_help_laughing"
    assert canonical_sfx("unknown_sfx") is None
    assert normalize_tag(None) == ""


# ---------------------------------------------------------------------------
# REST & WebSocket DTO Tests
# ---------------------------------------------------------------------------
def test_rest_dtos_validation_and_secret_rejection() -> None:
    health = HealthResponse(
        mode="local",
        version="0.1.0",
        providers=ProviderSummary(llm="offline", stt="offline", tts="offline", vision="disabled"),
    )
    assert health.status == "ok"

    login = LoginRequest(role="owner", secret="my-secret-passcode")
    assert login.role == "owner"
    with pytest.raises(ValidationError):
        LoginRequest(role="admin", secret="x")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        LoginRequest(role="visitor", extra_field="bad")  # type: ignore[call-arg]

    with pytest.raises(ValidationError):
        AuthSetupRequest(owner_passcode="123")  # min_length=6

    login_resp = LoginResponse(token="tok-123", role="visitor", expires_at="2026-11-29T00:00:00Z")
    me = AuthMeResponse(role=login_resp.role, authenticated=True)
    assert me.authenticated is True

    settings_resp = ServerSettingsResponse(
        persona={"name": "LISA"},
        quiet_hours=QuietHoursConfig(),
        proactive_frequency="normal",
        providers=MaskedProviderSettings(
            llm_provider="openrouter",
            llm_model="openai/gpt-4o-mini",
            stt_provider="offline",
            tts_provider="offline",
            vision_enabled=False,
            configured_keys={"openrouter_api_key": True},
            masked_keys={"openrouter_api_key": "••••1234"},
        ),
        voice={"volume": 0.8},
        hardware={"esp32_enabled": False},
    )
    assert settings_resp.providers.configured_keys["openrouter_api_key"] is True

    update = ServerSettingsUpdate(proactive_frequency="rare", provider_secrets={"openrouter_api_key": "sk-test-1234567890"})
    assert update.proactive_frequency == "rare"

    # Memory secret guard
    mem = MemoryCreateRequest(fact="Owner prefers dark roast coffee", category="preference", quote="I love dark roast")
    assert mem.category == "preference"
    with pytest.raises(ValidationError):
        MemoryCreateRequest(fact="My key is sk-live-abcdef1234567890", category="secret")
    with pytest.raises(ValidationError):
        MemoryCreateRequest(fact="Normal fact", quote="Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload")

    mem_list = MemoryListResponse(
        items=[MemoryItem(id="m1", fact="Likes coffee", category="preference", created_at="2026-11-28T00:00:00Z")],
        total=1,
    )
    assert mem_list.total == 1

    turn_req = ChatTurnRequest(text="Hey LISA!")
    turn_resp = ChatTurnResponse(
        turn_id="t1",
        filler="Hm...",
        reply="Hey! What are we working on?",
        emotion="casual_playful",
        gesture="wave",
    )
    assert turn_req.session_id == "default"
    assert turn_resp.memory_refs == []


def test_client_ws_messages_round_trip() -> None:
    frames = [
        WsHello(client_version="0.1.0", capabilities=ClientCapabilities(audio=True, camera_consent=False, esp32=True)),
        WsUserText(text="Hello LISA", session_id="s1"),
        WsAudioChunk(pcm16_b64="AAAA", sample_rate=16000, mode="ptt"),
        WsAudioCommit(),
        WsInterrupt(),
        WsTtsPlaying(turn_id="t1", sentence_id=0, duration_ms=1200),
        WsTtsFinished(turn_id="t1", sentence_id=0),
        WsSpeechDone(turn_id="t1"),
        WsEsp32Telemetry(distance_cm=42.5),
    ]
    assert len(frames) == 9
    for frame in frames:
        raw = frame.model_dump_json()
        parsed = CLIENT_WS_ADAPTER.validate_json(raw)
        assert parsed == frame

    with pytest.raises(ValidationError):
        CLIENT_WS_ADAPTER.validate_python({"type": "esp32_telemetry", "distance_cm": 500.0})
    with pytest.raises(ValidationError):
        CLIENT_WS_ADAPTER.validate_python({"type": "audio_chunk", "pcm16_b64": "AA", "sample_rate": 44100})
    with pytest.raises(ValidationError):
        CLIENT_WS_ADAPTER.validate_python({"type": "unknown_frame"})


def test_server_ws_and_vlm_messages_round_trip() -> None:
    frames = [
        WsReady(role="owner", server_mode="local"),
        WsFiller(turn_id="t1", text="Let's see...", emotion="casual_smile"),
        WsAiBegin(turn_id="t1", proactive=False),
        WsAiChunk(turn_id="t1", text="Hi there!", emotion="casual_playful", gesture="wave"),
        WsAiEnd(turn_id="t1", full_text="Hi there!", emotion="casual_playful", gesture="wave", interrupted=False),
        WsTtsAudio(turn_id="t1", sentence_id=0, audio_b64="UklGRg==", emotion="casual_playful", pause_after_ms=200),
        WsInterrupted(turn_id="t1", my_partial="Hi there"),
        WsProactiveSuppressed(reason="quiet_hours"),
        WsHardwareCommand(command="SERVO,90"),
        WsError(code="AUTH_REQUIRED", message="Owner token required"),
    ]
    assert len(frames) == 10
    for frame in frames:
        raw = frame.model_dump_json()
        parsed = SERVER_WS_ADAPTER.validate_json(raw)
        assert parsed == frame

    vlm_frames = [
        WsVlmPromptUpdate(prompt="User is holding a coffee mug.", language="en"),
        WsVlmDescription(description="Desk with laptop and mug.", ok=True),
    ]
    for vf in vlm_frames:
        assert VLM_WS_ADAPTER.validate_json(vf.model_dump_json()) == vf


def test_ws_hardware_command_strict_validation() -> None:
    assert WsHardwareCommand(command="SERVO,15").command == "SERVO,15"
    assert WsHardwareCommand(command="SERVO,90").command == "SERVO,90"
    assert WsHardwareCommand(command="SERVO,165").command == "SERVO,165"
    assert WsHardwareCommand(command="BUZZ,0").command == "BUZZ,0"
    assert WsHardwareCommand(command="BUZZ,1").command == "BUZZ,1"

    for bad in ("SERVO,14", "SERVO,166", "SERVO,-1", "BUZZ,2", "PING", "DROP TABLE", "SERVO,90;BUZZ,1"):
        with pytest.raises(ValidationError):
            WsHardwareCommand(command=bad)


# ---------------------------------------------------------------------------
# Config, Secret Isolation, Quiet Hours & ESP32 Tests
# ---------------------------------------------------------------------------
def test_client_config_secret_isolation_and_url_checks() -> None:
    cfg = ClientConfig(backend_url="https://lisa.example.com:8443/")
    assert cfg.backend_url == "https://lisa.example.com:8443"
    assert cfg.camera_consent is False

    # Reject unknown / secret keys
    for bad_key in ("openrouter_api_key", "cloudflare_api_key", "kitty_ai_token", "api_key", "secret", "password", "private_key", "unknown_field"):
        with pytest.raises(ValidationError):
            ClientConfig(**{bad_key: "value"})  # type: ignore[arg-type]

    # Reject secret-shaped values in legitimate string fields
    for bad_val in (
        "sk-1234567890abcdef",
        "gsk_1234567890abcdef",
        "AIzaSyD123456789012345678901",
        "Bearer eyJhbGciOiJIUzI1NiJ9",
        "api_key=something",
    ):
        assert contains_secret_value(bad_val) is True
        with pytest.raises(ValidationError):
            ClientConfig(audio_input_device=bad_val)

    # Reject embedded URL credentials or non-http(s) schemes
    with pytest.raises(ValidationError):
        ClientConfig(backend_url="https://user:pass@lisa.example.com")
    with pytest.raises(ValidationError):
        ClientConfig(backend_url="ftp://lisa.example.com")
    with pytest.raises(ValidationError):
        ClientConfig(ws_reconnect_min_s=10.0, ws_reconnect_max_s=5.0)


def test_server_config_secret_isolation_and_masking() -> None:
    srv = ServerConfig(
        mode="remote",
        openrouter_api_key="sk-or-v1-1234567890abcd",
        gemini_api_key="short",
        cloudflare_account_id="cf-acct-123",
        cloudflare_api_key="cf-token-xyz-9876",
        kitty_ai_token="fb-id-token-4321",
    )
    projected = srv.to_masked_settings()
    assert projected["configured_keys"]["openrouter_api_key"] is True
    assert projected["masked_keys"]["openrouter_api_key"] == "••••abcd"
    assert projected["configured_keys"]["gemini_api_key"] is True
    assert projected["masked_keys"]["gemini_api_key"] == "••••"
    assert projected["configured_keys"]["cloudflare_api_key"] is True
    assert projected["masked_keys"]["cloudflare_api_key"] == "••••9876"
    assert projected["configured_keys"]["kitty_ai_token"] is True
    assert projected["masked_keys"]["kitty_ai_token"] == "••••4321"
    assert projected["cloudflare_account_id"] == "cf-acct-123"
    assert projected["configured_keys"]["openai_api_key"] is False
    assert projected["masked_keys"]["openai_api_key"] is None
    assert "sk-or-v1-1234567890abcd" not in str(projected)
    assert "cf-token-xyz-9876" not in str(projected)
    assert "fb-id-token-4321" not in str(projected)


def test_kitty_ai_sse_stream_parser() -> None:
    from lisa_server.brain.kitty_ai import _parse_sse_stream_text

    sse = (
        "event: ping\ndata: {}\n\n"
        "event: delta\ndata: {\"text\": \"[playful]Hey \"}\n\n"
        "event: delta\ndata: {\"text\": \"Sir~[gesture:wave]\"}\n\n"
        "event: done\ndata: {\"requestId\": \"req-1\"}\n\n"
    )
    assert _parse_sse_stream_text(sse) == "[playful]Hey Sir~[gesture:wave]"


def test_amika_gpt_sovits_emotion_remap() -> None:
    from lisa_server.voice.amika_voice import format_amika_tts_text, map_emotion_to_v1

    assert map_emotion_to_v1("tsundere") == "tsun2"
    assert map_emotion_to_v1("casual_happy") == "happy2"
    assert map_emotion_to_v1("intimate_flustered") == "shy3"
    assert format_amika_tts_text("Hey there!", "tsundere") == "【tsun2】.Hey there!"


def test_quiet_hours_wrap_around_and_edge_cases() -> None:
    # Wrap-around window: 23:00 -> 07:00
    assert in_quiet_hours(23, 23, 7) is True
    assert in_quiet_hours(0, 23, 7) is True
    assert in_quiet_hours(6, 23, 7) is True
    assert in_quiet_hours(7, 23, 7) is False
    assert in_quiet_hours(15, 23, 7) is False
    assert in_quiet_hours(22, 23, 7) is False

    # Same-day window: 01:00 -> 05:00
    assert in_quiet_hours(1, 1, 5) is True
    assert in_quiet_hours(4, 1, 5) is True
    assert in_quiet_hours(5, 1, 5) is False
    assert in_quiet_hours(0, 1, 5) is False

    # Equal start & end disables window
    assert in_quiet_hours(3, 8, 8) is False

    with pytest.raises(ValueError):
        in_quiet_hours(True, 23, 7)  # type: ignore[arg-type]


def test_esp32_constants_clamping_and_command_validation() -> None:
    assert (ESP32_TRIG_PIN, ESP32_ECHO_PIN, ESP32_SERVO_PIN, ESP32_BUZZER_PIN) == (25, 26, 18, 23)
    assert ESP32_BAUD == 115200
    assert (SERVO_MIN_ANGLE, SERVO_MAX_ANGLE, SERVO_HOME_ANGLE) == (15, 165, 90)
    assert (DIST_MIN_CM, DIST_MAX_CM) == (2.0, 400.0)
    assert (AUDIO_SAMPLE_RATE, AUDIO_FRAME_SAMPLES, AUDIO_FRAME_MS) == (16000, 512, 32)
    assert (INTERRUPT_GATE_LOCK_MS, INTERRUPT_GATE_UNLOCK_END_MS) == (400, 600)
    assert IDLE_TRIGGER_SECONDS == 30
    assert IDLE_MAX_UNANSWERED_OPENS == 2
    assert SILENCE_REMARK_FACTORS == {"off": None, "rare": 3, "normal": 1}

    assert clamp_servo_angle(0) == 15
    assert clamp_servo_angle(180) == 165
    assert clamp_servo_angle(89.6) == 90
    for bad_angle in (True, False, float("nan"), float("inf"), "90"):
        with pytest.raises(ValueError):
            clamp_servo_angle(bad_angle)  # type: ignore[arg-type]

    assert validate_esp32_command(" SERVO,90 ") == "SERVO,90"
    assert validate_esp32_command("BUZZ,1") == "BUZZ,1"
    assert validate_esp32_command("PING", allow_ping=True) == "PING"
    with pytest.raises(ValueError):
        validate_esp32_command("PING", allow_ping=False)
    with pytest.raises(ValueError):
        validate_esp32_command("SERVO,10")


# ---------------------------------------------------------------------------
# Regression Tests (M1 Reconciliation Gate Iteration 2)
# ---------------------------------------------------------------------------
def test_github_tokens_rejected_across_secret_guards() -> None:
    github_tokens = (
        "ghp_1234567890abcdefghijklmnopqrstuvwxyz",
        "gho_1234567890abcdef",
        "ghu_1234567890abcdef",
        "ghs_1234567890abcdef",
        "ghr_1234567890abcdef",
        "github_pat_11ABCDEF0123456789_abcdef1234567890",
    )
    for token in github_tokens:
        assert contains_secret_value(token) is True
        with pytest.raises(ValidationError):
            ClientConfig(audio_input_device=token)
        with pytest.raises(ValidationError):
            MemoryCreateRequest(fact=f"Token is {token}")
        with pytest.raises(ValidationError):
            MemoryCreateRequest(fact="Valid fact", quote=token)


def test_esp32_commands_reject_non_ascii_unicode_digits() -> None:
    for unicode_cmd in ("SERVO,2\u0665", "SERVO,10\u0660", "BUZZ,\u0661"):
        with pytest.raises(ValidationError):
            WsHardwareCommand(command=unicode_cmd)
        with pytest.raises(ValueError):
            validate_esp32_command(unicode_cmd, allow_ping=True)
        with pytest.raises(ValueError):
            validate_esp32_command(unicode_cmd, allow_ping=False)


def test_whitespace_only_memory_fact_and_server_secret_handling() -> None:
    for blank in (" ", "   ", "\t\n"):
        with pytest.raises(ValidationError):
            MemoryCreateRequest(fact=blank)

    trimmed = MemoryCreateRequest(fact="  Owner prefers green tea  ")
    assert trimmed.fact == "Owner prefers green tea"

    srv = ServerConfig(
        elevenlabs_api_key="   ",
        groq_api_key="\t\n",
        openrouter_api_key="  sk-or-v1-1234567890abcd  ",
    )
    projected = srv.to_masked_settings()
    assert projected["configured_keys"]["elevenlabs_api_key"] is False
    assert projected["masked_keys"]["elevenlabs_api_key"] is None
    assert projected["configured_keys"]["groq_api_key"] is False
    assert projected["masked_keys"]["groq_api_key"] is None
    assert projected["configured_keys"]["openrouter_api_key"] is True
    assert projected["masked_keys"]["openrouter_api_key"] == "••••abcd"


# ---------------------------------------------------------------------------
# Regression Tests (M1 Verification Iteration 2)
# ---------------------------------------------------------------------------
def test_secret_regex_avoids_benign_hyphenated_and_prose_false_positives() -> None:
    benign_audio_devices = (
        "Realtek-High-Definition-Audio-Desk-Microphone-Array",
        "USB-Desk-Microphone-1",
    )
    for device in benign_audio_devices:
        assert contains_secret_value(device) is False
        cfg = ClientConfig(audio_input_device=device, audio_output_device=device)
        assert cfg.audio_input_device == device

    benign_memories = (
        "Owner is the bearer of good news",
        "Owner likes flask-sqlalchemy-tutorial",
        "Owner edited desk-configuration-notes.md",
        "Owner finished risk-assessment-matrix",
        r"C:\Users\HP\Desktop\task-scheduler-logs\run.txt",
        "https://docs.example.com/task-management-guide",
        "Owner likes dusk-to-dawn-lighting",
        "kiosk-configuration-kit",
        "mask-generation-pipeline",
    )
    for text in benign_memories:
        assert contains_secret_value(text) is False
        mem = MemoryCreateRequest(fact=text)
        assert mem.fact == text

    # Real secret prefixes & assignments must still be rejected
    for secret in (
        "Bearer abcdefghijklmnop",
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload",
        "OPENAI_API_KEY=something",
        "https://example.com/?token=sk-1234567890abcdef",
    ):
        assert contains_secret_value(secret) is True
        with pytest.raises(ValidationError):
            ClientConfig(audio_input_device=secret)
        with pytest.raises(ValidationError):
            MemoryCreateRequest(fact=secret)


def test_aws_and_slack_tokens_rejected_across_secret_guards() -> None:
    cloud_tokens = (
        "AKIA" + "IOSFODNN7EXAMPLE",
        "xoxb-" + "123456789012-" + "1234567890123-" + "abcdefghijklmnopqrstuvwx",
        "xoxp-" + "1234567890-" + "1234567890-" + "abcdef123456",
        "xoxa-" + "2-1234567890-" + "abcdef123456",
        "xoxr-" + "1234567890-" + "abcdef123456",
        "xoxs-" + "1234567890-" + "abcdef123456",
    )
    for token in cloud_tokens:
        assert contains_secret_value(token) is True
        with pytest.raises(ValidationError):
            ClientConfig(audio_input_device=token)
        with pytest.raises(ValidationError):
            MemoryCreateRequest(fact=f"Note: {token}")
        with pytest.raises(ValidationError):
            MemoryCreateRequest(fact="Valid fact", quote=token)


def test_amika_relived_emotion_alias_resolution() -> None:
    assert resolve_emotion("relived") == "casual_relieved"
    assert resolve_emotion("whisper_relived") == "whisper_relieved"
    assert resolve_emotion("intimate_relived") == "intimate_relieved"
    assert emotion_to_lisa_preset("relived") == "happy"
    # Register-alias precedence for bare "relaxed"/"affectionate"/"stern" vs prefixed forms
    assert resolve_emotion("stern") == "serious_neutral"
    assert resolve_emotion("relaxed") == "casual_neutral"
    assert resolve_emotion("whisper_relaxed") == "whisper_relieved"
    assert resolve_emotion("affectionate") == "intimate_neutral"
    assert resolve_emotion("intimate_affectionate") == "intimate_very_caring"


def test_backend_url_port_host_scheme_and_boundary_hardening() -> None:
    # Scheme normalization & IPv6 support
    assert ClientConfig(backend_url="HTTP://127.0.0.1:8765/").backend_url == "http://127.0.0.1:8765"
    assert ClientConfig(backend_url="HTTPS://lisa.example.com:8443/").backend_url == "https://lisa.example.com:8443"
    assert ClientConfig(backend_url="http://[::1]:8765/").backend_url == "http://[::1]:8765"

    # Missing hostname & invalid/out-of-range ports rejected
    for bad_url in (
        "http://:8765",
        "http://127.0.0.1:99999",
        "http://127.0.0.1:0",
        "http://127.0.0.1:abc",
    ):
        with pytest.raises(ValidationError):
            ClientConfig(backend_url=bad_url)

    # Raw ESP32 regexes must reject trailing newlines (\Z vs $)
    assert ESP32_HW_COMMAND_RE.match("SERVO,90\n") is None
    assert ESP32_HW_COMMAND_RE.match("BUZZ,1\n") is None
    assert ESP32_SERIAL_COMMAND_RE.match("PING\n") is None
    assert ESP32_HW_COMMAND_RE.match("SERVO,90") is not None
    assert ESP32_SERIAL_COMMAND_RE.match("PING") is not None

    # Whitespace-only DTO fields rejected, surrounding whitespace stripped
    for blank in (" ", "   ", "\t\n"):
        with pytest.raises(ValidationError):
            MemoryCreateRequest(fact="Valid fact", category=blank)
        with pytest.raises(ValidationError):
            ChatTurnRequest(text=blank)
        with pytest.raises(ValidationError):
            WsUserText(text=blank)

    for bad_passcode in ("      ", "  12345  ", "\t\nabc\n"):
        with pytest.raises(ValidationError):
            AuthSetupRequest(owner_passcode=bad_passcode)

    assert MemoryCreateRequest(fact="Valid fact", category="  habits  ").category == "habits"
    assert ChatTurnRequest(text="  Hello LISA  ").text == "Hello LISA"
    assert WsUserText(text="  Hello LISA  ").text == "Hello LISA"
    assert AuthSetupRequest(owner_passcode="  secret123  ").owner_passcode == "secret123"
