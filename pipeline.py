"""
pipeline.py — single image in, relief heightmap + STL out.

TILED depth IS the heightmap. A single-pass depth model downscales the whole
photo (~500px) so the face collapses to a smooth blob; running depth on
overlapping TILES at full model resolution recovers eye/nose/lip geometry, then
stitches it back. Once tiling bakes that detail into the depth map, the job of
post-processing is only: normalize -> seat the subject on a flat base -> mm mesh.
No emboss, no CLAHE, no normal-fusion, no smoothing — those only erase the detail.
"""
from dataclasses import dataclass
from pathlib import Path
import os
import cv2
import numpy as np
from PIL import Image

import relief_core as rc

# tile_detail -> (coarse grid, fine grid). Coarse stays <=3x3 for global scale
# stability; fine sized so one tile ~ the face box ~ the model's native res.
_GRIDS = {"low": ((2, 2), (4, 4)), "medium": ((3, 3), (6, 6)), "high": ((4, 4), (8, 8)),
          "ultra": ((5, 5), (10, 10)), "max": ((6, 6), (12, 12))}

# raw depth cache: geometry sliders re-tune instantly without re-running the GPU.
# Keyed on (image, model, tile_detail, da3_variant); holds only the most recent.
_RAW_CACHE = {}


@dataclass
class ReliefParams:
    relief_depth_mm: float = 8.0     # physical Z height of the carve (mm)
    pixel_mm: float = 0.1            # mm per pixel (plate size / XY resolution)
    depth_model: str = "depth-anything"  # DA-V2-L: crop-friendly + input_size scalable (best for tiling)
    da3_variant: str = "DA3MONO-LARGE"   # only when depth_model == depth-anything-3
    tile_detail: str = "medium"     # off | low | medium | high  (tile density = facial detail)
    face_crop: bool = True          # focus the tile budget on a detected face crop (sharper + faster)
    black_bg: bool = True           # pure-black background (vs a mid-gray base plate)
    invert: bool = False            # flip near<->far if the subject comes out sunken
    flatten_bg: bool = True         # seat the subject on a flat base via the mask
    base_height: float = 0.50       # base plate level
    fig_span: float = 0.45          # subject relief height above the base
    make_solid: bool = False        # watertight solid (3D print) vs open surface (CNC)
    normal_detail: bool = False     # fuse surface-normal facial relief onto the depth form
    normal_gain: float = 0.7        # how strongly the normal-derived detail stands out
    normal_source: str = "sapiens"  # which normal model: sapiens (human, sharpest) | marigold
    surface_detail: float = 0.0     # inject fine, EDGE-AWARE line detail (0 = off; carves only along real lines, leaves flat areas clean)
    surface_smooth: float = 0.3     # edge-preserving polish: removes grain/sandpaper noise, keeps grooves + feature lines crisp (0 = off)
    colormap: str = "turbo"         # heat-map render: turbo|inferno|magma|viridis|plasma|jet|off (viz only)
    make_preview: bool = True       # emit the downsampled 3D-preview GLB (off for the lean CNC path)
    backend: str = None             # "lite" | "full" | "auto" | None (env default)
    # --- Clay-render mode (relief_clay.py): for inputs that are already a shaded grey
    #     clay/relief render on black. Depth gives the form, image brightness the detail. ---
    mode: str = "photo"             # photo (tiled depth) | clay (depth + brightness fusion)
    clay_mix: float = 0.25          # share of image brightness mixed into the height
    clay_detail: float = 0.5        # strength of the mid-scale shading transfer
    clay_profile: str = "full"      # full | high_speed (gamma 1.2 lift inside the subject)
    out_size: str = "original"     # heightmap size: original | 2k | 4k (long side); keeps the mm size
    stl_full: bool = False          # STL at the output size (capped at STL_MAX) instead of the input size
    clay_res: int = 1260            # single-pass DA-V2-L resolution (falls back on OOM)
    clay_model: str = "v2l"         # v2l (DA-V2-L, best detail) | da3mono (DA3MONO-LARGE, Apache-2.0)
    clay_tiles: str = "off"         # off | low | medium | high: tiled DA-V2-L depth (v2l only)
    clay_smooth: float = 0.5        # surface-noise removal (denoise + coring + smoothing passes)
    clay_pit: float = 0.3           # limit how deep dark spots (pupils, shadows) carve
    clay_curve: float = 1.0         # height curve: >1 deeper valleys, <1 flatter
    # geometry fine tune (relief_clay.fine_tune), each -100..100, 0 = off
    ft_brightness: float = 0.0
    ft_contrast: float = 0.0
    ft_intensity: float = 0.0
    ft_highlights: float = 0.0
    ft_shadows: float = 0.0
    ft_midtones: float = 0.0
    # --- legacy fields (ignored by the tiled engine; kept so service.py / app_gradio
    #     don't break). Detail now comes from tiling, not these. ---
    normals: str = "marigold"
    facial_detail: float = 0.0
    depth_smooth: float = 0.0
    depth_compress: float = 1.0
    refine: float = 0.0
    tiling: bool = True


def _count_passes(params):
    """Exact number of depth forward-passes for this run — drives the tile progress bar.
    tiled_depth = 1 global + coarse grid + fine grid; the face-crop path adds 1 body pass.
    A grid of n×m overlapping tiles is (2n-1)×(2m-1) passes."""
    if getattr(params, "mode", "photo") == "clay":
        tiles = getattr(params, "clay_tiles", "off")
        if tiles == "off" or getattr(params, "clay_model", "v2l") != "v2l":
            return 1
        (a, b), (c, d) = _GRIDS.get(tiles, _GRIDS["medium"])
        g = lambda x, y: (2 * x - 1) * (2 * y - 1)
        return 1 + g(a, b) + g(c, d) + 1             # global + grids + face-crop body pass
    if params.tile_detail == "off" or params.depth_model == "sapiens":
        return 1
    (a, b), (c, d) = _GRIDS.get(params.tile_detail, _GRIDS["medium"])
    g = lambda x, y: (2 * x - 1) * (2 * y - 1)
    n = 1 + g(a, b) + g(c, d)
    if params.face_crop:
        n += 1                                   # + the body global pass (face-crop path)
    return n


def generate_relief(image_path, out_dir, params: ReliefParams = ReliefParams(),
                    backend=None):
    from backends import get_backend
    import relief_progress
    be = get_backend(backend or getattr(params, "backend", None))

    clay = getattr(params, "mode", "photo") == "clay"
    clay_tiled = clay and _count_passes(params) > 1
    phases = ["Depth + tiling" if (clay_tiled or not clay) else "Depth",
              "Clay fusion" if clay else "Heightmap", "STL mesh"]
    if getattr(params, "make_preview", True):
        phases.append("3D preview")
    relief_progress.start(phases, tiles_total=_count_passes(params))
    try:
        return _generate_relief(image_path, out_dir, params, be)
    finally:
        relief_progress.stop()


OUT_SIZES = {"original": 0, "2k": 2048, "4k": 4096}   # long side of the heightmap
STL_MAX = 2048        # STL long side cap when stl_full is on: a 4K surface STL would be ~1.6 GB


def _target_size(image, params):
    """(W, H) of the heightmap for this run's out_size; the input size for 'original'."""
    W, H = image.size
    L = OUT_SIZES.get(str(getattr(params, "out_size", "original")).lower(), 0)
    if not L or L == max(W, H):
        return W, H
    k = L / max(W, H)
    return max(2, round(W * k)), max(2, round(H * k))


def _resize(a, size, up_interp=cv2.INTER_CUBIC):
    """Resize a float/uint8 array to size=(W, H): area-average down, `up_interp` up."""
    a = np.asarray(a)
    if (a.shape[1], a.shape[0]) == size:
        return a
    up = size[0] > a.shape[1]
    return cv2.resize(a, size, interpolation=up_interp if up else cv2.INTER_AREA)


def _generate_relief(image_path, out_dir, params, be):
    import relief_progress
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    image = Image.open(image_path).convert("RGB")

    if getattr(params, "mode", "photo") == "clay":
        height, mask = _clay_height(image_path, image, params, be)
    else:
        height, mask = _photo_height(image_path, image, params, be)
        size = _target_size(image, params)          # photo: plain resample of the height
        height = np.clip(_resize(np.asarray(height, np.float32), size), 0, 1)
        if mask is not None:
            mask = _resize(np.asarray(mask, np.float32), size, cv2.INTER_LINEAR)
    return _export_relief(height, mask, out, params, px_mm=_px_mm(image, height, params))


def _px_mm(image, height, params):
    """mm per heightmap pixel: pixel_mm is per INPUT pixel, so the plate keeps its
    real-world size whatever the output resolution."""
    return float(params.pixel_mm) * image.width / max(1, height.shape[1])


def _export_relief(height, mask, out, params, px_mm=None):
    """16-bit heightmap PNG (+ shaded render in clay mode) + optional heat map + STL
    (+ preview GLB). Returns {artifact: path}. px_mm = mm per heightmap pixel."""
    import relief_progress
    px = float(px_mm if px_mm is not None else params.pixel_mm)
    shaded_path = None
    if getattr(params, "mode", "photo") == "clay":
        import relief_clay
        shaded_path = out / "relief_shaded.png"
        cv2.imwrite(str(shaded_path), cv2.cvtColor(relief_clay.shade(height), cv2.COLOR_RGB2BGR))

    # 3. export 16-bit (no renormalize — keep the shallow base/range we built)
    height16 = rc.to_heightmap_16bit(height, normalize=False)
    png_path = out / "relief_heightmap.png"
    cv2.imwrite(str(png_path), height16)         # 16-bit PNG

    # 3b. optional heat-map render — a colored "surface heat map" PNG (visualization only;
    #     the 16-bit heightmap + STL above are untouched). Background painted flat.
    heat_path = None
    cmap = getattr(params, "colormap", "turbo")
    if cmap and str(cmap).lower() != "off":
        hmask = mask
        if hmask is not None and hmask.shape[:2] != height16.shape[:2]:
            hmask = cv2.resize(hmask, (height16.shape[1], height16.shape[0]))
        heat = rc.colorize_height(height16, hmask, cmap=cmap)
        heat_path = out / "relief_heat.png"
        cv2.imwrite(str(heat_path), cv2.cvtColor(heat, cv2.COLOR_RGB2BGR))

    # 4. STL
    relief_progress.phase(2)
    # The STL stays at the INPUT size (as before 2K/4K existed) unless stl_full is on;
    # only the heightmap PNG grows. stl_full builds it at the output size, capped at STL_MAX.
    stl16, stl_px = height16, px
    in_w = max(2, round(height16.shape[1] * px / float(params.pixel_mm)))
    k_in = min(1.0, in_w / height16.shape[1])          # back to the input size
    if getattr(params, "stl_full", False):              # output size, capped, never below input
        k = max(k_in, min(1.0, STL_MAX / max(height16.shape)))
    else:
        k = k_in
    if k < 1.0:
        stl16 = cv2.resize(height16, (max(2, round(height16.shape[1] * k)), max(2, round(height16.shape[0] * k))),
                           interpolation=cv2.INTER_AREA)
        stl_px = px * height16.shape[1] / stl16.shape[1]
    if params.make_solid:
        mesh = rc.heightmap_to_solid(stl16, params.relief_depth_mm, stl_px)
    else:
        mesh = rc.heightmap_to_surface(stl16, params.relief_depth_mm, stl_px)
    stl_path = out / "relief.stl"
    mesh.export(str(stl_path))

    arts = {"heightmap": str(png_path), "stl": str(stl_path)}
    if shaded_path is not None:
        arts = {"shaded": str(shaded_path), **arts}

    # lightweight downsampled GLB for the in-browser 3D viewer (skipped on the lean path)
    if getattr(params, "make_preview", True):
        relief_progress.phase(3)
        if shaded_path is not None:              # clay: the UI builds the mesh from a packed height PNG
            arts["relief3d"] = rc.heightmap_to_packed_png(height16, out / "relief3d.png", RELIEF3D_FINAL)
        else:
            preview_path = out / "preview.glb"
            rc.heightmap_to_preview(height16, params.relief_depth_mm,
                                    px).export(str(preview_path))
            arts["preview3d"] = str(preview_path)
    if "relief3d" in arts:                       # clay: 3D view first, then the downloads
        arts = {"relief3d": arts.pop("relief3d"), **arts}
    if heat_path is not None:
        arts["relief_heat"] = str(heat_path)
        heat3d_path = out / "heat3d.glb"         # same relief, vertex-colored by the ramp
        rc.heightmap_to_preview(height16, params.relief_depth_mm, px,
                                colormap=cmap).export(str(heat3d_path))
        arts["heat3d"] = str(heat3d_path)
    return arts


def _photo_height(image_path, image, params, be):
    """Photo mode: tiled monocular depth -> lean heightmap. Returns (height, mask)."""
    import relief_progress
    # 1. TILED high-res depth (the detail lives here). Cached on (image, model,
    #    detail level) so the geometry sliders below re-tune instantly.
    relief_progress.phase(0)
    tiling = params.tile_detail != "off"
    grids = _GRIDS.get(params.tile_detail, _GRIDS["medium"])
    try:
        ckey = (image_path, os.path.getmtime(image_path), params.depth_model,
                params.tile_detail, params.da3_variant, params.face_crop)
    except OSError:
        ckey = None
    cache = _RAW_CACHE.get(ckey, {}) if ckey is not None else {}
    if "depth" not in cache:
        cache["depth"] = be.estimate_depth(image, model=params.depth_model, tiling=tiling,
                                           grids=grids, da3_variant=params.da3_variant,
                                           face_crop=params.face_crop,
                                           on_tile=relief_progress.tick_tile)
    else:
        relief_progress.tick_tile(9999)        # cached depth: fill the tiling bar instantly
    depth = cache["depth"]
    if ckey is not None:
        _RAW_CACHE.clear(); _RAW_CACHE[ckey] = cache

    # 2a. optional surface-normal map → fused as crisp facial detail onto the depth
    #     form (eyes / hair / lips). Cached with the depth so the gain slider re-tunes
    #     instantly. Graceful: if normals aren't available, fall back to depth-only.
    normal_map = None
    if params.normal_detail:
        if cache.get("normal_source") != params.normal_source or "normals" not in cache:
            try:
                cache["normals"] = be.estimate_normals(image, which=params.normal_source)
            except Exception as e:
                cache["normals"] = None
                print(f"[relief] normal detail skipped ({e}) — using depth only")
            cache["normal_source"] = params.normal_source
        normal_map = cache.get("normals")
        if ckey is not None:
            _RAW_CACHE[ckey] = cache

    # 2b. subject mask -> seat on a flat base.
    relief_progress.phase(1)
    mask = be.remove_background(image) if params.flatten_bg else None
    luma = np.asarray(image.convert("L"), np.float32) / 255.0   # fine-detail source
    height = rc.tiled_relief_heightmap(depth, mask, invert=params.invert,
                                       base=params.base_height, fig_span=params.fig_span,
                                       bg=(0.0 if params.black_bg else None),
                                       normal_map=normal_map, normal_detail=params.normal_gain,
                                       surface_detail=getattr(params, "surface_detail", 0.0),
                                       surface_luma=luma,
                                       surface_smooth=getattr(params, "surface_smooth", 0.0))
    return height, mask


# single-pass depth resolutions to try for clay mode, largest first (multiples of 14)
_CLAY_RES = (1260, 1036, 770)
_DA3_MAX_RES = 1008          # largest DA3 working size measured on the 12 GB box (3.1 GB)


def _clay_depth(image, params, be):
    """Clay-mode depth. v2l: one DA-V2-L pass at clay_res, or tiled (clay_tiles) with the
    face-crop tiler. da3mono: one DA3MONO-LARGE pass (<= 1008 px). On CUDA out-of-memory
    a single pass retries at the next size down."""
    import relief_progress
    model = getattr(params, "clay_model", "v2l")
    tiles = getattr(params, "clay_tiles", "off")
    if model == "v2l" and tiles != "off":
        return be.estimate_depth(image, model="depth-anything", tiling=True,
                                 grids=_GRIDS.get(tiles, _GRIDS["medium"]), face_crop=True,
                                 on_tile=relief_progress.tick_tile)
    want = int(getattr(params, "clay_res", 1260) or 1260)
    if model == "da3mono":
        want = min(want, _DA3_MAX_RES)
    sizes = [want] + [r for r in (_CLAY_RES if model == "v2l" else (770, 504)) if r < want]
    for i, res in enumerate(sizes):
        try:
            if model == "da3mono":
                return be.estimate_depth(image, model="depth-anything-3", tiling=False,
                                         da3_variant="DA3MONO-LARGE", input_size=res)
            return be.estimate_depth(image, model="depth-anything", tiling=False,
                                     input_size=res, on_tile=None)
        except Exception as e:
            if "out of memory" not in str(e).lower() or i == len(sizes) - 1:
                raise
            try:
                import torch
                torch.cuda.empty_cache()
            except Exception:
                pass
            print(f"[relief] clay depth at {res}px ran out of VRAM, retrying at {sizes[i + 1]}px")


def _clay_inputs(image_path, image, params, be):
    """Depth (one DA-V2-L pass) + optional AI mask for clay mode, cached on (image, res)
    so slider changes and live retunes reuse them without touching the GPU."""
    import relief_progress
    import relief_clay
    try:
        ckey = (str(image_path), os.path.getmtime(image_path), "clay", int(params.clay_res),
                getattr(params, "clay_model", "v2l"), getattr(params, "clay_tiles", "off"))
    except OSError:
        ckey = None
    cache = _RAW_CACHE.get(ckey, {}) if ckey is not None else {}
    if "depth" not in cache:
        cache["depth"] = _clay_depth(image, params, be)
    relief_progress.tick_tile(9999)
    # AI mask only when the image has no black background to cut the silhouette from
    if "mask" not in cache:
        cache["mask"] = None if relief_clay.has_black_background(np.asarray(image)) \
            else be.remove_background(image)
    if ckey is not None:
        _RAW_CACHE.clear(); _RAW_CACHE[ckey] = cache
    return cache["depth"], cache["mask"]


def _clay_fuse(rgb, depth, mask, params):
    import relief_clay
    return relief_clay.clay_relief_heightmap(
        rgb, depth, mask=mask, mix=float(params.clay_mix), detail=float(params.clay_detail),
        profile=params.clay_profile, smooth=float(getattr(params, "clay_smooth", 0.5)),
        pit=float(getattr(params, "clay_pit", 0.3)), curve=float(getattr(params, "clay_curve", 1.0)),
        tune={k: float(getattr(params, "ft_" + k, 0.0) or 0.0) for k in relief_clay.FINE_TUNE_KEYS})


def _clay_height(image_path, image, params, be):
    """Clay-render mode: one high-res depth pass fused with the image's own shading
    (relief_clay). Returns (height, mask)."""
    import relief_progress
    relief_progress.phase(0)
    depth, mask = _clay_inputs(image_path, image, params, be)
    relief_progress.phase(1)
    height, sil = _clay_fuse(*_clay_at_size(image, depth, mask, params), params)
    return height, sil.astype(np.float32)


def _clay_at_size(image, depth, mask, params):
    """rgb, depth, mask at the run's output size. The image is resampled with Lanczos,
    so its shading (the fine detail in clay mode) is fused at the target resolution."""
    size = _target_size(image, params)
    rgb = _resize(np.asarray(image), size, cv2.INTER_LANCZOS4)
    depth = _resize(np.asarray(depth, np.float32), size)
    if mask is not None:
        mask = _resize(np.asarray(mask, np.float32), size, cv2.INTER_LINEAR)
    return rgb, depth, mask


LIVE_MAX = 800   # live retune preview size (long side, px)
RELIEF3D_LIVE, RELIEF3D_FINAL = 384, 640   # longest side of the 3D-view height texture


def clay_retune(image_path, out_dir, params, backend="auto", final=False):
    """Re-run only the clay fusion for an existing job (depth comes from the cache, or one
    new pass on a cache miss). final=False: a quick shaded preview at LIVE_MAX px, written
    over relief_shaded.png. final=True: full-res heightmap + shaded + STL, like a run.
    Returns {artifact: path}."""
    from backends import get_backend
    import relief_clay
    be = get_backend(backend)
    out = Path(out_dir)
    image = Image.open(image_path).convert("RGB")
    depth, mask = _clay_inputs(image_path, image, params, be)
    rgb = np.asarray(image)
    if not final:
        H, W = rgb.shape[:2]
        k = min(1.0, LIVE_MAX / max(H, W))
        if k < 1.0:
            size = (max(1, round(W * k)), max(1, round(H * k)))
            rgb = cv2.resize(rgb, size, interpolation=cv2.INTER_AREA)
            depth = cv2.resize(np.asarray(depth, np.float32), size, interpolation=cv2.INTER_AREA)
            if mask is not None:
                mask = cv2.resize(np.asarray(mask, np.float32), size, interpolation=cv2.INTER_AREA)
        height, _ = _clay_fuse(rgb, depth, mask, params)
        shaded = out / "relief_shaded.png"
        cv2.imwrite(str(shaded), cv2.cvtColor(relief_clay.shade(height), cv2.COLOR_RGB2BGR))
        arts = {"shaded": str(shaded)}
        if getattr(params, "make_preview", True):    # coarse height texture for the 3D view
            arts["relief3d"] = rc.heightmap_to_packed_png(
                rc.to_heightmap_16bit(height, normalize=False), out / "relief3d.png", RELIEF3D_LIVE)
        return arts
    height, sil = _clay_fuse(*_clay_at_size(image, depth, mask, params), params)
    return _export_relief(height, sil.astype(np.float32), out, params, px_mm=_px_mm(image, height, params))
