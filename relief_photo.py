"""
relief_photo.py: Photo mode of the relief engine. An ordinary photo goes in, no clay picture is needed.

  shape   Depthue Relief 2 (Apache-2.0) reads the heights from the whole photo: smooth forms, flat background,
          and it does not take stains for relief. Fine lines come out soft
  fine    the small shapes our own network reads from the same photo (feathers, folds, lettering). On a photo it
          also sees stains and grain, so only a share of it is added (`photo_detail`)
  cut_out what belongs to the subject: the AI cut-out, plus parts it left out although they stand up from the ground

The result has the same form as relief_picture.raw_height, so clean-up, sliders and files are those of the clay
pictures. Nothing here needs torch: the networks are functions of the backend.
"""
import cv2
import numpy as np

import relief_outline
import relief_picture

WORK = (1024, 2048)         # long side of the height map, as in relief_net
FINE = 5 / 1280             # what counts as fine: blur radius as a share of the long side
FINE_MAX = 0.05             # a fine shape is never higher or deeper than this
PLATE = 0.1                 # height of the lowest part of the subject before the clean-up
GROUND_RISE = 0.25          # a ground is flat: when the rest of the photo varies more than this, it is relief too
STANDS_UP = (0.06, 0.14)    # height over the ground from which a left-out part belongs to the subject
SMALL_PART = 0.002          # left-out parts smaller than this share of the picture stay out


def _resize(a, size):
    if (a.shape[1], a.shape[0]) == size:
        return a.astype(np.float32)
    down = size[0] < a.shape[1]
    return cv2.resize(a.astype(np.float32), size, interpolation=cv2.INTER_AREA if down else cv2.INTER_CUBIC)


def _over_ground(heights, on, off):
    """Heights as a share of the subject's own: 0 = the ground around it, 1 = its top."""
    ground, top = float(np.median(heights[off])), float(np.percentile(heights[on], 99.5))
    return (heights - ground) / max(top - ground, 1e-6)


def cut_out(pic, heights, background="auto", ai_mask=None):
    """Coverage of the subject and what was found out, like relief_picture.outline.
    heights: of the whole photo, any scale. ai_mask: function that returns the mask of the AI cut-out."""
    shape = pic.grey.shape
    whole = np.ones(shape, np.float32), {"full_bleed": True, "source": "full"}
    if background == "keep":
        return whole
    if pic.alpha is not None or ai_mask is None:
        return relief_picture.outline(pic, background)
    mask = _resize(np.nan_to_num(np.asarray(ai_mask(), np.float32)), shape[::-1]).clip(0, 1)
    on, off = mask > 0.5, mask < 0.1
    if on.mean() < 0.01 or off.mean() < 0.01:
        return whole
    over = _over_ground(heights, on, off)
    if background == "auto" and np.subtract(*np.percentile(over[off], [90, 10])) > GROUND_RISE:
        return whole                                        # the cut-out took a piece out of one even relief
    plain, info = relief_outline.subject(pic.rgb)
    if not info["full_bleed"]:                              # leaves beside a head, a second figure
        low, high = STANDS_UP
        left_out = np.minimum(plain, np.clip((over - low) / (high - low), 0, 1)) * (mask < 0.5)
        _, label, stats, _ = cv2.connectedComponentsWithStats((left_out > 0.5).astype(np.uint8), connectivity=8)
        large = stats[:, cv2.CC_STAT_AREA] >= SMALL_PART * mask.size
        large[0] = False
        mask = np.maximum(mask, left_out * cv2.dilate(large[label].astype(np.uint8), np.ones((3, 3), np.uint8)))
    sil = relief_outline.by_mask(mask)
    return (sil, {"full_bleed": False, "source": "ai_mask"}) if sil is not None else whole


def _fine(heights, sil):
    """The small shapes alone, without the big form they sit on."""
    radius = FINE * max(sil.shape)
    broad = cv2.GaussianBlur(heights * sil, (0, 0), radius) / np.maximum(cv2.GaussianBlur(sil, (0, 0), radius), 1e-3)
    return (np.clip(heights - broad, -FINE_MAX, FINE_MAX) * sil).astype(np.float32)


def read(pic, read_shape, read_fine=None, background="auto", ai_mask=None):
    """-> dict(raw, fine, sil, info), arrays at working size.
    read_shape(rgb) -> heights of the whole photo; read_fine(grey, sil) -> heights by our network, or None."""
    H, W = pic.grey.shape
    k = float(np.clip(max(H, W), *WORK)) / max(H, W)
    size = max(1, round(W * k)), max(1, round(H * k))
    heights = np.asarray(read_shape(pic.rgb), np.float32)
    sil, info = cut_out(pic, _resize(heights, (W, H)), background, ai_mask)
    fine = None
    if read_fine is not None:
        fine = _resize(read_fine(relief_picture._on_black(pic.grey, sil), sil), size)
    sil, heights = _resize(sil, size).clip(0, 1), _resize(heights, size)
    on = sil > 0.5
    low, high = np.percentile(heights[on], [0.5, 99.8]) if on.any() else (0.0, 1.0)
    raw = PLATE + (1 - PLATE) * np.clip((heights - low) / max(high - low, 1e-6), 0, 1)
    return dict(raw=(raw * sil).astype(np.float32), sil=sil, info=info,
                fine=np.zeros_like(sil) if fine is None else _fine(fine, sil))


def with_detail(raw, fine, sil, amount):
    """The heights with a share (0..1) of the fine shapes."""
    return np.clip(raw + (1 - PLATE) * float(amount) * fine, 0, 1) * (sil > 0) if amount > 0 else raw


def advice(pic):
    """Plain sentences for the result card."""
    if max(pic.grey.shape) >= relief_picture.SMALL_PICTURE:
        return []
    return [f"The photo is small ({pic.grey.shape[1]} × {pic.grey.shape[0]}). About 1500 px or more gives finer detail."]
