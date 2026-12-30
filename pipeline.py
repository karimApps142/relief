"""
pipeline.py: one picture in, 16-bit height map + STL + 3D view out.

  mode "clay"          a grey clay picture, read by our own network (relief_picture.py)
  mode "photo_relief"  an ordinary photo, read by Depthue Relief 2 and our network (relief_photo.py)

The models run once per picture. Their result is kept, so every slider only repeats the last steps.
"""
from dataclasses import dataclass, field
from pathlib import Path
import os
import cv2
import numpy as np
from PIL import Image

import relief_core as rc

# results of the models: the sliders re-tune instantly without re-running the GPU.
# Keyed on the image file and the settings its model depends on; holds only the most recent.
_RAW_CACHE = {}


@dataclass
class ReliefParams:
    relief_depth_mm: float = 3.0     # physical Z height of the carve (mm)
    pixel_mm: float = 0.1            # mm per pixel (plate size / XY resolution)
    make_solid: bool = False        # watertight solid (3D print) vs open surface (CNC)
    backend: str = None             # "lite" | "full" | "auto" | None (env default)
    mode: str = "clay"              # clay | photo_relief
    picture_kind: str = "auto"      # auto | clay (light and shadow) | height (lighter = higher)
    background: str = "auto"        # auto | remove | keep, see relief_picture.outline
    flat_areas: float = 0.7         # level fields that are meant to be flat (0 = off)
    groove: float = 0.5             # depth of the valleys between shapes (0.5 = as read from the picture)
    clay_base: float = 0.2          # height of the lowest field over the plate
    low_relief: float = 0.0         # flatten the big forms, keep the fine carving (coins, plaques)
    photo_detail: float = 0.5       # photo_relief only: share of the fine shapes read by our own network
    clay_detail: float = 0.5        # strength of the small shapes
    clay_smooth: float = 0.5        # surface-noise removal
    clay_curve: float = 1.0         # height curve: >1 deeper valleys, <1 flatter
    deepen: float = 0.3             # bolder feathers, scales, hair, petals (0 = off, as read)
    clean_outline: bool = True      # enlarge small pictures first and even out the rim (off = as before 2026-12-30)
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


def generate_relief(image_path, out_dir, params: ReliefParams = None, backend=None):
    from backends import get_backend
    import relief_progress
    params = params or ReliefParams()
    be = get_backend(backend or getattr(params, "backend", None))

    _check_engine(params, be)
    relief_progress.start(["Reading heights", "Clean-up", "STL mesh", "3D view"], tiles_total=1)
    try:
        return _generate_relief(image_path, out_dir, params, be)
    finally:
        relief_progress.stop()


OUT_SIZES = {"original": 0, "2k": 2048, "4k": 4096}   # long side of the heightmap
STL_MAX = 2048        # long side of the STL grid at most: 2048 x 2048 is a 420 MB file, 4096 x 4096 would be 1.7 GB


def _target_size(rgb, params):
    """(W, H) of the heightmap for this run's out_size; the size of the (enlarged) picture for 'original'."""
    H, W = rgb.shape[:2]
    L = OUT_SIZES.get(str(params.out_size).lower(), 0)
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
    pic = _open(image_path, params)
    relief_progress.phase(0)
    inputs = _clay_inputs(image_path, pic, params, be)
    relief_progress.phase(1)
    height, _ = _clay_finish(pic, inputs, params)
    if "fine" in inputs:
        params.notes += relief_photo.advice(pic)
    else:
        params.notes += relief_picture.advice(pic, inputs["sil"], inputs["info"])
    return _export_relief(height, out, params, px_mm=_px_mm(pic, height, params))


def _open(image_path, params):
    """The picture of this run; a small one larger when Clean outline is on."""
    import relief_picture
    pic = relief_picture.open_picture(image_path)
    return relief_picture.enlarge(pic) if params.clean_outline else pic


def _px_mm(pic, height, params):
    """mm per heightmap pixel: pixel_mm is per INPUT pixel, so the plate keeps its
    real-world size whatever the output resolution."""
    return float(params.pixel_mm) * pic.rgb.shape[1] / pic.scale / max(1, height.shape[1])


def _export_relief(height, out, params, px_mm=None):
    """16-bit height map, shaded picture, STL and the data of the 3D view. Returns {artifact: path}.
    px_mm = mm per height map pixel."""
    import relief_clay
    import relief_export
    import relief_progress
    px = float(px_mm if px_mm is not None else params.pixel_mm)
    height = relief_export.side(height, params.carve_side)
    shaded_path = out / "relief_shaded.png"
    cv2.imwrite(str(shaded_path), cv2.cvtColor(relief_clay.shade(height), cv2.COLOR_RGB2BGR))
    height16 = rc.to_heightmap_16bit(height)
    png_path = out / "relief_heightmap.png"
    relief_export.save_png16(height16, png_path, px)      # 16-bit PNG with its real size (DPI)

    relief_progress.phase(2)
    # The STL stays at the INPUT size (as before 2K/4K existed) unless stl_full is on; only the
    # heightmap PNG grows. Never larger than STL_MAX: such files are too big for CAM programs.
    stl16, stl_px = height16, px
    in_w = max(2, round(height16.shape[1] * px / float(params.pixel_mm)))
    k = min(1.0, STL_MAX / max(height16.shape))
    if not params.stl_full:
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

    relief_progress.phase(3)
    view = rc.heightmap_to_packed(height16, out / "relief3d.webp", RELIEF3D_FINAL)      # the browser builds the 3D view from it
    return {"relief3d": view, "shaded": str(shaded_path), "heightmap": str(png_path), "stl": str(stl_path)}


def _check_engine(params, be):
    """Tell the user when the result does not come from the relief engine itself."""
    if be.name == "lite":
        params.notes.append("Lite mode: this is only a rough test result, made from the brightness of the picture and not "
                            "by the relief engine. Do not carve it.")
    elif not be.has_relief_net():
        if params.mode != "photo_relief":
            raise EngineMissing("The relief engine is not installed on this computer: the folder data/models/relief_net is "
                                "missing. Copy it there from the GPU PC, or choose Photo, which works without it.")
        params.notes.append("The relief engine is not installed on this computer, so the finest details of the photo "
                            "are missing.")


class EngineMissing(RuntimeError):
    plain = True                    # server.py shows the message as it is


def _clay_inputs(image_path, pic, params, be):
    """Everything that needs a model, cached so that slider changes never touch the GPU:
    raw (heights), sil, info; from a photo also fine."""
    import relief_photo
    import relief_picture
    import relief_progress
    photo = params.mode == "photo_relief"
    used = ("photo_relief", params.background) if photo else ("clay", params.picture_kind, params.background)
    used += (bool(params.clean_outline),)
    try:
        ckey = (str(image_path), os.path.getmtime(image_path), *used)
    except OSError:
        ckey = None
    cache = _RAW_CACHE.get(ckey) if ckey is not None else None
    if cache is None:
        ai_mask = lambda: be.remove_background(Image.fromarray(pic.rgb))
        if photo:
            cache = relief_photo.read(pic, be.photo_relief, be.relief_height if be.has_relief_net() else None,
                                      params.background, ai_mask)
        else:
            sil, info = relief_picture.outline(pic, params.background, ai_mask)
            raw, sil = relief_picture.raw_height(pic, sil, be.relief_height, params.picture_kind)
            cache = {"raw": raw, "sil": sil, "info": info}
        if ckey is not None:
            _RAW_CACHE.clear(); _RAW_CACHE[ckey] = cache
    relief_progress.tick_tile(9999)
    return cache


def _clay_finish(pic, inputs, params, live=False):
    """Height and coverage from the cached model results. live: a small, quick version."""
    import relief_clay
    import relief_photo
    import relief_picture
    tune = {k: float(getattr(params, "ft_" + k) or 0.0) for k in relief_clay.FINE_TUNE_KEYS}
    H, W = pic.rgb.shape[:2]
    k = min(1.0, LIVE_MAX / max(H, W))
    size = (max(1, round(W * k)), max(1, round(H * k))) if live else _target_size(pic.rgb, params)
    raw, sil = inputs["raw"], inputs["sil"]
    if "fine" in inputs:
        raw = relief_photo.with_detail(raw, inputs["fine"], sil, params.photo_detail)
    rim = (RIM_PHOTO if "fine" in inputs else RIM_CLAY) if params.clean_outline else 0.0
    if live:                                         # polishing the small copy is what makes it quick
        rim = rim and max(RIM_CLAY, rim * size[0] / raw.shape[1])
        raw, sil = _resize(raw, size, cv2.INTER_LINEAR), _resize(sil, size, cv2.INTER_LINEAR)
    base = 0.0 if inputs["info"].get("full_bleed") else float(params.clay_base)    # no plate shows: no base needed
    return relief_picture.finish(
        raw, sil, size, flat=float(params.flat_areas), smoothing=float(params.clay_smooth),
        details=float(params.clay_detail), groove=float(params.groove), base=base,
        curve=float(params.clay_curve), low_relief=float(params.low_relief), tune=tune,
        deepen=float(params.deepen), clean_rim=rim)


RIM_CLAY, RIM_PHOTO = 1.5, 3.0       # px of the raw heights: how far in the teeth of the outline reach
LIVE_MAX = 800   # live retune preview size (long side, px)
RELIEF3D_LIVE, RELIEF3D_FINAL = 640, 2048   # longest side of the 3D view's height picture


def clay_retune(image_path, out_dir, params, backend="auto", final=False):
    """Re-run only the last steps for an existing relief job (the model results come from the cache, or one new
    pass on a cache miss). final=False: a quick shaded preview at LIVE_MAX px, written over
    relief_shaded.png. final=True: full-res heightmap + shaded + STL, like a run. Returns {artifact: path}."""
    from backends import get_backend
    import relief_clay
    import relief_export
    import relief_picture
    be = get_backend(backend)
    _check_engine(params, be)
    out = Path(out_dir)
    pic = _open(image_path, params)
    height, _ = _clay_finish(pic, _clay_inputs(image_path, pic, params, be), params, live=not final)
    if final:
        return _export_relief(height, out, params, px_mm=_px_mm(pic, height, params))
    height = relief_export.side(height, params.carve_side)
    shaded = out / "relief_shaded.png"
    cv2.imwrite(str(shaded), cv2.cvtColor(relief_clay.shade(height), cv2.COLOR_RGB2BGR))
    view = rc.heightmap_to_packed(rc.to_heightmap_16bit(height), out / "relief3d.webp", RELIEF3D_LIVE)
    return {"shaded": str(shaded), "relief3d": view}
