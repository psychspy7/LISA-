"""Cross-platform self-updater & verified GitHub Release downloader for LISA (Windows, macOS & Android)."""
from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
from typing import Any
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

GITHUB_REPO = "psychspy7/LISA-"
GITHUB_LATEST_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
TRUSTED_RELEASE_HOSTS: frozenset[str] = frozenset(
    {
        "github.com",
        "api.github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "github-releases.githubusercontent.com",
        "codeload.github.com",
    }
)
MAX_UPDATE_BYTES = 700 * 1024 * 1024  # 700 MiB safety cap


def parse_semver(version: str | None) -> tuple[int, int, int]:
    """Parse 'v1.0.2' or '1.0.2-beta' into numeric (major, minor, patch)."""
    raw = str(version or "").strip().lstrip("vV")
    core = re.split(r"[-+]", raw, maxsplit=1)[0]
    parts = [int(p) if p.isdigit() else 0 for p in core.split(".")]
    while len(parts) < 3:
        parts.append(0)
    return (parts[0], parts[1], parts[2])


def is_newer_version(candidate: str | None, current: str | None) -> bool:
    """Return True strictly when candidate semantic version is newer than current."""
    return parse_semver(candidate) > parse_semver(current)


def detect_desktop_platform() -> str:
    if sys.platform == "darwin":
        return "macos"
    if sys.platform == "win32":
        return "windows"
    return "linux"


def is_trusted_release_url(url: str | None) -> bool:
    """Restrict updater downloads strictly to HTTPS GitHub Release hosts."""
    if not isinstance(url, str) or not url.strip():
        return False
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    host = (parsed.hostname or "").lower()
    if host in TRUSTED_RELEASE_HOSTS:
        return True
    return host.endswith(".githubusercontent.com")


def parse_sha256sums(text: str | None) -> dict[str, str]:
    """Parse standard GNU `sha256sum` manifest text into `{filename: hex_digest}`."""
    out: dict[str, str] = {}
    if not text:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", line)
        if m:
            out[Path(m.group(2).strip()).name] = m.group(1).lower()
    return out


def select_platform_asset(
    assets: list[dict[str, Any]],
    *,
    platform_name: str,
    android_variant: str = "release",
) -> dict[str, Any] | None:
    """Select the safest installable release asset for windows/macos/android."""
    plat = platform_name.lower()
    named = [a for a in assets if isinstance(a, dict) and a.get("name") and a.get("browser_download_url")]
    if plat == "windows":
        for a in named:
            n = str(a["name"]).lower()
            if n.endswith("-win64.exe") or n.endswith(".exe"):
                return a
    elif plat == "macos":
        for a in named:
            n = str(a["name"]).lower()
            if n.endswith("-macos.zip") or n.endswith(".dmg"):
                return a
    elif plat == "android":
        apks = [
            a for a in named
            if str(a["name"]).lower().endswith(".apk") and "unsigned" not in str(a["name"]).lower()
        ]
        if android_variant == "debug":
            for a in apks:
                if "debug" in str(a["name"]).lower():
                    return a
        for a in apks:
            n = str(a["name"]).lower()
            if "debug" not in n:
                return a
        return apks[0] if apks else None
    return None


def check_github_release(
    *,
    current_version: str,
    platform_name: str | None = None,
    android_variant: str = "release",
    repo: str = GITHUB_REPO,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Query GitHub latest release API and compare against current running version."""
    target_plat = (platform_name or detect_desktop_platform()).lower()
    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"LISA-Updater/{current_version}",
    }
    with httpx.Client(timeout=12.0, follow_redirects=True, transport=transport) as client:
        resp = client.get(api_url, headers=headers)
        resp.raise_for_status()
        rel = resp.json()

        tag = str(rel.get("tag_name") or "").strip()
        latest_ver = tag.lstrip("vV") or str(current_version)
        assets = rel.get("assets") or []
        asset = select_platform_asset(assets, platform_name=target_plat, android_variant=android_variant)

        sha_map: dict[str, str] = {}
        sha_asset = next((a for a in assets if str(a.get("name") or "") == "SHA256SUMS.txt"), None)
        if sha_asset and is_trusted_release_url(sha_asset.get("browser_download_url")):
            try:
                sresp = client.get(str(sha_asset["browser_download_url"]), headers={"User-Agent": headers["User-Agent"]})
                if sresp.status_code == 200:
                    sha_map = parse_sha256sums(sresp.text)
            except Exception:
                pass

    dl_url = str(asset["browser_download_url"]) if asset else str(rel.get("html_url") or "")
    asset_name = str(asset["name"]) if asset else ""
    expected_sha = sha_map.get(asset_name, "")
    update_available = is_newer_version(latest_ver, current_version)
    can_self_update = bool(
        update_available and asset and is_trusted_release_url(dl_url) and target_plat in ("windows", "macos", "android")
    )
    return {
        "current_version": str(current_version),
        "latest_version": latest_ver,
        "tag": tag or f"v{latest_ver}",
        "update_available": update_available,
        "platform": target_plat,
        "asset_name": asset_name,
        "asset_size": int(asset.get("size") or 0) if asset else 0,
        "download_url": dl_url,
        "sha256": expected_sha,
        "release_url": str(rel.get("html_url") or f"https://github.com/{repo}/releases/latest"),
        "release_notes": str(rel.get("body") or "").strip()[:1200],
        "published_at": str(rel.get("published_at") or ""),
        "can_self_update": can_self_update,
    }


def download_and_verify_asset(
    *,
    download_url: str,
    dest_dir: Path,
    filename: str = "",
    expected_sha256: str = "",
    transport: httpx.BaseTransport | None = None,
) -> Path:
    """Stream update package from a trusted GitHub HTTPS URL and verify SHA-256."""
    if not is_trusted_release_url(download_url):
        raise ValueError("Untrusted download URL; only official GitHub HTTPS release assets are allowed.")

    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    raw_name = Path(filename or urlparse(download_url).path).name or "lisa-update.bin"
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", raw_name)
    part_path = dest_dir / f"{safe_name}.part"
    final_path = dest_dir / safe_name

    hasher = hashlib.sha256()
    total_bytes = 0
    headers = {"User-Agent": "LISA-Updater/1.0"}

    try:
        with httpx.Client(timeout=120.0, follow_redirects=True, transport=transport) as client:
            with client.stream("GET", download_url, headers=headers) as resp:
                resp.raise_for_status()
                if not is_trusted_release_url(str(resp.url)):
                    raise ValueError(f"Redirected to untrusted host: {resp.url}")
                with part_path.open("wb") as out:
                    for chunk in resp.iter_bytes(chunk_size=65536):
                        if not chunk:
                            continue
                        total_bytes += len(chunk)
                        if total_bytes > MAX_UPDATE_BYTES:
                            raise ValueError("Update artifact exceeds safety size limit.")
                        hasher.update(chunk)
                        out.write(chunk)

        actual_sha = hasher.hexdigest().lower()
        clean_expected = expected_sha256.strip().lower()
        if clean_expected and actual_sha != clean_expected:
            raise ValueError(f"SHA-256 verification failed (expected {clean_expected}, got {actual_sha}).")

        if final_path.exists():
            final_path.unlink()
        part_path.replace(final_path)
        return final_path
    except Exception:
        part_path.unlink(missing_ok=True)
        raise


def _current_macos_app_bundle() -> Path | None:
    exe = Path(sys.executable).resolve()
    for p in exe.parents:
        if p.name.endswith(".app") and (p / "Contents").is_dir():
            return p
    return None


def apply_desktop_update(downloaded_path: Path, *, work_dir: Path, pid: int | None = None) -> dict[str, Any]:
    """Apply downloaded update cleanly for frozen apps, or reveal installer when running from source."""
    downloaded_path = Path(downloaded_path).resolve()
    work_dir = Path(work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    proc_pid = int(pid if pid is not None else os.getpid())

    if sys.platform == "win32":
        if getattr(sys, "frozen", False):
            current_exe = Path(sys.executable).resolve()
            script_path = work_dir / "apply_update.ps1"
            script_path.write_text(
                "\n".join(
                    [
                        "param([int]$TargetPid, [string]$NewExe, [string]$CurrentExe)",
                        "for ($i = 0; $i -lt 40; $i++) {",
                        "  if (!(Get-Process -Id $TargetPid -ErrorAction SilentlyContinue)) { break }",
                        "  Start-Sleep -Milliseconds 500",
                        "}",
                        "$backup = \"$CurrentExe.bak\"",
                        "try { Copy-Item -LiteralPath $CurrentExe -Destination $backup -Force } catch {}",
                        "try {",
                        "  Move-Item -LiteralPath $NewExe -Destination $CurrentExe -Force",
                        "  Remove-Item -LiteralPath $backup -Force -ErrorAction SilentlyContinue",
                        "} catch {",
                        "  if (Test-Path -LiteralPath $backup) { Copy-Item -LiteralPath $backup -Destination $CurrentExe -Force }",
                        "  Start-Process -FilePath $NewExe",
                        "  exit 0",
                        "}",
                        "Start-Process -FilePath $CurrentExe",
                    ]
                ),
                encoding="utf-8",
            )
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
            subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-WindowStyle",
                    "Hidden",
                    "-File",
                    str(script_path),
                    "-TargetPid",
                    str(proc_pid),
                    "-NewExe",
                    str(downloaded_path),
                    "-CurrentExe",
                    str(current_exe),
                ],
                creationflags=creationflags,
                close_fds=True,
            )
            threading.Timer(0.6, lambda: os._exit(0)).start()
            return {"ok": True, "mode": "restarting", "path": str(current_exe)}

        subprocess.Popen(["explorer.exe", f"/select,{downloaded_path}"])
        return {"ok": True, "mode": "downloaded", "path": str(downloaded_path)}

    if sys.platform == "darwin":
        unpacked = work_dir / "unpacked"
        if unpacked.exists():
            shutil.rmtree(unpacked, ignore_errors=True)
        unpacked.mkdir(parents=True, exist_ok=True)
        if downloaded_path.suffix.lower() == ".zip":
            subprocess.run(["ditto", "-x", "-k", str(downloaded_path), str(unpacked)], check=True)
        apps = list(unpacked.glob("*.app")) + list(unpacked.glob("*/*.app"))
        new_app = apps[0] if apps else downloaded_path
        cur_bundle = _current_macos_app_bundle()

        if cur_bundle is not None and new_app.suffix == ".app":
            script_path = work_dir / "apply_update.sh"
            script_path.write_text(
                "\n".join(
                    [
                        "#!/usr/bin/env bash",
                        "set -e",
                        f"TARGET_PID={proc_pid}",
                        "for i in $(seq 1 40); do kill -0 $TARGET_PID 2>/dev/null || break; sleep 0.5; done",
                        f'rm -rf "{cur_bundle}.bak"',
                        f'mv "{cur_bundle}" "{cur_bundle}.bak" || true',
                        f'cp -R "{new_app}" "{cur_bundle}"',
                        f'xattr -dr com.apple.quarantine "{cur_bundle}" 2>/dev/null || true',
                        f'open -n "{cur_bundle}"',
                    ]
                ),
                encoding="utf-8",
            )
            os.chmod(script_path, 0o755)
            subprocess.Popen(["/bin/bash", str(script_path)], start_new_session=True)
            threading.Timer(0.6, lambda: os._exit(0)).start()
            return {"ok": True, "mode": "restarting", "path": str(cur_bundle)}

        subprocess.Popen(["open", "-R", str(new_app)])
        return {"ok": True, "mode": "downloaded", "path": str(new_app)}

    return {"ok": True, "mode": "downloaded", "path": str(downloaded_path)}
