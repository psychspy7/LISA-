# LISA Client–Backend API Contract (`v1`)

Canonical Python schemas live in `shared/lisa_protocol/` (imported as `lisa_protocol`).

- **Local Base URL**: `http://127.0.0.1:8765` (`ws://127.0.0.1:8765`)
- **Remote Base URL**: `https://<server-host>` (`wss://<server-host>`)
- **Authentication**: `Authorization: Bearer <token>` header for REST; `?token=<token>` query parameter for WebSocket upgrades.

---

## 1. Owner vs. Visitor RBAC Matrix

| Endpoint / Capability | Unauthenticated | Visitor Token (`role="visitor"`) | Owner Token (`role="owner"`) |
|---|---|---|---|
| `GET /api/v1/health` | `200 OK` | `200 OK` | `200 OK` |
| `POST /api/v1/auth/login` | `200 OK` (or `401` on bad owner secret) | `200 OK` | `200 OK` |
| `POST /api/v1/auth/setup` | `200 OK` (first-boot only if unset; `403` once set) | `403 Forbidden` | `200 OK` |
| `GET /api/v1/auth/me` | `401` or `{authenticated: false}` | `200 OK` | `200 OK` |
| `POST /api/v1/auth/logout` | `401 Unauthorized` | `200 OK` | `200 OK` |
| `GET / PUT /api/v1/settings` | `401 Unauthorized` | `403 Forbidden` | `200 OK` (secrets masked on GET) |
| `GET / POST / DELETE /api/v1/memory*` | `401 Unauthorized` | `403 Forbidden` | `200 OK` |
| `POST /api/v1/chat/turn` | `401 Unauthorized` | `200 OK` (zero owner `memory_refs`) | `200 OK` (owner memory enabled) |
| `WS /ws/v1/dialog` | Rejected (`4401`) | Restricted (`ready.role="visitor"`, no `hardware_command`) | Full (`ready.role="owner"`, `hardware_command` permitted) |
| `WS /ws/v1/vlm_feed` | Rejected (`4401`) | Consent-gated / optional | Consent-gated |

---

## 2. REST API Endpoints (`/api/v1/*`)

### `GET /api/v1/health`
Returns server liveness, mode, version, and active provider names (`HealthResponse`):
```json
{
  "status": "ok",
  "mode": "local",
  "version": "1.0.0",
  "providers": {"llm": "offline", "stt": "offline", "tts": "offline", "vision": "disabled"}
}
```

### `POST /api/v1/auth/setup`
Initializes owner passcode on first boot (`AuthSetupRequest` -> `AuthSetupResponse`):
- Request: `{"owner_passcode": "<min 6 chars>"}`
- Response: `{"ok": true, "role": "owner", "configured": true}`

### `POST /api/v1/auth/login`
Issues a signed session token (`LoginRequest` -> `LoginResponse`):
- Request (Owner): `{"role": "owner", "secret": "<passcode>"}` (`401` on mismatch)
- Request (Visitor): `{"role": "visitor"}`
- Response: `{"token": "<opaque-signed-token>", "role": "owner", "expires_at": "2026-11-29T14:52:00Z"}`

### `GET /api/v1/auth/me` & `POST /api/v1/auth/logout`
- `GET /api/v1/auth/me` -> `{"role": "owner"|"visitor", "authenticated": true|false}`
- `POST /api/v1/auth/logout` -> `{"ok": true}` (revokes current token)

### `GET /api/v1/settings` & `PUT /api/v1/settings` (Owner Only)
- `GET` returns `ServerSettingsResponse` containing `persona`, `quiet_hours` (`enabled`, `start_hour`, `end_hour`), `proactive_frequency` (`"off"|"rare"|"normal"`), `providers` (`MaskedProviderSettings` with `configured_keys` booleans and `masked_keys` `"••••XXXX"`), `voice`, and `hardware`. Raw keys are **never** returned.
- `PUT` accepts `ServerSettingsUpdate` (including write-only `provider_secrets`).

### `GET / POST / DELETE /api/v1/memory` & `POST /api/v1/memory/wipe` (Owner Only)
- `GET /api/v1/memory` -> `MemoryListResponse` (`{"items": [...], "total": N}`)
- `POST /api/v1/memory` -> `MemoryCreateRequest` (`{"fact": "...", "category": "preference", "quote": "..."}`) -> `MemoryItem` (rejects secret-shaped strings)
- `DELETE /api/v1/memory/{id}` -> `{"ok": true, "deleted_id": "..."}`
- `POST /api/v1/memory/wipe` -> `{"ok": true, "wiped_count": N}`

### `POST /api/v1/chat/turn`
Synchronous turn endpoint (`ChatTurnRequest` -> `ChatTurnResponse`):
- Request: `{"text": "Hey Lisa!", "session_id": "default"}`
- Response: `{"turn_id": "...", "filler": "Hm...", "reply": "...", "emotion": "casual_playful", "gesture": "wave", "memory_refs": []}`

---

## 3. WebSocket Dialog Protocol (`/ws/v1/dialog?token=...`)

All JSON frames validate against `CLIENT_WS_ADAPTER` (9 client types) and `SERVER_WS_ADAPTER` (10 server types) discriminated on `"type"`. Binary frames on `/ws/v1/dialog` carry raw 16 kHz mono PCM16 audio (`512` samples = `1024` bytes / `32` ms per frame).

### Client -> Server Frames
1. `hello`: `{"type": "hello", "client_version": "1.0.0", "capabilities": {"audio": true, "camera_consent": false, "esp32": false}}`
2. `user_text`: `{"type": "user_text", "text": "...", "session_id": "default"}`
3. `audio_chunk`: `{"type": "audio_chunk", "pcm16_b64": "...", "sample_rate": 16000, "mode": "ptt"|"handsfree"}`
4. `audio_commit`: `{"type": "audio_commit"}`
5. `interrupt`: `{"type": "interrupt"}`
6. `tts_playing`: `{"type": "tts_playing", "turn_id": "...", "sentence_id": 0, "duration_ms": 1400}`
7. `tts_finished`: `{"type": "tts_finished", "turn_id": "...", "sentence_id": 0}`
8. `speech_done`: `{"type": "speech_done", "turn_id": "..."}` — anchors the proactive silence clock **only** after client audio playback finishes.
9. `esp32_telemetry`: `{"type": "esp32_telemetry", "distance_cm": 45.2}` (`[2.0, 400.0]`)

### Server -> Client Frames
1. `ready`: `{"type": "ready", "role": "owner"|"visitor", "server_mode": "local"|"remote"}`
2. `filler`: `{"type": "filler", "turn_id": "...", "text": "Hm...", "emotion": "casual_smile"}` — fast `~0.4–1.2s` conversational latency bridge before deep LLM stream.
3. `ai_begin`: `{"type": "ai_begin", "turn_id": "...", "proactive": false}`
4. `ai_chunk`: `{"type": "ai_chunk", "turn_id": "...", "text": "...", "emotion": "casual_playful", "gesture": "point_playful"}`
5. `tts_audio`: `{"type": "tts_audio", "turn_id": "...", "sentence_id": 0, "audio_b64": "...", "format": "wav", "emotion": "casual_playful", "pause_after_ms": 200, "sfx": null}`
6. `ai_end`: `{"type": "ai_end", "turn_id": "...", "full_text": "...", "emotion": "casual_playful", "gesture": "wave", "interrupted": false}`
7. `interrupted`: `{"type": "interrupted", "turn_id": "...", "my_partial": "..."}` — emitted when user barges in (`400–600ms` VAD gate) or sends `interrupt`; `my_partial` anchors what LISA had already spoken based on `tts_playing`/`tts_finished`. Client immediately `flush()`es queued audio and suppresses stale `tts_finished` acks.
8. `proactive_suppressed`: `{"type": "proactive_suppressed", "reason": "quiet_hours"|"unanswered_cap"|"busy"}`
9. `hardware_command`: `{"type": "hardware_command", "command": "SERVO,90"|"BUZZ,1"|"BUZZ,0"}` — emitted **only** for `owner` sessions; strictly validated regex (`SERVO,<15..165>` or `BUZZ,<0|1>`).
10. `error`: `{"type": "error", "code": "...", "message": "..."}`

---

## 4. Emotion, Preset & Gesture Contract (`lisa_protocol.emotions`)

- **Contract Version**: `lisa-po-3` (compatible with OpenAmika `po-3`).
- **69 Canonical Wire Keys (`VALID_EMOTIONS`)** across 5 registers:
  - `polite` (11), `casual` (19), `serious` (11), `intimate` (18), `whisper` (10).
- **10 Core Avatar Presets (`LISA_CORE_PRESETS`)**:
  `neutral`, `happy`, `laughing`, `tsundere`, `flustered`, `jealous`, `angry`, `sad`, `surprised`, `whisper`.
- **8 Stage Gestures (`LISA_GESTURES`)**:
  `none`, `explain`, `open_hands`, `wave`, `shy`, `think`, `celebrate`, `point_playful`.
- **9 Closed SFX (`SFX_NAMES`)**:
  `Laugh`, `Can_t_help_laughing`, `Soft_hmph`, `Sigh`, `Deep_breath`, `Yawn`, `Sniff`, `Light_cough`, `Throat_clear`.

---

## 5. Vision Feed WebSocket (`/ws/v1/vlm_feed?token=...`)

- **Client -> Server**: Binary JPEG frames (`<= 1 fps`), permitted only when `camera_consent` is explicitly enabled by the user. Raw frames are processed ephemerally in memory and never saved to disk.
- **Server -> Client**:
  - `WsVlmPromptUpdate`: `{"type": "prompt_update", "prompt": "...", "language": "en"}`
  - `WsVlmDescription`: `{"type": "vlm_description", "description": "...", "ok": true}`
