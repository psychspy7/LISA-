"""Ephemeral localhost port allocator and TCP readiness utilities."""

from __future__ import annotations

import socket
import time
from typing import List


def alloc_port(host: str = "127.0.0.1") -> int:
    """Allocate an ephemeral free TCP port on `host`."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        return int(sock.getsockname()[1])


def alloc_ports(count: int, host: str = "127.0.0.1") -> List[int]:
    """Allocate `count` distinct ephemeral free TCP ports simultaneously."""
    sockets: List[socket.socket] = []
    ports: List[int] = []
    try:
        for _ in range(count):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.bind((host, 0))
            ports.append(int(s.getsockname()[1]))
            sockets.append(s)
    finally:
        for s in sockets:
            try:
                s.close()
            except OSError:
                pass
    return ports


def is_port_open(host: str, port: int, timeout: float = 0.25) -> bool:
    """Return True if a TCP connection to `(host, port)` succeeds."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def wait_for_port(
    host: str,
    port: int,
    timeout: float = 10.0,
    poll_interval: float = 0.05,
) -> bool:
    """Poll until `(host, port)` accepts TCP connections or `timeout` expires."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if is_port_open(host, port, timeout=min(0.25, poll_interval * 2)):
            return True
        time.sleep(poll_interval)
    return False


class OccupiedPort:
    """Context manager holding a bound listening TCP socket (for port-conflict tests)."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        self.host = host
        self._requested_port = port
        self.port: int = port
        self._sock: socket.socket | None = None

    def __enter__(self) -> "OccupiedPort":
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind((self.host, self._requested_port))
        sock.listen(5)
        self.port = int(sock.getsockname()[1])
        self._sock = sock
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
