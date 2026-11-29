"""Helper to check, verify, and configure Amika-style GPT-SoVITS voice for LISA.

Reads/verifies an existing local OpenAmika (`vendor/tts-engine`) or GPT-SoVITS
server with the `MekaHime_Amika` speaker pack on port 8002 (Socket.IO) or
port 9880 (HTTP), or prints exact one-command setup steps.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
import urllib.request


DEFAULT_CANDIDATES = (
    Path.home() / "Downloads" / "OpenAmika" / "vendor" / "tts-engine",
    Path(__file__).resolve().parents[1] / "vendor" / "tts-engine",
)


def check_local_engine() -> Path | None:
    for p in DEFAULT_CANDIDATES:
        if (p / "main.py").is_file() or (p / "api_v2.py").is_file():
            return p
    return None


def ping_tts(url: str) -> bool:
    for probe in (f"{url.rstrip('/')}/ping", f"{url.rstrip('/')}/api/health"):
        try:
            with urllib.request.urlopen(probe, timeout=1.5) as resp:
                if resp.status < 500:
                    return True
        except Exception:
            continue
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Check or configure Amika GPT-SoVITS voice for LISA.")
    parser.add_argument("--url", default="http://127.0.0.1:8002", help="GPT-SoVITS / OpenAmika tts-engine URL")
    args = parser.parse_args()

    live = ping_tts(args.url)
    print(f"GPT-SoVITS endpoint {args.url}: {'ONLINE' if live else 'OFFLINE'}")
    engine_dir = check_local_engine()
    if engine_dir:
        speaker_dir = engine_dir / "Speakers" / "MekaHime_Amika"
        print(f"Found local engine: {engine_dir}")
        print(f"MekaHime_Amika speaker folder present: {speaker_dir.is_dir()}")
    else:
        print(
            "No local OpenAmika tts-engine directory detected.\n"
            "To run MekaHime_Amika locally (requires ~2.5 GB VRAM or --cpu):\n"
            "  1. Clone https://github.com/zeekk0/OpenAmika\n"
            "  2. Run: python scripts/setup_tts.py --accept-voice-license  (or add --cpu)\n"
            "  3. Start: vendor\\tts-engine\\.venv\\Scripts\\python.exe vendor\\tts-engine\\main.py --port 8002 --character MekaHime_Amika\n"
            "  4. In LISA Settings -> Speaking (TTS), select 'Amika GPT-SoVITS (V1)' and click 'Test Voice'."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
