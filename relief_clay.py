"""
relief_clay.py — "Clay render" relief: heightmap from an image that is ALREADY a shaded
clay / bas-relief render (e.g. an AI-generated grey relief on a black background).

Why a separate path: in such an image the brightness IS the carved shading (lapel edges,
hat texture, eye sockets). A monocular depth model only recovers the broad form and
smooths that shading away, so here depth gives the form and the image's own brightness
gives the carved detail. Steps (all CPU, numpy + OpenCV):

  1. brightness map (mean RGB) with isolated-speck cleanup
  2. silhouette = everything not in the black background connected to the image border
     (falls back to an AI mask when the image has no black background)
  3. level the depth: remove the tilt of the background plane, then the residual slope
     along the subject's bright outer band
  4. mix: (1 - mix) * depth + mix * brightness, background forced to 0 (crisp outline)
  5. small extra lift on broad convex areas
  6. a few passes of edge-preserving (Perona-Malik) smoothing
  7. detail transfer: add the image's mid-scale shading that the depth is missing
  8. optional "high speed" profile: gamma lift inside the subject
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
    return cv2.GaussianBlur(x, (0, 0), float(sigma), borderType=cv2.BORDER_REPLICATE)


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


def _normalize_depth(d, exterior, sil):
    """Background plane -> 0, subject top -> 1. Keeps the step between plate and subject
    (normalizing inside the subject alone would sink its lowest parts into the plate)."""
    if exterior.sum() >= MIN_BG_PIXELS:
        lo = float(np.median(d[exterior]))
    else:
        lo = float(np.percentile(d[sil], 0.5))
    hi = float(np.percentile(d[sil], 99.8))
    return np.clip((d - lo) / max(hi - lo, 1e-8), 0.0, 1.0).astype(np.float32)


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


def clay_relief_heightmap(rgb, depth, mask=None, mix=0.25, detail=0.5, profile="full",
                          lift=0.05, smooth_iters=5):
    """Full clay-render pipeline. `rgb` uint8 HxWx3; `depth` any-size float map with
    near = high; `mask` optional soft subject mask (used only when the image has no
    black background). Returns (height float32 [0,1] with background 0, silhouette)."""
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

    h = (1.0 - mix) * d + mix * g
    h[~sil] = 0.0
    prot = edge_protection(sil)
    h = convex_lift(h, sil, prot, lift)
    h[~sil] = 0.0
    h = edge_preserving_smooth(h, prot, smooth_iters)
    h[~sil] = 0.0
    h = detail_transfer(h, g, sil, prot, detail)
    if profile == "high_speed":
        h = high_speed_profile(h, sil, prot)
    h[~sil] = 0.0
    return np.clip(h, 0.0, 1.0).astype(np.float32), sil
