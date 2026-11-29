"""KITTY.AI-v2 (Cloudflare Worker) authentication, SSE chat client & token refresh."""
from __future__ import annotations

import base64
import hashlib
import json
import logging
from pathlib import Path
import re
import secrets
import time
from typing import Any
import uuid

import httpx

logger = logging.getLogger(__name__)

DEFAULT_KITTY_AI_URL = "https://kitty-ai-v2.kitty-ai.workers.dev"
_DEFAULT_FIREBASE_IDP_REQUEST_URI = "https://kittyai-f743c.firebaseapp.com/phone-login.html"
_ID_SAFE_RE = re.compile(r"[^a-zA-Z0-9-]")


def _b64u_sha256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _safe_id(raw: str, prefix: str = "lisa") -> str:
    cleaned = _ID_SAFE_RE.sub("-", (raw or "").strip()).strip("-")
    return (cleaned or prefix)[:80]


def _parse_sse_stream_text(sse_body: str) -> str:
    """Parse SSE frames (`event: delta|done|error`) returned by KITTY AI `/api/chat`."""
    chunks: list[str] = []
    err_msg = ""
    for frame in re.split(r"\r?\n\r?\n", sse_body or ""):
        ev_type = ""
        data_lines: list[str] = []
        for line in frame.splitlines():
            if line.startswith("event:"):
                ev_type = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if not data_lines:
            continue
        raw_json = "\n".join(data_lines)
        try:
            payload = json.loads(raw_json)
        except ValueError:
            continue
        if ev_type == "delta" and isinstance(payload, dict) and isinstance(payload.get("text"), str):
            chunks.append(payload["text"])
        elif ev_type == "error" and isinstance(payload, dict):
            err_msg = str(payload.get("message") or payload.get("error") or "KITTY AI chat error")
    if not chunks and err_msg:
        raise RuntimeError(err_msg)
    return "".join(chunks).strip()


class KittyAiClient:
    """Connects `lisa_server` to the user's deployed KITTY.AI-v2 backend."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.session_path = self.data_dir / "kitty_ai_session.json"
        self._pending_verifiers: dict[str, str] = {}
        self._session: dict[str, Any] = self._load_session()

    def _load_session(self) -> dict[str, Any]:
        if not self.session_path.is_file():
            return {}
        try:
            data = json.loads(self.session_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_session(self, session: dict[str, Any]) -> None:
        self._session = dict(session)
        tmp = self.session_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._session, indent=2), encoding="utf-8")
        tmp.replace(self.session_path)

    def status(self, *, manual_token_configured: bool = False, kitty_url: str = "") -> dict[str, Any]:
        """Return non-secret connection status safe to send to Owner UI."""
        has_refresh = bool(self._session.get("refresh_token"))
        has_id = bool(self._session.get("id_token"))
        return {
            "connected": bool(has_refresh or has_id or manual_token_configured),
            "via": "google" if (has_refresh or has_id) else ("token" if manual_token_configured else "none"),
            "email": str(self._session.get("email") or ""),
            "uid": str(self._session.get("uid") or ""),
            "url": (kitty_url or DEFAULT_KITTY_AI_URL).rstrip("/"),
        }

    def logout(self) -> None:
        self._pending_verifiers.clear()
        self._session = {}
        self.session_path.unlink(missing_ok=True)

    async def start_browser_login(self, kitty_url: str) -> dict[str, Any]:
        base = (kitty_url or DEFAULT_KITTY_AI_URL).strip().rstrip("/")
        verifier = secrets.token_urlsafe(48)[:64]
        challenge = _b64u_sha256(verifier)
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{base}/api/login/browser/start",
                json={"challenge": challenge},
            )
            resp.raise_for_status()
            data = resp.json()
        login_id = str(data.get("id") or "").strip()
        if not login_id:
            raise RuntimeError("KITTY AI browser login did not return a session id.")
        self._pending_verifiers[login_id] = verifier
        auth_url = f"{base}/phone-login?session={login_id}"
        return {
            "login_id": login_id,
            "auth_url": auth_url,
            "expires_at": data.get("expiresAt"),
        }

    async def poll_browser_login(self, kitty_url: str, login_id: str) -> dict[str, Any]:
        base = (kitty_url or DEFAULT_KITTY_AI_URL).strip().rstrip("/")
        verifier = self._pending_verifiers.get(login_id)
        if not verifier:
            raise RuntimeError("Unknown or expired login session; click Connect KITTY AI again.")

        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                f"{base}/api/login/browser/poll",
                json={"id": login_id, "verifier": verifier},
            )
            if resp.status_code == 202:
                return {"pending": True, "connected": False}
            resp.raise_for_status()
            poll_data = resp.json()
            if poll_data.get("pending"):
                return {"pending": True, "connected": False}

            google_id_token = str(poll_data.get("googleIdToken") or "").strip()
            if not google_id_token:
                raise RuntimeError("KITTY AI login did not return googleIdToken.")

            # Fetch public Firebase web config from KITTY AI console origin
            cfg_resp = await client.get(f"{base}/firebase-config.json")
            cfg_resp.raise_for_status()
            fb_cfg = cfg_resp.json()
            fb_api_key = str(fb_cfg.get("apiKey") or "").strip()
            auth_domain = str(fb_cfg.get("authDomain") or "kittyai-f743c.firebaseapp.com").strip()
            if not fb_api_key:
                raise RuntimeError("Missing Firebase apiKey in KITTY AI /firebase-config.json.")

            # Exchange Google ID token for Firebase ID token + refresh_token
            idp_resp = await client.post(
                f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithIdp?key={fb_api_key}",
                json={
                    "postBody": f"id_token={google_id_token}&providerId=google.com",
                    "requestUri": f"https://{auth_domain}/phone-login.html",
                    "returnIdpCredential": True,
                    "returnSecureToken": True,
                },
            )
            idp_resp.raise_for_status()
            fb = idp_resp.json()

        expires_in = int(fb.get("expiresIn") or 3600)
        session = {
            "id_token": str(fb.get("idToken") or ""),
            "refresh_token": str(fb.get("refreshToken") or ""),
            "api_key": fb_api_key,
            "email": str(fb.get("email") or ""),
            "uid": str(fb.get("localId") or poll_data.get("uid") or ""),
            "expires_at": time.time() + expires_in - 90,
        }
        self._pending_verifiers.pop(login_id, None)
        self._save_session(session)
        return {"pending": False, "connected": True, "email": session["email"], "uid": session["uid"]}

    async def get_valid_token(self, manual_token: str = "") -> str:
        """Return a valid Firebase ID token, automatically refreshing if expired."""
        manual = (manual_token or "").strip()
        if manual:
            return manual
        if not self._session:
            return ""
        now = time.time()
        tok = str(self._session.get("id_token") or "")
        exp = float(self._session.get("expires_at") or 0.0)
        if tok and now < exp:
            return tok

        ref_tok = str(self._session.get("refresh_token") or "")
        api_key = str(self._session.get("api_key") or "")
        if not ref_tok or not api_key:
            return tok

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    f"https://securetoken.googleapis.com/v1/token?key={api_key}",
                    data={"grant_type": "refresh_token", "refresh_token": ref_tok},
                )
                resp.raise_for_status()
                refreshed = resp.json()
            new_tok = str(refreshed.get("id_token") or "")
            if new_tok:
                new_exp = time.time() + int(refreshed.get("expires_in") or 3600) - 90
                self._save_session(
                    {
                        **self._session,
                        "id_token": new_tok,
                        "refresh_token": str(refreshed.get("refresh_token") or ref_tok),
                        "expires_at": new_exp,
                    }
                )
                return new_tok
        except Exception as exc:
            logger.warning("Failed to refresh KITTY AI Firebase token: %s", exc)
        return tok

    async def chat(
        self,
        *,
        kitty_url: str,
        user_text: str,
        session_id: str,
        history: list[dict[str, str]],
        system_prompt: str,
        override_model: str = "",
        bypass_filter: bool = True,
        manual_token: str = "",
        timeout: float = 35.0,
    ) -> str | None:
        """Send chat turn to KITTY.AI-v2 `/api/chat` and assemble full SSE reply text."""
        base = (kitty_url or DEFAULT_KITTY_AI_URL).strip().rstrip("/")
        token = await self.get_valid_token(manual_token=manual_token)
        if not token:
            logger.warning("KITTY AI selected as llm_provider but no Google session or token is paired yet.")
            return None

        ctx = [
            {"role": m["role"], "content": str(m.get("content", ""))[:8000]}
            for m in history[-16:]
            if m.get("role") in ("user", "assistant") and str(m.get("content", "")).strip()
        ]
        dev_cfg: dict[str, Any] = {
            "customSystemPrompt": (system_prompt or "")[:8000],
            "temperature": 0.9,
            "bypassResponseFilter": bool(bypass_filter),
        }
        if (override_model or "").strip():
            dev_cfg["overrideModel"] = override_model.strip()[:100]

        payload: dict[str, Any] = {
            "requestId": _safe_id(f"lisa-{uuid.uuid4().hex}", "lisa-req"),
            "conversationId": _safe_id(session_id or "lisa-main", "lisa-main"),
            "text": (user_text or "").strip()[:8000],
            "context": ctx,
            "devConfig": dev_cfg,
        }

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(
                    f"{base}/api/chat",
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json",
                        "Accept": "text/event-stream, application/json",
                    },
                    json=payload,
                )
                resp.raise_for_status()
                ctype = (resp.headers.get("content-type") or "").lower()
                if "application/json" in ctype:
                    data = resp.json()
                    txt = str(data.get("reply") or data.get("text") or data.get("answer") or "").strip()
                    return txt or None
                reply = _parse_sse_stream_text(resp.text)
                return reply or None
        except Exception as exc:
            logger.warning("KITTY AI `/api/chat` request failed (%s); falling back offline.", exc)
            return None
