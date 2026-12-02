# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parents[1]

a = Analysis(
    [str(ROOT / "lisa_launcher.py")],
    pathex=[str(ROOT), str(ROOT / "shared")],
    binaries=[],
    datas=[
        (str(ROOT / "lisa_client" / "web"), "lisa_client/web"),
        (str(ROOT / "lisa_client" / "ui" / "assets"), "lisa_client/ui/assets"),
        (str(ROOT / "assets" / "icon"), "assets/icon"),
        (str(ROOT / "no-cost-ai" / "README.md"), "no-cost-ai"),
    ],
    hiddenimports=[
        "uvicorn.logging",
        "uvicorn.loops.auto",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.lifespan.on",
        "lisa_server",
        "lisa_server.main",
        "lisa_server.http_pool",
        "lisa_server.brain.registry",
        "lisa_server.brain.no_cost_ai",
        "lisa_server.brain.kitty_corp",
        "lisa_server.brain.kitty_ai",
        "lisa_server.voice.amika_voice",
        "lisa_protocol",
    ],
    excludes=["tkinter", "matplotlib", "pytest"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="LISA",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(ROOT / "assets" / "icon" / "lisa.icns"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="LISA",
)

app = BUNDLE(
    coll,
    name="LISA.app",
    icon=str(ROOT / "assets" / "icon" / "lisa.icns"),
    bundle_identifier="com.kittycorp.lisa",
    info_plist={
        "CFBundleDisplayName": "LISA V1.0.2",
        "CFBundleShortVersionString": "1.0.2",
        "CFBundleVersion": "3",
        "NSHighResolutionCapable": True,
        "NSMicrophoneUsageDescription": "LISA uses your microphone when Mic or PTT is active.",
    },
)
