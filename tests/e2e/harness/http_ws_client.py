"""Pure-stdlib HTTP/REST JSON client and RFC6455 WebSocket client."""

from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import json
import os
import socket
import ssl
import struct
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple
import urllib.error
import urllib.parse
import urllib.request


_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


@dataclass
class HttpResponse:
    status: int
    headers: Dict[str, str]
    body: bytes
    url: str

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.text)


class HttpClient:
    """Zero-dependency HTTP/REST client built on `urllib.request`."""

    def __init__(
        self,
        base_url: str,
        default_headers: Optional[Mapping[str, str]] = None,
        timeout: float = 10.0,
        verify_tls: bool = True,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.default_headers: Dict[str, str] = dict(default_headers or {})
        self.timeout = float(timeout)
        self.verify_tls = verify_tls
        self._ssl_ctx = None if verify_tls else ssl._create_unverified_context()

    def with_token(self, token: str) -> "HttpClient":
        headers = dict(self.default_headers)
        headers["Authorization"] = f"Bearer {token}"
        return HttpClient(
            self.base_url,
            default_headers=headers,
            timeout=self.timeout,
            verify_tls=self.verify_tls,
        )

    def request(
        self,
        method: str,
        path: str,
        json_body: Any = None,
        data: Optional[bytes] = None,
        headers: Optional[Mapping[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> HttpResponse:
        if path.startswith("http://") or path.startswith("https://"):
            url = path
        else:
            rel = path if path.startswith("/") else f"/{path}"
            url = f"{self.base_url}{rel}"

        req_headers = dict(self.default_headers)
        if headers:
            req_headers.update(headers)

        payload = data
        if json_body is not None:
            payload = json.dumps(json_body).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")

        req = urllib.request.Request(
            url,
            data=payload,
            headers=req_headers,
            method=method.upper(),
        )
        eff_timeout = self.timeout if timeout is None else float(timeout)
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                with urllib.request.urlopen(req, timeout=eff_timeout, context=self._ssl_ctx) as resp:
                    return HttpResponse(
                        status=int(resp.status),
                        headers={k.lower(): v for k, v in resp.headers.items()},
                        body=resp.read(),
                        url=str(resp.geturl()),
                    )
            except urllib.error.HTTPError as err:
                body = b""
                try:
                    body = err.read()
                except Exception:
                    pass
                return HttpResponse(
                    status=int(err.code),
                    headers={k.lower(): v for k, v in err.headers.items()} if err.headers else {},
                    body=body,
                    url=url,
                )
            except (ConnectionAbortedError, ConnectionResetError) as exc:
                last_exc = exc
                if attempt == 0:
                    import time as _time
                    _time.sleep(0.05)
                    continue
                raise
        assert last_exc is not None
        raise last_exc

    def get(
        self,
        path: str,
        headers: Optional[Mapping[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> HttpResponse:
        return self.request("GET", path, headers=headers, timeout=timeout)

    def post(
        self,
        path: str,
        json_body: Any = None,
        data: Optional[bytes] = None,
        headers: Optional[Mapping[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> HttpResponse:
        return self.request("POST", path, json_body=json_body, data=data, headers=headers, timeout=timeout)

    def put(
        self,
        path: str,
        json_body: Any = None,
        headers: Optional[Mapping[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> HttpResponse:
        return self.request("PUT", path, json_body=json_body, headers=headers, timeout=timeout)

    def delete(
        self,
        path: str,
        headers: Optional[Mapping[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> HttpResponse:
        return self.request("DELETE", path, headers=headers, timeout=timeout)


class WsError(Exception):
    """Base WebSocket client error."""


class WsTimeoutError(WsError, TimeoutError):
    """Timed out waiting for WebSocket frame."""


class WsClosedError(WsError):
    """WebSocket closed by peer."""

    def __init__(self, code: int = 1000, reason: str = "") -> None:
        self.code = code
        self.reason = reason
        super().__init__(f"WebSocket closed ({code}): {reason}")


class WsHandshakeError(WsError):
    """HTTP upgrade failed during WebSocket handshake."""

    def __init__(self, status: int, headers: Dict[str, str], body: bytes) -> None:
        self.status = status
        self.headers = headers
        self.body = body
        super().__init__(f"WebSocket handshake failed with HTTP {status}: {body[:200]!r}")


@dataclass
class WsFrame:
    opcode: int
    data: bytes

    @property
    def text(self) -> str:
        return self.data.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.text)


class WsClient:
    """Minimal RFC6455 WebSocket client over pure-stdlib `socket` / `ssl`."""

    def __init__(self, sock: socket.socket, buffered: bytes = b"") -> None:
        self._sock = sock
        self._buf = bytearray(buffered)
        self._closed = False

    @classmethod
    def connect(
        cls,
        url: str,
        headers: Optional[Mapping[str, str]] = None,
        timeout: float = 10.0,
        verify_tls: bool = True,
    ) -> "WsClient":
        parsed = urllib.parse.urlsplit(url)
        scheme = parsed.scheme.lower()
        if scheme not in ("ws", "wss"):
            raise ValueError(f"Unsupported WebSocket scheme: {url}")

        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if scheme == "wss" else 80)
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        raw_sock = socket.create_connection((host, port), timeout=timeout)
        sock: socket.socket = raw_sock
        if scheme == "wss":
            ctx = ssl.create_default_context() if verify_tls else ssl._create_unverified_context()
            sock = ctx.wrap_socket(raw_sock, server_hostname=host)
        sock.settimeout(timeout)

        key_bytes = os.urandom(16)
        ws_key = base64.b64encode(key_bytes).decode("ascii")
        host_header = f"{host}:{port}" if parsed.port else host

        req_lines = [
            f"GET {path} HTTP/1.1",
            f"Host: {host_header}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {ws_key}",
            "Sec-WebSocket-Version: 13",
        ]
        if headers:
            for k, v in headers.items():
                req_lines.append(f"{k}: {v}")
        req_lines.extend(["", ""])
        sock.sendall("\r\n".join(req_lines).encode("ascii"))

        buf = bytearray()
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                sock.close()
                raise WsClosedError(1006, "EOF during WebSocket handshake")
            buf.extend(chunk)
            if len(buf) > 65536:
                sock.close()
                raise WsError("Oversized handshake response")

        header_end = buf.index(b"\r\n\r\n") + 4
        raw_head = bytes(buf[:header_end]).decode("latin-1")
        remainder = bytes(buf[header_end:])

        lines = raw_head.split("\r\n")
        status_line = lines[0]
        parts = status_line.split(" ", 2)
        status = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0
        resp_headers: Dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                resp_headers[k.strip().lower()] = v.strip()

        if status != 101:
            sock.close()
            raise WsHandshakeError(status, resp_headers, remainder)

        expected_accept = base64.b64encode(
            hashlib.sha1((ws_key + _WS_GUID).encode("ascii")).digest()
        ).decode("ascii")
        actual_accept = resp_headers.get("sec-websocket-accept", "")
        if actual_accept != expected_accept:
            sock.close()
            raise WsError(f"Invalid Sec-WebSocket-Accept: {actual_accept!r}")

        return cls(sock=sock, buffered=remainder)

    def _read_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            try:
                chunk = self._sock.recv(max(4096, n - len(self._buf)))
            except socket.timeout as exc:
                raise WsTimeoutError("Timed out reading from WebSocket") from exc
            if not chunk:
                raise WsClosedError(1006, "Connection reset / EOF")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        if self._closed:
            raise WsClosedError(1000, "Client already closed")
        mask_key = os.urandom(4)
        length = len(payload)
        header = bytearray([0x80 | (opcode & 0x0F)])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask_key)

        masked = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def send_text(self, text: str) -> None:
        self._send_frame(0x1, text.encode("utf-8"))

    def send_json(self, obj: Any) -> None:
        self.send_text(json.dumps(obj))

    def send_bytes(self, data: bytes) -> None:
        self._send_frame(0x2, data)

    def _recv_single_frame(self) -> Tuple[bool, int, bytes]:
        b1, b2 = self._read_exact(2)
        fin = bool(b1 & 0x80)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        length = b2 & 0x7F
        if length == 126:
            (length,) = struct.unpack("!H", self._read_exact(2))
        elif length == 127:
            (length,) = struct.unpack("!Q", self._read_exact(8))
        mask_key = self._read_exact(4) if masked else b""
        payload = self._read_exact(length) if length else b""
        if masked:
            payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
        return fin, opcode, payload

    def recv(self, timeout: Optional[float] = None) -> WsFrame:
        if timeout is not None:
            self._sock.settimeout(float(timeout))
        frag_opcode: Optional[int] = None
        frag_buf = bytearray()

        while True:
            fin, opcode, payload = self._recv_single_frame()
            if opcode == 0x8:  # CLOSE
                code = 1005
                reason = ""
                if len(payload) >= 2:
                    (code,) = struct.unpack("!H", payload[:2])
                    reason = payload[2:].decode("utf-8", errors="replace")
                if not self._closed:
                    try:
                        self._send_frame(0x8, payload[:2])
                    except Exception:
                        pass
                    self._closed = True
                raise WsClosedError(code, reason)
            if opcode == 0x9:  # PING -> PONG
                try:
                    self._send_frame(0xA, payload)
                except Exception:
                    pass
                continue
            if opcode == 0xA:  # PONG
                continue

            if opcode in (0x1, 0x2):
                if fin:
                    return WsFrame(opcode=opcode, data=payload)
                frag_opcode = opcode
                frag_buf = bytearray(payload)
                continue

            if opcode == 0x0 and frag_opcode is not None:
                frag_buf.extend(payload)
                if fin:
                    out = WsFrame(opcode=frag_opcode, data=bytes(frag_buf))
                    frag_opcode = None
                    frag_buf.clear()
                    return out
                continue

            return WsFrame(opcode=opcode, data=payload)

    def recv_json(self, timeout: Optional[float] = 5.0) -> Any:
        while True:
            frame = self.recv(timeout=timeout)
            if frame.opcode == 0x1:
                return frame.json()

    def collect_json_until(
        self,
        predicate: Callable[[List[Dict[str, Any]], Dict[str, Any]], bool],
        timeout: float = 10.0,
    ) -> List[Dict[str, Any]]:
        import time

        messages: List[Dict[str, Any]] = []
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                msg = self.recv_json(timeout=min(remaining, 1.0))
            except WsTimeoutError:
                continue
            if isinstance(msg, dict):
                messages.append(msg)
                if predicate(messages, msg):
                    break
        return messages

    def close(self, code: int = 1000, reason: str = "") -> None:
        if not self._closed:
            try:
                payload = struct.pack("!H", code) + reason.encode("utf-8")
                self._send_frame(0x8, payload)
            except Exception:
                pass
            self._closed = True
        try:
            self._sock.close()
        except Exception:
            pass

    def __enter__(self) -> "WsClient":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
