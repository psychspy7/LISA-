"""Shared opaque-box assertion and protocol helpers for LISA E2E tests."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import pytest

from .http_ws_client import WsClient, WsTimeoutError
from .process_runner import make_isolated_env


VALID_EMOTIONS = {
    "neutral",
    "happy",
    "laughing",
    "tsundere",
    "flustered",
    "jealous",
    "angry",
    "sad",
    "surprised",
    "whisper",
    "heartbroken",
    "scared",
    # Amika / register aliases
    "casual_neutral",
    "casual_happy",
    "casual_cheeky",
    "intimate_flustered",
    "intimate_whisper",
    "warm_caring",
    "playful",
    "relieved",
}

VALID_GESTURES = {
    "none",
    "explain",
    "open_hands",
    "wave",
    "shy",
    "think",
    "celebrate",
    "point_playful",
}


def fail_unmet(test_id: str, expected: str, observed: Any) -> None:
    pytest.fail(f"[E2E][{test_id}] Contract unmet: {expected} | Observed: {observed}")


def run_git(repo_root: Path, *args: str, timeout: float = 8.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def resolve_lisa_python(lisa_root: Path) -> str:
    venv_py = lisa_root / ".venv" / "Scripts" / "python.exe"
    return str(venv_py) if venv_py.is_file() else sys.executable


def run_module_cli(
    lisa_root: Path,
    module: str,
    args: Sequence[str],
    data_dir: Path,
    extra_env: Optional[Dict[str, str]] = None,
    timeout: float = 8.0,
) -> subprocess.CompletedProcess[str]:
    env = make_isolated_env(
        data_dir,
        extra_env={"PYTHONPATH": str(lisa_root), **(extra_env or {})},
    )
    py_exe = resolve_lisa_python(lisa_root)
    return subprocess.run(
        [py_exe, "-m", module, *args],
        cwd=str(lisa_root),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def scan_dir_for_strings(root: Path, forbidden: Iterable[str]) -> List[Tuple[str, str]]:
    """Return `(file_path, matched_string)` for any occurrences of `forbidden` under `root`."""
    hits: List[Tuple[str, str]] = []
    needles = [s for s in forbidden if s]
    if not root.exists():
        return hits
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        if p.suffix.lower() in (".png", ".ico", ".exe", ".dll", ".pyd", ".wav"):
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for needle in needles:
            if needle in text:
                hits.append((str(p), needle))
    return hits


def ws_hello(
    ws: WsClient,
    client_version: str = "1.0.1",
    audio: bool = True,
    camera_consent: bool = False,
    esp32: bool = False,
    timeout: float = 3.0,
) -> Dict[str, Any]:
    ws.send_json(
        {
            "type": "hello",
            "client_version": client_version,
            "capabilities": {
                "audio": audio,
                "camera_consent": camera_consent,
                "esp32": esp32,
            },
        }
    )
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        msg = ws.recv_json(timeout=max(0.2, deadline - time.monotonic()))
        if isinstance(msg, dict) and msg.get("type") == "ready":
            return msg
    raise TimeoutError("Did not receive WS ready frame")


def ws_collect_turn(
    ws: WsClient,
    text: str,
    session_id: str = "e2e-s1",
    timeout: float = 10.0,
    send_speech_done: bool = True,
) -> List[Dict[str, Any]]:
    ws.send_json({"type": "user_text", "text": text, "session_id": session_id})
    frames: List[Dict[str, Any]] = []
    deadline = time.monotonic() + timeout
    turn_id: Optional[str] = None
    while time.monotonic() < deadline:
        try:
            msg = ws.recv_json(timeout=min(1.0, max(0.1, deadline - time.monotonic())))
        except WsTimeoutError:
            continue
        if isinstance(msg, dict):
            frames.append(msg)
            if msg.get("turn_id") and turn_id is None:
                turn_id = str(msg["turn_id"])
            if msg.get("type") in ("ai_end", "error"):
                break
    if send_speech_done and turn_id is not None:
        ws.send_json({"type": "speech_done", "turn_id": turn_id})
    return frames


def ws_drain_quiet(ws: WsClient, duration: float = 1.0) -> List[Dict[str, Any]]:
    frames: List[Dict[str, Any]] = []
    deadline = time.monotonic() + duration
    while time.monotonic() < deadline:
        try:
            msg = ws.recv_json(timeout=min(0.25, max(0.05, deadline - time.monotonic())))
            if isinstance(msg, dict):
                frames.append(msg)
        except WsTimeoutError:
            continue
    return frames
