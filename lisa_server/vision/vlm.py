"""Strict JPEG header/size validation for consent-gated `/ws/v1/vlm_feed`."""
from __future__ import annotations

MAX_VLM_FRAME_BYTES = 5 * 1024 * 1024  # 5 MiB hard ceiling


def validate_jpeg_frame(data: bytes) -> tuple[bool, str]:
    """Validate ephemeral JPEG frame in memory without persisting anything to disk."""
    if not isinstance(data, (bytes, bytearray)) or len(data) < 4:
        return False, "Empty or truncated image frame"
    if len(data) > MAX_VLM_FRAME_BYTES:
        return False, "Image frame exceeds 5 MiB limit"
    if not (data[0] == 0xFF and data[1] == 0xD8 and data[2] == 0xFF):
        return False, "Invalid JPEG SOI header"
    return True, "ok"
