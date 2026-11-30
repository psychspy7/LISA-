"""LISA Beta centralized sync client & offline queue for Windows/macOS Python desktop clients."""
from __future__ import annotations

import json
import logging
from pathlib import Path
import platform as py_platform
import uuid
from typing import Any

import httpx

from lisa_client import __version__
from lisa_protocol.beta import BetaConversationRecord, BetaMessage
from lisa_protocol.config import contains_secret_value

logger = logging.getLogger(__name__)


def detect_client_platform() -> str:
    sys_name = py_platform.system().lower()
    if sys_name == "darwin":
        return "macos"
    if sys_name == "windows":
        return "windows"
    return "web"


class BetaSyncClient:
    """Manages Beta session, explicit consent state, and offline-resilient conversation upload queue."""

    def __init__(
        self,
        *,
        beta_url: str,
        data_dir: Path,
        app_version: str = __version__,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.beta_url = beta_url.rstrip("/")
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.data_dir / "beta_state.json"
        self.queue_path = self.data_dir / "beta_queue.json"
        self.app_version = app_version
        self.platform = detect_client_platform()
        self._client = httpx.Client(timeout=15.0, transport=transport)
        self._state = self._load_json(
            self.state_path,
            {
                "user_ref": f"desk-{uuid.uuid4().hex[:12]}",
                "device_fingerprint": f"{self.platform}-{uuid.uuid4().hex[:12]}",
                "token": "",
                "consented": False,
                "consent_status": "pending",
                "policy_version": "",
                "update_required": False,
            },
        )
        self._queue: list[dict[str, Any]] = self._load_json(self.queue_path, [])

    @staticmethod
    def _load_json(path: Path, default: Any) -> Any:
        if path.is_file():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return default

    @staticmethod
    def _save_json(path: Path, data: Any) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)

    def _headers(self) -> dict[str, str]:
        h = {
            "Content-Type": "application/json",
            "X-LISA-App-Version": self.app_version,
            "X-LISA-Platform": self.platform,
        }
        if self._state.get("token"):
            h["Authorization"] = f"Bearer {self._state['token']}"
        return h

    def ensure_session(self, *, display_name: str = "Desktop Beta User") -> dict[str, Any]:
        resp = self._client.post(
            f"{self.beta_url}/api/v1/auth/session",
            headers=self._headers(),
            json={
                "user_ref": self._state["user_ref"],
                "device_fingerprint": self._state["device_fingerprint"],
                "platform": self.platform,
                "app_version": self.app_version,
                "display_name": display_name,
            },
        )
        if resp.status_code == 426:
            self._state["update_required"] = True
            self._save_json(self.state_path, self._state)
            raise RuntimeError(resp.json().get("error", "Client update required"))
        resp.raise_for_status()
        data = resp.json()
        self._state["token"] = data["token"]
        self._state["consented"] = bool(data.get("consented"))
        self._state["consent_status"] = data.get("consent_status", "pending")
        self._state["policy_version"] = data.get("policy_version", "")
        self._state["update_required"] = False
        self._save_json(self.state_path, self._state)
        return data

    def submit_consent(self, action: str) -> dict[str, Any]:
        if not self._state.get("token"):
            self.ensure_session()
        resp = self._client.post(
            f"{self.beta_url}/api/v1/beta/consent",
            headers=self._headers(),
            json={"action": action, "platform": self.platform},
        )
        resp.raise_for_status()
        data = resp.json()
        self._state["consented"] = bool(data.get("consented"))
        if action == "withdraw":
            self._state["consent_status"] = "withdrawn"
        elif action == "delete_request":
            self._state["consent_status"] = "deleted"
            self._queue.clear()
            self._save_json(self.queue_path, self._queue)
        elif action == "agree":
            self._state["consent_status"] = "agreed"
        else:
            self._state["consent_status"] = "pending"
        self._save_json(self.state_path, self._state)
        return data

    def queue_conversation_turn(
        self,
        *,
        conversation_id: str,
        user_text: str,
        assistant_text: str,
        model: str = "offline",
        provider: str = "local",
    ) -> bool:
        """Queue a consented conversation turn locally; returns False if user has not consented."""
        if not self._state.get("consented") or self._state.get("consent_status") != "agreed":
            return False
        if contains_secret_value(user_text):
            user_text = "[REDACTED_CLIENT_SECRET]"
        ts = self._utc_now()
        rec = BetaConversationRecord(
            conversation_id=conversation_id,
            platform=self.platform,  # type: ignore[arg-type]
            app_version=self.app_version,
            model=model,
            provider=provider,
            messages=[
                BetaMessage(message_id=f"u-{uuid.uuid4().hex[:12]}", role="user", content=user_text, timestamp=ts),
                BetaMessage(message_id=f"a-{uuid.uuid4().hex[:12]}", role="assistant", content=assistant_text, timestamp=ts),
            ],
        )
        self._queue.append(rec.model_dump())
        self._save_json(self.queue_path, self._queue)
        return True

    def flush_queue(self) -> dict[str, int]:
        """Upload queued conversations idempotently; keeps unsent items if offline."""
        if not self._state.get("consented") or not self._queue:
            return {"uploaded": 0, "remaining": len(self._queue)}
        if not self._state.get("token"):
            self.ensure_session()
        remaining: list[dict[str, Any]] = []
        uploaded = 0
        for item in self._queue:
            try:
                resp = self._client.post(
                    f"{self.beta_url}/api/v1/conversations",
                    headers=self._headers(),
                    json=item,
                )
                if resp.status_code == 200:
                    uploaded += 1
                elif resp.status_code in (401, 403, 426):
                    # Consent withdrawn/revoked or auth expired — stop uploading
                    remaining.append(item)
                    if resp.status_code == 403:
                        self._state["consented"] = False
                        self._save_json(self.state_path, self._state)
                else:
                    remaining.append(item)
            except Exception:
                remaining.append(item)
        self._queue = remaining
        self._save_json(self.queue_path, self._queue)
        return {"uploaded": uploaded, "remaining": len(remaining)}

    @staticmethod
    def _utc_now() -> str:
        import time

        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def close(self) -> None:
        self._client.close()
