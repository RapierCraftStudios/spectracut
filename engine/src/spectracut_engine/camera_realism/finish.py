"""Plate finishing in numpy (works inside Blender's python and on Arch; no PIL/scipy). Operates on display-referred float
RGB arrays (H, W, 3) in 0..1. Order (``finish_frame``): lateral CA (plate only) -> halation + bloom (hot highlights only,
plate only) -> onion-ring edge on bokeh highlights -> type restored from its own pass -> vignette -> barrel distortion +
crop (everything, type included, because distortion is the lens) -> highlight shoulder -> grain + sensor noise.
Nothing here sharpens."""
from __future__ import annotations

import numpy as np

LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


def luma(a): return a @ LUMA


def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / max(e1 - e0, 1e-6), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def _radius(h, w, cx=None, cy=None):
    """Normalised radius: 0 at centre, 1 at the corner."""
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    cx = (w - 1) / 2 if cx is None else cx; cy = (h - 1) / 2 if cy is None else cy
    return np.hypot(xs - cx, ys - cy) / np.hypot(cx, cy), xs, ys


def sample(img, xs, ys):
    """Bilinear sample of ``img`` (H, W[, C]) at float pixel coords; out-of-range clamps to the edge."""
    h, w = img.shape[:2]
    x = np.clip(xs, 0, w - 1.001); y = np.clip(ys, 0, h - 1.001)
    x0 = x.astype(np.int32); y0 = y.astype(np.int32); fx = (x - x0).astype(np.float32); fy = (y - y0).astype(np.float32)
    if img.ndim == 3: fx = fx[..., None]; fy = fy[..., None]
    a = img[y0, x0]; b = img[y0, x0 + 1]; c = img[y0 + 1, x0]; d = img[y0 + 1, x0 + 1]
    return (a * (1 - fx) + b * fx) * (1 - fy) + (c * (1 - fx) + d * fx) * fy


def _gauss_kernel(sigma):
    r = max(1, int(np.ceil(sigma * 3)))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2).astype(np.float32)
    return k / k.sum()


def _blur_small(a, sigma):
    k = _gauss_kernel(sigma); r = len(k) // 2
    for ax in (0, 1):
        pad = [(0, 0)] * a.ndim; pad[ax] = (r, r)
        p = np.pad(a, pad, mode="edge"); out = np.zeros_like(a)
        for i, kv in enumerate(k):
            sl = [slice(None)] * a.ndim; sl[ax] = slice(i, i + a.shape[ax])
            out += kv * p[tuple(sl)]
        a = out
    return a


def _down(a, f):
    h, w = a.shape[:2]; h2, w2 = h // f * f, w // f * f
    b = a[:h2, :w2]
    return b.reshape(h2 // f, f, w2 // f, f, *a.shape[2:]).mean(axis=(1, 3))


def _up(a, h, w):
    sh, sw = a.shape[:2]
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    return sample(a, (xs + 0.5) * sw / w - 0.5, (ys + 0.5) * sh / h - 0.5)


def blur(a, radius_px):
    """Gaussian blur with sigma ``radius_px`` for any size: big radii go via a down/up-sampled pyramid (smooth, cheap)."""
    if radius_px < 3.0: return _blur_small(a, max(radius_px, 0.3))
    f = int(2 ** np.floor(np.log2(radius_px / 2.5)))
    f = max(f, 1)
    d = _down(a, f)
    d = _blur_small(d, radius_px / f)
    return _up(d, a.shape[0], a.shape[1])


def lateral_ca(img, px_at_corner, type_free=True):
    """Radial red/blue shift (red out, blue in), growing with r^2 (zero at the centre). Plate only."""
    h, w = img.shape[:2]
    r, xs, ys = _radius(h, w)
    cx, cy = (w - 1) / 2, (h - 1) / 2
    diag = np.hypot(cx, cy)
    out = img.copy()
    for ch, sign in ((0, +1.0), (2, -1.0)):
        s = sign * px_at_corner * r * r / diag     # fractional radial displacement (px / px)
        out[..., ch] = sample(img[..., ch], cx + (xs - cx) * (1 - s), cy + (ys - cy) * (1 - s))
    return out


def halation_bloom(img, lens_halation, tint, threshold, bloom, bloom_threshold, width_px):
    """Add a warm halation (wide, tinted) and a neutral bloom (tighter) built ONLY from pixels above the threshold."""
    L = luma(img)
    out = img
    if lens_halation > 0:
        m = smoothstep(threshold, min(threshold + 0.22, 1.0), L)[..., None]
        hot = blur(img * m, max(width_px * 0.002, 1.0))     # pre-smooth so noisy highlights cannot print a blotchy halo
        wide = blur(hot, width_px * 0.012)
        out = out + wide * np.array(tint, dtype=np.float32) * lens_halation
    if bloom > 0:
        m = smoothstep(bloom_threshold, min(bloom_threshold + 0.1, 1.0), L)[..., None]
        out = out + blur(img * m, width_px * 0.0035) * bloom
    return out


def onion_rings(img, strength, ring_px, threshold=0.85, fraction=0.45):
    """Faint concentric ring structure on out-of-focus highlights: convolve the hot-highlight layer with a thin annulus of
    radius ``ring_px`` and add it at ``strength``. Rings are weak (a few % of the highlight), as on a real aspheric prime."""
    if strength <= 0 or ring_px < 3: return img
    L = luma(img); m = smoothstep(threshold, 1.0, L)
    f = max(int(ring_px // 6), 1)
    d = _down(m, f); h, w = d.shape
    rr = max(ring_px / f, 1.5)
    k = np.zeros((h, w), dtype=np.float32)
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    dist = np.hypot(xs - w // 2, ys - h // 2)
    k = np.exp(-0.5 * ((dist - rr) / 0.9) ** 2) + 0.5 * np.exp(-0.5 * ((dist - rr * 0.72) / 0.9) ** 2)
    k = np.fft.ifftshift(k / k.sum())
    ring = np.fft.irfft2(np.fft.rfft2(d) * np.fft.rfft2(k), s=d.shape).astype(np.float32)
    ring = np.clip(ring, 0, None)
    ring = _up(ring, img.shape[0], img.shape[1])
    return img + ring[..., None] * strength * fraction * np.array([1.0, 0.96, 0.9], dtype=np.float32)


def vignette(img, strength):
    h, w = img.shape[:2]
    r, _, _ = _radius(h, w)
    g = 1.0 - strength * r * r * (2.0 - r * r)
    return img * g[..., None]


def barrel_crop(arrs, out_w, out_h, k1):
    """Render with overscan, then resample so the output is the distorted (barrel) view cropped to ``out_w x out_h``. The
    same warp is applied to every array in ``arrs`` (plate, type mask) so they stay registered. r_ideal = r_d (1 + k1 r_d^2),
    with r normalised to the half-diagonal of the *output* frame."""
    src_h, src_w = arrs[0].shape[:2]
    ys, xs = np.mgrid[0:out_h, 0:out_w].astype(np.float32)
    cx, cy = (out_w - 1) / 2, (out_h - 1) / 2
    half = np.hypot(cx, cy)
    dx, dy = (xs - cx), (ys - cy)
    r = np.hypot(dx, dy) / half
    s = 1.0 + k1 * r * r
    scx, scy = (src_w - 1) / 2, (src_h - 1) / 2
    sx = scx + dx * s; sy = scy + dy * s
    return [sample(a, sx, sy) for a in arrs]


def shoulder(img, knee=0.9):
    """Soft highlight roll-off: identity below ``knee``, asymptotic to 1.0 above (no hard clip, C1 at the knee)."""
    k = knee
    over = np.clip(img - k, 0, None)
    comp = k + (1 - k) * (1 - np.exp(-over / (1 - k)))
    return np.where(img > k, comp, img)


def grain(img, amount, size_px, chroma, sensor_noise, seed, width_px):
    """Film grain + sensor noise. Grain: gaussian noise at a coarser scale (``size_px`` at 1080p, scaled by resolution), luma-
    weighted so it peaks in the mid-tones and thins in deep shadows and clipped highlights; a small chroma share. Sensor
    noise: near pixel scale, strongest in the shadows. Pure additive, zero-mean (no bias, no sharpening)."""
    h, w = img.shape[:2]
    rng = np.random.default_rng(seed)
    scale = width_px / 1920.0
    gs = max(size_px * scale, 0.8)
    n = rng.standard_normal((h, w, 3)).astype(np.float32)
    lum_n = n.mean(axis=2, keepdims=True); chr_n = n - lum_n
    mix = lum_n * np.float32(1 - chroma) + chr_n * np.float32(chroma) * 1.5
    if gs > 1.0:
        mix = blur(mix, gs * 0.55); mix = mix / (mix.std() + 1e-6)
    else:
        mix = mix / (mix.std() + 1e-6)
    L = np.clip(luma(img), 0, 1)[..., None]
    w_grain = 0.30 + 0.70 * np.sin(np.pi * np.clip(L, 0, 1) ** 0.8) ** 1.0      # mid-tone weighted
    out = img + mix * amount * w_grain
    if sensor_noise > 0:
        s = rng.standard_normal((h, w, 3)).astype(np.float32)
        s = _blur_small(s, 0.55 * max(scale, 1.0)); s = s / (s.std() + 1e-6)
        out = out + s * sensor_noise * (0.35 + 1.0 * (1 - L) ** 1.5)
    return out


def finish_frame(plate, recipe, type_rgba=None, out_size=None, subject_coc_px=0.0, pre_grain=False, grain_seed=None):
    """Run the whole finishing chain. ``plate``: float32 (H, W, 3) display-referred, rendered at ``recipe.render_size()``.
    ``type_rgba``: float32 (H, W, 4) the claims-type pass (straight colour in rgb, coverage in alpha, same size as the plate)
    or None. Returns float32 (out_h, out_w, 3) in 0..1."""
    L, F, C = recipe.lens, recipe.finish, recipe.camera
    out_w, out_h = out_size or (C.width_px, C.height_px)
    w = plate.shape[1]
    x = plate.astype(np.float32)
    if L.softness_px_1080 > 0: x = blur(x, L.softness_px_1080 * w / 1920.0)
    x = lateral_ca(x, L.lateral_ca_px_1080 * w / 1920.0)
    x = halation_bloom(x, L.halation, L.halation_tint, L.halation_threshold, L.bloom, L.bloom_threshold, w)
    if L.onion_rings > 0 and subject_coc_px > 0: x = onion_rings(x, L.onion_rings, subject_coc_px / 2.0)
    x = vignette(x, L.vignette)
    if type_rgba is not None:
        # type is on its own clean pass: composited over the finished plate BEFORE distortion (CA/halation never touched it)
        a = type_rgba[..., 3:4].astype(np.float32)
        x = x * (1 - a) + type_rgba[..., :3].astype(np.float32) * a
    (x,) = barrel_crop([x], out_w, out_h, L.barrel) if L.barrel else (_centre_crop(x, out_w, out_h),)
    x = shoulder(x, F.shoulder)
    if F.black_lift > 0: x = F.black_lift * np.array(F.black_tint, dtype=np.float32) + (1.0 - F.black_lift) * x
    if pre_grain: return x
    return add_grain(x, recipe, grain_seed)


def add_grain(x, recipe, seed=None):
    F = recipe.finish
    x = grain(x, F.grain, F.grain_size_px_1080, F.chroma_grain, F.sensor_noise, F.seed if seed is None else seed, x.shape[1])
    return np.clip(x, 0.0, 1.0)


def _centre_crop(a, w, h):
    H, W = a.shape[:2]; y0 = (H - h) // 2; x0 = (W - w) // 2
    return a[y0:y0 + h, x0:x0 + w]


def clipping_report(img, thr=0.995):
    """Fraction of pixels with every channel at/above ``thr`` (flat clipped white) and the largest fraction in any 64px tile."""
    m = (img >= thr).all(axis=2)
    h, w = m.shape; t = 64
    tiles = m[:h // t * t, :w // t * t].reshape(h // t, t, w // t, t).mean(axis=(1, 3))
    return {"clipped_fraction": float(m.mean()), "worst_tile": float(tiles.max())}


def read_image(path):
    """float32 (H, W, C) 0..1, top row first. Uses bpy when present (16-bit safe), else PIL."""
    try:
        import bpy
        im = bpy.data.images.load(path, check_existing=False); im.colorspace_settings.name = "Non-Color"
        w, h = im.size; n = im.channels
        buf = np.empty(w * h * 4, dtype=np.float32); im.pixels.foreach_get(buf)
        a = buf.reshape(h, w, 4)[::-1]; bpy.data.images.remove(im)
        return np.ascontiguousarray(a if n == 4 else a[..., :3])
    except ImportError:
        from PIL import Image
        im = Image.open(path); im = im.convert("RGBA" if "A" in im.mode else "RGB")
        return np.asarray(im, dtype=np.float32) / 255.0


def write_image(path, arr, bits=8):
    arr = np.clip(arr, 0, 1).astype(np.float32)
    try:
        import bpy
        h, w = arr.shape[:2]
        rgba = np.ones((h, w, 4), dtype=np.float32); rgba[..., :arr.shape[2]] = arr
        im = bpy.data.images.new("fin_out", w, h, alpha=False, float_buffer=True)
        im.colorspace_settings.name = "Non-Color"; im.pixels.foreach_set(rgba[::-1].ravel()); im.update()
        sc = bpy.context.scene; s = sc.render.image_settings
        s.file_format = "PNG"; s.color_depth = str(bits); s.color_mode = "RGB"
        sc.view_settings.view_transform = "Raw"; sc.view_settings.look = "None"
        im.save_render(path, scene=sc); bpy.data.images.remove(im)
    except ImportError:
        from PIL import Image
        Image.fromarray((arr * 255 + 0.5).astype(np.uint8)).save(path)
