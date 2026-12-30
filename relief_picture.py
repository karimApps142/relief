"""
relief_picture.py: the relief engine of Clay mode. A grey picture of a relief goes in, a height map that
is ready to carve comes out.

  open_picture  any image file; transparent parts become black, 16-bit grey keeps its 16 bits
  outline       where the subject is, as a smooth curve (relief_outline)
  raw_height    our network reads the heights from the picture (relief_net, GPU box). The only step that
                needs the GPU, so pipeline.py keeps its result for the sliders
  finish        flat fields flat, no ripples, the sliders (relief_polish), then the wanted size
  advice        hints for the user when the picture is not what the engine expects

Heights are float32 0..1: the plate is 0, the highest point 1. `sil` is the coverage of the subject, 0..1.
"""
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image, ImageOps

import relief_clay
import relief_outline
import relief_polish

# how much of the grey is height, for relief_net.predict; -1 = the network judges it itself
KIND_HINT = {"auto": -1.0, "clay": 0.2, "height": 1.0}
SMALL_PICTURE = 900             # long side in px; below this the relief lacks fine detail
ENLARGE_BELOW = 2048            # long side in px; a smaller picture is enlarged first (Clean outline) ...
ENLARGE_TO, ENLARGE_MOST = 3072, 2.0        # ... to this long side, but at most twice


@dataclass
class Picture:
    rgb: np.ndarray             # uint8 HxWx3, transparent parts black
    grey: np.ndarray            # float32 HxW 0..1 in the file's own bit depth
    alpha: np.ndarray = None    # float32 HxW 0..1, None when the file has no transparency
    scale: float = 1.0          # size now / size of the file, see enlarge


class PictureError(ValueError):
    plain = True                # server.py shows the message as it is


# ---------------------------------------------------------------- opening
def upright(path):
    """The picture file as a PIL image, turned the way its camera tag says."""
    try:
        with open(path, "rb") as file:                      # not by its name: Pillow then leaves some TIFFs unturned
            im = Image.open(file)
            im.load()
            try:
                return ImageOps.exif_transpose(im)
            except Exception:                               # damaged camera data, the picture itself is fine
                return im
    except Exception as e:                                  # no picture, half a download, HEIC, far too large
        raise PictureError("This file cannot be opened as a picture. Please use a PNG, JPG or WebP file. "
                           "iPhone photos (HEIC): save them as JPG first.") from e


def open_picture(path):
    """Read an image file. Transparent parts become black: the colour stored under them is arbitrary (often
    blue or white) and must never reach the height."""
    im = upright(path)
    if im.mode[0] in "IF":                                  # 16-bit grey: PIL's own conversion clips it to white
        v = np.nan_to_num(np.asarray(im).astype(np.float32))
        top = 65535.0 if v.max() > 255 else 255.0 if v.max() > 1 else 1.0
        grey = np.clip(v / top, 0, 1)
        rgb = np.repeat(np.round(grey * 255).astype(np.uint8)[..., None], 3, axis=2)
        return Picture(rgb, grey)
    if "A" in im.getbands() or "transparency" in im.info:
        rgba = np.asarray(im.convert("RGBA"))
        alpha = rgba[..., 3].astype(np.float32) / 255
        if alpha.max() > 0.5 and alpha.min() < 0.98 and np.ptp(alpha) > 0.02:   # the same everywhere says nothing
            rgb = np.round(rgba[..., :3] * alpha[..., None]).astype(np.uint8)
            return Picture(rgb, relief_clay.brightness(rgb), alpha)
    rgb = np.asarray(im.convert("RGB"))
    return Picture(rgb, relief_clay.brightness(rgb))


def enlarge(pic):
    """A small picture larger, so that its outline and its relief come out without pixel steps. Adds no detail."""
    H, W = pic.grey.shape
    if max(H, W) >= ENLARGE_BELOW:
        return pic
    k = min(ENLARGE_MOST, ENLARGE_TO / max(H, W))
    size = round(W * k), round(H * k)
    larger = lambda a: None if a is None else cv2.resize(a, size, interpolation=cv2.INTER_LANCZOS4)
    unit = lambda a: None if a is None else np.clip(a, 0, 1)
    return Picture(larger(pic.rgb), unit(larger(pic.grey)), unit(larger(pic.alpha)), scale=size[0] / W)


# ---------------------------------------------------------------- outline
def outline(pic, background="auto", ai_mask=None):
    """Coverage of the subject and what was found out about the ground.
    background: 'auto' removes a plain ground and keeps a picture that fills its frame, 'remove' also cuts
    the subject out of a busy ground (with ai_mask, a function that returns a mask), 'keep' takes all."""
    if background == "keep":
        return np.ones(pic.grey.shape, np.float32), {"full_bleed": True, "source": "full"}
    sil, info = relief_outline.subject(pic.rgb)
    if background == "remove" and info["full_bleed"] and ai_mask is not None:
        sil, info = relief_outline.subject(pic.rgb, ai_mask=ai_mask())
    if pic.alpha is None:
        return sil, info
    # Is the transparency the cut-out of the subject, or only a spot (erased watermark, round corners) in a
    # picture that also has an ordinary black ground?
    cover = np.clip((pic.alpha - 0.1) / 0.8, 0, 1)
    ground = sil < 0.5
    if np.count_nonzero(ground & (cover > 0.5)) <= 0.5 * np.count_nonzero(ground):
        return cover, {"full_bleed": bool(cover.mean() > 0.98), "source": "alpha"}
    return np.minimum(sil, cover), info


def _on_black(grey, sil):
    """The subject on black, as the network knows it. On a light ground the pixels along the outline are a
    mix of subject and ground; they take the grey of the nearest pixel that is all subject."""
    ground = grey[sil < 0.02]
    if not ground.size or float(np.median(ground)) < 0.06:
        return np.where(sil > 0.02, grey, 0).astype(np.float32)
    inner = sil > 0.98
    if not inner.any():
        return grey * sil
    dist, label = cv2.distanceTransformWithLabels((~inner).astype(np.uint8), cv2.DIST_L2, 5,
                                                  labelType=cv2.DIST_LABEL_PIXEL)
    where = np.zeros(int(label.max()) + 1, np.int64)
    where[label[inner]] = np.flatnonzero(inner)
    reach = 4 * max(1.0, max(grey.shape) / 1280)            # farther away it is a thin part of its own, not an outline
    return np.where(dist <= reach, grey.ravel()[where[label]], grey).astype(np.float32) * sil


# ---------------------------------------------------------------- network and finish
def _resize(a, size):
    if (a.shape[1], a.shape[0]) == tuple(size):
        return a
    return cv2.resize(a, tuple(size), interpolation=cv2.INTER_AREA if size[0] < a.shape[1] else cv2.INTER_LINEAR)


def raw_height(pic, sil, predict, kind="auto"):
    """The network's heights and the coverage, both at the size the network worked at.
    predict: backend function (grey, sil, hint) -> height."""
    raw = predict(_on_black(pic.grey, sil), sil, KIND_HINT.get(kind, -1.0))
    return raw, np.clip(_resize(sil, (raw.shape[1], raw.shape[0])), 0, 1)


def finish(raw, sil, size, flat=0.7, smoothing=0.5, details=0.5, groove=0.5, base=0.2, curve=1.0,
           low_relief=0.0, tune=None, deepen=0.0, clean_rim=0.0):
    """Raw heights -> (finished height map, coverage) at size (width, height). tune: relief_clay.fine_tune values.
    clean_rim: width in px of the strip along the outline that is evened out, 0 = none."""
    h = relief_polish.even_rim(raw, sil, clean_rim) if clean_rim > 0 else raw
    h = relief_polish.low_relief(h, sil, low_relief) if low_relief > 0 else h
    h = relief_polish.polish(h, sil, flat=flat, smoothing=smoothing, details=details, groove=groove,
                             base=base, curve=curve, deepen=deepen)
    if size[0] > h.shape[1]:
        h, sil = relief_outline.upsample(h, sil, size)
    else:
        h, sil = _resize(h, size), _resize(sil, size)
    if tune and any(tune.values()):
        whole = h / np.maximum(sil, 0.05)                   # tune the true height, not the soft edge of the outline
        h = relief_clay.fine_tune(whole, sil > 0, **tune) * sil
    return np.clip(h, 0, 1).astype(np.float32), sil.astype(np.float32)


# ---------------------------------------------------------------- hints
def _looks_like_a_photo(rgb, sil):
    """Many different, clear colours: a photo, not a clay picture (one tint all over is fine)."""
    small = cv2.resize(rgb, (160, 160), interpolation=cv2.INTER_AREA).astype(np.float32) / 255
    on = cv2.resize(sil, (160, 160), interpolation=cv2.INTER_AREA) > 0.5
    chroma = small.max(2) - small.min(2)
    vivid = on & (chroma > 0.12)
    if vivid.sum() < 0.25 * max(int(on.sum()), 1):
        return False
    mean = small.mean(2, keepdims=True)
    tint = ((small - mean) / np.maximum(chroma, 1e-3)[..., None])[vivid]
    return float(tint.std(0).mean()) > 0.12


def small_size(pic):
    """'600 × 800' when the picture file is too small for fine detail, else ''."""
    H, W = (round(n / pic.scale) for n in pic.grey.shape)
    return f"{W} × {H}" if max(H, W) < SMALL_PICTURE else ""


def advice(pic, sil, info):
    """Plain sentences for the result card; an empty list when all is well."""
    notes = []
    if _looks_like_a_photo(pic.rgb, sil):
        notes.append("This looks like a colour photo. First turn it into a grey clay picture with one of the "
                     "picture prompts, or use Photo mode.")
    if small := small_size(pic):
        notes.append(f"The picture is small ({small}). About 1500 px or more "
                     "gives finer detail.")
    if info.get("maybe_frame"):
        notes.append("The even border was taken as background. If it is a frame that belongs to the design, set "
                     "Background to Keep.")
    return notes
