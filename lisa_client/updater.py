"""Client re-export of LISA's cross-platform verified self-updater."""
from __future__ import annotations

from lisa_protocol.updater import (  # noqa: F401
    GITHUB_LATEST_API,
    GITHUB_REPO,
    MAX_UPDATE_BYTES,
    TRUSTED_RELEASE_HOSTS,
    apply_desktop_update,
    check_github_release,
    detect_desktop_platform,
    download_and_verify_asset,
    is_newer_version,
    is_trusted_release_url,
    parse_semver,
    parse_sha256sums,
    select_platform_asset,
)
