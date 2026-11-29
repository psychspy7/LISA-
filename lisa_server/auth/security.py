"""SQLite-backed PBKDF2 passcode verification, HMAC token signing & revocation."""
from __future__ import annotations

import base64
import datetime
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import sqlite3
import threading
import time
from typing import Literal

logger = logging.getLogger(__name__)

RoleType = Literal["owner", "visitor"]


def _b64u_enc(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_dec(s: str) -> bytes:
    pad = (-len(s)) % 4
    return base64.urlsafe_b64decode(s + ("=" * pad))


class AuthManager:
    """Server-side RBAC manager backed by SQLite so auth & revocations persist across restarts."""

    def __init__(self, db_path: Path, ttl_s: int = 86400) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._ttl_s = int(ttl_s)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._init_schema()
        self._signing_key = self._load_or_create_signing_key()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS auth_config (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    signing_key BLOB NOT NULL,
                    owner_salt BLOB,
                    owner_hash BLOB
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS revoked_tokens (
                    jti TEXT PRIMARY KEY,
                    revoked_at INTEGER NOT NULL
                )
                """
            )
            self._conn.commit()

    def _load_or_create_signing_key(self) -> bytes:
        with self._lock:
            row = self._conn.execute("SELECT signing_key FROM auth_config WHERE id = 1").fetchone()
            if row and row[0]:
                return bytes(row[0])
            key = os.urandom(32)
            self._conn.execute(
                "INSERT INTO auth_config (id, signing_key, owner_salt, owner_hash) VALUES (1, ?, NULL, NULL)",
                (key,),
            )
            self._conn.commit()
            return key

    @property
    def owner_configured(self) -> bool:
        with self._lock:
            row = self._conn.execute("SELECT owner_hash FROM auth_config WHERE id = 1").fetchone()
            return bool(row and row[0] is not None)

    def setup_owner(self, passcode: str) -> None:
        if len(passcode) < 6:
            raise ValueError("Owner passcode must be at least 6 characters.")
        salt = os.urandom(16)
        digest = hashlib.pbkdf2_hmac("sha256", passcode.encode("utf-8"), salt, 200_000)
        with self._lock:
            self._conn.execute(
                "UPDATE auth_config SET owner_salt = ?, owner_hash = ? WHERE id = 1",
                (salt, digest),
            )
            self._conn.commit()

    def verify_owner_passcode(self, passcode: str) -> bool:
        if not passcode:
            return False
        with self._lock:
            row = self._conn.execute("SELECT owner_salt, owner_hash FROM auth_config WHERE id = 1").fetchone()
            if not row or not row[0] or not row[1]:
                return False
            salt, expected_hash = bytes(row[0]), bytes(row[1])
        actual = hashlib.pbkdf2_hmac("sha256", passcode.encode("utf-8"), salt, 200_000)
        return hmac.compare_digest(actual, expected_hash)

    def issue_token(self, role: RoleType) -> tuple[str, str]:
        now = int(time.time())
        exp = now + self._ttl_s
        jti = _b64u_enc(os.urandom(16))
        header = _b64u_enc(json.dumps({"alg": "LISA-HS256", "typ": "JWT"}, separators=(",", ":")).encode("ascii"))
        payload = _b64u_enc(
            json.dumps({"role": role, "iat": now, "exp": exp, "jti": jti}, separators=(",", ":")).encode("ascii")
        )
        signing_input = f"{header}.{payload}".encode("ascii")
        sig = hmac.new(self._signing_key, signing_input, hashlib.sha256).digest()
        expires_iso = datetime.datetime.fromtimestamp(exp, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return f"{header}.{payload}.{_b64u_enc(sig)}", expires_iso

    def is_revoked(self, jti: str) -> bool:
        if not jti:
            return True
        with self._lock:
            row = self._conn.execute("SELECT 1 FROM revoked_tokens WHERE jti = ?", (jti,)).fetchone()
            return row is not None

    def revoke_token(self, token: str) -> bool:
        payload = self.verify_token(token)
        if not payload:
            return False
        jti = str(payload.get("jti", ""))
        if not jti:
            return False
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO revoked_tokens (jti, revoked_at) VALUES (?, ?)",
                (jti, int(time.time())),
            )
            self._conn.commit()
        return True

    def verify_token(self, token: str | None) -> dict | None:
        if not token or not isinstance(token, str):
            return None
        try:
            parts = token.strip().split(".")
            if len(parts) != 3:
                return None
            h_b64, p_b64, sig_b64 = parts
            signing_input = f"{h_b64}.{p_b64}".encode("ascii")
            expected = hmac.new(self._signing_key, signing_input, hashlib.sha256).digest()
            actual = _b64u_dec(sig_b64)
            if not hmac.compare_digest(expected, actual):
                return None
            payload = json.loads(_b64u_dec(p_b64).decode("utf-8"))
            if not isinstance(payload, dict):
                return None
            if int(payload.get("exp", 0)) < int(time.time()):
                return None
            if payload.get("role") not in ("owner", "visitor"):
                return None
            if self.is_revoked(str(payload.get("jti", ""))):
                return None
            return payload
        except Exception:
            return None

    def get_role(self, token: str | None) -> RoleType | None:
        payload = self.verify_token(token)
        if payload is None:
            return None
        return payload["role"]  # type: ignore[return-value]

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass
