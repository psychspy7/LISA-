"""LISA AI Backend Server — FastAPI + WebSocket Streaming + Owner/Visitor RBAC."""
from __future__ import annotations

import argparse
import asyncio
import base64
from collections.abc import Sequence
from contextlib import asynccontextmanager
import json
import logging
import os
from pathlib import Path
from typing import Any
import uuid

from fastapi import Depends, FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import ValidationError
import uvicorn

from lisa_protocol.config import contains_secret_value
from lisa_protocol.messages import (
    CLIENT_WS_ADAPTER,
    AuthMeResponse,
    AuthSetupRequest,
    AuthSetupResponse,
    ChatTurnRequest,
    ChatTurnResponse,
    HealthResponse,
    LoginRequest,
    LoginResponse,
    LogoutResponse,
    MemoryCreateRequest,
    MemoryDeleteResponse,
    MemoryItem,
    MemoryListResponse,
    MemoryWipeResponse,
    ProviderSummary,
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
    WsReady,
    WsSpeechDone,
    WsTtsAudio,
    WsTtsFinished,
    WsTtsPlaying,
    WsUserText,
    WsVlmDescription,
)
from lisa_server import __version__
from lisa_server.auth.security import AuthManager
from lisa_server.brain.mind import CompanionMind
from lisa_server.config import ServerStateConfig
from lisa_server.memory.store import MemoryStore
from lisa_server.proactive.scheduler import ProactiveScheduler
from lisa_server.vision.vlm import MAX_VLM_FRAME_BYTES, validate_jpeg_frame
from lisa_server.voice.stt import transcribe_pcm16
from lisa_server.voice.tts import synthesize_wav_b64
from lisa_server.voice.vad import BargeInVadGate

logger = logging.getLogger(__name__)


class AppRuntime:
    def __init__(self, data_dir: Path) -> None:
        self.cfg = ServerStateConfig(data_dir)
        self.auth = AuthManager(Path(data_dir) / "lisa.db", ttl_s=self.cfg.server.token_ttl_s)
        self.memory = MemoryStore(Path(data_dir) / "lisa.db")
        self.mind = CompanionMind(self.cfg, self.memory)
        self.active_sessions: dict[str, dict[str, Any]] = {}

    def close(self) -> None:
        self.auth.close()
        self.memory.close()


_RUNTIME: AppRuntime | None = None


def _get_runtime() -> AppRuntime:
    global _RUNTIME
    if _RUNTIME is None:
        d = Path(os.environ.get("LISA_DATA_DIR") or (Path.home() / ".lisa_server"))
        _RUNTIME = AppRuntime(d)
    return _RUNTIME


def create_app(data_dir: Path | None = None) -> FastAPI:
    """Construct a FastAPI instance scoped to the configured `data_dir`."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        global _RUNTIME
        target_dir = data_dir or Path(os.environ.get("LISA_DATA_DIR") or (Path.home() / ".lisa_server"))
        _RUNTIME = AppRuntime(target_dir)
        yield
        if _RUNTIME is not None:
            _RUNTIME.close()
            _RUNTIME = None

    app = FastAPI(title="LISA Backend", version=__version__, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _bearer_token(authorization: str | None = Header(default=None)) -> str | None:
        if not authorization:
            return None
        parts = authorization.strip().split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return parts[1].strip()
        return None

    def require_auth(authorization: str | None = Header(default=None)) -> tuple[str, str, str]:
        tok = _bearer_token(authorization)
        if not tok:
            raise HTTPException(401, "Authentication required")
        rt = _get_runtime()
        payload = rt.auth.verify_token(tok)
        if not payload:
            raise HTTPException(401, "Invalid, expired, or revoked token")
        return str(payload["role"]), tok, str(payload.get("jti", ""))

    def require_owner(auth_info: tuple[str, str, str] = Depends(require_auth)) -> tuple[str, str, str]:
        role, tok, jti = auth_info
        if role != "owner":
            raise HTTPException(403, "Owner privileges required")
        return role, tok, jti

    # ------------------------------------------------------------------
    # Health & Auth
    # ------------------------------------------------------------------
    @app.get("/api/v1/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        rt = _get_runtime()
        return HealthResponse(
            status="ok",
            mode=rt.cfg.server.mode,
            version=__version__,
            providers=ProviderSummary(
                llm=rt.cfg.server.llm_provider,
                stt=rt.cfg.server.stt_provider,
                tts=rt.cfg.server.tts_provider,
                vision="enabled" if rt.cfg.server.vision_enabled else "disabled",
            ),
        )

    @app.post("/api/v1/auth/setup", response_model=AuthSetupResponse)
    async def auth_setup(
        body: AuthSetupRequest,
        authorization: str | None = Header(default=None),
    ) -> AuthSetupResponse:
        rt = _get_runtime()
        if rt.auth.owner_configured:
            tok = _bearer_token(authorization)
            role = rt.auth.get_role(tok)
            if role != "owner":
                raise HTTPException(403, "Owner already configured.")
        rt.auth.setup_owner(body.owner_passcode)
        return AuthSetupResponse(ok=True, role="owner", configured=True)

    @app.post("/api/v1/auth/login", response_model=LoginResponse)
    async def auth_login(body: LoginRequest) -> LoginResponse:
        rt = _get_runtime()
        if body.role == "owner":
            if not rt.auth.owner_configured:
                raise HTTPException(401, "Owner passcode not configured yet.")
            if not body.secret or not rt.auth.verify_owner_passcode(body.secret):
                raise HTTPException(401, "Invalid owner passcode.")
        tok, exp = rt.auth.issue_token(body.role)
        return LoginResponse(token=tok, role=body.role, expires_at=exp)

    @app.get("/api/v1/auth/me", response_model=AuthMeResponse)
    async def auth_me(auth_info: tuple[str, str, str] = Depends(require_auth)) -> AuthMeResponse:
        return AuthMeResponse(role=auth_info[0], authenticated=True)  # type: ignore[arg-type]

    @app.post("/api/v1/auth/logout", response_model=LogoutResponse)
    async def auth_logout(auth_info: tuple[str, str, str] = Depends(require_auth)) -> LogoutResponse:
        rt = _get_runtime()
        _role, tok, jti = auth_info
        rt.auth.revoke_token(tok)
        # Immediately strip owner privileges from any active WS connection holding this token
        sess = rt.active_sessions.get(jti)
        if sess is not None:
            sess["revoked"] = True
            sess["role"] = "visitor"
        return LogoutResponse(ok=True)

    # ------------------------------------------------------------------
    # Settings (Owner Only, Secret-Masked)
    # ------------------------------------------------------------------
    @app.get("/api/v1/settings")
    async def get_settings(_: tuple[str, str, str] = Depends(require_owner)) -> dict[str, Any]:
        return _get_runtime().cfg.to_settings_dict()

    @app.put("/api/v1/settings")
    @app.patch("/api/v1/settings")
    async def update_settings(
        request: Request,
        _: tuple[str, str, str] = Depends(require_owner),
    ) -> dict[str, Any]:
        rt = _get_runtime()
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(422, "Invalid JSON payload") from None
        if not isinstance(body, dict):
            raise HTTPException(422, "Settings payload must be an object")
        try:
            rt.cfg.apply_update(body)
        except Exception as exc:
            raise HTTPException(422, str(exc)) from None
        return rt.cfg.to_settings_dict()

    # ------------------------------------------------------------------
    # Memory CRUD (Owner Only, Secret-Guarded)
    # ------------------------------------------------------------------
    @app.get("/api/v1/memory", response_model=MemoryListResponse)
    async def list_memory(_: tuple[str, str, str] = Depends(require_owner)) -> MemoryListResponse:
        items = _get_runtime().memory.get_all()
        return MemoryListResponse(items=[MemoryItem(**m) for m in items], total=len(items))

    @app.post("/api/v1/memory", response_model=MemoryItem)
    async def add_memory(
        body: MemoryCreateRequest,
        _: tuple[str, str, str] = Depends(require_owner),
    ) -> MemoryItem:
        if not body.fact.strip():
            raise HTTPException(422, "Memory fact cannot be whitespace-only.")
        if contains_secret_value(body.fact) or contains_secret_value(body.quote):
            raise HTTPException(422, "Memory entries must not contain API keys or tokens.")
        try:
            item = _get_runtime().memory.add(body.fact, body.category, body.quote)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        return MemoryItem(**item)

    @app.delete("/api/v1/memory/{item_id}", response_model=MemoryDeleteResponse)
    async def delete_memory(
        item_id: str,
        _: tuple[str, str, str] = Depends(require_owner),
    ) -> MemoryDeleteResponse:
        if not _get_runtime().memory.delete(item_id):
            raise HTTPException(404, f"Memory {item_id!r} not found")
        return MemoryDeleteResponse(ok=True, deleted_id=item_id)

    @app.post("/api/v1/memory/wipe", response_model=MemoryWipeResponse)
    @app.delete("/api/v1/memory", response_model=MemoryWipeResponse)
    async def wipe_memory(_: tuple[str, str, str] = Depends(require_owner)) -> MemoryWipeResponse:
        count = _get_runtime().memory.wipe()
        return MemoryWipeResponse(ok=True, wiped_count=count)

    # ------------------------------------------------------------------
    # Synchronous Chat Turn Fallback (Owner or Visitor)
    # ------------------------------------------------------------------
    @app.post("/api/v1/chat/turn", response_model=ChatTurnResponse)
    async def chat_turn(
        body: ChatTurnRequest,
        auth_info: tuple[str, str, str] = Depends(require_auth),
    ) -> ChatTurnResponse:
        if not body.text.strip():
            raise HTTPException(422, "Prompt text cannot be empty.")
        rt = _get_runtime()
        role = auth_info[0]
        res = await rt.mind.run_turn(text=body.text.strip(), session_id=body.session_id, role=role)
        return ChatTurnResponse(
            turn_id=res.turn_id,
            filler=res.filler_text,
            reply=res.reply_text,
            emotion=res.emotion,
            gesture=res.gesture,
            memory_refs=res.memory_refs,
        )

    # ------------------------------------------------------------------
    # WebSocket /ws/v1/dialog
    # ------------------------------------------------------------------
    @app.websocket("/ws/v1/dialog")
    async def ws_dialog(ws: WebSocket, token: str | None = None):
        rt = _get_runtime()
        payload = rt.auth.verify_token(token)
        if not payload:
            await ws.close(code=4401)
            return

        role = str(payload["role"])
        jti = str(payload.get("jti", ""))
        sess_state: dict[str, Any] = {
            "role": role,
            "revoked": False,
            "camera_consent": False,
            "esp32": False,
            "active_turn_id": None,
            "tts_active": False,
            "spoken_partial": "",
        }
        rt.active_sessions[jti] = sess_state
        await ws.accept()

        send_lock = asyncio.Lock()
        vad = BargeInVadGate()
        proactive = ProactiveScheduler(rt.cfg)
        active_task: asyncio.Task[None] | None = None
        closed = False

        async def _send_model(model_obj: Any) -> None:
            async with send_lock:
                if not closed:
                    await ws.send_text(model_obj.model_dump_json())

        def _effective_role() -> str:
            if sess_state["revoked"] or rt.auth.is_revoked(jti):
                sess_state["revoked"] = True
                sess_state["role"] = "visitor"
                return "visitor"
            return str(sess_state["role"])

        async def _emit_turn(text: str, session_id: str, *, is_proactive: bool = False) -> None:
            eff_role = _effective_role()
            res = await rt.mind.run_turn(text=text, session_id=session_id, role=eff_role)
            sess_state["active_turn_id"] = res.turn_id
            sess_state["spoken_partial"] = ""

            if not is_proactive:
                await _send_model(WsFiller(turn_id=res.turn_id, text=res.filler_text, emotion=res.filler_emotion))

            await _send_model(WsAiBegin(turn_id=res.turn_id, proactive=is_proactive))
            await asyncio.sleep(0)

            el_key = (
                rt.cfg.server.elevenlabs_api_key.get_secret_value()
                if rt.cfg.server.elevenlabs_api_key
                else ""
            )

            for idx, seg in enumerate(res.segments):
                await _send_model(
                    WsAiChunk(
                        turn_id=res.turn_id,
                        text=seg.text + (" " if idx + 1 < len(res.segments) else ""),
                        emotion=seg.emotion,
                        gesture=seg.gesture,
                    )
                )
                wav_b64 = await synthesize_wav_b64(
                    seg.text,
                    emotion=seg.emotion,
                    provider=rt.cfg.server.tts_provider,
                    elevenlabs_key=el_key,
                )
                await _send_model(
                    WsTtsAudio(
                        turn_id=res.turn_id,
                        sentence_id=idx,
                        audio_b64=wav_b64,
                        format="wav",
                        emotion=seg.emotion,
                        pause_after_ms=160,
                    )
                )
                sess_state["spoken_partial"] = (sess_state["spoken_partial"] + " " + seg.text).strip()
                await asyncio.sleep(0)

            # Hardware commands strictly restricted to live, non-revoked Owner tokens
            if not is_proactive and _effective_role() == "owner":
                for cmd in res.hardware_commands:
                    await _send_model(WsHardwareCommand(command=cmd))

            await _send_model(
                WsAiEnd(
                    turn_id=res.turn_id,
                    full_text=res.reply_text,
                    emotion=res.emotion,
                    gesture=res.gesture,
                    interrupted=False,
                )
            )

        async def _trigger_interrupt() -> None:
            nonlocal active_task
            if active_task and not active_task.done():
                active_task.cancel()
                try:
                    await active_task
                except asyncio.CancelledError:
                    pass
                active_task = None
            tid = sess_state.get("active_turn_id")
            had_tts = bool(sess_state.get("tts_active"))
            partial = str(sess_state.get("spoken_partial") or "")
            sess_state["tts_active"] = False
            vad.reset_bargein()
            if tid and had_tts:
                await _send_model(WsInterrupted(turn_id=str(tid), my_partial=partial))
            elif tid:
                await _send_model(WsInterrupted(turn_id=str(tid), my_partial=partial))
            sess_state["active_turn_id"] = None
            proactive.busy = False

        async def _proactive_loop() -> None:
            try:
                while not closed:
                    await asyncio.sleep(0.15)
                    due = proactive.check_due(proximity_trigger=False)
                    if due is not None:
                        ptext, pemo, pgest = due
                        tid = uuid.uuid4().hex[:12]
                        sess_state["active_turn_id"] = tid
                        sess_state["spoken_partial"] = ptext
                        await _send_model(WsAiBegin(turn_id=tid, proactive=True))
                        await _send_model(WsAiChunk(turn_id=tid, text=ptext, emotion=pemo, gesture=pgest))
                        wav_b64 = await synthesize_wav_b64(ptext, emotion=pemo, provider=rt.cfg.server.tts_provider)
                        await _send_model(
                            WsTtsAudio(turn_id=tid, sentence_id=0, audio_b64=wav_b64, format="wav", emotion=pemo)
                        )
                        await _send_model(
                            WsAiEnd(turn_id=tid, full_text=ptext, emotion=pemo, gesture=pgest, interrupted=False)
                        )
            except asyncio.CancelledError:
                return
            except Exception as exc:
                logger.debug("Proactive loop ended: %s", exc)

        proactive_task = asyncio.create_task(_proactive_loop())

        try:
            while True:
                pkt = await ws.receive()
                if pkt.get("type") == "websocket.disconnect":
                    break

                if "bytes" in pkt and pkt["bytes"] is not None:
                    pcm = pkt["bytes"]
                    if vad.feed_chunk(pcm, tts_active=bool(sess_state["tts_active"])):
                        await _trigger_interrupt()
                    continue

                raw_txt = pkt.get("text")
                if raw_txt is None:
                    continue

                try:
                    raw_obj = json.loads(raw_txt)
                except Exception:
                    await _send_model(WsError(code="INVALID_JSON", message="Malformed JSON frame"))
                    continue

                if not isinstance(raw_obj, dict) or not raw_obj.get("type"):
                    await _send_model(WsError(code="INVALID_FRAME", message="Missing frame type"))
                    continue

                # Gracefully ignore unknown future message types without crashing session
                known_types = {
                    "hello",
                    "user_text",
                    "audio_chunk",
                    "audio_commit",
                    "interrupt",
                    "tts_playing",
                    "tts_finished",
                    "speech_done",
                    "esp32_telemetry",
                }
                if raw_obj["type"] not in known_types:
                    logger.debug("Ignoring unknown WS message type %r", raw_obj["type"])
                    continue

                # Normalize legacy numeric/string sentence_id compatibility cleanly
                if "sentence_id" in raw_obj and isinstance(raw_obj["sentence_id"], str) and raw_obj["sentence_id"].isdigit():
                    raw_obj["sentence_id"] = int(raw_obj["sentence_id"])

                try:
                    msg = CLIENT_WS_ADAPTER.validate_python(raw_obj)
                except ValidationError as exc:
                    await _send_model(WsError(code="VALIDATION_ERROR", message=str(exc)))
                    continue

                if isinstance(msg, WsHello):
                    sess_state["camera_consent"] = bool(msg.capabilities.camera_consent)
                    sess_state["esp32"] = bool(msg.capabilities.esp32)
                    await _send_model(WsReady(role=_effective_role(), server_mode=rt.cfg.server.mode))  # type: ignore[arg-type]

                elif isinstance(msg, WsUserText):
                    if not msg.text.strip():
                        await _send_model(WsError(code="EMPTY_TEXT", message="Whitespace user_text rejected"))
                        continue
                    proactive.note_user_interaction()
                    if active_task and not active_task.done():
                        active_task.cancel()
                    active_task = asyncio.create_task(_emit_turn(msg.text.strip(), msg.session_id))

                elif isinstance(msg, WsAudioChunk):
                    try:
                        pcm = base64.b64decode(msg.pcm16_b64) if msg.pcm16_b64 else b""
                    except Exception:
                        pcm = b""
                    if vad.feed_chunk(pcm, tts_active=bool(sess_state["tts_active"]), sample_rate=msg.sample_rate):
                        await _trigger_interrupt()

                elif isinstance(msg, WsAudioCommit):
                    proactive.note_user_interaction()
                    pcm = vad.take_audio_buffer()
                    groq_key = rt.cfg.server.groq_api_key.get_secret_value() if rt.cfg.server.groq_api_key else ""
                    oa_key = rt.cfg.server.openai_api_key.get_secret_value() if rt.cfg.server.openai_api_key else ""
                    transcript = await transcribe_pcm16(
                        pcm,
                        provider=rt.cfg.server.stt_provider,
                        api_key=groq_key or oa_key,
                    )
                    if transcript:
                        if active_task and not active_task.done():
                            active_task.cancel()
                        active_task = asyncio.create_task(_emit_turn(transcript, "voice"))

                elif isinstance(msg, WsInterrupt):
                    if sess_state.get("active_turn_id") or sess_state.get("tts_active"):
                        await _trigger_interrupt()
                    else:
                        # Idle interrupt is a safe no-op
                        proactive.busy = False

                elif isinstance(msg, WsTtsPlaying):
                    sess_state["active_turn_id"] = msg.turn_id
                    sess_state["tts_active"] = True
                    proactive.note_tts_playing()

                elif isinstance(msg, WsTtsFinished):
                    pass

                elif isinstance(msg, WsSpeechDone):
                    sess_state["tts_active"] = False
                    sess_state["active_turn_id"] = None
                    vad.reset_bargein()
                    proactive.note_speech_done()

                elif isinstance(msg, WsEsp32Telemetry):
                    if msg.distance_cm <= 80.0:
                        due = proactive.check_due(proximity_trigger=True)
                        if due is not None:
                            ptext, pemo, pgest = due
                            tid = uuid.uuid4().hex[:12]
                            sess_state["active_turn_id"] = tid
                            await _send_model(WsAiBegin(turn_id=tid, proactive=True))
                            await _send_model(WsAiChunk(turn_id=tid, text=ptext, emotion=pemo, gesture=pgest))
                            await _send_model(
                                WsAiEnd(turn_id=tid, full_text=ptext, emotion=pemo, gesture=pgest, interrupted=False)
                            )

        except WebSocketDisconnect:
            pass
        finally:
            closed = True
            proactive_task.cancel()
            if active_task and not active_task.done():
                active_task.cancel()
            rt.active_sessions.pop(jti, None)

    # ------------------------------------------------------------------
    # WebSocket /ws/v1/vlm_feed (Consent-Gated Ephemeral Vision)
    # ------------------------------------------------------------------
    @app.websocket("/ws/v1/vlm_feed")
    async def ws_vlm_feed(ws: WebSocket, token: str | None = None):
        rt = _get_runtime()
        payload = rt.auth.verify_token(token)
        if not payload:
            await ws.close(code=4401)
            return

        await ws.accept()
        try:
            while True:
                pkt = await ws.receive()
                if pkt.get("type") == "websocket.disconnect":
                    break
                if "bytes" in pkt and pkt["bytes"] is not None:
                    raw_img = pkt["bytes"]
                    if len(raw_img) > MAX_VLM_FRAME_BYTES:
                        await ws.send_text(WsError(code="FRAME_TOO_LARGE", message="Frame exceeds 5 MiB").model_dump_json())
                        await ws.close(code=1009)
                        return
                    ok, reason = validate_jpeg_frame(raw_img)
                    if not ok:
                        await ws.send_text(WsError(code="INVALID_JPEG", message=reason).model_dump_json())
                        await ws.close(code=1003)
                        return
                    if not rt.cfg.server.vision_enabled:
                        await ws.send_text(WsError(code="VISION_DISABLED", message="Camera consent/vision disabled").model_dump_json())
                        continue
                    await ws.send_text(WsVlmDescription(description="Desk view active.", ok=True).model_dump_json())
        except WebSocketDisconnect:
            pass

    return app


app = create_app()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lisa-server", description="LISA (Kitty Corp) AI backend server.")
    parser.add_argument("--version", action="version", version=f"lisa-server {__version__}")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", default="")
    parser.add_argument("--log-level", default="warning")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.data_dir:
        os.environ["LISA_DATA_DIR"] = str(Path(args.data_dir).resolve())

    logging.basicConfig(
        level=getattr(logging, str(args.log_level).upper(), logging.WARNING),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    uvicorn.run(
        create_app(Path(args.data_dir) if args.data_dir else None),
        host=args.host,
        port=int(args.port),
        log_level=args.log_level,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
