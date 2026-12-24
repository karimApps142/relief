"""
relief_windows.py: reads a large picture twice. Once as a whole, for the levels of the big parts, and once
through overlapping close-up windows, for the fine relief. Then it joins the two.

Each window's relief is stretched and shifted by amounts that change slowly from place to place, until its
broad levels agree with the whole picture. A step therefore stays one clean step; adding the fine part on
top of a blurred whole would leave a soft bank along it.

`read` gets the network as a function, so this file needs neither torch nor a graphics card.
"""
import cv2
import numpy as np

WHOLE = 1024            # long side at which the whole picture is read
WINDOW = 768            # side of a close-up window, px of the picture at its working size
STRIDE = 0.72           # distance between windows, share of WINDOW
FADE = 0.22             # soft border of a window, share of WINDOW
LEVELS = 48             # px; relief broader than this takes its level from the whole picture
STRETCH = (0.5, 1.6)    # a window's relief is never made weaker or stronger than this
COARSE = 8              # the broad levels are compared on a copy this many times smaller
EMPTY = 0.004           # windows with less of the subject than this share are skipped


def places(length, window=WINDOW):
    """Start of every window along a side of the picture; the last one ends at the edge."""
    if length <= window:
        return [0]
    n = int(np.ceil((length - window) / (window * STRIDE)))
    return [round(i * (length - window) / n) for i in range(n + 1)]


def _fade(part, length):
    """Weight of a window along one side: 1 inside, a soft ramp to 0 where another window goes on."""
    start, stop = part.start, min(part.stop, length)
    i = np.arange(start, stop)
    t = np.ones(len(i))
    if start > 0:
        t = np.minimum(t, (i - start) / (WINDOW * FADE))
    if stop < length:
        t = np.minimum(t, (stop - 1 - i) / (WINDOW * FADE))
    return (t * t * (3 - 2 * t)).astype(np.float32)


def _fit_levels(close, whole, sil):
    """`close` stretched and shifted by smooth amounts until its broad levels are those of `whole`."""
    h, w = sil.shape
    size = (max(2, round(w / COARSE)), max(2, round(h / COARSE)))       # broad levels need only a small copy

    def mean(a):
        return cv2.GaussianBlur(cv2.resize(a * sil, size, interpolation=cv2.INTER_AREA), (0, 0), LEVELS / COARSE)

    norm = np.maximum(mean(np.ones_like(sil)), 1e-3)
    c, o, cc, co = (mean(a) / norm for a in (close, whole, close * close, close * whole))
    flat = 2e-4                                                         # flat places: not stretched
    stretch = np.clip((co - c * o + flat) / (cc - c * c + flat), *STRETCH).astype(np.float32)
    stretch = cv2.GaussianBlur(stretch, (0, 0), LEVELS / COARSE)
    shift = o - stretch * c
    stretch, shift = (cv2.resize(a, (w, h), interpolation=cv2.INTER_CUBIC) for a in (stretch, shift))
    return close * stretch + shift


def windows(sil):
    """The close-up windows of a picture, as (row slice, column slice). Those without the subject are left out."""
    if max(sil.shape) <= WHOLE:
        return []
    every = [np.s_[y:y + WINDOW, x:x + WINDOW] for y in places(sil.shape[0]) for x in places(sil.shape[1])]
    return [at for at in every if float((sil[at] > 0.5).mean()) >= EMPTY]


def _at_size(a, shape):
    if a.shape == shape:
        return a
    return cv2.resize(a, shape[::-1], interpolation=cv2.INTER_AREA if shape[0] < a.shape[0] else cv2.INTER_CUBIC)


def read(grey, sil, run, close_ups):
    """grey, sil: HxW 0..1 at working size. run(grey, sil, side) -> heights, long side `side` or less.
    close_ups: windows(sil); when there are none, the picture is read only as a whole.
    Returns the heights, HxW, 0 outside the subject."""
    side = max(grey.shape)
    whole = _at_size(run(grey, sil, min(side, WHOLE) if close_ups else side), grey.shape)
    if not close_ups:
        return whole * sil
    weight = np.full(grey.shape, 0.01, np.float32)      # the whole picture counts a little everywhere, so that
    total = weight * whole                              # windows that were left out do not show as a seam
    for at in close_ups:
        s = sil[at]
        fade = np.outer(_fade(at[0], grey.shape[0]), _fade(at[1], grey.shape[1]))
        close = _at_size(run(grey[at], s, max(s.shape)), s.shape)
        total[at] += fade * _fit_levels(close, whole[at], s)
        weight[at] += fade
    return total / weight * sil
