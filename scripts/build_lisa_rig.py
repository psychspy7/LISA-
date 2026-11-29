"""Build LISA's high-resolution Amika-style 2D PixiJS portrait rig from approved artwork.

Preserves LISA's exact visual identity (long wavy burgundy hair, crimson eyes,
black ribbed crop top with 4 buttons, layered pleated black skirt with buckle belt,
cross necklace & earrings) as a unified, seam-free body illustration with
face-only/lip-sync animation (no severed arms, legs, or rectangular hair cutouts).

Usage:
    python scripts/build_lisa_rig.py
    python scripts/build_lisa_rig.py --ref-dir <dir> --out <dir>
"""
from __future__ import annotations

import argparse
from collections import deque
import json
import math
from pathlib import Path
import sys
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

DEFAULT_REF_DIR = Path(__file__).resolve().parents[1] / "assets" / "references"
DEFAULT_DRESS_PATH = Path(__file__).resolve().parents[1] / "assets" / "lisa-dress-approved.png"
DEFAULT_OUT_DIR = Path(__file__).resolve().parents[1] / "lisa_client" / "web" / "assets" / "lisa"

CANVAS_W = 960
CANVAS_H = 1260
REQUIRED_REFS = (
    "lisa-standing-approved.png",
    "lisa-expressions.png",
    "lisa-orthographic-turnaround.png",
)


def _sharpen_rgb(im: Image.Image, radius: float = 0.95, percent: int = 135, threshold: int = 2) -> Image.Image:
    """Sharpen RGB detail (eyes, hair strands, jewelry) without haloing alpha borders."""
    rgba = im.convert("RGBA")
    r, g, b, a = rgba.split()
    rgb_sharp = Image.merge("RGB", (r, g, b)).filter(
        ImageFilter.UnsharpMask(radius=radius, percent=percent, threshold=threshold)
    )
    sr, sg, sb = rgb_sharp.split()
    return Image.merge("RGBA", (sr, sg, sb, a))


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
    spill = edge & ((g > r + 25) | (b > r + 25))
    arr[:, :, 1] = np.where(spill, np.minimum(g, r + 10), g)
    arr[:, :, 2] = np.where(spill, np.minimum(b, r + 8), b)
    out = np.clip(arr, 0, 255).astype(np.uint8)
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
    m = np.clip(1.0 - np.maximum(0.0, d - 0.72) / 0.28, 0.0, 1.0)
    if blur > 0:
        img_m = Image.fromarray((m * 255).astype(np.uint8), mode="L").filter(ImageFilter.GaussianBlur(blur))
        m = np.asarray(img_m, dtype=np.float32) / 255.0
    return m


def _detect_standing_eyes(arr: np.ndarray) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float]]:
    """Detect left iris, right iris, and mouth center in placed 960x1260 canvas."""
    r = arr[:, :, 0].astype(int)
    g = arr[:, :, 1].astype(int)
    b = arr[:, :, 2].astype(int)
    a = arr[:, :, 3]
    iris = (a > 128) & (r > 105) & (g < 80) & (b < 80) & ((r - g) > 35)
    roi = iris[211:242, 434:526]
    mid = roi.shape[1] // 2
    lx, ly = 441.76, 219.98
    rx, ry = 513.44, 215.92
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
    my0, my1 = int(cy + 46), int(cy + 66)
    mx0, mx1 = int(cx - 12), int(cx + 12)
    mroi = arr[my0:my1, mx0:mx1]
    lum = mroi[:, :, :3].mean(axis=2)
    valid = (mroi[:, :, 3] > 128) & ((mroi[:, :, 0].astype(int) - mroi[:, :, 2].astype(int)) > 8)
    if valid.any():
        dark_band = valid & (lum <= float(np.percentile(lum[valid], 12)) + 12.0)
        if dark_band.any():
            mys, mxs = np.where(dark_band)
            mouth = (float(mx0 + mxs.mean()), float(my0 + mys.mean()))
        else:
            mouth = (cx, cy + 56.0)
    else:
        mouth = (cx, cy + 56.0)
    return (lx, ly), (rx, ry), mouth


def _measure_tile_eyes(tile_arr: np.ndarray) -> tuple[tuple[float, float], tuple[float, float]] | None:
    tr = tile_arr[:, :, 0].astype(int)
    tg = tile_arr[:, :, 1].astype(int)
    tb = tile_arr[:, :, 2].astype(int)
    ta = tile_arr[:, :, 3]
    iris = (ta > 128) & (tr > 108) & (tg < 85) & (tb < 85) & ((tr - tg) > 35)
    roi = iris[180:220, 128:258]
    mid = roi.shape[1] // 2
    if not roi[:, : mid - 8].any() or not roi[:, mid + 8 :].any():
        return None
    lys, lxs = np.where(roi[:, : mid - 8])
    rys, rxs = np.where(roi[:, mid + 8 :])
    lx = 128.0 + float(lxs.mean())
    ly = 180.0 + float(lys.mean())
    rx = 128.0 + mid + 8 + float(rxs.mean())
    ry = 180.0 + float(rys.mean())
    return (lx, ly), (rx, ry)


def _align_tile_to_canvas(
    tile_rgba: Image.Image,
    ref_eyes: tuple[tuple[float, float], tuple[float, float]],
    tile_eyes: tuple[tuple[float, float], tuple[float, float]],
) -> Image.Image:
    """Warp an expression tile onto the 960x1260 standing canvas by similarity transform of iris pairs."""
    (rlx, rly), (rrx, rry) = ref_eyes
    (tlx, tly), (trx, try_) = tile_eyes

    ref_dx, ref_dy = rrx - rlx, rry - rly
    tile_dx, tile_dy = trx - tlx, try_ - tly

    scale = math.hypot(ref_dx, ref_dy) / max(10.0, math.hypot(tile_dx, tile_dy))
    angle_diff = math.atan2(ref_dy, ref_dx) - math.atan2(tile_dy, tile_dx)

    # Inverse affine matrix (a, b, c, d, e, f): maps dst (x, y) -> src (sx, sy)
    inv_s = 1.0 / scale
    ca = math.cos(-angle_diff) * inv_s
    sa = math.sin(-angle_diff) * inv_s

    rcx = 0.5 * (rlx + rrx)
    rcy = 0.5 * (rly + rry)
    tcx = 0.5 * (tlx + trx)
    tcy = 0.5 * (tly + try_)

    a = ca
    b = -sa
    c = tcx - (a * rcx + b * rcy)
    d = sa
    e = ca
    f = tcy - (d * rcx + e * rcy)

    warped = tile_rgba.transform(
        (CANVAS_W, CANVAS_H),
        Image.Transform.AFFINE,
        (a, b, c, d, e, f),
        resample=Image.Resampling.BICUBIC,
    )
    return warped


def _build_auxiliary_face_sprites(
    canvas_arr: np.ndarray,
    left_eye: tuple[float, float],
    right_eye: tuple[float, float],
    mouth: tuple[float, float],
    parts_dir: Path,
    aligned_tiles: dict[str, Image.Image],
) -> dict[str, Any]:
    """Generate soft iris sprites, skin-matched closed eyelids, cheek blush, and real anime mouth sprites."""
    aux: dict[str, Any] = {}
    h, w = canvas_arr.shape[:2]

    # 1. Irises (soft circular blend for subtle cursor gaze inside sclera)
    for side, (ex, ey) in (("eye_left", left_eye), ("eye_right", right_eye)):
        mask = _ellipse_mask(h, w, ex, ey, 9.5, 9.5, blur=1.4)
        img, meta = _crop_part(canvas_arr, mask > 0.05, (ex, ey), pad=4, feather_mask=mask)
        rel = f"parts/{side}.png"
        img.save(parts_dir / f"{side}.png", optimize=True)
        aux[side] = {"file": rel, **meta}

    # 2. Natural skin-toned closed eyelids matching LISA's shaded upper eye socket & dark lash arch
    cheek_sample = np.median(
        canvas_arr[int(mouth[1] - 12) : int(mouth[1] - 4), int(left_eye[0] + 4) : int(left_eye[0] + 14), :3].reshape(-1, 3),
        axis=0,
    )
    lid_upper = np.clip(cheek_sample * np.array([0.84, 0.74, 0.69]), 0, 255).astype(np.uint8)
    lid_lower = np.clip(cheek_sample * np.array([0.94, 0.88, 0.85]), 0, 255).astype(np.uint8)

    for side, (ex, ey), dx_off in (("eyelid_left", left_eye, -3.0), ("eyelid_right", right_eye, 4.5)):
        lid_w, lid_h = 66, 36
        yy_l, xx_l = np.mgrid[0:lid_h, 0:lid_w].astype(np.float32)
        cx_l, cy_l = lid_w / 2.0, lid_h * 0.50
        dist = np.sqrt(((xx_l - cx_l) / 28.0) ** 2 + ((yy_l - cy_l) / 15.5) ** 2)
        alpha_f = np.clip(1.0 - np.maximum(0.0, dist - 0.64) / 0.36, 0.0, 1.0)
        grad_t = np.clip(yy_l / float(lid_h - 1), 0.0, 1.0)[:, :, None]
        lid_rgb = (1.0 - grad_t) * lid_upper[None, None, :] + grad_t * lid_lower[None, None, :]
        l_arr = np.zeros((lid_h, lid_w, 4), dtype=np.uint8)
        l_arr[:, :, :3] = np.clip(np.round(lid_rgb), 0, 255).astype(np.uint8)
        l_arr[:, :, 3] = np.clip(np.round(alpha_f * 255.0), 0, 255).astype(np.uint8)

        # Crisp tapered dark-burgundy lash line along closing lid curve
        lash_y = cy_l + 3.5 + 2.8 * (((xx_l - cx_l) / 24.0) ** 2 - 0.42)
        lash_dist = np.abs(yy_l - lash_y)
        x_taper = np.clip(1.0 - (np.abs(xx_l - cx_l) / 25.5) ** 2, 0.0, 1.0)
        lash_w = (1.0 - np.clip(lash_dist / 2.3, 0.0, 1.0)) * x_taper
        lash_rgb = np.array([34.0, 10.0, 14.0])
        for ch_i in range(3):
            l_arr[:, :, ch_i] = np.clip(
                np.round(l_arr[:, :, ch_i] * (1.0 - lash_w * 0.94) + lash_rgb[ch_i] * (lash_w * 0.94)),
                0,
                255,
            ).astype(np.uint8)
        l_arr[:, :, 3] = np.maximum(l_arr[:, :, 3], np.clip(np.round(lash_w * 252.0), 0, 255).astype(np.uint8))

        lid_im = _decontaminate_edges(Image.fromarray(l_arr, mode="RGBA"))
        lid_im.save(parts_dir / f"{side}.png", optimize=True)
        aux[side] = {
            "file": f"parts/{side}.png",
            "x": round(ex + dx_off, 2),
            "y": round(ey - 13.5, 2),
            "width": lid_w,
            "height": lid_h,
            "pivotX": round(lid_w / 2.0, 2),
            "pivotY": 2.0,
        }

    # 3. Cheek blush gradient overlay
    bw, bh = 160, 72
    yy, xx = np.mgrid[0:bh, 0:bw].astype(np.float32)
    b_arr = np.zeros((bh, bw, 4), dtype=np.uint8)
    for cx_cheek in (36.0, bw - 36.0):
        dist = np.sqrt(((xx - cx_cheek) / 26.0) ** 2 + ((yy - bh / 2.0) / 13.0) ** 2)
        g_val = np.exp(-2.4 * (dist**2))
        a_val = np.clip(g_val * 205.0, 0, 255).astype(np.uint8)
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
        "y": round(0.5 * (left_eye[1] + right_eye[1]) + 28.0, 2),
        "width": bw,
        "height": bh,
        "pivotX": round(bw / 2.0, 2),
        "pivotY": round(bh / 2.0, 2),
    }

    # 4. Real artist-drawn mouth crops centered on standing mouth (mx, my)
    mx, my = mouth
    mouth_mask = _ellipse_mask(h, w, mx, my, 27.0, 18.0, blur=2.5)
    closed_im, mouth_meta = _crop_part(canvas_arr, mouth_mask > 0.04, (mx, my), pad=4, feather_mask=mouth_mask)
    closed_im.save(parts_dir / "mouth_closed.png", optimize=True)

    # Extract mid ("o") mouth from surprised and wide ("a") mouth from laugh, centered cleanly on (mx, my)
    for target_key, src_tile_name, dy_bias in (
        ("mouth_mid.png", "surprised", 1),
        ("mouth_wide.png", "laugh", 1),
    ):
        tile_img = aligned_tiles[src_tile_name]
        t_arr = np.array(tile_img, dtype=np.uint8)
        roi_x0, roi_x1 = int(mx - 24), int(mx + 25)
        roi_y0, roi_y1 = int(my - 18), int(my + 22)
        roi = t_arr[roi_y0:roi_y1, roi_x0:roi_x1]
        rr, rg, rb = roi[:, :, 0].astype(int), roi[:, :, 1].astype(int), roi[:, :, 2].astype(int)
        rlum = (rr + rg + rb) / 3.0
        mouth_pix = (roi[:, :, 3] > 128) & ((rlum < 155) | ((rr - rb > 38) & (rlum < 195)))
        if mouth_pix.any():
            cys, cxs = np.where(mouth_pix)
            cur_x = roi_x0 + float(cxs.mean())
            cur_y = roi_y0 + float(cys.mean())
            dx_s = round(mx - cur_x)
            dy_s = round(my + dy_bias - cur_y)
            shifted = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
            shifted.alpha_composite(tile_img, (dx_s, dy_s))
            t_arr = np.array(shifted, dtype=np.uint8)

        m_mask_local = _ellipse_mask(CANVAS_H, CANVAS_W, mx, my, 27.0, 18.0, blur=2.5)
        bx0, by0, bx1, by1 = mouth_meta["box"]
        exact_crop = t_arr[by0:by1, bx0:bx1].copy()
        exact_mask = m_mask_local[by0:by1, bx0:bx1]
        exact_crop[:, :, 3] = np.clip(np.round(exact_crop[:, :, 3].astype(np.float32) * exact_mask), 0, 255).astype(np.uint8)
        _zero_transparent_rgb(exact_crop)
        out_m = _decontaminate_edges(Image.fromarray(exact_crop, mode="RGBA"))
        out_m.save(parts_dir / target_key, optimize=True)

    # Keep mouth_open.png as alias of mouth_mid.png for backwards manifest checks
    Image.open(parts_dir / "mouth_mid.png").save(parts_dir / "mouth_open.png", optimize=True)

    aux["mouth"] = {
        "closed_file": "parts/mouth_closed.png",
        "open_file": "parts/mouth_open.png",
        "mid_file": "parts/mouth_mid.png",
        "wide_file": "parts/mouth_wide.png",
        **mouth_meta,
    }
    return aux


def _extract_expressions(
    aligned_tiles: dict[str, Image.Image],
    expr_dir: Path,
    left_eye: tuple[float, float],
    right_eye: tuple[float, float],
    mouth_canvas: tuple[float, float],
) -> dict[str, dict[str, Any]]:
    """Extract aligned, hair-free facial feature overlays (eyes+brows + mouth, zero jaw seams)."""
    out: dict[str, dict[str, Any]] = {}
    eye_mid = (0.5 * (left_eye[0] + right_eye[0]), 0.5 * (left_eye[1] + right_eye[1]))
    cx = eye_mid[0] + 1.5
    cy = 0.5 * (eye_mid[1] + mouth_canvas[1]) + 2.0

    yy, xx = np.mgrid[0:CANVAS_H, 0:CANVAS_W].astype(np.float32)
    # Union of 3 crisp facial feature zones: left eye/brow, right eye/brow, mouth (cheeks & jaw stay 100% from head.png)
    m_left_eye = _ellipse_mask(CANVAS_H, CANVAS_W, left_eye[0] - 2.0, left_eye[1] - 4.0, 26.0, 21.0, blur=2.2)
    m_right_eye = _ellipse_mask(CANVAS_H, CANVAS_W, right_eye[0] + 2.0, right_eye[1] - 4.0, 26.0, 21.0, blur=2.2)
    m_mouth = _ellipse_mask(CANVAS_H, CANVAS_W, mouth_canvas[0], mouth_canvas[1] + 2.0, 29.0, 19.0, blur=2.8)
    face_mask = np.maximum.reduce([m_left_eye, m_right_eye, m_mouth])

    for name, aligned_im in aligned_tiles.items():
        arr = np.array(aligned_im, dtype=np.uint8)
        r = arr[:, :, 0].astype(np.int16)
        g = arr[:, :, 1].astype(np.int16)
        b = arr[:, :, 2].astype(np.int16)
        # Keep crimson irises intact while suppressing red forehead bangs
        is_forehead_hair = (yy < eye_mid[1] - 6.0) & (r > g + 26) & (r > b + 20)
        hair_keep = 1.0 - np.asarray(
            Image.fromarray(np.where(is_forehead_hair, 255, 0).astype(np.uint8), mode="L").filter(
                ImageFilter.GaussianBlur(2.0)
            ),
            dtype=np.float32,
        ) / 255.0

        combined = face_mask * hair_keep
        img, meta = _crop_part(arr, combined > 0.04, (cx, cy), pad=6, feather_mask=combined)
        img.save(expr_dir / f"{name}.png", optimize=True)
        out[name] = {
            "file": f"expressions/{name}.png",
            **meta,
        }
    return out


def _make_seamless_body_part(
    canvas_arr: np.ndarray,
    yy: np.ndarray,
    xx: np.ndarray,
    *,
    is_dress: bool = False,
) -> tuple[Image.Image, dict[str, Any]]:
    """Build a unified seamless body RGBA image with smooth neck overlap transition under `head`."""
    body_arr = canvas_arr.copy()
    if is_dress:
        # Dress lace choker begins around y~310; fade dress neck strictly between y=296..312 so head chin covers cleanly at 100%
        overlap_fade = np.clip((yy - 296.0) / 16.0, 0.0, 1.0)
        in_head_col = np.abs(xx - 480.0) < 165.0
        body_fade = np.where(in_head_col & (yy < 316.0), overlap_fade, 1.0).astype(np.float32)
        hair_keep_outer = (np.abs(xx - 480.0) > 84.0) & (yy >= 265.0)
        body_fade = np.where(hair_keep_outer, np.maximum(body_fade, np.clip((yy - 265.0) / 28.0, 0.0, 1.0)), body_fade)
    else:
        overlap_fade = np.clip((yy - 275.0) / 48.0, 0.0, 1.0)
        in_head_col = np.abs(xx - 480.0) < 165.0
        body_fade = np.where(in_head_col & (yy < 325.0), overlap_fade, 1.0).astype(np.float32)
        hair_keep_outer = (np.abs(xx - 480.0) > 78.0) & (yy >= 255.0)
        body_fade = np.where(hair_keep_outer, np.maximum(body_fade, np.clip((yy - 255.0) / 35.0, 0.0, 1.0)), body_fade)
    body_arr[:, :, 3] = np.clip(np.round(body_arr[:, :, 3].astype(np.float32) * body_fade), 0, 255).astype(np.uint8)
    _zero_transparent_rgb(body_arr)
    body_bool = body_arr[:, :, 3] > 4
    return _crop_part(body_arr, body_bool, (480.0, 560.0))


def _align_dress_canvas(
    dress_path: Path,
    target_left_eye: tuple[float, float],
    target_right_eye: tuple[float, float],
) -> np.ndarray:
    """Remove studio white backdrop (including hair pockets & halos) and align dress onto 960x1260 standing canvas."""
    dress_raw = Image.open(dress_path).convert("RGBA")
    clean = _remove_light_studio_bg(dress_raw)
    c_arr = np.array(clean, dtype=np.uint8)
    h_d, w_d = c_arr.shape[:2]

    # Aggressively clear light-gray/white pockets trapped inside hair curls (preserve face/legs/hands skin tones)
    rgb_d = c_arr[:, :, :3].astype(np.int16)
    lum_d = rgb_d.mean(axis=2)
    chroma_d = rgb_d.max(axis=2) - rgb_d.min(axis=2)
    skin_like = (rgb_d[:, :, 0] - rgb_d[:, :, 2]) > 16
    face_protect = np.zeros((h_d, w_d), dtype=bool)
    face_protect[int(h_d * 0.08) : int(h_d * 0.22), int(w_d * 0.42) : int(w_d * 0.60)] = True
    white_island = (c_arr[:, :, 3] > 0) & (~face_protect) & (~skin_like) & (lum_d > 152) & (chroma_d < 26)
    c_arr[white_island, 3] = 0

    # Defringe 2px pale paper-background halo around hair curls using pure-PIL MaxFilter on zero-alpha mask
    zero_mask_im = Image.fromarray(np.where(c_arr[:, :, 3] < 40, 255, 0).astype(np.uint8), mode="L")
    near_bg = np.asarray(zero_mask_im.filter(ImageFilter.MaxFilter(5)), dtype=np.uint8) > 128
    pale_halo = near_bg & (c_arr[:, :, 3] > 0) & (~face_protect) & (~skin_like) & (lum_d > 102)
    for ch_i in range(3):
        c_arr[:, :, ch_i] = np.where(pale_halo, (c_arr[:, :, ch_i].astype(np.float32) * 0.42).astype(np.uint8), c_arr[:, :, ch_i])
    c_arr[:, :, 3] = np.where(pale_halo, (c_arr[:, :, 3].astype(np.float32) * 0.28).astype(np.uint8), c_arr[:, :, 3])

    _zero_transparent_rgb(c_arr)
    clean = _sharpen_rgb(Image.fromarray(c_arr, mode="RGBA"), radius=0.9, percent=128, threshold=2)

    # Precise eye centroids in dress image inside tight pupil bands (excluding red bangs above y=139)
    d_arr = np.array(clean, dtype=np.uint8)
    dr, dg, db = d_arr[:, :, 0].astype(int), d_arr[:, :, 1].astype(int), d_arr[:, :, 2].astype(int)
    pupil_red = (dr > 145) & (dg < 75) & (db < 75) & ((dr - dg) > 65)
    src_l = (367.0, 144.0)
    src_r = (424.0, 143.0)
    l_band = pupil_red[139:152, 355:380]
    r_band = pupil_red[139:152, 412:437]
    if l_band.any():
        lys, lxs = np.where(l_band)
        src_l = (355.0 + float(lxs.mean()), 139.0 + float(lys.mean()))
    if r_band.any():
        rys, rxs = np.where(r_band)
        src_r = (412.0 + float(rxs.mean()), 139.0 + float(rys.mean()))

    slx, sly = src_l
    srx, sry = src_r
    tlx, tly = target_left_eye
    trx, try_ = target_right_eye
    src_dx, src_dy = srx - slx, sry - sly
    tgt_dx, tgt_dy = trx - tlx, try_ - tly
    src_dist = math.hypot(src_dx, src_dy) or 1.0
    tgt_dist = math.hypot(tgt_dx, tgt_dy) or 1.0
    scale = tgt_dist / src_dist
    theta = math.atan2(tgt_dy, tgt_dx) - math.atan2(src_dy, src_dx)
    cos_t, sin_t = math.cos(theta) * scale, math.sin(theta) * scale
    scx, scy = 0.5 * (slx + srx), 0.5 * (sly + sry)
    tcx, tcy = 0.5 * (tlx + trx), 0.5 * (tly + try_)

    a_fwd = np.array([[cos_t, -sin_t], [sin_t, cos_t]], dtype=np.float64)
    inv_a = np.linalg.inv(a_fwd)
    t_vec = np.array([tcx, tcy], dtype=np.float64) - a_fwd @ np.array([scx, scy], dtype=np.float64)
    off = -inv_a @ t_vec
    coeffs = (inv_a[0, 0], inv_a[0, 1], off[0], inv_a[1, 0], inv_a[1, 1], off[1])
    warped = clean.transform((CANVAS_W, CANVAS_H), Image.Transform.AFFINE, coeffs, resample=Image.Resampling.BICUBIC)
    w_arr = np.array(warped, dtype=np.uint8)

    fade_start, fade_end = 1175, 1244
    for y in range(fade_start, CANVAS_H):
        if y >= fade_end:
            w_arr[y, :, 3] = 0
        else:
            t = 1.0 - (y - fade_start) / float(fade_end - fade_start)
            w_arr[y, :, 3] = np.round(w_arr[y, :, 3].astype(np.float32) * t).astype(np.uint8)
    _zero_transparent_rgb(w_arr)
    return w_arr


def build_rig(ref_dir: Path | None = None, out_dir: Path | None = None) -> Path:
    """Build LISA's crisp, seam-free portrait 2D rig manifest and RGBA sprite textures."""
    ref_path = Path(ref_dir or DEFAULT_REF_DIR)
    out_path = Path(out_dir or DEFAULT_OUT_DIR)

    missing = [name for name in REQUIRED_REFS if not (ref_path / name).is_file()]
    if missing:
        raise FileNotFoundError(f"Missing required LISA reference asset(s) in {ref_path}: {missing}")

    parts_dir = out_path / "parts"
    expr_dir = out_path / "expressions"
    parts_dir.mkdir(parents=True, exist_ok=True)
    expr_dir.mkdir(parents=True, exist_ok=True)

    # Remove stale legacy sliced limb PNGs if present
    for old_png in list(parts_dir.glob("*.png")) + list(expr_dir.glob("*.png")):
        old_png.unlink(missing_ok=True)

    # Load standing approved artwork (767 x 2051 RGBA) and place cleanly on 960 x 1260
    standing = _sharpen_rgb(Image.open(ref_path / "lisa-standing-approved.png").convert("RGBA"), radius=0.9, percent=130, threshold=2)
    canvas = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
    offset_x, offset_y = 66, 16
    crop_stand = standing.crop((0, 0, standing.width, min(standing.height, CANVAS_H - offset_y - 12)))
    canvas.alpha_composite(crop_stand, (offset_x, offset_y))
    arr = np.array(canvas, dtype=np.uint8)

    # Soft bottom thigh fade (y = 1175..1244)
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
    a = arr[:, :, 3] > 6

    # 1. Unified seamless BODY: Cute Dress default (`body.png`) + Classic Outfit (`body_classic.png`)
    classic_img, classic_meta = _make_seamless_body_part(arr, yy, xx, is_dress=False)
    if DEFAULT_DRESS_PATH.is_file():
        dress_arr = _align_dress_canvas(DEFAULT_DRESS_PATH, left_eye, right_eye)
        body_img, body_meta = _make_seamless_body_part(dress_arr, yy, xx, is_dress=True)
        classic_img.save(parts_dir / "body_classic.png", optimize=True)
    else:
        body_img, body_meta = classic_img, classic_meta
        classic_img.save(parts_dir / "body_classic.png", optimize=True)
    body_img.save(parts_dir / "body.png", optimize=True)

    # 2. Seamless HEAD + front bangs + cross earrings (keep full chin opacity down to y=298, fade neck 298..322)
    head_fade = 1.0 - np.clip((yy - 298.0) / 24.0, 0.0, 1.0)
    head_bool = a & (yy >= 20) & (yy <= 324) & (xx >= 295) & (xx <= 665)
    head_img, head_meta = _crop_part(arr, head_bool, (480.0, 298.0), feather_mask=head_fade)
    head_img.save(parts_dir / "head.png", optimize=True)

    # 3. Align all 8 tiles from lisa-expressions.png to exact standing eye geometry
    sheet = Image.open(ref_path / "lisa-expressions.png").convert("RGBA")
    names = ["neutral", "warm_smile", "laugh", "serious", "angry", "sad_worried", "surprised", "playful_wink"]
    tile_w, tile_h = sheet.width // 4, sheet.height // 2

    raw_tiles: dict[str, Image.Image] = {}
    for idx, ename in enumerate(names):
        r_idx, c_idx = idx // 4, idx % 4
        tile = sheet.crop((c_idx * tile_w, r_idx * tile_h, (c_idx + 1) * tile_w, (r_idx + 1) * tile_h))
        raw_tiles[ename] = _remove_light_studio_bg(tile)

    # All 8 tiles in lisa-expressions.png share identical camera framing:
    # Eyes centered around L=(152.0, 194.5), R=(228.0, 192.5) (76px apart, nearly level).
    shared_tile_eyes = ((152.0, 194.5), (228.0, 192.5))
    aligned_tiles: dict[str, Image.Image] = {
        ename: _sharpen_rgb(_align_tile_to_canvas(tile_im, (left_eye, right_eye), shared_tile_eyes), radius=0.85, percent=118, threshold=2)
        for ename, tile_im in raw_tiles.items()
    }

    # 4. Auxiliary live irises, eyelids, cheek blush, mouths + 8 expressions
    aux_meta = _build_auxiliary_face_sprites(arr, left_eye, right_eye, mouth, parts_dir, aligned_tiles)
    expr_meta = _extract_expressions(aligned_tiles, expr_dir, left_eye, right_eye, mouth)

    # 5. Pre-rendered creamy Gaussian-blurred bokeh studio backdrop (zero per-frame blur CPU cost)
    bg_w, bg_h = 640, 400
    by, bx = np.mgrid[0:bg_h, 0:bg_w].astype(np.float32)
    nx = bx / float(bg_w)
    ny = by / float(bg_h)
    bg = np.zeros((bg_h, bg_w, 3), dtype=np.float32)
    bg[:, :, 0] = 8.0
    bg[:, :, 1] = 6.0
    bg[:, :, 2] = 10.0

    # Soft studio glow + warm burgundy/rose bokeh orbs
    orbs = [
        (0.50, 0.44, 0.36, 0.36, (108.0, 16.0, 42.0), 0.72),
        (0.32, 0.28, 0.16, 0.22, (158.0, 28.0, 62.0), 0.42),
        (0.68, 0.34, 0.18, 0.24, (132.0, 22.0, 56.0), 0.38),
        (0.24, 0.62, 0.14, 0.20, (118.0, 18.0, 48.0), 0.34),
        (0.74, 0.64, 0.15, 0.21, (145.0, 24.0, 58.0), 0.36),
        (0.45, 0.22, 0.10, 0.14, (195.0, 55.0, 88.0), 0.26),
        (0.58, 0.56, 0.11, 0.15, (180.0, 44.0, 78.0), 0.24),
    ]
    for ox, oy, rx_o, ry_o, col, strength in orbs:
        d2 = ((nx - ox) / rx_o) ** 2 + ((ny - oy) / ry_o) ** 2
        w_orb = np.exp(-1.9 * d2) * strength
        for ch_i in range(3):
            bg[:, :, ch_i] += col[ch_i] * w_orb

    # Outer dark vignette so corners stay crisp #08060a
    vd = np.sqrt(((nx - 0.5) / 0.52) ** 2 + ((ny - 0.48) / 0.52) ** 2)
    vig = np.clip(1.0 - np.maximum(0.0, vd - 0.55) / 0.45, 0.08, 1.0)
    bg = bg * vig[:, :, None]
    bg_im = Image.fromarray(np.clip(np.round(bg), 0, 255).astype(np.uint8), mode="RGB").filter(
        ImageFilter.GaussianBlur(radius=22.0)
    )
    bg_im.save(out_path.parent / "stage_bg.png", optimize=True)

    manifest = {
        "version": "3.0.0",
        "character": "LISA",
        "mode": "seamless_bust_face_lips",
        "canvas": [CANVAS_W, CANVAS_H],
        "landmarks": {
            "left_eye": [round(left_eye[0], 2), round(left_eye[1], 2)],
            "right_eye": [round(right_eye[0], 2), round(right_eye[1], 2)],
            "mouth": [round(mouth[0], 2), round(mouth[1], 2)],
            "face_center": [round(face_cx, 2), round(face_cy, 2)],
            "bust_bottom_y": 645,
        },
        "anatomy": {
            "hair": "long wavy burgundy hair integrated seamlessly in body + head",
            "neck": "collarbones + lace choker + cross necklace in seamless body",
            "ear": "cross earrings integrated in head silhouette",
            "arm": "static relaxed velvet dress sleeves integrated in seamless body",
            "hand": "static hands integrated in seamless body",
            "skirt": "flared gothic-chic lace mini dress skirt with waist bow",
            "thighs": "softly faded thigh-up lower crop visible on zoom-out",
        },
        "outfits": {
            "default": "dress",
            "dress": {"file": "parts/body.png", **body_meta},
            "classic": {"file": "parts/body_classic.png", **classic_meta},
        },
        "parts": {
            "body": {"file": "parts/body.png", **body_meta},
            "body_classic": {"file": "parts/body_classic.png", **classic_meta},
            "head": {"file": "parts/head.png", **head_meta},
            **aux_meta,
        },
        "expressions": expr_meta,
    }

    rig_json = out_path / "rig.json"
    rig_json.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return rig_json


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build LISA Amika-style 2D portrait rig assets.")
    parser.add_argument("--ref-dir", type=Path, default=DEFAULT_REF_DIR, help="Reference artwork folder")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_DIR, help="Output assets directory")
    args = parser.parse_args(argv)
    try:
        rig_path = build_rig(ref_dir=args.ref_dir, out_dir=args.out)
        print(f"Built LISA portrait rig: {rig_path}")
        return 0
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
