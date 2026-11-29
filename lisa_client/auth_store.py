"""Session token store for LISA desktop client (zero AI provider keys)."""
from __future__ import annotations

import base64
import json
import logging
from pathlib import Path
import sys
from typing import Optional

logger = logging.getLogger(__name__)


def _dpapi_protect(raw: bytes) -> bytes:
    """Encrypt token bytes using Windows DPAPI when available, else base64 envelope."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class DATA_BLOB(ctypes.Structure):
                _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

            in_blob = DATA_BLOB(len(raw), ctypes.create_string_buffer(raw, len(raw)))
            out_blob = DATA_BLOB()
            if ctypes.windll.crypt32.CryptProtectData(
                ctypes.byref(in_blob), None, None, None, None, 0x1, ctypes.byref(out_blob)
            ):
                try:
                    return b"DPAPI1:" + ctypes.string_at(out_blob.pbData, out_blob.cbData)
                finally:
                    ctypes.windll.kernel32.LocalFree(out_blob.pbData)
        except Exception:
            pass
    return b"B64:" + base64.b64encode(raw)


def _dpapi_unprotect(enc: bytes) -> bytes:
    if enc.startswith(b"DPAPI1:") and sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class DATA_BLOB(ctypes.Structure):
                _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

            payload = enc[7:]
            in_blob = DATA_BLOB(len(payload), ctypes.create_string_buffer(payload, len(payload)))
            out_blob = DATA_BLOB()
            if ctypes.windll.crypt32.CryptUnprotectData(
                ctypes.byref(in_blob), None, None, None, None, 0x1, ctypes.byref(out_blob)
            ):
                try:
                    return ctypes.string_at(out_blob.pbData, out_blob.cbData)
                finally:
                    ctypes.windll.kernel32.LocalFree(out_blob.pbData)
        except Exception:
            return b""
    if enc.startswith(b"B64:"):
        try:
            return base64.b64decode(enc[4:])
        except Exception:
            return b""
    return b""


class AuthSessionStore:
    """Stores only scoped backend auth session token (role + token), never secrets/API keys."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self._data_dir = Path(data_dir) if data_dir else None
        self._token: Optional[str] = None
        self._role: str = "visitor"
        if self._data_dir:
            self._load()

    @property
    def _file(self) -> Path | None:
        return (self._data_dir / "session_token.bin") if self._data_dir else None

    def _load(self) -> None:
        fp = self._file
        if not fp or not fp.is_file():
            return
        try:
            raw = _dpapi_unprotect(fp.read_bytes())
            if not raw:
                return
            data = json.loads(raw.decode("utf-8"))
            self._token = data.get("token")
            self._role = data.get("role", "visitor")
        except Exception as exc:
            logger.debug("Ignoring unreadable token store: %s", exc)

    def set_session(self, token: str, role: str = "visitor") -> None:
        self._token = token
        self._role = role
        fp = self._file
        if fp:
            fp.parent.mkdir(parents=True, exist_ok=True)
            blob = _dpapi_protect(json.dumps({"token": token, "role": role}).encode("utf-8"))
            fp.write_bytes(blob)

    def clear(self) -> None:
        self._token = None
        self._role = "visitor"
        fp = self._file
        if fp and fp.exists():
            fp.unlink(missing_ok=True)

    @property
    def token(self) -> Optional[str]:
        return self._token

    @property
    def role(self) -> str:
        return self._role
