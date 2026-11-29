"""Client-only configuration loader/saver with corruption recovery & zero-secret enforcement."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from lisa_protocol.config import ClientConfig

logger = logging.getLogger(__name__)


def default_client_data_dir() -> Path:
    return Path.home() / ".lisa_client"


def load_client_config(data_dir: Path | None = None, *, backend_url_override: str | None = None) -> ClientConfig:
    """Load ClientConfig from `<data_dir>/config.json`, falling back safely on corruption."""
    root = Path(data_dir or default_client_data_dir())
    root.mkdir(parents=True, exist_ok=True)
    raw_data: dict[str, Any] = {}

    for candidate in (root / "config.json", root / "config" / "config.json"):
        if candidate.is_file():
            try:
                parsed = json.loads(candidate.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    raw_data = parsed
                    break
            except Exception as exc:
                logger.warning("Corrupt client config %s (%s); recovering with defaults.", candidate, exc)

    if backend_url_override:
        raw_data["backend_url"] = backend_url_override

    try:
        return ClientConfig(**raw_data)
    except Exception as exc:
        logger.warning("Invalid client config fields (%s); falling back to safe defaults.", exc)
        if backend_url_override:
            try:
                return ClientConfig(backend_url=backend_url_override)
            except Exception:
                pass
        return ClientConfig()


def save_client_config(cfg: ClientConfig, data_dir: Path | None = None) -> Path:
    """Persist validated non-secret ClientConfig atomically."""
    root = Path(data_dir or default_client_data_dir())
    root.mkdir(parents=True, exist_ok=True)
    target = root / "config.json"
    tmp = target.with_suffix(".tmp")
    tmp.write_text(cfg.model_dump_json(indent=2), encoding="utf-8")
    tmp.replace(target)
    return target
