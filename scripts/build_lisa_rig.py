"""Build LISA's multi-part articulated PixiJS 2D puppet rig from approved artwork.

Preserves LISA's exact visual identity (long wavy burgundy hair, crimson eyes,
black ribbed crop top with 4 buttons, layered pleated black skirt with buckle belt,
cross necklace & earrings) while decomposing the artwork into cleanly matted,
zero-fringe RGBA sprites with anatomical pivot joints in `rig.json`.

Usage:
    python scripts/build_lisa_rig.py
    python scripts/build_lisa_rig.py --ref-dir <dir> --out <dir>
"""
from __future__ import annotations

import argparse
from collections import deque
import json
from pathlib import Path
import sys
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

DEFAULT_REF_DIR = Path(r"C:\Users\HP\Downloads\LISA AI\assets\suite\references")
DEFAULT_OUT_DIR = Path(__file__).resolve().parents[1] / "lisa_client" / "web" / "assets" / "lisa"

CANVAS_W = 960
CANVAS_H = 1260
REQUIRED_REFS = (
    "lisa-standing-approved.png",
    "lisa-expressions.png",
    "lisa-orthographic-turnaround.png",
)


def _zero_transparent_rgb(arr: np.ndarray) -> np.ndarray:
    arr[arr[:, :, 3] == 0, :3] = 0
    return arr


def _remove_light_studio_bg(im: Image.Image) -> Image.Image:
    """Flood-remove uniform light gray studio backdrop with zero edge fringe."""
    rgba = im.convert("RGBA")
    arr = np.array(rgba, dtype=np.uint8)
    h, w = arr.shape[:2]
    rgb = arr[:, :, :3].astype(np.int16)
    lum = rgb.mean(axis=2)
    chroma = rgb.max(axis=2) - rgb.min(axis=2)
    bg_cand = (lum > 192) & (chroma < 24)

    vis = np.zeros((h, w), dtype=bool)
    q: deque[tuple[int, int]] = deque()
    for x in range(w):
        for y in (0, h - 1):
            if bg_cand[y, x] and not vis[y, x]:
                vis[y, x] = True
                q.append((y, x))
    for y in range(h):
        for x in (0, w - 1):
            if bg_cand[y, x] and not vis[y, x]:
                vis[y, x] = True
                q.append((y, x))
    while q:
        cy, cx = q.popleft()
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            ny, nx = cy + dy, cx + dx
            if 0 <= ny < h and 0 <= nx < w and not vis[ny, nx] and bg_cand[ny, nx]:
                vis[ny, nx] = True
                q.append((ny, nx))

    alpha = np.where(vis, 0, 255).astype(np.uint8)
    soft = np.array(Image.fromarray(alpha, mode="L").filter(ImageFilter.GaussianBlur(radius=0.6)))
    arr[:, :, 3] = np.where(vis, 0, np.maximum(soft, 210))
    arr[vis, 3] = 0
    # Clear tiny enclosed light gray pockets outside face skin
    inner_face = np.zeros((h, w), dtype=bool)
    inner_face[int(h * 0.22) : int(h * 0.62), int(w * 0.28) : int(w * 0.72)] = True
    pocket = (arr[:, :, 3] > 0) & (~inner_face) & (lum > 196) & (chroma < 18)
    arr[pocket, 3] = 0
    _zero_transparent_rgb(arr)
    return Image.fromarray(arr, mode="RGBA")


def _decontaminate_edges(im: Image.Image) -> Image.Image:
    """Ensure clean RGBA borders & zero green/cyan edge spill."""
    arr = np.array(im.convert("RGBA"), dtype=np.int16)
    a = arr[:, :, 3]
    edge = (a >= 1) & (a <= 240)
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    # Clamp any accidental cool/cyan tint on semi-transparent borders toward neutral/warm
    spill = edge & ((g > r + 25) | (b > r + 25))
    arr[:, :, 1] = np.where(spill, np.minimum(g, r + 10), g)
    arr[:, :, 2] = np.where(spill, np.minimum(b, r + 8), b)
    out = np.clip(arr, 0, 255).astype(np.uint8)
    # Zero corners & outer 1px border to guarantee corners <= 5 alpha
    out[0, :, 3] = 0
    out[-1, :, 3] = 0
    out[:, 0, 3] = 0
    out[:, -1, 3] = 0
    _zero_transparent_rgb(out)
    return Image.fromarray(out, mode="RGBA")


def _crop_part(
    canvas_arr: np.ndarray,
    mask: np.ndarray,
    pivot_canvas: tuple[float, float],
    pad: int = 8,
    feather_mask: np.ndarray | None = None,
) -> tuple[Image.Image, dict[str, Any]]:
    """Extract masked region with transparent padding and return PIL image + placement metadata."""
    part = canvas_arr.copy()
    alpha_f = (part[:, :, 3].astype(np.float32) / 255.0) * mask.astype(np.float32)
    if feather_mask is not None:
        alpha_f *= feather_mask
    part[:, :, 3] = np.clip(np.round(alpha_f * 255.0), 0, 255).astype(np.uint8)
    _zero_transparent_rgb(part)

    ys, xs = np.where(part[:, :, 3] > 2)
    if len(xs) == 0:
        raise ValueError("Empty part mask encountered while building LISA rig.")

    x0 = max(0, int(xs.min()) - pad)
    y0 = max(0, int(ys.min()) - pad)
    x1 = min(part.shape[1], int(xs.max()) + pad + 1)
    y1 = min(part.shape[0], int(ys.max()) + pad + 1)

    cropped = part[y0:y1, x0:x1]
    img = _decontaminate_edges(Image.fromarray(cropped, mode="RGBA"))
    meta = {
        "x": round(pivot_canvas[0], 2),
        "y": round(pivot_canvas[1], 2),
        "width": img.width,
        "height": img.height,
        "pivotX": round(pivot_canvas[0] - x0, 2),
        "pivotY": round(pivot_canvas[1] - y0, 2),
        "box": [x0, y0, x1, y1],
    }
    return img, meta


def _ellipse_mask(h: int, w: int, cx: float, cy: float, rx: float, ry: float, blur: float = 0.0) -> np.ndarray:
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    d = np.sqrt(((xx - cx) / max(1.0, rx)) ** 2 + ((yy - cy) / max(1.0, ry)) ** 2)
    m = np.clip(1.0 - np.maximum(0.0, d - 0.85) / 0.15, 0.0, 1.0)
    if blur > 0:
        img_m = Image.fromarray((m * 255).astype(np.uint8), mode="L").filter(ImageFilter.GaussianBlur(blur))
        m = np.asarray(img_m, dtype=np.float32) / 255.0
    return m


def _soft_band_mask(mask_bool: np.ndarray, radius: float = 2.0) -> np.ndarray:
    m = Image.fromarray(np.where(mask_bool, 255, 0).astype(np.uint8), mode="L")
    if radius > 0:
        m = m.filter(ImageFilter.GaussianBlur(radius))
    return np.asarray(m, dtype=np.float32) / 255.0


def _detect_standing_eyes(arr: np.ndarray) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float]]:
    """Detect left iris, right iris, and mouth center in placed 960x1260 canvas."""
    r = arr[:, :, 0].astype(int)
    g = arr[:, :, 1].astype(int)
    b = arr[:, :, 2].astype(int)
    a = arr[:, :, 3]
    # Search strict interior face box for crimson irises (excludes red hair & upper brows)
    iris = (a > 128) & (r > 105) & (g < 80) & (b < 80) & ((r - g) > 35)
    roi = iris[211:242, 434:526]
    mid = roi.shape[1] // 2
    lx, ly = 442.0, 220.0
    rx, ry = 516.0, 217.0
    if roi[:, : mid - 8].any():
        lys, lxs = np.where(roi[:, : mid - 8])
        lx = 434.0 + float(lxs.mean())
        ly = 211.0 + float(lys.mean())
    if roi[:, mid + 8 :].any():
        rys, rxs = np.where(roi[:, mid + 8 :])
        rx = 434.0 + mid + 8 + float(rxs.mean())
        ry = 211.0 + float(rys.mean())

    cx = 0.5 * (lx + rx)
    cy = 0.5 * (ly + ry)
    # Mouth crease strictly below nose (around y=275 on placed canvas)
    my0, my1 = int(cy + 46), int(cy + 66)
    mx0, mx1 = int(cx - 12), int(cx + 12)
    mroi = arr[my0:my1, mx0:mx1]
    lum = mroi[:, :, :3].mean(axis=2)
    valid = (mroi[:, :, 3] > 128) & ((mroi[:, :, 0].astype(int) - mroi[:, :, 2].astype(int)) > 8)
    if valid.any():
        masked = np.where(valid, lum, 999.0)
        mr_y, mr_x = np.unravel_index(np.argmin(masked), masked.shape)
        mouth = (float(mx0 + mr_x), float(my0 + mr_y))
    else:
        mouth = (cx, cy + 56.0)
    return (lx, ly), (rx, ry), mouth


def _build_auxiliary_face_sprites(
    canvas_arr: np.ndarray,
    left_eye: tuple[float, float],
    right_eye: tuple[float, float],
    mouth: tuple[float, float],
    parts_dir: Path,
) -> dict[str, Any]:
    """Generate live iris crops, blinking eyelids, cheek blush, and mouth overlays."""
    aux: dict[str, Any] = {}
    h, w = canvas_arr.shape[:2]

    # 1. Irises (extracted cleanly for pointer gaze tracking)
    for side, (ex, ey) in (("eye_left", left_eye), ("eye_right", right_eye)):
        mask = _ellipse_mask(h, w, ex, ey, 11.5, 11.5, blur=1.2)
        img, meta = _crop_part(canvas_arr, mask > 0.05, (ex, ey), pad=4, feather_mask=mask)
        rel = f"parts/{side}.png"
        img.save(parts_dir / f"{side}.png", optimize=True)
        aux[side] = {"file": rel, **meta}

    # 2. Eyelids (warm skin lid + dark lash arch for natural automatic blink)
    for side, (ex, ey) in (("eyelid_left", left_eye), ("eyelid_right", right_eye)):
        lid_w, lid_h = 44, 30
        lid_im = Image.new("RGBA", (lid_w, lid_h), (0, 0, 0, 0))
        d = ImageDraw.Draw(lid_im)
        # Warm skin cover matching LISA face tone
        d.pieslice((2, 2, lid_w - 2, lid_h + 10), start=180, end=360, fill=(242, 207, 193, 248))
        # Curved dark burgundy-black upper eyelash line
        d.arc((3, 6, lid_w - 3, lid_h - 2), start=195, end=345, fill=(38, 12, 16, 255), width=3)
        lid_im = _decontaminate_edges(lid_im)
        lid_im.save(parts_dir / f"{side}.png", optimize=True)
        aux[side] = {
            "file": f"parts/{side}.png",
            "x": round(ex, 2),
            "y": round(ey - 10.0, 2),
            "width": lid_w,
            "height": lid_h,
            "pivotX": round(lid_w / 2.0, 2),
            "pivotY": 2.0,
        }

    # 3. Cheek blush gradient overlay (visible deepening on flustered/shy/happy)
    bw, bh = 160, 72
    blush_im = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    yy, xx = np.mgrid[0:bh, 0:bw].astype(np.float32)
    b_arr = np.zeros((bh, bw, 4), dtype=np.uint8)
    for cx_cheek in (34.0, bw - 34.0):
        dist = np.sqrt(((xx - cx_cheek) / 26.0) ** 2 + ((yy - bh / 2.0) / 14.0) ** 2)
        g_val = np.exp(-2.2 * (dist ** 2))
        a_val = np.clip(g_val * 215.0, 0, 255).astype(np.uint8)
        b_arr[:, :, 0] = np.maximum(b_arr[:, :, 0], 235)
        b_arr[:, :, 1] = 84
        b_arr[:, :, 2] = 98
        b_arr[:, :, 3] = np.maximum(b_arr[:, :, 3], a_val)
    _zero_transparent_rgb(b_arr)
    blush_im = _decontaminate_edges(Image.fromarray(b_arr, mode="RGBA"))
    blush_im.save(parts_dir / "blush.png", optimize=True)
    aux["blush"] = {
        "file": "parts/blush.png",
        "x": round(0.5 * (left_eye[0] + right_eye[0]), 2),
        "y": round(0.5 * (left_eye[1] + right_eye[1]) + 34.0, 2),
        "width": bw,
        "height": bh,
        "pivotX": round(bw / 2.0, 2),
        "pivotY": round(bh / 2.0, 2),
    }

    # 4. Mouth sprites (closed, open vowel, wide smile) for lip-sync
    mx, my = mouth
    mw, mh = 56, 40
    # mouth_closed
    mc = Image.new("RGBA", (mw, mh), (0, 0, 0, 0))
    dm = ImageDraw.Draw(mc)
    dm.arc((16, 14, 40, 26), start=15, end=165, fill=(138, 66, 68, 255), width=2)
    mc = _decontaminate_edges(mc)
    mc.save(parts_dir / "mouth_closed.png", optimize=True)
    # mouth_open (soft expressive anime speaking mouth without harsh white blocks)
    mo = Image.new("RGBA", (mw, mh), (0, 0, 0, 0))
    do = ImageDraw.Draw(mo)
    do.ellipse((18, 12, 38, 28), fill=(86, 22, 32, 235), outline=(146, 68, 74, 230), width=2)
    do.pieslice((20, 19, 36, 27), start=180, end=360, fill=(210, 114, 124, 235))
    mo = _decontaminate_edges(mo)
    mo.save(parts_dir / "mouth_open.png", optimize=True)

    aux["mouth"] = {
        "closed_file": "parts/mouth_closed.png",
        "open_file": "parts/mouth_open.png",
        "x": round(mx, 2),
        "y": round(my, 2),
        "width": mw,
        "height": mh,
        "pivotX": round(mw / 2.0, 2),
        "pivotY": round(mh / 2.0, 2),
    }
    return aux


def _extract_expressions(
    src_path: Path,
    expr_dir: Path,
    eye_mid_canvas: tuple[float, float],
    mouth_canvas: tuple[float, float],
) -> dict[str, dict[str, Any]]:
    """Slice and clean the 8 high-detail bust expressions from lisa-expressions.png."""
    sheet = Image.open(src_path).convert("RGBA")
    names = ["neutral", "warm_smile", "laugh", "serious", "angry", "sad_worried", "surprised", "playful_wink"]
    tile_w, tile_h = sheet.width // 4, sheet.height // 2
    out: dict[str, dict[str, Any]] = {}

    # Measured landmark anchors in 384x512 neutral tile: eyes ~(189, 198), mouth ~(189, 249)
    t0 = np.array(sheet.crop((0, 0, tile_w, tile_h)))
    tm_roi = t0[238:262, 178:202, :3].mean(axis=2)
    tmy, tmx = np.unravel_index(np.argmin(tm_roi), tm_roi.shape)
    tile_mouth_x = float(178 + tmx)
    tile_mouth_y = float(238 + tmy)
    tile_eye_mid_y = 198.0

    canvas_eye_to_mouth = max(42.0, mouth_canvas[1] - eye_mid_canvas[1])
    tile_eye_to_mouth = max(40.0, tile_mouth_y - tile_eye_mid_y)
    scale = max(0.95, min(1.18, canvas_eye_to_mouth / tile_eye_to_mouth))

    new_w, new_h = round(tile_w * scale), round(tile_h * scale)
    anchor_x_tile = 192.0 * scale
    anchor_y_tile = 0.5 * (tile_eye_mid_y + tile_mouth_y) * scale
    target_cx = eye_mid_canvas[0] + 1.5
    target_cy = 0.5 * (eye_mid_canvas[1] + mouth_canvas[1])

    for idx, name in enumerate(names):
        r, c = idx // 4, idx % 4
        tile = sheet.crop((c * tile_w, r * tile_h, (c + 1) * tile_w, (r + 1) * tile_h))
        clean = _remove_light_studio_bg(tile)
        resized = clean.resize((new_w, new_h), Image.Resampling.LANCZOS)

        # Softly feathered facial core covering eyes, brows, nose, and mouth without hard cheek/jaw seam
        rarr = np.array(resized, dtype=np.uint8)
        oval = _ellipse_mask(new_h, new_w, anchor_x_tile, anchor_y_tile - 2.0, 66.0, 56.0, blur=8.0)
        rarr[:, :, 3] = np.clip(np.round(rarr[:, :, 3].astype(np.float32) * oval), 0, 255).astype(np.uint8)
        _zero_transparent_rgb(rarr)

        ys, xs = np.where(rarr[:, :, 3] > 4)
        pad = 6
        x0, y0 = max(0, int(xs.min()) - pad), max(0, int(ys.min()) - pad)
        x1, y1 = min(new_w, int(xs.max()) + pad + 1), min(new_h, int(ys.max()) + pad + 1)
        crop_im = _decontaminate_edges(Image.fromarray(rarr[y0:y1, x0:x1], mode="RGBA"))
        crop_im.save(expr_dir / f"{name}.png", optimize=True)
        out[name] = {
            "file": f"expressions/{name}.png",
            "x": round(target_cx, 2),
            "y": round(target_cy, 2),
            "width": crop_im.width,
            "height": crop_im.height,
            "pivotX": round(anchor_x_tile - x0, 2),
            "pivotY": round(anchor_y_tile - y0, 2),
        }
    return out


def build_rig(ref_dir: Path | None = None, out_dir: Path | None = None) -> Path:
    """Build LISA's articulated PixiJS 2D rig manifest and RGBA sprite textures."""
    ref_path = Path(ref_dir or DEFAULT_REF_DIR)
    out_path = Path(out_dir or DEFAULT_OUT_DIR)

    missing = [name for name in REQUIRED_REFS if not (ref_path / name).is_file()]
    if missing:
        raise FileNotFoundError(f"Missing required LISA reference asset(s) in {ref_path}: {missing}")

    parts_dir = out_path / "parts"
    expr_dir = out_path / "expressions"
    parts_dir.mkdir(parents=True, exist_ok=True)
    expr_dir.mkdir(parents=True, exist_ok=True)

    # Load standing approved artwork (767 x 2051 RGBA) and place thigh-up on 960 x 1260
    standing = Image.open(ref_path / "lisa-standing-approved.png").convert("RGBA")
    canvas = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
    # Character skin centerline sits at x=414 -> shift +66 so cx=480; shift y=+16 so crown=35
    offset_x, offset_y = 66, 16
    crop_stand = standing.crop((0, 0, standing.width, min(standing.height, CANVAS_H - offset_y - 12)))
    canvas.alpha_composite(crop_stand, (offset_x, offset_y))
    arr = np.array(canvas, dtype=np.uint8)

    # Soft bottom thigh fade (y = 1175..1244) so thigh-up silhouette terminates cleanly
    fade_start, fade_end = 1175, 1244
    for y in range(fade_start, CANVAS_H):
        if y >= fade_end:
            arr[y, :, 3] = 0
        else:
            t = 1.0 - (y - fade_start) / float(fade_end - fade_start)
            arr[y, :, 3] = np.round(arr[y, :, 3].astype(np.float32) * t).astype(np.uint8)
    _zero_transparent_rgb(arr)

    left_eye, right_eye, mouth = _detect_standing_eyes(arr)
    face_cx = 0.5 * (left_eye[0] + right_eye[0])
    face_cy = 0.5 * (left_eye[1] + right_eye[1]) + 16.0

    yy, xx = np.mgrid[0:CANVAS_H, 0:CANVAS_W].astype(np.float32)
    r = arr[:, :, 0].astype(np.int16)
    g = arr[:, :, 1].astype(np.int16)
    b = arr[:, :, 2].astype(np.int16)
    a = arr[:, :, 3] > 8
    is_red_hair = a & (r > g + 22) & (r > b + 15) & (r >= 55)
    is_bright_hair = a & (r > g + 34) & (r > b + 24) & (r >= 82)

    # Diagonal arm/torso seam boundaries (shifted by offset_x=66, offset_y=16):
    # Inner armpit seams curve smoothly from shoulder (328/632, y=385) outward along body edges
    t_arm = np.clip((yy - 430.0) / 520.0, 0.0, 1.0)
    left_seam_x = 340.0 - 85.0 * (t_arm ** 1.05)   # viewer-left arm boundary
    right_seam_x = 620.0 + 85.0 * (t_arm ** 1.05)  # viewer-right arm boundary

    # 1. Thighs (legs below skirt y >= 945, inner region avoiding hanging hands)
    thighs_bool = a & (yy >= 940) & (yy <= fade_end) & (xx >= 245) & (xx <= 715)
    thighs_img, thighs_meta = _crop_part(
        arr, thighs_bool, (480.0, 960.0), feather_mask=_soft_band_mask(thighs_bool, 1.5)
    )
    thighs_img.save(parts_dir / "thighs.png", optimize=True)

    # 2. Skirt & belt (y 685..1025 inside central seam)
    skirt_bool = a & (yy >= 685) & (yy <= 1025) & (xx >= 225) & (xx <= 735)
    skirt_bool &= ~((yy > 900) & ((xx < 220) | (xx > 730)))
    skirt_img, skirt_meta = _crop_part(
        arr, skirt_bool, (480.0, 725.0), feather_mask=_soft_band_mask(skirt_bool, 1.5)
    )
    skirt_img.save(parts_dir / "skirt.png", optimize=True)

    # 3. Torso (black ribbed crop top + shoulders inside seam, y 355..735)
    torso_bool = a & (yy >= 355) & (yy <= 735) & (xx >= left_seam_x - 6) & (xx <= right_seam_x + 6)
    torso_img, torso_meta = _crop_part(
        arr, torso_bool, (480.0, 560.0), feather_mask=_soft_band_mask(torso_bool, 2.0)
    )
    torso_img.save(parts_dir / "torso.png", optimize=True)

    # 4. Left & Right Arms + Hands (viewer-left/right sleeves + hands, excluding stray hair curls)
    arm_l_bool = a & (yy >= 375) & (yy <= 920) & (xx < left_seam_x + 12) & (~is_bright_hair)
    arm_r_bool = a & (yy >= 375) & (yy <= 920) & (xx > right_seam_x - 12) & (~is_bright_hair)
    hand_l_bool = a & (yy >= 890) & (yy <= 1125) & (xx < 245)
    hand_r_bool = a & (yy >= 890) & (yy <= 1125) & (xx > 715)

    arm_l_img, arm_l_meta = _crop_part(arr, arm_l_bool, (320.0, 415.0), feather_mask=_soft_band_mask(arm_l_bool, 1.8))
    arm_r_img, arm_r_meta = _crop_part(arr, arm_r_bool, (640.0, 415.0), feather_mask=_soft_band_mask(arm_r_bool, 1.8))
    hand_l_img, hand_l_meta = _crop_part(arr, hand_l_bool, (128.0, 912.0), feather_mask=_soft_band_mask(hand_l_bool, 1.5))
    hand_r_img, hand_r_meta = _crop_part(arr, hand_r_bool, (828.0, 912.0), feather_mask=_soft_band_mask(hand_r_bool, 1.5))
    arm_l_img.save(parts_dir / "arm_left.png", optimize=True)
    arm_r_img.save(parts_dir / "arm_right.png", optimize=True)
    hand_l_img.save(parts_dir / "hand_left.png", optimize=True)
    hand_r_img.save(parts_dir / "hand_right.png", optimize=True)

    # 5. Back wavy burgundy hair (behind torso & arms, excludes only inner neck skin)
    hair_back_bool = is_red_hair & (yy >= 140) & (yy <= 885) & (~((yy < 330) & (xx > 445) & (xx < 515)))
    hair_back_img, hair_back_meta = _crop_part(
        arr, hair_back_bool, (480.0, 265.0), feather_mask=_soft_band_mask(hair_back_bool, 1.8)
    )
    hair_back_img.save(parts_dir / "hair_back.png", optimize=True)

    # 6. Neck + collarbones + cross necklace (y 280..450)
    neck_bool = a & (yy >= 280) & (yy <= 450) & (xx >= 410) & (xx <= 550)
    neck_img, neck_meta = _crop_part(arr, neck_bool, (480.0, 355.0), feather_mask=_soft_band_mask(neck_bool, 1.8))
    neck_img.save(parts_dir / "neck.png", optimize=True)

    # 7. Ears & dangling cross earrings (clean oval masks around ears/earrings)
    ear_l_mask = _ellipse_mask(CANVAS_H, CANVAS_W, 412.0, 258.0, 14.0, 34.0, blur=2.0) * a.astype(np.float32)
    ear_r_mask = _ellipse_mask(CANVAS_H, CANVAS_W, 548.0, 258.0, 14.0, 34.0, blur=2.0) * a.astype(np.float32)
    ear_l_img, ear_l_meta = _crop_part(arr, ear_l_mask > 0.05, (420.0, 250.0), feather_mask=ear_l_mask)
    ear_r_img, ear_r_meta = _crop_part(arr, ear_r_mask > 0.05, (540.0, 250.0), feather_mask=ear_r_mask)
    ear_l_img.save(parts_dir / "ear_left.png", optimize=True)
    ear_r_img.save(parts_dir / "ear_right.png", optimize=True)

    # 8. Head + front bangs & face (smoothly feathered crown to chin, keeps hair behind earrings intact)
    head_bool = a & (yy >= 25) & (yy <= 335) & (xx >= 325) & (xx <= 635)
    head_img, head_meta = _crop_part(
        arr, head_bool, (480.0, 302.0), feather_mask=_soft_band_mask(head_bool, 2.5)
    )
    head_img.save(parts_dir / "head.png", optimize=True)

    # 9. Auxiliary live eyes, eyelids, cheek blush, mouths + 8 expressions
    aux_meta = _build_auxiliary_face_sprites(arr, left_eye, right_eye, mouth, parts_dir)
    eye_mid_canvas = (0.5 * (left_eye[0] + right_eye[0]), 0.5 * (left_eye[1] + right_eye[1]))
    expr_meta = _extract_expressions(
        ref_path / "lisa-expressions.png", expr_dir, eye_mid_canvas, mouth
    )

    manifest = {
        "version": "2.0.0",
        "character": "LISA",
        "canvas": [CANVAS_W, CANVAS_H],
        "landmarks": {
            "left_eye": [round(left_eye[0], 2), round(left_eye[1], 2)],
            "right_eye": [round(right_eye[0], 2), round(right_eye[1], 2)],
            "mouth": [round(mouth[0], 2), round(mouth[1], 2)],
            "face_center": [round(face_cx, 2), round(face_cy, 2)],
        },
        "parts": {
            "hair_back": {"file": "parts/hair_back.png", **hair_back_meta},
            "thighs": {"file": "parts/thighs.png", **thighs_meta},
            "skirt": {"file": "parts/skirt.png", **skirt_meta},
            "torso": {"file": "parts/torso.png", **torso_meta},
            "arm_left": {"file": "parts/arm_left.png", **arm_l_meta},
            "hand_left": {"file": "parts/hand_left.png", **hand_l_meta},
            "arm_right": {"file": "parts/arm_right.png", **arm_r_meta},
            "hand_right": {"file": "parts/hand_right.png", **hand_r_meta},
            "neck": {"file": "parts/neck.png", **neck_meta},
            "ear_left": {"file": "parts/ear_left.png", **ear_l_meta},
            "ear_right": {"file": "parts/ear_right.png", **ear_r_meta},
            "head": {"file": "parts/head.png", **head_meta},
            **aux_meta,
        },
        "expressions": expr_meta,
    }

    rig_json = out_path / "rig.json"
    rig_json.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return rig_json


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build LISA articulated PixiJS 2D rig assets.")
    parser.add_argument("--ref-dir", type=Path, default=DEFAULT_REF_DIR, help="Reference artwork folder")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_DIR, help="Output assets directory")
    args = parser.parse_args(argv)
    try:
        rig_path = build_rig(ref_dir=args.ref_dir, out_dir=args.out)
        print(f"Built LISA articulated rig: {rig_path}")
        return 0
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
