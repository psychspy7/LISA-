"""Unit and FastAPI integration tests for LISA cross-platform self-updater."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from fastapi.testclient import TestClient
import httpx
import pytest

from lisa_client.updater import (
    check_github_release,
    download_and_verify_asset,
    is_newer_version,
    is_trusted_release_url,
    parse_sha256sums,
    select_platform_asset,
)
from lisa_server.main import create_app


def test_semver_and_trusted_url_security() -> None:
    assert is_newer_version("v1.0.3", "1.0.2") is True
    assert is_newer_version("1.0.2", "1.0.2") is False
    assert is_newer_version("1.0.1", "1.0.2") is False

    assert is_trusted_release_url("https://github.com/psychspy7/LISA-/releases/download/v1.0.2/LISA-V1.0.2-win64.exe") is True
    assert is_trusted_release_url("https://objects.githubusercontent.com/github-production-release-asset/123") is True
    assert is_trusted_release_url("http://github.com/psychspy7/LISA-/releases") is False
    assert is_trusted_release_url("https://evil.example.com/payload.exe") is False
    assert is_trusted_release_url("https://user:pass@github.com/file.exe") is False


def test_select_platform_asset_avoids_unsigned_apks() -> None:
    assets = [
        {"name": "LISA-V1.0.2-win64.exe", "browser_download_url": "https://github.com/psychspy7/LISA-/releases/download/v1.0.2/LISA-V1.0.2-win64.exe", "size": 100},
        {"name": "LISA-V1.0.2-release-unsigned.apk", "browser_download_url": "https://github.com/psychspy7/LISA-/releases/download/v1.0.2/LISA-V1.0.2-release-unsigned.apk", "size": 100},
        {"name": "LISA-V1.0.2-android.apk", "browser_download_url": "https://github.com/psychspy7/LISA-/releases/download/v1.0.2/LISA-V1.0.2-android.apk", "size": 100},
        {"name": "LISA-V1.0.2-debug.apk", "browser_download_url": "https://github.com/psychspy7/LISA-/releases/download/v1.0.2/LISA-V1.0.2-debug.apk", "size": 100},
        {"name": "LISA-V1.0.2-macos.zip", "browser_download_url": "https://github.com/psychspy7/LISA-/releases/download/v1.0.2/LISA-V1.0.2-macos.zip", "size": 100},
    ]
    assert select_platform_asset(assets, platform_name="windows")["name"] == "LISA-V1.0.2-win64.exe"
    assert select_platform_asset(assets, platform_name="macos")["name"] == "LISA-V1.0.2-macos.zip"
    assert select_platform_asset(assets, platform_name="android", android_variant="release")["name"] == "LISA-V1.0.2-android.apk"
    assert select_platform_asset(assets, platform_name="android", android_variant="debug")["name"] == "LISA-V1.0.2-debug.apk"


def test_github_release_check_and_sha256_verified_download(tmp_path: Path) -> None:
    payload = b"LISA-VERIFIED-BINARY-BYTES"
    good_sha = hashlib.sha256(payload).hexdigest()
    sums_text = f"{good_sha}  LISA-V1.0.3-win64.exe\n"

    def handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if u.endswith("/releases/latest"):
            return httpx.Response(
                200,
                json={
                    "tag_name": "v1.0.3",
                    "html_url": "https://github.com/psychspy7/LISA-/releases/tag/v1.0.3",
                    "body": "Bug fixes and updater improvements.",
                    "published_at": "2026-12-01T00:00:00Z",
                    "assets": [
                        {
                            "name": "LISA-V1.0.3-win64.exe",
                            "size": len(payload),
                            "browser_download_url": "https://github.com/psychspy7/LISA-/releases/download/v1.0.3/LISA-V1.0.3-win64.exe",
                        },
                        {
                            "name": "SHA256SUMS.txt",
                            "size": len(sums_text),
                            "browser_download_url": "https://github.com/psychspy7/LISA-/releases/download/v1.0.3/SHA256SUMS.txt",
                        },
                    ],
                },
            )
        if u.endswith("SHA256SUMS.txt"):
            return httpx.Response(200, text=sums_text)
        if u.endswith("LISA-V1.0.3-win64.exe"):
            return httpx.Response(200, content=payload)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    info = check_github_release(current_version="1.0.2", platform_name="windows", transport=transport)
    assert info["update_available"] is True
    assert info["latest_version"] == "1.0.3"
    assert info["sha256"] == good_sha
    assert parse_sha256sums(sums_text)["LISA-V1.0.3-win64.exe"] == good_sha

    downloaded = download_and_verify_asset(
        download_url=info["download_url"],
        dest_dir=tmp_path / "updates",
        filename=info["asset_name"],
        expected_sha256=info["sha256"],
        transport=transport,
    )
    assert downloaded.is_file()
    assert downloaded.read_bytes() == payload

    with pytest.raises(ValueError, match="SHA-256 verification failed"):
        download_and_verify_asset(
            download_url=info["download_url"],
            dest_dir=tmp_path / "updates_bad",
            filename="bad.exe",
            expected_sha256="0" * 64,
            transport=transport,
        )


def test_server_update_install_rejects_untrusted_urls(tmp_path: Path) -> None:
    app = create_app(data_dir=tmp_path)
    with TestClient(app) as client:
        tok = client.post("/api/v1/auth/login", json={"role": "visitor"}).json()["token"]
        bad = client.post(
            "/api/v1/update/install",
            headers={"Authorization": f"Bearer {tok}"},
            json={"download_url": "https://evil.example.org/malware.exe"},
        )
        assert bad.status_code == 422
