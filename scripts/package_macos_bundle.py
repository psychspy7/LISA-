"""Create portable macOS LISA.app source bundle structure cleanly on any OS.

Produces dist/macos/LISA.app/Contents/{Info.plist,Resources/lisa.icns,MacOS/LISA}
plus bundled application sources so macOS users can run directly with Python 3.13
or freeze natively via packaging/macos/build_macos_app.sh.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "dist" / "macos" / "LISA.app"


def stage_macos_bundle() -> Path:
    if APP_DIR.exists():
        shutil.rmtree(APP_DIR)
    contents = APP_DIR / "Contents"
    macos_bin = contents / "MacOS"
    resources = contents / "Resources"
    app_src = resources / "app"
    macos_bin.mkdir(parents=True, exist_ok=True)
    app_src.mkdir(parents=True, exist_ok=True)

    shutil.copy2(ROOT / "packaging" / "macos" / "Info.plist", contents / "Info.plist")
    shutil.copy2(ROOT / "assets" / "icon" / "lisa.icns", resources / "lisa.icns")

    shutil.copy2(ROOT / "lisa_launcher.py", app_src / "lisa_launcher.py")
    shutil.copy2(ROOT / "pyproject.toml", app_src / "pyproject.toml")
    for rel in ("lisa_client", "lisa_server", "shared"):
        shutil.copytree(
            ROOT / rel,
            app_src / rel,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.db"),
        )

    launcher = macos_bin / "LISA"
    launcher.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "DIR=\"$(cd \"$(dirname \"$0\")/../Resources/app\" && pwd)\"\n"
        "export PYTHONPATH=\"$DIR:$DIR/shared:${PYTHONPATH:-}\"\n"
        "exec python3 \"$DIR/lisa_launcher.py\" \"$@\"\n",
        encoding="utf-8",
        newline="\n",
    )
    try:
        os.chmod(launcher, 0o755)
    except OSError:
        pass
    print(f"Staged macOS .app bundle at: {APP_DIR}")
    return APP_DIR


if __name__ == "__main__":
    stage_macos_bundle()
