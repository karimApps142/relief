"""
relief_polish.py: the last touch on a height map before it is carved.

The network reads the big heights well, but its height map is not clean: fine ripples everywhere, fields that
should be flat sag or differ a little from each other, and next to ornaments the ground is hollow where the
picture showed a shadow. polish() repairs that in four steps:

  1 smooth   ripples go, walls and carved lines stay. The size of the ripples is measured in the height map
             itself, so a clean one is left as it is
  2 flatten  fields that are meant to be flat become exactly flat, equal fields get one level, and ornaments
             that stand on a field move with it. Whatever is doubtful (a cheek, a petal, a dome) is left alone
  3 shape    the sliders for the small shapes (details), for the valleys between shapes (groove) and for bolder
             feathers, scales, hair and petals (deepen)
  4 levels   lowest field = base, highest point = 1, height curve

low_relief() squeezes the big forms and keeps the small carving, for coins, plaques and shallow cuts.

A height map is float32 0..1 (plate 0, top 1); `sil` is the coverage of the subject, 0..1.
All lengths below are pixels of a picture 1280 px long; s = long side / 1280 turns them into real pixels.
Slopes are heights per long side: when the relief is 6 % of the long side deep, slope 1 is 3.4 degrees.
Whatever is wider than a few pixels is worked out on a copy of at most 800 px and only the change is added
to the full picture. That is quick, and walls stay as sharp as they were.
"""
from dataclasses import dataclass

import cv2
import numpy as np

EDGE = cv2.BORDER_REPLICATE
REFERENCE = 1280        # long side of the picture for which the lengths are given
WORK = 800              # long side of the small copy
CALM = 1.6              # slope up to which a place can belong to a flat field (5.5 degrees)
WALL = 6.0              # slope from which on it is a wall (20 degrees)
DEEP = 0.22             # deeper than this under the ground plate is another storey, not a fault
DEFAULT_FLAT = 0.7      # `flat` up to here: more and more of the correction; beyond: more doubtful fields count


# ---------------------------------------------------------------- helpers
def _ease(x):
    """Soft step from 0 (x <= 0) to 1 (x >= 1)."""
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


def _disc(radius):
    """Round brush for cv2.dilate, cv2.erode and cv2.morphologyEx."""
    r = max(1, int(round(radius)))
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def _blur(x, sigma):
    """Gaussian blur that repeats the last row and column at the border of the picture."""
    return cv2.GaussianBlur(x, (0, 0), sigma, borderType=EDGE)


def _blur_inside(x, mask, sigma):
    """Blur that sees only the pixels of `mask`."""
    return _blur(x * mask, sigma) / np.maximum(_blur(mask, sigma), 1e-3)


def _resize(x, shape):
    """x at another size, shape = (height, width)."""
    if x.shape == tuple(shape):
        return x
    way = cv2.INTER_AREA if shape[0] < x.shape[0] else cv2.INTER_LINEAR
    return cv2.resize(x, (shape[1], shape[0]), interpolation=way)


def _small_copy(x, on):
    """Heights, subject and scale of the copy on which everything wider than a few pixels is worked out."""
    k = min(1.0, WORK / max(x.shape))
    shape = tuple(max(1, round(n * k)) for n in x.shape)
    cover = _resize(on.astype(np.float32), shape)
    return _resize(x, shape), cover > 0.5, max(shape) / REFERENCE


def _nearest(core):
    """For every pixel the flat index of the nearest pixel of `core`, and the distance to it."""
    distance, label = cv2.distanceTransformWithLabels((~core).astype(np.uint8), cv2.DIST_L2, 5,
                                                      labelType=cv2.DIST_LABEL_PIXEL)
    index = np.flatnonzero(core)
    where = np.zeros(int(label.max()) + 1, np.int64)
    where[label.ravel()[index]] = index
    return where[label], distance


# ---------------------------------------------------------------- smoothing
def _line_brush(angle, length):
    """A soft line as a small filter: it averages along one direction only."""
    n = min(5, int(np.ceil(2.4 * length)))
    y, x = np.mgrid[-n:n + 1, -n:n + 1]
    along = x * np.cos(angle) + y * np.sin(angle)
    across = y * np.cos(angle) - x * np.sin(angle)
    brush = np.exp(-0.5 * (along / length) ** 2) * np.clip(1 - np.abs(across), 0, 1)
    brush[brush < 1e-3] = 0
    return (brush / brush.sum()).astype(np.float32)


def _along_lines(x, brushes, box):
    """What smoothing along each direction would change, and how strong that change is around each pixel."""
    changes, strengths = [], []
    for brush in brushes:
        y = cv2.filter2D(x, -1, brush, borderType=EDGE)
        y = cv2.filter2D(y, -1, brush, borderType=EDGE)
        change = cv2.subtract(y, x)
        changes.append(change)
        strengths.append(cv2.blur(cv2.multiply(change, change), (box, box)))
    return changes, strengths


def _ripple_size(strengths, on, s):
    """Size (rms) of the ripples, read where the relief is calmest: there is nothing else to see there."""
    k = 2 * int(round(6 * s)) + 1
    inner = np.flatnonzero(cv2.erode(on.astype(np.uint8), np.ones((k, k), np.uint8)))[::7]
    if inner.size < 200:
        inner = np.flatnonzero(on)
    weakest = np.min([e.ravel()[inner] for e in strengths], axis=0)
    # the calmest 1 % shows a little less than the usual ripple, and a line filter takes only a part of it
    return 1.68 * float(np.sqrt(max(np.percentile(weakest, 1), 0)))


def _ties(guide, on, reach, step, rise=np.inf):
    """How firmly neighbours hold together (0..1), in rows and in columns. `reach` = how far a point still
    counts; a height difference of about `step` from one pixel to the next cuts, and so does a climb of `rise`."""
    ties = []
    for axis in (1, 0):
        d = np.abs(np.diff(guide, axis=axis))
        tie = cv2.exp(-1.414 * (1 / reach + d / rise) - (d / step) ** 2)
        both = (on[:, 1:] & on[:, :-1]) if axis == 1 else (on[1:] & on[:-1])
        ties.append(tie * both)
    return ties


def _run(x, tie):
    """Pass heights on from row to row, down and up again, as far as the ties hold."""
    y = x.copy()
    for i in range(1, len(y)):
        y[i] += tie[i - 1] * (y[i - 1] - y[i])
    for i in range(len(y) - 2, -1, -1):
        y[i] += tie[i] * (y[i + 1] - y[i])
    return y


def _even_out(x, ties):
    """Smooth along the rows and then along the columns without crossing a wall."""
    in_rows, in_columns = ties
    y = _run(np.ascontiguousarray(x.T), np.ascontiguousarray(in_rows.T))
    return _run(np.ascontiguousarray(y.T), in_columns)


def _smooth(x, on, s, extra=0.0):
    """Take the ripples away; also returns their size. extra 0..1 smooths beyond what the ripples ask for."""
    brushes = [_line_brush(np.pi * k / 4, max(2.5 * s, 0.8)) for k in range(4)]
    box = 2 * max(1, int(round(3 * s))) + 1
    y = x
    size = None
    for _ in range(2):
        changes, strengths = _along_lines(y, brushes, box)
        if size is None:
            ripple = _ripple_size(strengths, on, s)
            size = ripple * (1 + 2 * extra) + 0.005 * extra
            if size < 1e-5:
                return x, 0.0
        # a direction counts where it takes no more away than ripples: across a ridge or a wall it takes far more
        limit = 1.5 * size * size
        total = np.zeros_like(x)
        weight = np.full_like(x, 0.12)
        for change, strength in zip(changes, strengths):
            r = cv2.min(cv2.divide(limit, cv2.add(strength, 1e-14)), 1.0)
            r = cv2.multiply(r, r)
            total = cv2.add(total, cv2.multiply(r, change))
            weight = cv2.add(weight, r)
        y = cv2.add(y, cv2.divide(total, weight))
    # longer ripples, on the small copy: neighbours that differ by no more than ripples even each other out
    v, on_v, sv = _small_copy(y, on)
    ties = _ties(v, on_v, 10 * sv, 2.5 * size)
    z = _even_out(v, ties)
    z = z + _even_out(v - z, ties)                          # a second time, so that domes keep their curve
    change = np.clip(z - v, -3 * size, 3 * size)
    return y + _resize(change, x.shape), ripple


# ---------------------------------------------------------------- flat fields
@dataclass
class Fields:
    """The calm areas of the relief on the small copy. Field 0 stands for "no field"."""
    number: np.ndarray      # per pixel: the field it belongs to
    nearest: np.ndarray     # per pixel: the nearest field
    distance: np.ndarray    # per pixel: distance to that field
    slope: np.ndarray       # per pixel: slope of the slightly blurred heights
    area: np.ndarray        # per field: number of pixels
    level: np.ndarray       # per field: usual height
    tilt: np.ndarray        # per field: mean slope (root of the mean square, so steep parts count more)
    usual: np.ndarray       # per field: usual slope (median)
    shut: np.ndarray        # per field: share of its border that lies at the foot or on top of a wall


def _slope(h):
    """Slope at every pixel, in heights per long side."""
    k = max(h.shape) / 8
    gx = cv2.Sobel(h, cv2.CV_32F, 1, 0, ksize=3, scale=k, borderType=EDGE)
    gy = cv2.Sobel(h, cv2.CV_32F, 0, 1, ksize=3, scale=k, borderType=EDGE)
    return cv2.magnitude(gx, gy)


def _per_field(number, values, n):
    """Mean of `values` in each field."""
    count = np.bincount(number.ravel(), minlength=n)
    return np.bincount(number.ravel(), values.ravel(), n) / np.maximum(count, 1)


def _medians(number, values, n):
    """Median of `values` in each field, read on every third pixel."""
    pick = np.flatnonzero(number)[::3]
    group, value = number.ravel()[pick], values.ravel()[pick]
    order = np.lexsort((value, group))
    first = np.searchsorted(group[order], np.arange(n))
    last = np.searchsorted(group[order], np.arange(n), side="right")
    middle = np.minimum((first + last) // 2, len(pick) - 1)
    return np.where(last > first, value[order][middle], 0.0)


def _find_fields(h, on, s):
    """Calm areas big enough to be fields, with what tells a flat one from the middle of a dome. None if none."""
    slope = _slope(_blur(h, 1.8 * s))
    inside = cv2.erode(on.astype(np.uint8), _disc(2 * s), borderValue=1)
    calm = ((slope < CALM) & (inside > 0)).astype(np.uint8)
    calm = cv2.morphologyEx(calm, cv2.MORPH_OPEN, _disc(4 * s))             # narrow strips are no fields
    n, number, stats, _ = cv2.connectedComponentsWithStats(calm, connectivity=4)
    area = stats[:, cv2.CC_STAT_AREA].astype(float)
    big = area >= 150 * s * s
    big[0] = False
    if not big.any():
        return None
    number = np.where(big[number], number, 0)
    nearest, distance = _nearest(number > 0)
    nearest = number.ravel()[nearest]
    wall_near = cv2.dilate(((slope > WALL) | ~on).astype(np.uint8), _disc(7 * s))
    border = (distance > 0) & (distance < 1.8) & on
    shut = _per_field(nearest[border], wall_near[border].astype(float), n)
    tilt = np.sqrt(_per_field(number, slope * slope, n))
    return Fields(number, nearest, distance, slope, area * big, _medians(number, h, n), tilt,
                  _medians(number, slope, n), shut)


def _patterned(F, h, s, ripple):
    """Fields that carry a fine pattern (fluting, scales, leather) all over: they must not be ironed out."""
    mask = (F.number > 0).astype(np.float32)
    inner = cv2.erode(mask, _disc(4 * s)) > 0
    fine = np.abs(h - _blur_inside(h, mask, 5 * s))
    marks = (fine > 0.0005 + 0.75 * ripple) & inner         # clearly more than what is left of the ripples
    close = cv2.dilate(marks.astype(np.uint8), _disc(12 * s))
    return _per_field(F.number[inner], close[inner].astype(float), len(F.area)) > 0.8


def _ground_level(F, h, on, s):
    """Height of the plate from which the ornaments rise, or None when there is no such plate."""
    inner = cv2.erode(on.astype(np.uint8), _disc(3 * s), borderValue=1) > 0
    calm = inner & (F.slope < CALM)
    gentle = inner & (F.slope < WALL)
    count = np.bincount(np.clip(h[calm] * 200, 0, 220).astype(int), minlength=221)      # heights in steps of 0.5 %
    often = np.convolve(count, np.ones(7), "same")
    peaks = [i for i in range(3, 218) if often[i] > 0.03 * inner.sum() and often[i] >= often[max(0, i - 6):i + 7].max()]
    near = 0.025                                            # what still belongs to the plate
    for i in peaks[:3]:                                     # the lowest one that behaves like a plate
        level = float(np.average(np.arange(i - 3, i + 4) + 0.5, weights=count[i - 3:i + 4])) / 200
        plate = np.count_nonzero(calm & (np.abs(h - level) < near))
        above = np.count_nonzero(gentle & (h > level + near) & (h < level + 3.5 * near))
        if plate < 0.04 * inner.sum() or above > 0.25 * plate:      # a lot just above it: hills, not a plate
            continue
        low = h < level - near
        hollow = _enclosed(low, ~on | (h < level - DEEP)) > 0
        lower = np.count_nonzero(gentle & low & ~hollow)            # another, lower storey
        sunken = np.count_nonzero(gentle & low & hollow)
        if lower < 0.5 * plate and plate > 0.25 * (plate + lower + sunken):
            return level
    return None


def _enclosed(low, outside):
    """Number the connected parts of `low` that have no contact with `outside`; everything else is 0."""
    n, part = cv2.connectedComponents((low | outside).astype(np.uint8))
    closed = np.ones(n, bool)
    closed[part[outside]] = False
    closed[0] = False
    return np.where(closed[part], part, 0)


def _shadow_hollows(h, F, ground, on, s):
    """Where the network took a contact shadow for depth: 1 inside hollows of the ground at the foot of a wall."""
    part = _enclosed(h < ground - 0.008, ~on | (h < ground - DEEP))
    n = int(part.max()) + 1
    index = np.flatnonzero(part)
    group = part.ravel()[index]
    depth = ground - h.ravel()[index]
    deepest = np.zeros(n)
    np.maximum.at(deepest, group, depth)
    high = h > ground + 0.03
    # a shadow is deepest at the foot of what throws it
    foot = cv2.dilate(high.astype(np.uint8), _disc(10 * s)).ravel()[index]
    bottom = depth > 0.88 * deepest[group]
    at_foot = np.bincount(group[bottom], foot[bottom], n) / np.maximum(np.bincount(group[bottom], minlength=n), 1)
    # around it: some wall, and towards the plate a gentle slope instead of a crisp edge
    grown = cv2.dilate(part.astype(np.float32), _disc(2 * s)).astype(int)
    ring = (grown > 0) & (part == 0) & on
    around = np.bincount(grown[ring], minlength=n)
    wall = np.bincount(grown[ring], cv2.dilate(high.astype(np.uint8), _disc(3.5 * s))[ring], n)
    soft = np.bincount(grown[ring], (F.slope[ring] < 5) & (cv2.dilate(high.astype(np.uint8), _disc(3.5 * s))[ring] == 0), n)
    good = (at_foot > 0.6) & (wall > 0.1 * around) & (soft > 0.6 * (around - wall))
    good &= (np.bincount(group, minlength=n) > 400 * s * s) & (deepest > 0.025)     # not a carved line or a mesh
    good[0] = False
    return good[part].astype(np.float32)


def _crisp_steps(F, s):
    """Pairs of neighbouring fields with a crisp step between them: they are two levels, however small the step."""
    n = len(F.area)
    close = F.distance < 6 * s
    keys, slopes = [], []
    for a, b in ((np.s_[:, 1:], np.s_[:, :-1]), (np.s_[1:], np.s_[:-1])):
        meet = (F.nearest[a] != F.nearest[b]) & close[a] & close[b]
        one, two = F.nearest[a][meet].astype(np.int64), F.nearest[b][meet]
        keys.append(np.minimum(one, two) * n + np.maximum(one, two))
        slopes.append(F.slope[a][meet])
    pairs, group, count = np.unique(np.concatenate(keys), return_inverse=True, return_counts=True)
    slope = np.bincount(group.ravel(), np.concatenate(slopes), len(pairs)) / np.maximum(count, 1)
    one, two = pairs // n, pairs % n
    width = np.abs(F.level[one] - F.level[two]) * max(F.number.shape) / np.maximum(slope, 1e-3)
    crisp = (count >= 6) & (width < 9 * s)
    return set(zip(one[crisp], two[crisp])) | set(zip(two[crisp], one[crisp]))


def _common_levels(F, trust, tolerance, s):
    """One level for all trusted fields that nearly agree. Returns the levels and the fields that take part."""
    steps = _crisp_steps(F, s)
    groups = []
    for i in np.argsort(-F.area * trust):
        if trust[i] <= 0.5:
            continue
        fitting = [g for g in groups if abs(g["level"] - F.level[i]) < tolerance
                   and not any((i, k) in steps for k in g["fields"])]
        if fitting:
            g = min(fitting, key=lambda g: abs(g["level"] - F.level[i]))
            g["level"] = (g["level"] * g["area"] + F.level[i] * F.area[i]) / (g["area"] + F.area[i])
            g["area"] += F.area[i]
            g["fields"].append(i)
        else:
            groups.append({"level": F.level[i], "area": F.area[i], "fields": [i]})
    level = F.level.copy()
    taken = np.zeros(len(level), bool)
    for g in groups:
        level[g["fields"]] = g["level"]
        taken[g["fields"]] = g["area"] > 500 * s * s        # a single tiny one proves nothing
    return level, taken


def _spread(values, known):
    """Carry values from the known places over the rest of the picture, fading out far away from them."""
    layers = []
    value, weight = values * known, known
    while min(value.shape) > 6 and len(layers) < 6:
        layers.append((value, weight))
        half = tuple((n + 1) // 2 for n in value.shape)
        value, weight = _resize(value, half), _resize(weight, half)
        more = np.clip(3 * weight, 0, 1)                    # a coarse pixel that knows a third knows enough
        value, weight = value * more / np.maximum(weight, 1e-6), more
    out = value
    for value, weight in reversed(layers):
        out = value + (1 - weight) * _resize(out, value.shape)
    return out


def _flatten(x, clean, on, amount, ripple):
    """Level the fields that are meant to be flat. Also returns where the relief is flat now (0..1)."""
    h, on, s = _small_copy(clean, on)
    F = _find_fields(h, on, s) if amount > 0 else None
    if F is None:
        return x, np.zeros_like(x)
    strength = min(amount / DEFAULT_FLAT, 1.0)
    loose = max(amount - DEFAULT_FLAT, 0) / (1 - DEFAULT_FLAT)

    # a flat field ends at walls and is level all over; the calm middle of a cheek runs out into slopes
    # (the bigger a field, the less the bumps next to its walls may excuse a slope)
    big = _ease(np.log(np.maximum(F.area, 1) / (1000 * s * s)) / np.log(5))
    trust = _ease((F.shut - 0.75 + 0.25 * loose) / 0.15)
    trust *= _ease((0.80 - 0.20 * big + 0.35 * loose - F.usual) / 0.20)
    trust *= _ease((1.02 + 0.35 * loose - F.tilt) / 0.15)
    ground = _ground_level(F, h, on, s)
    plate = np.zeros(len(trust), bool)
    if ground is not None:                                  # shadows make its edge soft, so its height speaks for it
        plate = (np.abs(F.level - ground) < 0.025) & (F.tilt < 1.3) & (F.area > 400 * s * s)
        trust[plate] = 1
    level, taken = _common_levels(F, trust, 0.022 + 0.015 * loose, s)
    if not taken.any():
        return x, np.zeros_like(x)
    plate &= taken
    pattern = _patterned(F, h, s, ripple)

    # wide correction: takes the sag and the wrong height out of each field and carries on over the ornaments on it
    known = taken[F.number].astype(np.float32)
    usual = np.where(pattern[F.number], F.level[F.number], _blur_inside(h, known, 6 * s))
    change = _blur(_spread((level[F.number] - usual).astype(np.float32), known), 2 * s)

    # near a field: how much its level counts here
    goal = level[F.nearest].astype(np.float32)
    hold = (trust * taken * ~pattern)[F.nearest] * (1 - _ease((F.distance - 2 * s) / (5 * s)))
    hold = hold.astype(np.float32)
    if plate.any():
        ground = level[np.argmax(F.area * plate)]
        hollow = _shadow_hollows(h + change, F, ground, on, s)
        fill = np.minimum(1.5 * _blur(cv2.dilate(hollow, _disc(4 * s)), s), 1)
        change += fill * np.maximum(ground - h - change, 0)
        hold = np.maximum(hold, fill * (goal == np.float32(ground)))

    # unevenness narrower than the wide correction but wider than a carved line
    off = h + change - goal
    small = hold * (np.abs(off) < np.where(plate[F.nearest], 0.010, 0.004))
    change -= hold * _blur(off * small, 2.5 * s) / np.maximum(_blur(small, 2.5 * s), 0.3)

    # at full size: next to a field tiny deviations vanish, what is clearly higher or lower stays as it is
    y = x + strength * _resize(change, x.shape)
    size = (x.shape[1], x.shape[0])
    goal = cv2.resize(goal, size, interpolation=cv2.INTER_NEAREST)
    hold = _resize(hold, x.shape)
    off = y - goal
    height = np.abs(off)
    tiny = max(3 * ripple, 0.0015)
    kept = np.copysign(np.clip(1.5 * (height - tiny), 0, height), off)
    y += strength * hold * (kept - off)
    return y, strength * hold * (height < tiny)


# ---------------------------------------------------------------- sliders for the shape
def _small_shapes(x, on, reach, rise):
    """What stands out from its surroundings by less than `rise`, up to about `reach` px wide. Never a wall."""
    h, on, s = _small_copy(x, on)
    step = 16 / max(h.shape)                                # a slope of 16 (45 degrees) is not crossed
    base = h
    for part in (0.87, 0.44, 0.22):                         # three runs, or else rows and columns would show
        base = _even_out(base, _ties(h, on, part * reach * s, step, rise))
    return _resize(h - base, x.shape)


def _details(x, on, amount, flat):
    """Stronger or weaker small shapes: 0.5 = as they are, 0 = almost gone, 1 = twice as strong."""
    factor = 0.1 + 1.8 * amount if amount < 0.5 else 2 * amount
    if abs(factor - 1) < 1e-3:
        return x
    return x + (factor - 1) * (1 - flat) * _small_shapes(x, on, 10, 0.08)


def _grooves(x, on, amount, flat):
    """Deeper or shallower valleys between shapes: 0.5 = as they are, 0 = nearly filled, 1 = twice as deep."""
    k = 2 * amount - 1
    if abs(k) < 1e-3:
        return x
    h, on, s = _small_copy(x, on)
    h = h * on                                              # low outside: the way down to the plate is no valley
    valley = cv2.morphologyEx(h, cv2.MORPH_CLOSE, _disc(4.5 * s)) - h
    valley = _blur(valley * on, 0.8 * s)
    valley = (0.10 * np.tanh(valley / 0.10)).astype(np.float32)     # deep ones are deep enough
    return x - 0.9 * k * (1 - flat) * _resize(valley, x.shape)


DEEPEN = ((2.5, 1.5), (8, 1.0), (24, 0.3))      # width of the shapes (blur radius) and how much bolder they get
FAINT = 0.004           # shapes lower than this stay as they are: skin, faint veins of the stone
BOLD = 0.10             # a change never gets larger than about this
BESIDE = 4.0            # strip beside a flat field that is left alone: the wall and its two rims


def _deepen(x, on, amount, flat):
    """Bolder small shapes, each measured against its surroundings: crests rise and the valleys beside them sink.
    `_details` leaves the edge of a feather or a scale alone, because it is as steep as a wall; this step does not.
    Flat fields stay flat, and so does the strip beside them: no ditch around an ornament on a plain ground."""
    if amount < 1e-3:
        return x
    h, _, s = _small_copy(x, on)
    field = _resize(np.asarray(flat, np.float32) / max(float(np.max(flat)), 1e-6), h.shape)
    number, label, stats, _ = cv2.connectedComponentsWithStats((field > 0.4).astype(np.uint8), connectivity=4)
    large = stats[:, cv2.CC_STAT_AREA] >= 0.0006 * h.size
    large[0] = False
    fields = large[label]
    away = np.full(h.shape, 1e3, np.float32)                # distance to the nearest flat field
    if fields.any():
        nearest, gap = _nearest(fields)                     # up to its true rim, which was found only roughly
        fields |= (gap <= 10 * s) & (np.abs(h - h.ravel()[nearest]) < 0.008)
        away = cv2.distanceTransform((~fields).astype(np.uint8), cv2.DIST_L2, 5) / s
    finer, change = h, np.zeros_like(h)
    for radius, share in DEEPEN:
        broader = _blur(h, radius * s)
        shape = finer - broader
        finer = broader
        strength = np.sqrt(_blur(shape * shape, max(radius, 3) * s))
        shape = BOLD * np.tanh(shape * _ease((strength - FAINT) / FAINT) / BOLD)
        change += share * shape * _ease((away - BESIDE) / (np.where(shape < 0, 2.5, 1.2) * radius))
    return x + amount * _resize(change.astype(np.float32), x.shape)


def _levels(x, on, s, base, curve):
    """Lowest field -> base, highest point -> 1. curve > 1 lowers the middle heights, < 1 lifts them."""
    inner = np.flatnonzero(cv2.erode(on.astype(np.uint8), _disc(2.5 * s)))[::5]
    if inner.size < 200:
        inner = np.flatnonzero(on)
    lowest = np.partition(x.ravel()[inner], inner.size // 50)[:inner.size // 50 + 1]
    low = float(lowest.mean())                              # a mean: a percentile would jump where two levels meet
    high = float(_blur(x, 1.5 * s)[on].max())               # a single stray pixel is not the top
    t = (x - low) / max(high - low, 1e-4)
    c = 2.0 ** curve - 1                                    # slope 1/c at the bottom, c at the top: no sharp bends
    middle = np.clip(t, 0, 1)
    y = base + (1 - base) * middle / (middle + c * (1 - middle))
    room = 0.75 * max(base, 0.02)                           # grooves below the lowest field stay above the plate
    y = np.where(t < 0, base - room * (1 - np.exp(np.minimum(t, 0) * (1 - base) / (c * room))), y)
    y = np.where(t > 1, 1 + 0.02 * (1 - np.exp((1 - np.maximum(t, 1)) * (1 - base) * c / 0.02)), y)
    return np.maximum(y, 0.004)


# ---------------------------------------------------------------- public
def even_rim(H, sil, width=1.5):
    """The outermost pixels take the height found `width` px further inside. In the network's height map every few
    pixels of the rim are half ground already, which shows as teeth along the outline. Parts too thin to have an
    inside keep their heights."""
    H = np.asarray(H, np.float32)
    on = sil > 0.5
    depth = cv2.distanceTransform(on.astype(np.uint8), cv2.DIST_L2, 5)
    core = depth > width
    if on.all() or not core.any():
        return H
    nearest, away = _nearest(core)
    inner = _blur(H.ravel()[nearest], 0.75 * width)
    share = np.clip(width + 1 - depth, 0, 1) * (away <= 2.2 * width)
    return np.where(sil > 0, H + share * (inner - H), 0).astype(np.float32)


def _carried_on(H, on):
    """Heights of the subject carried on beyond its outline, so that the outline is not taken for a wall."""
    if on.all():
        return H, None
    nearest, _ = _nearest(on)
    return H.ravel()[nearest], nearest


def _on_the_plate(x, nearest, sil):
    """Finished height map: heights x coverage, plate exactly 0, highest point exactly 1."""
    if nearest is not None:
        x = x.ravel()[nearest]
    y = x * sil
    return (y / max(float(y.max()), 1e-6)).astype(np.float32)


def polish(H, sil, flat=0.7, smoothing=0.5, details=0.5, groove=0.5, base=0.2, curve=1.0, deepen=0.0):
    """The whole last touch: raw heights of the network in, height map that is ready to carve out."""
    H = np.asarray(H, np.float32)
    on = sil > 0.5
    if not on.any():
        return np.zeros_like(H)
    s = max(H.shape) / REFERENCE
    x, nearest = _carried_on(H, on)
    clean, ripple = _smooth(x, on, s, extra=max(0.0, 2 * smoothing - 1))
    x = x + min(2 * smoothing, 1) * (clean - x)
    x, flat_now = _flatten(x, clean, on, flat, ripple)
    x = _details(x, on, details, flat_now)
    x = _grooves(x, on, groove, flat_now)
    x = _deepen(x, on, deepen, flat_now)
    x = _levels(x, on, s, base, curve)
    return _on_the_plate(x, nearest, sil)


def low_relief(H, sil, amount):
    """Squeeze the big forms and keep the small carving at its size. 0 = off, 1 = big forms at a quarter."""
    H = np.asarray(H, np.float32)
    on = sil > 0.5
    if amount <= 0 or not on.any():
        return H
    x, nearest = _carried_on(H, on)
    k = 1 - 0.75 * min(amount, 1)
    x = k * x + (1 - k) * _small_shapes(x, on, 16, 0.10)
    return _on_the_plate(np.maximum(x, 0.004), nearest, sil)
