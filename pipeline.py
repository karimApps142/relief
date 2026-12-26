"""
pipeline.py — single image in, relief heightmap + STL out.

TILED depth IS the heightmap. A single-pass depth model downscales the whole
photo (~500px) so the face collapses to a smooth blob; running depth on
overlapping TILES at full model resolution recovers eye/nose/lip geometry, then
stitches it back. Once tiling bakes that detail into the depth map, the job of
post-processing is only: normalize -> seat the subject on a flat base -> mm mesh.
No emboss, no CLAHE, no normal-fusion, no smoothing — those only erase the detail.
"""
from dataclasses import dataclass, field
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
# Keyed on the image file and the settings its model depends on; holds only the most recent.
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
    # --- Clay mode: for pictures that already show a grey clay / stone relief. ---
    mode: str = "photo"             # photo (tiled depth, the older way) | clay | photo_relief (relief_photo.py)
    clay_model: str = "relief"      # relief (our network, relief_picture.py) | the older way, relief_clay.py:
                                    # v2l (DA-V2-L) or da3mono (DA3MONO-LARGE, Apache-2.0) + brightness fusion
    # relief engine only
    picture_kind: str = "auto"      # auto | clay (light and shadow) | height (lighter = higher)
    background: str = "auto"        # auto | remove | keep, see relief_picture.outline
    flat_areas: float = 0.7         # level fields that are meant to be flat (0 = off)
    groove: float = 0.5             # depth of the valleys between shapes (0.5 = as read from the picture)
    clay_base: float = 0.2          # height of the lowest field over the plate
    low_relief: float = 0.0         # flatten the big forms, keep the fine carving (coins, plaques)
    photo_detail: float = 0.5       # photo_relief only: share of the fine shapes read by our own network
    # both ways
    clay_detail: float = 0.5        # strength of the small shapes
    clay_smooth: float = 0.5        # surface-noise removal
    clay_curve: float = 1.0         # height curve: >1 deeper valleys, <1 flatter
    # the older way only
    clay_mix: float = 0.25          # share of image brightness mixed into the height
    clay_profile: str = "full"      # full | high_speed (gamma 1.2 lift inside the subject)
    clay_pit: float = 0.3           # limit how deep dark spots (pupils, shadows) carve
    clay_res: int = 1260            # single-pass DA-V2-L resolution (falls back on OOM)
    clay_tiles: str = "off"         # off | low | medium | high: tiled DA-V2-L depth (v2l only)
    # --- output ---
    out_size: str = "original"     # heightmap size: original | 2k | 4k (long side); keeps the mm size
    carve_side: str = "raised"      # raised | sunk (into the plate) | mould (sunk + mirrored)
    stl_full: bool = False          # STL at the output size instead of the input size (both at most STL_MAX)
    # geometry fine tune (relief_clay.fine_tune), each -100..100, 0 = off
    ft_brightness: float = 0.0
    ft_contrast: float = 0.0
    ft_intensity: float = 0.0
    ft_highlights: float = 0.0
    ft_shadows: float = 0.0
    ft_midtones: float = 0.0
    notes: list = field(default_factory=list)   # out: hints for the user, filled during the run
    # --- legacy fields (ignored by the tiled engine; kept so service.py / app_gradio
    #     don't break). Detail now comes from tiling, not these. ---
    normals: str = "marigold"
    facial_detail: float = 0.0
    depth_smooth: float = 0.0
    depth_compress: float = 1.0
    refine: float = 0.0
    tiling: bool = True


def _clay_like(params):
    """Clay mode, or Photo mode of the relief engine: outline, cached heights, live sliders, 3D view."""
    return getattr(params, "mode", "photo") in ("clay", "photo_relief")


def _count_passes(params):
    """Exact number of depth forward-passes for this run — drives the tile progress bar.
    tiled_depth = 1 global + coarse grid + fine grid; the face-crop path adds 1 body pass.
    A grid of n×m overlapping tiles is (2n-1)×(2m-1) passes."""
    if getattr(params, "mode", "photo") == "photo_relief":
        return 1
    if getattr(params, "mode", "photo") == "clay":
        tiles = getattr(params, "clay_tiles", "off")
        if tiles == "off" or getattr(params, "clay_model", "relief") != "v2l":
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


def generate_relief(image_path, out_dir, params: ReliefParams = None, backend=None):
    from backends import get_backend
    import relief_progress
    params = params or ReliefParams()
    be = get_backend(backend or getattr(params, "backend", None))

    clay = _clay_like(params)
    if clay:
        _check_engine(params, be)
    if clay and (params.mode == "photo_relief" or params.clay_model == "relief"):
        phases = ["Reading heights", "Clean-up", "STL mesh"]
    else:
        phases = ["Depth + tiling" if (not clay or _count_passes(params) > 1) else "Depth",
                  "Clay fusion" if clay else "Heightmap", "STL mesh"]
    if getattr(params, "make_preview", True):
        phases.append("3D preview")
    relief_progress.start(phases, tiles_total=_count_passes(params))
    try:
        return _generate_relief(image_path, out_dir, params, be)
    finally:
        relief_progress.stop()


OUT_SIZES = {"original": 0, "2k": 2048, "4k": 4096}   # long side of the heightmap
STL_MAX = 2048        # long side of the STL grid at most: 2048 x 2048 is a 420 MB file, 4096 x 4096 would be 1.7 GB


def _target_size(rgb, params):
    """(W, H) of the heightmap for this run's out_size; the input size for 'original'."""
    H, W = rgb.shape[:2]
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
    import relief_photo
    import relief_picture
    import relief_progress
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    pic = relief_picture.open_picture(image_path)
    image = Image.fromarray(pic.rgb)

    if _clay_like(params):
        relief_progress.phase(0)
        inputs = _clay_inputs(image_path, pic, params, be)
        relief_progress.phase(1)
        height, mask = _clay_finish(pic, inputs, params)
        if "fine" in inputs:
            params.notes += relief_photo.advice(pic)
        elif "raw" in inputs:
            params.notes += relief_picture.advice(pic, inputs["sil"], inputs["info"])
    else:
        height, mask = _photo_height(image_path, image, params, be)
        size = _target_size(pic.rgb, params)        # photo: plain resample of the height
        height = np.clip(_resize(np.asarray(height, np.float32), size), 0, 1)
        if mask is not None:
            mask = _resize(np.asarray(mask, np.float32), size, cv2.INTER_LINEAR)
    return _export_relief(height, mask, out, params, px_mm=_px_mm(pic.rgb, height, params))


def _px_mm(rgb, height, params):
    """mm per heightmap pixel: pixel_mm is per INPUT pixel, so the plate keeps its
    real-world size whatever the output resolution."""
    return float(params.pixel_mm) * rgb.shape[1] / max(1, height.shape[1])


def _export_relief(height, mask, out, params, px_mm=None):
    """16-bit heightmap PNG (+ shaded render in clay mode) + optional heat map + STL
    (+ preview GLB). Returns {artifact: path}. px_mm = mm per heightmap pixel."""
    import relief_export
    import relief_progress
    px = float(px_mm if px_mm is not None else params.pixel_mm)
    height, mask = _carve_side(height, mask, params)
    shaded_path = None
    if _clay_like(params):
        import relief_clay
        shaded_path = out / "relief_shaded.png"
        cv2.imwrite(str(shaded_path), cv2.cvtColor(relief_clay.shade(height), cv2.COLOR_RGB2BGR))

    # 3. export 16-bit (no renormalize — keep the shallow base/range we built)
    height16 = rc.to_heightmap_16bit(height, normalize=False)
    png_path = out / "relief_heightmap.png"
    relief_export.save_png16(height16, png_path, px)      # 16-bit PNG with its real size (DPI)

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
    # The STL stays at the INPUT size (as before 2K/4K existed) unless stl_full is on; only the
    # heightmap PNG grows. Never larger than STL_MAX: such files are too big for CAM programs.
    stl16, stl_px = height16, px
    in_w = max(2, round(height16.shape[1] * px / float(params.pixel_mm)))
    k = min(1.0, STL_MAX / max(height16.shape))
    if not getattr(params, "stl_full", False):
        k = min(k, in_w / height16.shape[1])            # back to the input size
    if k < 1.0:
        stl16 = cv2.resize(height16, (max(2, round(height16.shape[1] * k)), max(2, round(height16.shape[0] * k))),
                           interpolation=cv2.INTER_AREA)
        stl_px = px * height16.shape[1] / stl16.shape[1]
    if params.make_solid:
        mesh = rc.heightmap_to_solid(stl16, params.relief_depth_mm, stl_px)
    else:
        mesh = rc.heightmap_to_surface(stl16, params.relief_depth_mm, stl_px)
    stl_path, part = out / "relief.stl", out / "relief.stl.part"
    mesh.export(str(part), file_type="stl")               # takes seconds; the old file stays whole meanwhile
    relief_export.swap_in(part, stl_path)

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


def _carve_side(height, mask, params):
    """Height and mask for the chosen side: raised, sunk into the plate, or a mirrored mould."""
    import relief_export
    which = getattr(params, "carve_side", "raised")
    if which == "mould" and mask is not None:
        mask = np.ascontiguousarray(np.asarray(mask)[:, ::-1])
    return relief_export.side(height, which), mask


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


def _check_engine(params, be):
    """Tell the user when the result does not come from the relief engine itself."""
    lite = ("Lite mode: this is only a rough test result, made from the brightness of the picture and not by the relief "
            "engine. Do not carve it.")
    if params.mode == "photo_relief":
        if not be.has_relief_net():
            params.notes.append("The relief engine is not installed on this computer, so the finest details of the photo "
                                "are missing.")
        elif be.name == "lite":
            params.notes.append(lite)
        return
    if params.clay_model != "relief":
        return
    if not be.has_relief_net():
        params.clay_model = "v2l"
        params.notes.append(
            "The relief engine is not installed on this computer, so this result was made with the older way (Depth "
            "Anything V2 Large). Its licence does not allow commercial work, and its flat fields and edges are less clean.")
    elif be.name == "lite":
        params.notes.append(lite)


def _clay_inputs(image_path, pic, params, be):
    """Everything in Clay mode that needs a model, cached so that slider changes never touch the GPU.
    Relief engine: raw (heights of our network), sil, info; photo_relief: also fine. Older way: depth, mask."""
    import relief_clay
    import relief_photo
    import relief_picture
    import relief_progress
    photo, engine = params.mode == "photo_relief", params.clay_model == "relief"
    if photo:
        used = ("photo_relief", params.background)
    elif engine:
        used = ("clay", "relief", params.picture_kind, params.background)
    else:
        used = ("clay", params.clay_model, int(params.clay_res), params.clay_tiles)
    try:
        ckey = (str(image_path), os.path.getmtime(image_path), *used)
    except OSError:
        ckey = None
    cache = _RAW_CACHE.get(ckey) if ckey is not None else None
    if cache is None:
        image = Image.fromarray(pic.rgb)
        if photo:
            cache = relief_photo.read(pic, be.photo_relief, be.relief_height if be.has_relief_net() else None,
                                      params.background, lambda: be.remove_background(image))
        elif engine:
            sil, info = relief_picture.outline(pic, params.background, lambda: be.remove_background(image))
            raw, sil = relief_picture.raw_height(pic, sil, be.relief_height, params.picture_kind)
            cache = {"raw": raw, "sil": sil, "info": info}
        else:
            # AI mask only when the image has no black background to cut the silhouette from
            cache = {"depth": _clay_depth(image, params, be),
                     "mask": None if relief_clay.has_black_background(pic.rgb) else be.remove_background(image)}
        if ckey is not None:
            _RAW_CACHE.clear(); _RAW_CACHE[ckey] = cache
    relief_progress.tick_tile(9999)
    return cache


def _clay_finish(pic, inputs, params, live=False):
    """Height and mask in Clay mode from the cached model results. live: a small, quick version."""
    import relief_clay
    import relief_photo
    import relief_picture
    tune = {k: float(getattr(params, "ft_" + k, 0.0) or 0.0) for k in relief_clay.FINE_TUNE_KEYS}
    H, W = pic.rgb.shape[:2]
    k = min(1.0, LIVE_MAX / max(H, W))
    size = (max(1, round(W * k)), max(1, round(H * k))) if live else _target_size(pic.rgb, params)
    if "raw" in inputs:
        raw, sil = inputs["raw"], inputs["sil"]
        if "fine" in inputs:
            raw = relief_photo.with_detail(raw, inputs["fine"], sil, params.photo_detail)
        if live:                                     # polishing the small copy is what makes it quick
            raw, sil = _resize(raw, size, cv2.INTER_LINEAR), _resize(sil, size, cv2.INTER_LINEAR)
        base = 0.0 if inputs["info"].get("full_bleed") else float(params.clay_base)    # no plate shows: no base needed
        return relief_picture.finish(
            raw, sil, size, flat=float(params.flat_areas), smoothing=float(params.clay_smooth),
            details=float(params.clay_detail), groove=float(params.groove), base=base,
            curve=float(params.clay_curve), low_relief=float(params.low_relief), tune=tune)
    rgb, depth, mask = _clay_at_size(pic.rgb, inputs["depth"], inputs["mask"], size, live)
    height, sil = relief_clay.clay_relief_heightmap(
        rgb, depth, mask=mask, mix=float(params.clay_mix), detail=float(params.clay_detail),
        profile=params.clay_profile, smooth=float(params.clay_smooth), pit=float(params.clay_pit),
        curve=float(params.clay_curve), tune=tune)
    return height, sil.astype(np.float32)


def _clay_at_size(rgb, depth, mask, size, live):
    """rgb, depth, mask at the wanted size. Full runs resample the image with Lanczos, so its shading
    (the fine detail of the older way) is fused at the target resolution."""
    rgb = _resize(rgb, size, cv2.INTER_AREA if live else cv2.INTER_LANCZOS4)
    depth = _resize(np.asarray(depth, np.float32), size)
    if mask is not None:
        mask = _resize(np.asarray(mask, np.float32), size, cv2.INTER_LINEAR)
    return rgb, depth, mask


LIVE_MAX = 800   # live retune preview size (long side, px)
RELIEF3D_LIVE, RELIEF3D_FINAL = 512, 1536   # longest side of the 3D-view height texture (shading detail; the mesh is lighter)


def clay_retune(image_path, out_dir, params, backend="auto", final=False):
    """Re-run only the last steps for an existing Clay job (the model results come from the cache, or one new
    pass on a cache miss). final=False: a quick shaded preview at LIVE_MAX px, written over
    relief_shaded.png. final=True: full-res heightmap + shaded + STL, like a run. Returns {artifact: path}."""
    from backends import get_backend
    import relief_clay
    import relief_picture
    be = get_backend(backend)
    _check_engine(params, be)
    out = Path(out_dir)
    pic = relief_picture.open_picture(image_path)
    height, sil = _clay_finish(pic, _clay_inputs(image_path, pic, params, be), params, live=not final)
    if final:
        return _export_relief(height, sil, out, params, px_mm=_px_mm(pic.rgb, height, params))
    height, _ = _carve_side(height, None, params)
    shaded = out / "relief_shaded.png"
    cv2.imwrite(str(shaded), cv2.cvtColor(relief_clay.shade(height), cv2.COLOR_RGB2BGR))
    arts = {"shaded": str(shaded)}
    if getattr(params, "make_preview", True):    # coarse height texture for the 3D view
        arts["relief3d"] = rc.heightmap_to_packed_png(
            rc.to_heightmap_16bit(height, normalize=False), out / "relief3d.png", RELIEF3D_LIVE)
    return arts
