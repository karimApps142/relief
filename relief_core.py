"""
relief_core.py: heights to files, on the CPU. 16-bit height map, STL, 3D views, and the projection of a
3D model to a height map. The heights themselves come from the relief engine (relief_picture, relief_photo).
"""
import cv2
import numpy as np
import trimesh
from PIL import Image


def to_heightmap_16bit(height):
    """Heights 0..1 -> 16-bit grey."""
    return (np.clip(height.astype(np.float64), 0.0, 1.0) * 65535.0).astype(np.uint16)


# ----- MESH -> heightmap (orthographic Z render; the pro 'project a 3D model' path) -----
def mesh_to_heightmap(mesh, view="front", resolution=1024):
    """Orthographic depth render of a 3D mesh → a front-surface height field + mask.

    Rotates `view` to face the camera (+Z), then z-buffers the NEAREST surface per pixel
    with a small numpy triangle rasteriser (headless — no OpenGL). This is how ZBrush
    'Bas Relief' / Carveco / Aspire turn a 3D model into a carve-able heightmap, and it
    captures true z-order (ears, nose, profiles).
    Returns (depth HxW float32 [near=high], mask HxW float32 in {0,1})."""
    rot = {
        "front": None,
        "back":   trimesh.transformations.rotation_matrix(np.pi, [0, 1, 0]),
        "left":   trimesh.transformations.rotation_matrix(-np.pi / 2, [0, 1, 0]),
        "right":  trimesh.transformations.rotation_matrix(np.pi / 2, [0, 1, 0]),
        "top":    trimesh.transformations.rotation_matrix(-np.pi / 2, [1, 0, 0]),
        "bottom": trimesh.transformations.rotation_matrix(np.pi / 2, [1, 0, 0]),
    }.get(view)
    m = mesh.copy()
    if rot is not None:
        m.apply_transform(rot)
    v = np.asarray(m.vertices, np.float64)
    f = np.asarray(m.faces, np.int64)
    mn = v.min(0)
    ex = np.maximum(v.max(0) - mn, 1e-9)
    scale = (resolution - 1) / max(ex[0], ex[1])
    W = max(2, int(round(ex[0] * scale)) + 1)
    H = max(2, int(round(ex[1] * scale)) + 1)
    px = (v[:, 0] - mn[0]) * scale
    py = (v[:, 1] - mn[1]) * scale
    pz = v[:, 2]
    zbuf = np.full((H, W), -np.inf)
    tris = np.stack([px[f], py[f], pz[f]], -1)            # (T, 3, 3): rows = [x, y, z]
    for (x0, y0, z0), (x1, y1, z1), (x2, y2, z2) in tris:
        lox = max(int(np.floor(min(x0, x1, x2))), 0); hix = min(int(np.ceil(max(x0, x1, x2))), W - 1)
        loy = max(int(np.floor(min(y0, y1, y2))), 0); hiy = min(int(np.ceil(max(y0, y1, y2))), H - 1)
        if hix < lox or hiy < loy:
            continue
        den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(den) < 1e-12:
            continue
        gy, gx = np.mgrid[loy:hiy + 1, lox:hix + 1]
        a = ((y1 - y2) * (gx - x2) + (x2 - x1) * (gy - y2)) / den
        b = ((y2 - y0) * (gx - x2) + (x0 - x2) * (gy - y2)) / den
        c = 1.0 - a - b
        ins = (a >= 0) & (b >= 0) & (c >= 0)
        if not ins.any():
            continue
        z = a * z0 + b * z1 + c * z2
        sub = zbuf[loy:hiy + 1, lox:hix + 1]              # view into zbuf
        upd = ins & (z > sub)
        sub[upd] = z[upd]
    mask = np.isfinite(zbuf)
    fill = float(zbuf[mask].min()) if mask.any() else 0.0
    depth = np.where(mask, zbuf, fill).astype(np.float32)
    return depth[::-1].copy(), mask[::-1].astype(np.float32).copy()   # flip → upright image


def seat_on_plate(depth, mask, invert=False, base=0.50, fig_span=0.45, bg=0.0):
    """Heights 0..1 of a depth map (near = high): the subject stands on `base` and uses `fig_span` above it;
    everything outside the mask becomes `bg`."""
    m, out = mask > 0.5, np.full(depth.shape, float(bg), np.float32)
    if m.any():
        lo, hi = np.percentile(depth[m], [1, 99])
        d = np.clip((depth[m] - lo) / (hi - lo + 1e-8), 0.0, 1.0)
        out[m] = base + (1.0 - d if invert else d) * fig_span
    return out


# ----- heightmap -> STL and 3D views -----
def heightmap_to_surface(height16, z_scale_mm=8.0, pixel_mm=0.1):
    """Open top-surface mesh — fine for CNC (CAM closes the model)."""
    h = height16.astype(np.float64) / 65535.0
    rows, cols = h.shape
    # image row 0 is the TOP of the picture, so it gets the largest Y: the STL opens
    # upright (Y up) in CAM / slicers / viewers instead of upside down.
    xv, yv = np.meshgrid(np.arange(cols) * pixel_mm, (rows - 1 - np.arange(rows)) * pixel_mm)
    V = np.stack([xv.ravel(), yv.ravel(), (h * z_scale_mm).ravel()], 1)
    idx = np.arange(rows * cols).reshape(rows, cols)
    v00, v10 = idx[:-1, :-1].ravel(), idx[1:, :-1].ravel()
    v01, v11 = idx[:-1, 1:].ravel(), idx[1:, 1:].ravel()
    F = np.concatenate([np.stack([v00, v10, v11], 1),
                        np.stack([v00, v11, v01], 1)], 0)
    return trimesh.Trimesh(vertices=V, faces=F, process=False)


def heightmap_to_packed(height16, path, max_px=640):
    """Small height picture for the browser 3D viewer, a lossless WebP: the height is split over
    two 8-bit channels (R = high byte, G = low byte, B = 0), because browsers decode pictures to
    8 bits per channel. The viewer puts the value together again and makes the mesh itself.
    Heights are rounded to 14 bits (0.0005 mm at 8 mm depth; the files keep all 16), which makes
    it about 40% smaller than a PNG."""
    h = np.asarray(height16)
    rows, cols = h.shape
    scale = min(1.0, float(max_px) / max(rows, cols))
    if scale < 1.0:
        h = cv2.resize(h.astype(np.float32),
                       (max(2, int(round(cols * scale))), max(2, int(round(rows * scale)))),
                       interpolation=cv2.INTER_AREA)
    h = (np.clip(np.round(h), 0, 65531).astype(np.uint16) + 2) & 0xFFFC
    rgb = np.zeros(h.shape + (3,), np.uint8)
    rgb[..., 0] = h >> 8
    rgb[..., 1] = h & 255
    Image.fromarray(rgb, "RGB").save(str(path), "WEBP", lossless=True, quality=10, method=1, exact=True)
    return str(path)


def heightmap_to_preview(height16, z_scale_mm=8.0, pixel_mm=0.1, max_px=320):
    """Lightweight DOWNSAMPLED, viewer-oriented SOLID mesh for the in-browser 3D
    preview. A closed solid renders correctly lit from any angle (an open surface
    goes dark/invisible from the back). The full-res STL (100+ MB) is too heavy
    for a browser, so we downsample. The image Y axis points DOWN while the 3D
    viewer is Y-up; heightmap_to_solid already puts image row 0 at the top (max Y)."""
    h = height16
    rows, cols = h.shape
    scale = min(1.0, float(max_px) / max(rows, cols))
    if scale < 1.0:
        h = cv2.resize(h.astype(np.float32),
                       (max(2, int(cols * scale)), max(2, int(rows * scale))),
                       interpolation=cv2.INTER_AREA).astype(np.uint16)
        pixel_mm = pixel_mm / scale            # keep the physical dimensions
    m = heightmap_to_solid(h, z_scale_mm, pixel_mm)   # already upright (row 0 = max Y)
    # matte, non-metallic material so the viewer's lighting reveals the relief
    # surface instead of washing out as flat white.
    m.visual = trimesh.visual.TextureVisuals(
        material=trimesh.visual.material.PBRMaterial(
            name="relief", baseColorFactor=[182, 186, 194, 255],
            metallicFactor=0.0, roughnessFactor=0.9))
    return m


def heightmap_to_solid(height16, z_scale_mm=8.0, pixel_mm=0.1, base_mm=2.0):
    """Watertight solid (top + base + walls) — needed for 3D printing."""
    h = height16.astype(np.float64) / 65535.0
    rows, cols = h.shape
    # image row 0 is the TOP of the picture, so it gets the largest Y: the STL opens
    # upright (Y up) in CAM / slicers / viewers instead of upside down.
    xv, yv = np.meshgrid(np.arange(cols) * pixel_mm, (rows - 1 - np.arange(rows)) * pixel_mm)
    N = rows * cols
    top = np.stack([xv.ravel(), yv.ravel(),
                    (h * z_scale_mm + base_mm).ravel()], 1)
    bot = np.stack([xv.ravel(), yv.ravel(), np.zeros(N)], 1)
    V = np.vstack([top, bot])
    idx, b = np.arange(N).reshape(rows, cols), np.arange(N).reshape(rows, cols) + N

    def grid(a, up=True):
        v00, v10 = a[:-1, :-1].ravel(), a[1:, :-1].ravel()
        v01, v11 = a[:-1, 1:].ravel(), a[1:, 1:].ravel()
        if up:
            return np.concatenate([np.stack([v00, v10, v11], 1),
                                   np.stack([v00, v11, v01], 1)], 0)
        return np.concatenate([np.stack([v00, v11, v10], 1),
                               np.stack([v00, v01, v11], 1)], 0)

    def wall(t, bt):
        return np.concatenate([np.stack([t[:-1], t[1:], bt[1:]], 1),
                               np.stack([t[:-1], bt[1:], bt[:-1]], 1)], 0)

    F = np.concatenate([
        grid(idx, True), grid(b, False),
        wall(idx[0, :], b[0, :]), wall(idx[-1, ::-1], b[-1, ::-1]),
        wall(idx[::-1, 0], b[::-1, 0]), wall(idx[:, -1], b[:, -1]),
    ], 0)
    m = trimesh.Trimesh(vertices=V, faces=F, process=True)
    trimesh.repair.fix_normals(m)
    return m
