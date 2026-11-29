"""Generate multi-platform flagship LISA V1.0 icons (.ico, .icns, .png, Android mipmaps).

Uses assets/icon/lisa-v1-master.png to produce:
- Windows multi-res .ico (lisa_client/ui/assets/lisa.ico + lisa_client/web/favicon.ico)
- Web / splash PNG (lisa_client/web/assets/lisa-icon-256.png)
- Apple .icns (assets/icon/lisa.icns)
- macOS PNG sizes & Android mipmap-* ic_launcher.png + ic_launcher_round.png
"""
from __future__ import annotations

import io
from pathlib import Path
import struct
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
MASTER = ROOT / "assets" / "icon" / "lisa-v1-master.png"


def make_squircle(img: Image.Image, size: int, radius_ratio: float = 0.22) -> Image.Image:
    resized = img.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    r = max(2, int(round(size * radius_ratio)))
    draw.rounded_rectangle((0, 0, size - 1, size - 1), radius=r, fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(resized, (0, 0), mask)
    return out


def make_circle(img: Image.Image, size: int) -> Image.Image:
    resized = img.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    draw.ellipse((0, 0, size - 1, size - 1), fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(resized, (0, 0), mask)
    return out


def build_icns(master: Image.Image, out_path: Path) -> None:
    """Write a valid Apple .icns file using modern PNG icon chunks."""
    # ic07=128, ic08=256, ic09=512, ic10=1024, ic11=64, ic12=128 (retina), ic13=256, ic14=512
    chunk_specs = [
        (b"ic07", 128),
        (b"ic08", 256),
        (b"ic09", 512),
        (b"ic10", 1024),
    ]
    chunks: list[bytes] = []
    for ostype, size in chunk_specs:
        sq = make_squircle(master, size, radius_ratio=0.225)
        buf = io.BytesIO()
        sq.save(buf, format="PNG")
        png_data = buf.getvalue()
        chunks.append(ostype + struct.pack(">I", 8 + len(png_data)) + png_data)
    body = b"".join(chunks)
    header = b"icns" + struct.pack(">I", 8 + len(body))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(header + body)


def build_all() -> None:
    if not MASTER.is_file():
        raise FileNotFoundError(f"Master icon missing: {MASTER}")
    master = Image.open(MASTER).convert("RGBA")

    # 1. Standard squircle PNGs for docs, README, Electron/macOS/Linux
    for sz in (1024, 512, 256, 128):
        sq = make_squircle(master, sz, radius_ratio=0.22)
        sq.save(ROOT / "assets" / "icon" / f"lisa-v1-{sz}.png")

    # 2. Windows multi-resolution .ico & web favicon
    ico_base = make_squircle(master, 256, radius_ratio=0.18)
    for ico_dest in (
        ROOT / "lisa_client" / "ui" / "assets" / "lisa.ico",
        ROOT / "lisa_client" / "web" / "favicon.ico",
    ):
        ico_dest.parent.mkdir(parents=True, exist_ok=True)
        ico_base.save(
            ico_dest,
            format="ICO",
            sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)],
        )

    # 3. Web splash icon
    splash_icon = make_squircle(master, 256, radius_ratio=0.22)
    splash_icon_dest = ROOT / "lisa_client" / "web" / "assets" / "lisa-icon-256.png"
    splash_icon_dest.parent.mkdir(parents=True, exist_ok=True)
    splash_icon.save(splash_icon_dest)

    # 4. Apple .icns for macOS .app bundle
    build_icns(master, ROOT / "assets" / "icon" / "lisa.icns")

    # 5. Android launcher mipmaps
    android_res = ROOT / "packaging" / "android" / "app" / "src" / "main" / "res"
    mipmaps = {
        "mipmap-mdpi": 48,
        "mipmap-hdpi": 72,
        "mipmap-xhdpi": 96,
        "mipmap-xxhdpi": 144,
        "mipmap-xxxhdpi": 192,
    }
    for folder, px in mipmaps.items():
        d = android_res / folder
        d.mkdir(parents=True, exist_ok=True)
        make_squircle(master, px, radius_ratio=0.22).save(d / "ic_launcher.png")
        make_circle(master, px).save(d / "ic_launcher_round.png")

    print("Generated LISA V1.0 icons (.ico, .icns, .png, Android mipmaps).")


if __name__ == "__main__":
    build_all()
