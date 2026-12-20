"""
relief_clay.py — "Clay render" relief: heightmap from an image that is ALREADY a shaded
clay / bas-relief render (e.g. an AI-generated grey relief on a black background).

Why a separate path: in such an image the brightness IS the carved shading (lapel edges,
hat texture, eye sockets). A monocular depth model only recovers the broad form and
smooths that shading away, so here depth gives the form and the image's own brightness
gives the carved detail. Steps (all CPU, numpy + OpenCV):

  1. brightness map (mean RGB) with isolated-speck cleanup, then an edge-preserving
     (guided-filter) denoise whose strength follows `smooth`
  2. silhouette = everything not in the black background connected to the image border
     (falls back to an AI mask when the image has no black background)
  3. level the depth: remove the tilt of the background plane, then the residual slope
     along the subject's bright outer band
  4. shading detail: brightness minus its broad lighting (only what is finer than size/40),
     fine ripples below a threshold removed (coring: skin grain, JPEG noise), dark dips
     limited (`pit`: pupils and cast shadows would otherwise carve deep holes)
  5. height = depth + mix * shading detail, background forced to 0 (crisp outline)
  6. small extra lift on broad convex areas
  7. edge-preserving (Perona-Malik) smoothing; more passes with higher `smooth`
  8. detail transfer: add the image's mid-scale shading that the depth is missing
  9. optional "high speed" profile (gamma lift), rescale so the true top is 1 (no flat
     clipped tips), then an optional height curve
  Every step except the mix fades out near the outline (edge_protection), so the
  silhouette edge stays clean.

Contract: clay_relief_heightmap(rgb uint8 HxWx3, depth HxW float, mask=None) ->
(height float32 HxW in [0,1], background exactly 0; silhouette bool HxW).
"""
import numpy as np
import cv2

BLACK_LEVEL = 5 / 255.0          # pixels at or below this count as "black background"
MIN_BG_PIXELS = 100              # fewer exterior black pixels than this = no black background


def brightness(rgb):
    """Mean of R, G, B in [0,1] (not perceptual luma: a grey clay render is neutral)."""
    return (np.asarray(rgb, np.float32).mean(axis=2) / 255.0).astype(np.float32)


def despeckle(g, thresh=0.06, strength=0.72):
    """Pull isolated outlier pixels (JPEG specks, dust) toward their 3x3 median.
    Only pixels that differ from the median by more than `thresh` AND by more than
    the local spread of their neighbours are touched, so real edges survive."""
    med = cv2.medianBlur(g, 3)
    k = np.ones((3, 3), np.uint8)
    spread = cv2.dilate(med, k) - cv2.erode(med, k)
    diff = g - med
    fix = np.abs(diff) > np.maximum(thresh, 0.7 * spread)
    out = g.copy()
    out[fix] -= strength * diff[fix]
    return out


def exterior_black(g, level=BLACK_LEVEL):
    """Black pixels connected (4-way) to the image border = the background."""
    black = (g <= level).astype(np.uint8)
    if not black.any():
        return np.zeros(g.shape, bool)
    _, lab = cv2.connectedComponents(black, connectivity=4)
    border = np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]])
    ids = np.unique(border[border > 0])
    return np.isin(lab, ids)


def has_black_background(rgb):
    return int(exterior_black(brightness(rgb)).sum()) >= MIN_BG_PIXELS


def _smoothstep(x):
    return x * x * (3.0 - 2.0 * x)


def _blur(x, sigma):
    """Gaussian blur. Wide blurs (sigma > 8 px) run on an area-downscaled copy and are
    scaled back up: same result to within ~1e-3 of the range, 10-50x faster at 2K/4K."""
    sigma = float(sigma)
    if sigma <= 8 or min(x.shape[:2]) < 64:
        return cv2.GaussianBlur(x, (0, 0), sigma, borderType=cv2.BORDER_REPLICATE)
    f = max(2, int(sigma / 3))                      # keep >= 3 px of sigma at the small size
    H, W = x.shape[:2]
    p = f * int(np.ceil(3 * sigma / f))             # replicate-pad first, so edges match too
    xp = cv2.copyMakeBorder(x, p, p + (-H) % f, p, p + (-W) % f, cv2.BORDER_REPLICATE)
    Hp, Wp = xp.shape[:2]
    small = cv2.resize(xp, (Wp // f, Hp // f), interpolation=cv2.INTER_AREA)
    # area averaging already blurred by a box of width f (variance f^2/12)
    s = np.sqrt(max(sigma * sigma - f * f / 12.0, 1.0)) / f
    small = cv2.GaussianBlur(small, (0, 0), s, borderType=cv2.BORDER_REPLICATE)
    return np.ascontiguousarray(cv2.resize(small, (Wp, Hp), interpolation=cv2.INTER_CUBIC)[p:p + H, p:p + W])


def edge_protection(sil):
    """0 at the outline, ramping smoothly to 1 inside. The protected band and the ramp
    scale with the subject's size (8 % / 10 % of its smaller half-extent)."""
    sil = np.asarray(sil, bool)
    if not sil.any():
        return np.zeros(sil.shape, np.float32)
    ys, xs = np.nonzero(sil)
    scale = max(min((xs.max() - xs.min()) / 2.0, (ys.max() - ys.min()) / 2.0), 1.0)
    protected = max(1, round(scale * 0.08))
    transition = max(1, round(scale * 0.10))
    # city-block distance to the outside; the image frame counts as outside
    pad = np.pad(sil, 1, constant_values=False).astype(np.uint8)
    dist = cv2.distanceTransform(pad, cv2.DIST_L1, 3)[1:-1, 1:-1] - 1.0
    p = np.clip((dist - protected) / transition, 0.0, 1.0).astype(np.float32)
    p = _smoothstep(p)
    soft = _blur(p, 2.0)
    soft[p == 0] = 0.0
    soft[p == 1] = 1.0
    return (soft * sil).astype(np.float32)


def _fit_plane(d, sel, with_offset=True):
    """Least-squares a*x + b*y (+ c) over the selected pixels; returns the plane image."""
    h, w = d.shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    xx /= max(w - 1, 1)
    yy /= max(h - 1, 1)
    xx -= 0.5
    yy -= 0.5
    A = np.column_stack([xx[sel], yy[sel], np.ones(int(sel.sum()), np.float32)])
    a, b, c = np.linalg.lstsq(A, d[sel].astype(np.float64), rcond=None)[0]
    return (a * xx + b * yy + (c if with_offset else 0.0)).astype(np.float32)


def level_depth(d, g, exterior, sil):
    """Remove the camera tilt the depth model adds: fit a plane to the background and
    subtract it, then subtract the residual SLOPE seen along the subject's bright outer
    band (where a relief should sit flat on its plate)."""
    d = d.astype(np.float32)
    if exterior.sum() >= MIN_BG_PIXELS:
        d = d - _fit_plane(d, exterior)
    h, w = d.shape
    band = max(1, round(min(h, w) * 0.02))
    k = cv2.getStructuringElement(cv2.MORPH_RECT, (2 * band + 1, 2 * band + 1))
    inner = cv2.erode(np.pad(sil, band, constant_values=False).astype(np.uint8), k)
    inner = inner[band:-band, band:-band].astype(bool)
    ref = sil & ~inner & (g > 100 / 255.0)
    if ref.sum() >= MIN_BG_PIXELS:
        d = d - _fit_plane(d, ref, with_offset=False)
    return d


def _top(h, sil):
    """Highest point of the subject, lightly blurred so one stray pixel can't set it.
    A percentile would clip the real summit (the nose tip is the top 0.1 %) flat."""
    return float(_blur(h, 2.0)[sil].max())


def _normalize_depth(d, exterior, sil):
    """Background plane -> 0, subject top -> 1. Keeps the step between plate and subject
    (normalizing inside the subject alone would sink its lowest parts into the plate)."""
    if exterior.sum() >= MIN_BG_PIXELS:
        lo = float(np.median(d[exterior]))
    else:
        lo = float(np.percentile(d[sil], 0.5))
    hi = _top(d, sil)
    return np.clip((d - lo) / max(hi - lo, 1e-8), 0.0, 1.0).astype(np.float32)


def guided_filter(I, p, r, eps):
    """He et al. guided filter (box-filter form): edge-preserving smoothing of p guided by I."""
    k = (2 * int(r) + 1, 2 * int(r) + 1)
    mean_I, mean_p = cv2.boxFilter(I, -1, k), cv2.boxFilter(p, -1, k)
    cov_Ip = cv2.boxFilter(I * p, -1, k) - mean_I * mean_p
    var_I = cv2.boxFilter(I * I, -1, k) - mean_I * mean_I
    a = cov_Ip / (var_I + eps)
    b = mean_p - a * mean_I
    return cv2.boxFilter(a, -1, k) * I + cv2.boxFilter(b, -1, k)


def _masked_blur(x, m, sigma):
    return _blur(x * m, sigma) / np.maximum(_blur(m, sigma), 1e-6)


def denoise_brightness(g, smooth):
    """Edge-preserving denoise: removes skin grain and JPEG noise, keeps carved edges."""
    if smooth <= 0:
        return g
    size = max(g.shape)
    r = max(1, round(size / 500 * (1 + 4 * smooth)))
    return guided_filter(g, g, r, (0.005 + 0.04 * smooth) ** 2).astype(np.float32)


def shading_detail(gc, sil, smooth=0.5, pit=0.3):
    """The image's shading with its broad lighting removed (only what is finer than
    size/40), small fine ripples cored away and dark dips limited."""
    m = sil.astype(np.float32)
    size = max(gc.shape)
    s_small, s_large = max(size / 200.0, 1.0), max(size / 40.0, 2.0)
    detail = gc - _masked_blur(gc, m, s_large)
    fine = gc - _masked_blur(gc, m, s_small)
    t = 0.003 + 0.015 * smooth
    cored = np.sign(fine) * np.maximum(np.abs(fine) - t, 0.0)
    detail = detail - fine + cored
    return np.where(detail < 0, detail * (1.0 - pit), detail).astype(np.float32)


def convex_lift(h, sil, prot, amount=0.05):
    """Lift broad convex areas (cheeks, lapels, petals) a little, most at mid-height."""
    sigma = max(h.shape) / 100.0
    curv = -cv2.Laplacian(_blur(h, sigma), cv2.CV_32F)
    convex = np.maximum(curv, 0.0)
    if not sil.any():
        return h
    ref = max(float(np.percentile(convex[sil], 95)), 1e-8)
    convex = _blur(np.clip(convex / ref, 0.0, 1.0), sigma * 0.5)
    return h + amount * convex * h * (1.0 - h) * prot


def edge_preserving_smooth(h, prot, iters=5, kappa=0.015, dt=0.20):
    """Perona-Malik diffusion: smooths small bumps, stops at height steps > ~kappa."""
    z = h.astype(np.float32).copy()
    for _ in range(int(iters)):
        p = np.pad(z, 1, mode="edge")
        upd = np.zeros_like(z)
        for nb in (p[:-2, 1:-1], p[2:, 1:-1], p[1:-1, :-2], p[1:-1, 2:]):
            diff = nb - z
            upd += diff / (1.0 + (diff / kappa) ** 2)
        z += dt * upd * prot
    return z


def detail_transfer(h, g, sil, prot, amount=0.5):
    """Add the image's mid-scale shading (band-pass between size/200 and size/40) that
    the height is missing. Mask-normalized blurs keep the black background out; the
    correction is clipped, softened near any boundary and compressed against the
    available headroom so it never punches through the top or the plate."""
    m = sil.astype(np.float32)
    size = max(h.shape)
    s_small, s_large = max(size / 200.0, 1.0), max(size / 40.0, 2.0)
    ws, wl = _blur(m, s_small), _blur(m, s_large)

    def band(x):
        xm = x * m
        return _blur(xm, s_small) / np.maximum(ws, 1e-6) - _blur(xm, s_large) / np.maximum(wl, 1e-6)

    missing = np.clip(band(g) - band(h), -0.15, 0.15)
    missing = _blur(missing, s_small)
    edge = _smoothstep(np.clip((ws - 0.90) / 0.09, 0.0, 1.0))
    corr = missing * amount * prot * edge * m
    zmin, zmax = float(h[sil].min()), float(h[sil].max())
    room = np.maximum(np.where(corr >= 0, zmax - h, h - zmin), 0.0)
    corr = corr * room / (room + np.abs(corr) + 1e-8)
    return h + corr


def high_speed_profile(h, sil, prot, gamma=1.2):
    """Gamma lift inside the subject (keeps the top height): deeper valleys, bolder form."""
    zmax = float(h[sil].max()) if sil.any() else 1.0
    if zmax <= 0:
        return h
    lifted = np.power(np.clip(h / zmax, 0.0, 1.0), gamma) * zmax
    return h + (lifted - h) * prot


def soft_top(v, knee=0.85):
    """Fit values into [0, 1] without a clipped plateau: unchanged if the peak is <= 1,
    else everything above `knee` is compressed by a smooth rational curve (slope 1 at the
    knee) chosen so the peak lands exactly on 1. Order and slopes above the knee are kept."""
    v = np.maximum(v, 0.0).astype(np.float32)
    peak = float(v.max()) if v.size else 0.0
    if peak <= 1.0:
        return v
    factor = (peak - 1.0) / ((1.0 - knee) * (peak - knee))
    over = v > knee
    e = v[over] - knee
    v[over] = np.minimum(knee + e / (1.0 + factor * e), 1.0)
    return v


FINE_TUNE_KEYS = ("brightness", "contrast", "intensity", "highlights", "shadows", "midtones")


def _smooth_range(a, b, x):
    return _smoothstep(np.clip((x - a) / (b - a), 0.0, 1.0))


def fine_tune(h, sil, brightness=0, contrast=0, intensity=0, highlights=0, shadows=0,
              midtones=0):
    """Tonal 'geometry fine tune' on the finished height, each control -100..100:
    contrast around mid-height, brightness = overall lift, intensity = overall scale,
    shadows / midtones / highlights = lift of the low / middle / high heights only.
    Values pushed past the top roll off softly (no flat clipped plateaus); the
    background stays 0."""
    if not any((brightness, contrast, intensity, highlights, shadows, midtones)):
        return h
    v = (h - 0.5) * (1.0 + contrast / 100.0) + 0.5
    v = (v + brightness / 255.0) * (1.0 + intensity / 100.0)
    v += (shadows / 255.0) * (1.0 - _smooth_range(0.10, 0.45, h))
    v += (highlights / 255.0) * _smooth_range(0.55, 0.90, h)
    v += (midtones / 255.0) * np.maximum(0.0, 1.0 - np.abs(h - 0.5) * 2.0)
    return np.where(sil, soft_top(v), 0.0).astype(np.float32)


def clay_relief_heightmap(rgb, depth, mask=None, mix=0.25, detail=0.5, profile="full",
                          smooth=0.5, pit=0.3, curve=1.0, lift=0.05, tune=None):
    """Full clay-render pipeline. `rgb` uint8 HxWx3; `depth` any-size float map with
    near = high; `mask` optional soft subject mask (used only when the image has no
    black background). `smooth` 0..1 removes surface noise, `pit` 0..1 limits how deep
    dark spots carve, `curve` >1 deepens / <1 flattens the height curve; `tune` =
    optional dict of fine_tune() controls (FINE_TUNE_KEYS, -100..100).
    Returns (height float32 [0,1] with background 0, silhouette)."""
    rgb = np.asarray(rgb)
    H, W = rgb.shape[:2]
    g = despeckle(brightness(rgb))
    exterior = exterior_black(g)
    if exterior.sum() < MIN_BG_PIXELS:
        if mask is not None:
            m = np.asarray(mask, np.float32)
            if m.shape != (H, W):
                m = cv2.resize(m, (W, H), interpolation=cv2.INTER_LINEAR)
            exterior = m < 0.5
        else:
            exterior = np.zeros((H, W), bool)
    sil = ~exterior
    if not sil.any():
        sil = np.ones((H, W), bool)
        exterior = ~sil

    d = np.asarray(depth, np.float32)
    if d.shape != (H, W):
        d = cv2.resize(d, (W, H), interpolation=cv2.INTER_LINEAR)
    d = _normalize_depth(level_depth(d, g, exterior, sil), exterior, sil)

    gc = denoise_brightness(g, smooth)
    h = d + mix * 1.2 * shading_detail(gc, sil, smooth, pit)
    h[~sil] = 0.0
    prot = edge_protection(sil)
    h = convex_lift(h, sil, prot, lift)
    h[~sil] = 0.0
    h = edge_preserving_smooth(h, prot, iters=int(round(5 + 15 * smooth)))
    h[~sil] = 0.0
    h = detail_transfer(h, gc, sil, prot, detail)
    if profile == "high_speed":
        h = high_speed_profile(h, sil, prot)
    h[~sil] = 0.0
    h = np.where(sil, soft_top(h / max(_top(h, sil), 1e-6), knee=0.95), 0.0)
    if curve != 1.0:
        h = np.power(h, float(curve))
    if tune:
        h = fine_tune(h, sil, **{k: float(tune.get(k, 0) or 0) for k in FINE_TUNE_KEYS})
    return h.astype(np.float32), sil


def shade(height, depth_ratio=0.06, tint=(0.86, 0.62, 0.36)):
    """Lit render of a heightmap for on-screen judging (RGB uint8, warm clay tone).
    `depth_ratio` = relief height as a fraction of the plate width."""
    h = np.asarray(height, np.float32)
    z = h * depth_ratio * max(h.shape)
    gy, gx = np.gradient(z)
    n = np.dstack([-gx, -gy, np.ones_like(z)])
    n /= np.linalg.norm(n, axis=2, keepdims=True)
    L = np.array([-0.45, -0.55, 0.70], np.float32)
    L /= np.linalg.norm(L)
    half = L + np.array([0, 0, 1.0], np.float32)
    half /= np.linalg.norm(half)
    diffuse = np.clip((n * L).sum(2), 0, 1)
    spec = np.clip((n * half).sum(2), 0, 1) ** 40
    c = 0.18 + 0.72 * diffuse
    img = np.dstack([c * tint[0], c * tint[1], c * tint[2]]) + spec[..., None] * 0.35
    return (np.clip(img, 0, 1) * 255).astype(np.uint8)
