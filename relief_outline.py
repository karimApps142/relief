"""
relief_outline.py: where is the subject in the picture of a relief? And a clean outline at any size.

  subject    picture -> coverage: how much of every pixel the subject fills (0..1), with a smooth outline
  upsample   height map + coverage -> the same relief at 2K / 4K, with its outline drawn anew

How subject() works:
  1. ground tone   The strip along the picture border tells how the ground looks: tone, noise, slow changes.
  2. ground mask   What has that tone and hangs together with the border is ground. Soft glow and contact
                   shadows are followed up to the first real edge.
  3. coverage      Across the outline the tone changes from that of the ground to that of the subject's rim.
                   So the tone of a pixel tells how much of it is covered; the outline runs at one half.
  4. openings      Enclosed patches of ground (a handle, a lattice) are cut out, dark pupils are not.
  5. curve         The outline is traced as a curve and smoothed along its course, never across it, so stems,
                   tips and corners survive. Then it is painted back with the exact coverage of every pixel.
A relief that fills its picture shows no ground. Then everything is subject: info["full_bleed"].

Tones, noise and tolerances are grey levels (0..255). Curves are (x, y) points measured from the corner of
the picture: pixel i covers i..i+1.
"""
from dataclasses import dataclass, replace

import cv2
import numpy as np
from scipy import ndimage, sparse

LARGE = 1800                    # a picture with a longer side than this is searched on a smaller copy ...
WORK_SIZE = 1536                # ... with this long side
SURE = 0.4                      # from this confidence on, a plain ground is believed
GLOW = 0.12                     # JPEG glow in front of an edge is weaker than this share of the edge
CROSS = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
SQUARE = np.ones((3, 3), np.uint8)
SQUARE_5 = np.ones((5, 5), np.uint8)


# ---------------------------------------------------------------- small helpers
def _rise(x, low, high):
    """Soft switch: 0 up to `low`, 1 from `high` on."""
    x = np.clip((x - low) / (high - low), 0, 1)
    return x * x * (3 - 2 * x)


def _blur(x, sigma):
    """Gaussian blur that keeps the channel axis of a one-channel picture (OpenCV drops it)."""
    return cv2.GaussianBlur(x, (0, 0), sigma, borderType=cv2.BORDER_REPLICATE).reshape(x.shape)


def _resize(x, size, method=cv2.INTER_AREA):
    """Resize to (width, height), channel axis kept as in _blur."""
    return cv2.resize(x, size, interpolation=method).reshape(size[1], size[0], *x.shape[2:])


def _disc(radius):
    """Round kernel for _widen and _shrink."""
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1, 2 * radius + 1))


def _widen(mask, kernel=SQUARE):
    """Mask grown by a kernel."""
    return cv2.dilate(mask.astype(np.uint8), kernel) > 0


def _shrink(mask, kernel=SQUARE):
    """Mask eaten away by a kernel."""
    return cv2.erode(mask.astype(np.uint8), kernel) > 0


def _distance(mask):
    """Distance (px) of every pixel of a mask to the nearest pixel outside of it."""
    return cv2.distanceTransform(mask.astype(np.uint8), cv2.DIST_L2, 5)


def _parts(mask, connectivity=8):
    """Connected parts of a mask: number + 1, label of every pixel (0 = outside), x y w h area, centres."""
    return cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=connectivity)


def _strength(difference):
    """Colour difference as one number: RMS over the channels, so a grey step of n levels counts as n."""
    if difference.shape[2] == 1:
        return np.abs(difference[..., 0])
    return np.sqrt((difference * difference) @ np.full(3, 1 / 3, np.float32))


def _light(picture):
    """Brightness as the eye sees it."""
    if picture.shape[2] == 1:
        return picture[..., 0]
    return picture @ np.array([0.299, 0.587, 0.114], np.float32)


# ---------------------------------------------------------------- the outline as a curve
# A walk along the outline, subject on the left hand, passes cells between four pixel centres. For every kind of
# cell: the sides (Top, Right, Bottom, Left) by which it enters and leaves. The number tells which corners are
# inside: 8 top left, 4 top right, 2 bottom right, 1 bottom left. In 5 and 10 two opposite corners are, and the
# walk passes twice; 16 is added if they are joined through the middle of the cell.
WALK = {1: "BL", 2: "RB", 3: "RL", 4: "TR", 6: "TB", 7: "TL", 8: "LT", 9: "BT", 11: "RT", 12: "LR", 13: "BR", 14: "LB",
        5: "TRBL", 10: "LTRB", 21: "TLBR", 26: "RTLB"}


def _trace(cover):
    """Closed curves along which the coverage is one half (marching squares: exact to a fraction of a pixel)."""
    margin = 13                 # the border pixels go on outwards, so a subject cut by the border gets a straight cut
    f = np.pad(np.pad(cover, margin - 1, mode="edge"), 1) - 0.5
    f[f == 0] = 1e-6
    inside = f > 0
    y1, x1 = np.nonzero(inside[:, 1:] != inside[:, :-1])            # the outline passes between two pixels of a row
    y2, x2 = np.nonzero(inside[1:] != inside[:-1])                  # ... or of a column
    in_row = x1 + f[y1, x1] / (f[y1, x1] - f[y1, x1 + 1])
    in_column = y2 + f[y2, x2] / (f[y2, x2] - f[y2 + 1, x2])
    points = np.concatenate([np.stack([in_row, y1], axis=1), np.stack([x2, in_column], axis=1)]) + 0.5 - margin
    row_point = np.zeros(f.shape, np.int32)                         # number of the point at each of these places
    column_point = np.zeros(f.shape, np.int32)
    row_point[y1, x1] = np.arange(len(y1))
    column_point[y2, x2] = np.arange(len(y1), len(points))

    corner = inside.astype(np.uint8)
    cell = 8 * corner[:-1, :-1] + 4 * corner[:-1, 1:] + 2 * corner[1:, 1:] + corner[1:, :-1]
    y, x = np.nonzero((cell > 0) & (cell < 15))
    cell = cell[y, x]
    middle = f[y, x] + f[y, x + 1] + f[y + 1, x + 1] + f[y + 1, x]
    cell[((cell == 5) | (cell == 10)) & (middle > 0)] += 16
    side = {"T": row_point[y, x], "B": row_point[y + 1, x], "L": column_point[y, x], "R": column_point[y, x + 1]}
    following = np.zeros(len(points), np.int64)                     # the point that comes next on the walk
    for kind, way in WALK.items():
        these = cell == kind
        for enter, leave in zip(way[::2], way[1::2]):
            following[side[enter][these]] = side[leave][these]

    following = following.tolist()
    seen = bytearray(len(points))
    curves = []
    for start in range(len(points)):
        walk = []
        at = start
        while not seen[at]:
            seen[at] = 1
            walk.append(at)
            at = following[at]
        if walk:
            curves.append(points[walk])
    return curves


def _resample(curve):
    """Evenly spaced points along a closed curve, half a pixel apart."""
    closed = np.concatenate([curve, curve[:1]])
    steps = np.diff(closed, axis=0)
    way = np.concatenate([[0], np.cumsum(np.hypot(steps[:, 0], steps[:, 1]))])
    if way[-1] < 6:                                                 # a speck of a few pixels stays as it is
        return curve
    count = int(round(way[-1] / 0.5))
    at = np.arange(count) * way[-1] / count
    return np.stack([np.interp(at, way, closed[:, 0]), np.interp(at, way, closed[:, 1])], axis=1)


def _fit_stretches(curve, length):
    """Fit a constant, a line and a parabola to every stretch of `length` consecutive points of a closed curve."""
    # basis: constant, slope and bow (length x 3), orthonormal, so the factors of a fit are plain products
    basis = np.linalg.qr(np.vander(np.arange(length) - (length - 1) / 2, 3, increasing=True))[0]
    xy = np.concatenate([curve, curve[:length - 1]]).T
    factors = np.array([[np.correlate(line, b, "valid") for line in xy] for b in basis.T])      # 3 x 2 x points
    squares = np.correlate((xy * xy).sum(axis=0), np.ones(length), "valid")
    rest = squares - np.cumsum((factors * factors).sum(axis=1), axis=0)
    freedom = length - np.arange(1, 4)
    misfit = np.maximum(rest / freedom[:, None], 0)                 # mean square of the three fits, 3 x points
    return basis, factors, misfit


def _smooth_curve(curve, jitter):
    """Smooth a closed curve along its course: every point becomes a blend of many lines and parabolas around it."""
    # The fits are short and long, with the point in their middle or at their end. A fit counts by how well it agrees
    # with the curve (within its jitter) and by how much it averages. So straight and round parts are smoothed over
    # long stretches, corners only from their two sides: nothing shrinks and corners stay sharp.
    if len(curve) < 12:
        return curve
    allowed = 1.6 * jitter ** 2                                     # mean square misfit that still is only jitter
    total = 0
    blend = 0
    for half in (3, 5, 9, 17, 32):                                  # half length in points, two points are one px
        if 3 * half + 1 >= len(curve):
            break
        near = (half + 1) // 2
        far = (3 * half + 1) // 2
        # length of the stretch, places of the point in it, fits: 2 terms = line, 3 terms = parabola
        middle_or_end = (2 * half + 1, (0, half, 2 * half), (2, 3))
        in_between = (near + far + 1, (near, far), (3,))
        for length, places, fits in (middle_or_end, in_between):
            basis, factors, misfit = _fit_stretches(curve, length)
            for terms in fits:
                error = misfit[terms - 1]
                trust = np.exp(-np.minimum(0.5 * (error / allowed) ** 2, 80)) + 1e-20 / (error + 1e-3)
                for place in places:
                    row = basis[place, :terms]
                    weight = trust / (row @ row)                    # row @ row: share of the jitter that is left
                    fitted = np.tensordot(row, factors[:terms], 1)
                    total = total + np.roll(weight, place)
                    blend = blend + np.roll(weight * fitted, place, axis=1)
    return (blend / total).T


def _smooth(curves):
    """A traced outline without the steps of the pixel grid."""
    curves = [_resample(curve) for curve in curves]
    # how much it trembles (px): misfit of parabolas 13 px long, on the calmer third of the outline
    misfits = [_fit_stretches(curve, 27)[2][2] for curve in curves if len(curve) >= 60]
    jitter = 0.12
    if misfits:
        jitter = float(np.clip(1.25 * np.sqrt(np.percentile(np.concatenate(misfits), 33)), 0.05, 0.6))
    return [_smooth_curve(curve, jitter) for curve in curves]


def _split(a, b, axis):
    """Cut straight edges a-b wherever they cross a pixel line (axis 0: between two columns, 1: between two rows)."""
    p = a[:, axis]
    q = b[:, axis]
    first = np.floor(np.minimum(p, q))
    count = np.maximum(np.ceil(np.maximum(p, q)) - first, 1).astype(np.int64)       # pixels that the edge passes
    edge = np.repeat(np.arange(len(a)), count)
    pixel = np.arange(len(edge)) + (first + count - np.cumsum(count))[edge]         # first, first + 1, ... of its edge
    a = a[edge]
    way = b[edge] - a
    along = way[:, axis]
    level = along == 0                                              # such an edge runs along the lines and stays whole
    cuts = (np.stack([pixel, pixel + 1]) - a[:, axis]) / np.where(level, 1, along)  # 0..1 on the edge
    cuts = np.clip(np.where(level, [[0], [1]], cuts), 0, 1)
    return a + cuts.min(axis=0)[:, None] * way, a + cuts.max(axis=0)[:, None] * way


def _paint(curves, shape, scale):
    """Exact coverage (0..1) of every pixel by the area inside closed curves, enlarged by `scale` (x, y)."""
    if not curves:
        return np.zeros(shape, np.float32)
    h, w = shape
    start = np.concatenate(curves) * scale
    end = np.concatenate([np.roll(curve, -1, axis=0) for curve in curves]) * scale
    start, end = _split(np.clip(start, 0, (w, h)), np.clip(end, 0, (w, h)), 0)
    start, end = _split(start, end, 1)                              # now every piece lies in one pixel
    # a piece covers all pixels to its right by its height (one that goes up uncovers them), its own only in part
    height = end[:, 1] - start[:, 1]
    x, y = (start + end).T / 2
    column = np.floor(x).astype(np.int64)
    row = np.minimum(np.floor(y), h - 1).astype(np.int64)
    part = x - column
    place = row * (w + 2) + column                                  # two spare columns for pieces on the right border
    change = np.bincount(np.concatenate([place, place + 1]), np.concatenate([height * (1 - part), height * part]),
                         h * (w + 2)).reshape(h, w + 2)
    cover = np.clip(np.cumsum(change, axis=1)[:, :w], 0, 1).astype(np.float32)
    cover[cover < 1e-4] = 0
    cover[cover > 1 - 1e-4] = 1
    return cover


# ---------------------------------------------------------------- 1. ground tone, from the border of the picture
@dataclass
class _Border:
    """The strip along the picture border in small tiles, once round the picture."""
    boxes: list                 # x0, y0, x1, y1 of every tile
    terms: np.ndarray           # 1, x, y, x², xy, y² of its centre; x and y go from -1 to 1 across the picture
    tones: np.ndarray           # its median colour
    noises: np.ndarray


@dataclass
class _Tone:
    """One guess how the ground looks."""
    on: np.ndarray              # which border tiles show it
    slopes: np.ndarray          # its slow change across the picture: factors of _Border.terms for every channel
    colour: np.ndarray          # median
    share: float                # part of the border that shows it
    noise: float
    certain: bool = False       # a tone that no grey relief has by itself: dead calm black or a strong colour

    @property
    def kind(self):
        """'clear' = nearly black or white, no part of a grey subject has that by chance; else 'colour' or 'grey'."""
        if np.ptp(self.colour) > 20:
            return "colour"
        return "clear" if self.colour.max() < 30 or self.colour.min() > 235 else "grey"


def _read_border(picture):
    """Measure the border strip: 1 % of the picture wide, in tiles twice as long as wide."""
    h, w, channels = picture.shape
    wide = min(max(3, int(round(0.010 * max(h, w)))), h, w)
    long = 2 * wide
    along_x = range(0, w - long + 1, long)
    along_y = range(0, h - long + 1, long)
    boxes = [(x, 0, x + long, wide) for x in along_x]
    boxes += [(w - wide, y, w, y + long) for y in along_y]
    boxes += [(x, h - wide, x + long, h) for x in reversed(along_x)]
    boxes += [(0, y, wide, y + long) for y in reversed(along_y)]
    pixels = np.stack([picture[y0:y1, x0:x1].reshape(-1, channels) for x0, y0, x1, y1 in boxes])
    tones = np.median(pixels, axis=1)
    noises = 1.4826 * np.median(np.abs(pixels - tones[:, None]), axis=1).max(axis=1)
    x0, y0, x1, y1 = np.array(boxes).T
    x = (x0 + x1) / w - 1
    y = (y0 + y1) / h - 1
    return _Border(boxes, np.stack([np.ones_like(x), x, y, x * x, x * y, y * y], axis=1), tones, noises)


def _tone(border, on, slopes, certain=False):
    """Sum up the border tiles that show a tone."""
    noise = float(np.median(border.noises[on]))
    return _Tone(on, slopes, np.median(border.tones[on], axis=0), float(on.mean()), noise, certain)


def _fit_tone(border, start):
    """A slowly changing tone near a first guess, by the tiles that agree with it. None if hardly any tile does."""
    calm = border.noises < 9
    on = calm & (np.abs(border.tones - start).max(axis=1) < 14)
    if on.sum() < 4:
        return None
    # Tiles where the subject touches the border drop out round by round. For every round: number of terms (1 = one
    # tone, 3 = slope, 6 = bow) and by how many levels a tile may differ.
    for count, tolerance in ((1, 14), (3, 14), (3, 9), (6, 8), (6, 6), (6, 6)):
        terms = border.terms[:, :count]
        calming = np.diag([0] + [0.02] * (count - 1)) * on.sum()    # few tiles must not lead to wild slopes
        slopes = np.linalg.solve(terms[on].T @ terms[on] + calming, terms[on].T @ border.tones[on])
        agree = calm & (np.abs(border.tones - terms @ slopes).max(axis=1) < tolerance + border.noises)
        if agree.sum() < 4:
            break
        on = agree
    return _tone(border, on, slopes)


def _hue_share(picture, colour):
    """How much of the hue of `colour` a pixel has, bright or dark: 0 = grey, 1 = the same hue and saturation."""
    colour = np.array(colour, np.float32)
    own_light = float(_light(colour[None, None])[0, 0])
    tint = colour - own_light
    size = float(np.linalg.norm(tint))
    light = _light(picture)
    along = (picture - light[..., None]) @ (tint / size)            # tint of the pixel in the direction of this hue
    return along / (light + 12) * ((own_light + 12) / size)         # 12 levels calm the hue of dark pixels


def _ground_tones(picture, border):
    """Tones that may be the ground, the best guess first."""
    # Dead calm black and strong colours (the hidden colour of transparent pictures) come before the most common tone:
    # a grey relief does not have them by itself, so they are the ground even if it covers nearly the whole border.
    tones = border.tones
    found = []
    black = (tones.max(axis=1) < 12) & (border.noises < 0.7)
    colour_photo = np.percentile(np.ptp(picture[::4, ::4], axis=2), 90) > 19        # may well have black corners
    if black.sum() >= 3 and (black.mean() >= 0.2 or not colour_photo):
        found.append(_tone(border, black, np.median(tones[black], axis=0)[None], certain=True))
    vivid = (np.ptp(tones, axis=1) > 90) & (border.noises < 4)
    if vivid.sum() >= 3:
        colour = np.median(tones[vivid], axis=0)
        vivid &= np.abs(tones - colour).max(axis=1) < 14
    if vivid.sum() >= 3:                                            # it counts only if the rest of the picture is grey
        h, w = picture.shape[:2]
        hue = _hue_share(_resize(picture, (max(1, w // 4), max(1, h // 4))), colour)
        if ((hue > 0.2) & (hue < 0.7)).mean() <= 0.12 and (hue < 0.2).mean() >= 0.02:
            found.append(_tone(border, vivid, colour[None], certain=True))

    # first guesses: the median of the whole border, of its four quarters, and a dozen single tiles
    starts = [np.median(tones, axis=0)] + [np.median(side, axis=0) for side in np.array_split(tones, 4)]
    starts += list(tones[::max(1, len(tones) // 12)])
    fits = [fit for fit in (_fit_tone(border, start) for start in starts) if fit is not None]
    if not fits:
        return found
    common = max(fits, key=lambda fit: fit.share - 0.01 * fit.noise)
    if found and common.on[found[0].on].mean() > 0.8 and found[0].share > 0.8 * common.share:
        return [replace(common, certain=True)]                      # the same ground, but with its slow changes
    return found + [common]


# ---------------------------------------------------------------- 2. ground mask
@dataclass
class _Ground:
    """What is known about the ground of one picture."""
    look: _Tone
    picture: np.ndarray         # levels, height x width x channels
    soft: np.ndarray            # the same with less noise
    steep: np.ndarray           # steepness of `soft`, levels per px
    grain: float                # noise of `steep`
    tolerance: float            # a pixel of the ground differs from its tone by less than this
    reach: float                # glow or shadow changes the tone by less than this
    plain: np.ndarray           # tone everywhere, as the border tells
    first: np.ndarray           # mask: ground by `plain`
    tone: np.ndarray            # tone everywhere, with uneven parts, glow and shadow
    mask: np.ndarray            # mask: ground by `tone`


def _tone_picture(slopes, h, w):
    """The slowly changing tone (see _Tone.slopes) of every pixel."""
    x = np.vander((2 * np.arange(w) + 1) / w - 1, 3, increasing=True)
    y = np.vander((2 * np.arange(h) + 1) / h - 1, 3, increasing=True)
    slopes = np.concatenate([slopes, np.zeros((6 - len(slopes), slopes.shape[1]))])
    channels = [y @ np.array([[one, by_x, by_xx], [by_y, by_xy, 0], [by_yy, 0, 0]]) @ x.T
                for one, by_x, by_y, by_xx, by_xy, by_yy in slopes.T]
    return np.stack(channels, axis=2).astype(np.float32)


def _steepness(picture):
    """Levels per px, the largest of the channels."""
    steep = 0
    for channel in cv2.split(picture):
        across = cv2.Sobel(channel, cv2.CV_32F, 1, 0, ksize=3)
        down = cv2.Sobel(channel, cv2.CV_32F, 0, 1, ksize=3)
        steep = np.maximum(steep, cv2.magnitude(across, down) / 8)
    return steep


def _spread(picture, mask, sigmas, far):
    """Mean of the picture inside a mask, carried on into the rest: a local mean near the mask, `far` elsewhere."""
    h, w = mask.shape
    weight = mask.astype(np.float32)
    out = far
    for sigma in sigmas:                                            # from wide to narrow
        k = max(1, int(sigma / 2.5))                                # a wide blur needs only a small copy
        size = (max(1, w // k), max(1, h // k))
        near = _blur(_resize(weight, size), sigma / k)              # how much of the mask is close by
        total = _blur(_resize(picture * weight[..., None], size), sigma / k)
        mean = _resize(total / np.maximum(near, 1e-6)[..., None], (w, h), cv2.INTER_LINEAR)
        trust = _resize(_rise(near, 0, 0.08), (w, h), cv2.INTER_LINEAR)[..., None]
        out = out + (mean - out) * trust
    return out


def _creep(mask, free, steps):
    """Grow a mask inside `free` by at most `steps` px, measured along the way, so nothing jumps over a thin rim."""
    free = (free | mask).astype(np.uint8)
    grown = mask.astype(np.uint8)
    for i in range(steps):
        grown = cv2.min(cv2.dilate(grown, CROSS if i % 2 else SQUARE), free)
    return grown > 0


def _connected(free, seeds, radius=1.6):
    """The parts of `free` that hang together with the seeds by passages wider than about two radii."""
    # a pin hole in a dark rim must not let the ground flow into the subject
    wide = (_distance(free) > radius) | (seeds & free)
    count, labels = cv2.connectedComponents(wide.astype(np.uint8), connectivity=4)
    reached = np.zeros(count, bool)
    reached[labels[seeds & wide]] = True
    reached[0] = False
    return _creep(reached[labels], free, int(np.ceil(radius)) + 1)


def _small_mask(mask):
    """A mask on the small copy (about 420 px) that is used for slow changes."""
    h, w = mask.shape
    k = max(1, int(round(max(h, w) / 420)))
    return _resize(mask.astype(np.float32), (w // k, h // k)) > 0.99


def _follow(picture, plain, known, tolerance, reach):
    """Follow slow changes of the ground inwards from its known part, on the small copy."""
    # the front moves on where the tone stays near the mean of the ground just behind it
    free = ((_strength(picture - plain) < reach) & ~known).astype(np.uint8)
    mask = known.astype(np.uint8)
    pixels = np.dstack([picture, np.ones(known.shape, np.float32)])                 # tones, and a 1 to count pixels
    ground = pixels * known[..., None]
    for _ in range(160):
        y, x = np.nonzero(cv2.min(cv2.dilate(mask, SQUARE_5), free))
        behind = _blur(ground, 2.5)[y, x]
        weight = behind[:, -1:]
        off = pixels[y, x, :-1] * weight - behind[:, :-1]
        near = (off * off).mean(axis=1) < (tolerance * weight[:, 0]) ** 2
        y = y[near]
        x = x[near]
        if len(y) < 3:
            break
        mask[y, x] = 1
        free[y, x] = 0
        ground[y, x] = pixels[y, x]
    return mask > 0


def _tone_field(picture, plain, known):
    """Tone of the ground at every pixel, by means over its known part (a mask on the small copy)."""
    h, w = picture.shape[:2]
    small = known.shape[::-1]
    long = max(small)
    sigmas = (0.15 * long, 0.04 * long, 0.012 * long + 1)
    field = _spread(_resize(picture, small), _shrink(known), sigmas, _resize(plain, small))
    return _resize(field, (w, h), cv2.INTER_CUBIC)


def _climb(ground):
    """Ground with its glow and contact shadows: walk from the sure ground uphill in steepness to the first edge."""
    # A walk may climb, but where it comes down again it has crossed an edge. So it ends at the first real edge,
    # however strong the shadow in front of it is.
    slack = 1.0 + 2.2 * ground.grain                                # noise must not stop a walk
    free = (_strength(ground.soft - ground.tone) < ground.reach) & (ground.steep < 16)
    free &= _strength(ground.soft - ground.plain) < 1.4 * ground.reach
    # steepness in steps of 1/14 level per px. own = of the pixel, most = steepest place that a walk may have passed
    # to enter it (0 = none may), passed = steepest place on the easiest walk to it (255 = no way there)
    own = np.minimum(1 + 14 * ground.steep, 254).astype(np.uint8)
    most = np.where(free, np.minimum(1 + 14 * (ground.steep + slack) / 0.85, 254), 0).astype(np.uint8)
    passed = np.where(ground.mask, 1, 255).astype(np.uint8)
    before = 0
    for i in range(int(0.07 * max(own.shape))):                     # a shadow is at most 7 % of the picture wide
        near = cv2.erode(passed, CROSS)
        blocked = cv2.compare(near, most, cv2.CMP_GT)
        passed = cv2.min(passed, cv2.max(cv2.max(near, own), blocked))
        if i % 5 == 4:                                              # nearly nothing new? then stop
            reached = np.count_nonzero(passed < 255)
            if reached - before < 20:
                break
            before = reached
    return ground.mask | (passed < 255)


def _with_edge(known, wider, ground, off, need):
    """`known` plus those parts of `wider` that end at a clear edge: uneven ground, glow or shadow."""
    # That edge must be much steeper than the place where the part begins, on `need` (0..1) of its inner side, and the
    # part must hold no flat terrace of another tone. A soft slope of the relief itself (a dome, a cushion) has no
    # such edge and stays subject.
    added = wider & ~known
    count, labels = cv2.connectedComponents(added.astype(np.uint8), connectivity=8)

    def pixels(where):
        """Number of marked pixels in every part."""
        return np.bincount(labels[where], minlength=count)

    def mean(values, where):
        """Mean of the values over the marked pixels of every part."""
        return np.bincount(labels[where], values[where], count) / np.maximum(pixels(where), 1)

    outer = added & _widen(known)
    inner = added & _widen(~wider)
    edge = np.maximum(7, 2.2 * mean(ground.steep, outer))           # levels per px that make a clear edge
    clear = cv2.dilate(ground.steep, _disc(3)) > edge[labels]
    terrace = (ground.steep < 0.4 + 0.8 * ground.grain) & (off > 2.5 * ground.tolerance)
    good = (mean(clear, inner) > need) | (pixels(inner) < 3 + 0.02 * pixels(outer))
    good &= mean(terrace, added) < 0.35
    good[0] = False
    return known | good[labels]


def _find_ground(picture, border, look):
    """Everything about the ground, if it looks like `look`."""
    h, w = picture.shape[:2]
    soft = _blur(picture, 1.0)
    steep = _steepness(soft)
    plain = _tone_picture(look.slopes, h, w)
    noise = max(0.35 * look.noise, 0.4)                             # the blur leaves about a third
    tolerance = 3.0 + 3.5 * noise
    seeds = np.zeros((h, w), bool)
    for tile in np.flatnonzero(look.on):
        x0, y0, x1, y1 = border.boxes[tile]
        seeds[y0:y1, x0:x1] = True
    first = _connected(_strength(soft - plain) < tolerance, seeds)
    grain = float(np.median(steep[first])) / 1.18 if first.any() else 1.0           # 1.18: median -> sigma
    # shadows on light grounds are strong, glows on black are weak
    reach = float(np.interp(border.tones[look.on].mean(), (0, 40, 130, 220), (38, 45, 70, 135)))

    known = _small_mask(first)
    small = known.shape[::-1]
    known = _follow(_resize(picture, small), _resize(plain, small), known, 2.5 + 2 * noise, reach)
    tone = _tone_field(picture, plain, known)
    off = _strength(soft - tone)
    mask = _connected(off < tolerance, seeds)
    ground = _Ground(look, picture, soft, steep, grain, tolerance, reach, plain, first, tone, mask)

    wider = mask
    rim = _widen(mask) & ~mask
    blurred = cv2.dilate(off, _disc(4))[rim] < 4 * tolerance        # a sharp edge is higher than that within 4 px
    if blurred.size and blurred.mean() >= 0.04:                     # then there is glow or shadow round the subject
        radius = 4.0 if look.kind == "grey" else 2.4                # a field of the relief may be nearly as grey
        wider = mask | _connected(_climb(ground), mask, radius)
    ground.mask = _with_edge(_with_edge(first, mask, ground, off, 0.35), wider, ground, off, 0.6)
    if np.count_nonzero(mask & ~ground.mask) > 1e-4 * mask.size:    # a part of it was a soft slope of the relief
        ground.tone = _tone_field(picture, plain, _small_mask(ground.mask))
    return ground


# ---------------------------------------------------------------- 3. coverage from the tone
def _highest(x, radius):
    """Largest value within some px, a little softened."""
    return _blur(cv2.dilate(x, _disc(radius), borderType=cv2.BORDER_REPLICATE), 1.0)


def _at_edge(x, highest):
    """Value of x right at the outline, if that were sharp (`highest` = largest value within 2 px)."""
    # rims get darker towards the outline, so carry on the change from 4 px to 2 px inside
    return np.clip(2 * highest - _highest(x, 4), 0.6 * highest, highest)


def _coverage(ground):
    """Coverage by tone: 0 on the ground, 0.5 on the outline, 1 or more on the subject's rim."""
    # returned with it: contrast = levels between pixel and ground, rim = contrast just inside of the outline,
    # tone = tone of the ground close by
    tone = _spread(ground.picture, _shrink(ground.mask), (3.5,), ground.tone)
    difference = _blur(ground.picture - tone, 0.45)
    least = 2.2 * ground.tolerance                                  # contrast that is certainly no ground
    contrast = _strength(difference)
    rim = _highest(contrast, 2)
    # JPEG leaves a faint glow up to a block (8 px) in front of a strong edge. Measured by itself it would be an outline
    # of its own, a small box on top of the real one, so there a tone must also hold its own against that edge.
    least = np.maximum(least, GLOW * cv2.dilate(contrast, _disc(8), borderType=cv2.BORDER_REPLICATE))
    cover = contrast / np.maximum(_at_edge(contrast, rim), least)
    if ground.look.kind == "clear":
        return cover, contrast, rim, tone

    # Lighter and darker than the ground are judged apart: a dark rim in front of a bright body passes through the
    # tone of the ground, but it is subject all the same.
    light = _light(difference)
    sides = [np.maximum(light, 0), np.maximum(-light, 0)]
    tops = [_highest(side, 2) for side in sides]
    if ground.look.kind == "grey":
        for side, top in zip(sides, tops):
            cover = np.maximum(cover, side / np.maximum(top, np.maximum(0.33 * rim, least)))
        return cover, contrast, rim, tone

    # On a coloured ground the hue tells best, as clay has one hue whatever its shading. But JPEG stores hue at half
    # the resolution, so the brightness places the outline wherever it differs enough right at the rim.
    hue = _strength(difference - light[..., None])
    hue_rim = _highest(hue, 3)
    by_hue = hue / np.maximum(hue_rim, least)
    cover = cover + (by_hue - cover) * _rise(hue_rim / np.maximum(rim, 1), 0.35, 0.6)
    by_light = 0
    step = 0                                                        # change of brightness right at the outline
    for side, top in zip(sides, tops):
        by_light = np.maximum(by_light, side / np.maximum(_at_edge(side, top), np.maximum(0.25 * rim, least)))
        step = np.maximum(step, 2 * top - _highest(side, 4))
    cover = cover + (by_light - cover) * _rise(step / np.maximum(rim, 1), 0.2, 0.45)
    return cover, contrast, rim, tone


# ---------------------------------------------------------------- 4. openings, dust
# A patch of the subject that has the tone of the ground is a hole by one of three rules:
#   colour    The ground has a strong colour that the relief has nowhere, and so has the patch, also in shadow.
#   edge      The patch has the tone and calm of the ground, its edge is as sharp and as high as the outline and it is
#             wide for the material around it. On grey ground a flat field may have that tone by chance, so there the
#             match must be closer and the patch wider.
#   lattice   On black, also with a soft dark foot, if other ground lies close by. Holes that were found count as ground
#             for their neighbours, so a carved lattice opens from the outside inwards, while pupils and nostrils lie
#             deep in a solid body and stay.
@dataclass
class _Patch:
    """An enclosed patch of the subject that has the tone of the ground."""
    box: tuple                  # its place in the picture (slices)
    mask: np.ndarray            # its pixels in the box
    width: float                # from its middle to its edge, px
    coloured: bool              # it has the strong colour of the ground
    lift: float                 # its difference to the ground, levels
    unrest: float               # and how much that varies
    edge: np.ndarray            # difference to the ground 3 to 4.5 px outside of it
    body: np.ndarray            # and 6 to 9 px outside of it


@dataclass
class _Likeness:
    """How much every pixel looks like ground."""
    off: np.ndarray             # difference to the ground, levels
    limit: float                # below this a pixel may be ground
    glow: float                 # levels that a glow round the subject adds in the holes
    coloured: np.ndarray        # mask: has the strong colour of the ground


def _ring(away, off, inside, near, far):
    """Differences to the ground at the pixels of the subject that are between `near` and `far` px away."""
    return off[(away > near) & (away <= far) & inside]


def _compare(ground, tone, inside):
    """Compare the subject with the ground, to find the patches of it that may be openings."""
    look = ground.look
    off = _strength(ground.soft - tone)
    limit = 0.9 * ground.tolerance
    glow = 0.0
    if look.colour.max() < 48:
        # On black: inner shadows of clay stay above about 15 levels, so the limit may be wider. A glow is stronger
        # in a hole than just outside of the outline, where it is measured.
        sharper = _blur(ground.picture, 0.6) if look.certain else ground.soft
        off = _strength(sharper - ground.plain)
        outside = off[_widen(inside, _disc(8)) & ~_widen(inside, _disc(3))]
        if outside.size:
            glow = 1.3 * max(0.0, min(float(np.percentile(outside, 90)), 30) - 3)
        limit = max(limit, 10.0) + glow
    coloured = np.zeros_like(inside)
    if np.ptp(look.colour) > 60:
        hue = _hue_share(ground.soft, look.colour)
        relief = hue[_shrink(inside)]
        if relief.size and ((relief > 0.25) & (relief < 0.7)).mean() < 0.08:
            coloured = inside & (hue > 0.6)
    return _Likeness(off, limit, glow, coloured)


def _patches(like, inside):
    """Measure all patches of the subject that look like ground and are large enough to be an opening."""
    size = max(inside.shape)
    ground_like = (inside & (like.off < like.limit)) | like.coloured
    to_edge = _distance(ground_like)
    _, labels, stats, _ = _parts(ground_like, connectivity=4)
    found = []
    for i in np.flatnonzero(stats[1:, cv2.CC_STAT_AREA] >= 8) + 1:
        x, y, w, h, area = stats[i]
        box = (slice(max(y - 11, 0), y + h + 11), slice(max(x - 11, 0), x + w + 11))
        mask = labels[box] == i
        width = float(to_edge[box][mask].max())
        coloured = bool(like.coloured[box][mask].mean() > 0.5)
        if coloured:
            too_small = width < 1.3
        else:
            too_small = area < max(10, (0.0035 * size) ** 2) or width < max(1.6, 0.0014 * size)
        if too_small:
            continue
        away = _distance(~mask)
        edge = _ring(away, like.off[box], inside[box], 3, 4.5)
        body = _ring(away, like.off[box], inside[box], 6, 9)
        if min(edge.size, body.size) < 4 and not coloured:
            continue
        core = _shrink(mask)
        own = like.off[box][core if core.sum() > 6 else mask]
        middle = np.median(own)
        unrest = float(np.median(np.abs(own - middle)))
        found.append(_Patch(box, mask, width, coloured, float(own.mean()), unrest, edge - middle, body - middle))
    return found


def _openings(ground, tone, inside):
    """Mask of the holes, and the number of patches that may be holes, but may as well be flat fields of the relief."""
    tolerance = ground.tolerance
    colour = ground.look.colour
    size = max(inside.shape)
    dark = colour.max() < 48
    telling = dark or np.ptp(colour) > 24                           # no field of a grey relief has this tone by chance
    paper = colour.min() > 243 and ground.look.noise < 1.5          # clean white
    like = _compare(ground, tone, inside)
    glow = like.glow
    away = _distance(inside | (like.off >= like.limit))           # from the ground that is known so far
    outline_edge = _ring(away, like.off, inside, 3, 4.5)           # the same two rings as in _Patch
    outline_body = _ring(away, like.off, inside, 6, 9)
    edge = 20 * tolerance
    body = 20 * tolerance
    if outline_edge.size and outline_body.size:
        edge = float(np.median(outline_edge))
        body = float(np.median(outline_body))

    def judge(patch):
        """Is the patch a hole ('yes', 'maybe', 'no'), seen from the ground that is known so far?"""
        if patch.coloured:
            return "yes"
        if glow > 3 and patch.width < 0.004 * size:
            return "no"                                             # small dark spots prove nothing in a glow
        unlike = patch.unrest / (6 + 0.4 * glow) if dark else patch.lift / tolerance
        if unlike > 0.5:
            return "no"
        depth = float(away[patch.box][patch.mask].min())            # material between the patch and other ground
        slender = patch.width / max(depth, 1.0)                     # how wide the patch is for that material
        step = float(np.median(patch.edge))
        foot = step > max(3 * tolerance, (0.45 if glow else 0.25) * edge)
        if dark and foot and slender > 0.08 and depth < 0.045 * size:
            return "yes"                                            # lattice
        sharp = np.percentile(patch.edge, 20) >= 0.45 * step
        sharp &= step / max(float(np.median(patch.body)), 1e-3) >= 0.62 * min(edge / max(body, 1e-3), 1)
        # a wide hole between thin parts may have a lower edge
        high = step >= max(np.interp(slender, (0.2, 0.5), (0.5, 0.25)) * edge, 3 * tolerance)
        if not (sharp and high and slender >= 0.09):
            return "no"
        wide = patch.width > max(0.25 * depth, 0.004 * size) or (paper and patch.width > 0.008 * size)
        return "yes" if telling or (wide and unlike < 0.3) else "maybe"

    holes = np.zeros_like(inside)
    patches = _patches(like, inside)
    while True:
        verdicts = [judge(patch) for patch in patches]
        if "yes" not in verdicts:
            return holes, verdicts.count("maybe")
        for patch, verdict in zip(patches, verdicts):
            if verdict == "yes":
                holes[patch.box] |= patch.mask
        patches = [patch for patch, verdict in zip(patches, verdicts) if verdict != "yes"]
        away = np.minimum(away, _distance(~holes))


def _tidy(inside, contrast, tolerance):
    """Drop dust: hairs and small pieces that hardly differ from the ground, tiny pieces, a lone mark in a corner."""
    def peaks(mask, labels, count):
        """Largest contrast in every labelled part."""
        top = np.zeros(count, np.float32)
        np.maximum.at(top, labels[mask], contrast[mask])
        return top

    hair = inside & ~_creep(_distance(inside) > 2, inside, 3)       # real stems and strings differ clearly
    count, labels, _, _ = _parts(hair)
    faint = peaks(hair, labels, count) < 4 * tolerance
    faint[0] = False
    inside = inside & ~faint[labels]

    count, labels, stats, centres = _parts(inside)
    if count < 2:
        return inside
    h, w = inside.shape
    unit = (max(h, w) / 1000) ** 2                                  # areas grow with the picture
    area = stats[:, cv2.CC_STAT_AREA].astype(float)
    area[0] = 0
    main = int(np.argmax(area))
    peak = peaks(inside, labels, count)
    keep = (area >= 9 * unit) | (peak > 0.7 * peak[main])
    keep[0] = False
    small = np.flatnonzero(keep & (area < max(0.004 * area.sum(), 60 * unit)))
    if len(small) >= 400:                                           # a relief of many small pieces, no dust
        return keep[labels]
    for i in small[small != main]:
        x, y, wide, high, _ = stats[i]
        reach = int(0.02 * max(h, w))
        near = labels[max(y - reach, 0):y + high + reach, max(x - reach, 0):x + wide + reach]
        alone = not keep[near[near != i]].any()
        off_x, off_y = abs(centres[i] / (w, h) - 0.5)
        in_corner = max(off_x, off_y) > 0.38 and min(off_x, off_y) > 0.36
        stamp = alone and in_corner and max(wide, high) < 0.09 * max(h, w)          # of a picture generator
        faint = area[i] < 60 * unit and peak[i] < 0.4 * peak[main]
        keep[i] = not (faint or stamp)
    return keep[labels]


def _heal(outside, matte, contrast):
    """Undo bites: ground that has run into the subject, where that is as dark, if a matte knows better."""
    size = max(matte.shape)
    deep = _shrink(matte > 0.9, _disc(max(2, round(0.004 * size))))
    count, labels, stats, _ = _parts(outside & deep)
    away = _distance(~outside)
    outline = contrast[(away > 2) & (away < 4.5)]
    usual = float(np.median(outline)) if outline.size else np.inf
    bites = np.zeros_like(outside)
    for i in range(1, count):
        x, y, w, h, area = stats[i]
        box = (slice(max(y - 7, 0), y + h + 7), slice(max(x - 7, 0), x + w + 7))
        bite = labels[box] == i
        away = _distance(~bite)
        edge = contrast[box][(away > 2) & (away < 4.5) & ~outside[box]]
        if area > 8 and (edge.size == 0 or np.median(edge) < 0.6 * usual):          # else a gap that the matte missed
            bites[box] |= bite
    return outside & ~_widen(bites, _disc(max(3, round(0.005 * size))))


# ---------------------------------------------------------------- is there a plain ground at all?
def _steepest(ground, mask):
    """Steepness that 95 % of a ground mask stay below, away from its edges."""
    values = ground.steep[_shrink(mask, SQUARE_5)]
    return float(np.percentile(values, 95)) if values.size else 99.0


def _calm(ground):
    """How sure is it (0..1) that the tone of the border is a plain ground? A relief that fills the picture is not."""
    # Three things must hold: enough of the border shares the tone, the ground is calm, and the border tone alone
    # finds a good part of it (ground that was mostly reached along soft slopes proves nothing).
    look = ground.look
    if _shrink(ground.mask, SQUARE_5).mean() < (0.003 if look.certain else 0.01):
        return 0.0
    if look.certain:
        shared = _rise(look.share, 0.008, 0.038)
    else:
        paper = look.noise < 0.6 and look.colour.min() > 243        # clean white counts more
        shared = _rise(look.share * (1.6 if paper else 1), 0.2, 0.45)

    def flat(mask):
        """1 = no steeper than its noise explains."""
        usual = max(2.8, 1 + 0.55 * look.noise)
        return 1 - _rise(_steepest(ground, mask) / usual, 0.85, 1.2)

    proof = shared * flat(ground.mask) * _rise(ground.first.sum() / ground.mask.sum(), 0.3, 0.5)
    if look.noise < 2.5 and _shrink(ground.first, SQUARE_5).mean() > 0.02:
        # one calm tone along nearly the whole border is proof enough, however steep the shadow round the subject is
        proof = max(proof, _rise(look.share, 0.78, 0.9) * flat(ground.first))
    return float(proof)


def _stands_out(ground, rim, inside):
    """Does the subject end at a real edge (0..1)? In front of a dead calm ground it may also fade softly."""
    border = _widen(inside) & ~inside
    if not border.any():
        return 0.0
    edge = _rise(float(np.median(rim[border])) / ground.tolerance, 1.8, 4.4)
    silent = 1 - _rise(_steepest(ground, ground.first), 1.4, 2.2)
    return float(max(edge, _rise(ground.look.share, 0.7, 0.9) * silent))


def _maybe_frame(inside, colour):
    """Is the subject a plain rectangle in a border strip that is not dark? That may be a flat raised frame."""
    # a white frame and a plaque on white paper are the same picture: only the user can tell
    rows = np.flatnonzero(inside.any(axis=1))
    columns = np.flatnonzero(inside.any(axis=0))
    h, w = inside.shape
    y0, y1, x0, x1 = rows[0], rows[-1] + 1, columns[0], columns[-1] + 1
    strip_all_round = min(y0, x0, h - y1, w - x1) > 0
    grey_or_light = colour.max() > 30 and np.ptp(colour) < 60
    return bool(grey_or_light and strip_all_round and inside[y0:y1, x0:x1].mean() > 0.985)


# ---------------------------------------------------------------- subject
def _outline(inside, cover):
    """The outline as smooth curves: `inside` says what belongs together, the coverage where exactly it runs."""
    f = np.where(inside, np.maximum(cover, 0.501), np.where(cover < 0.5, cover, 0))
    near = _widen(~inside, _disc(4))                                # farther inside every pixel is full, dark or not
    f = np.where(near, np.clip(f, 0, 1), 1).astype(np.float32)
    return _smooth([curve for curve in _trace(f) if len(curve) > 10])


def _cut_plain(picture, border, look, matte, force):
    """The outline of the subject, if the ground looks like `look`, and what is worth telling about it."""
    # the outline is None if this is no plain ground (unless `force`)
    ground = _find_ground(picture, border, look)
    confidence = _calm(ground)
    if confidence < SURE and not force:
        return None, dict(confidence=confidence)
    cover, contrast, rim, tone = _coverage(ground)
    outside = _creep(ground.mask, cover < 0.5, 4)                   # the ground goes on to the very outline
    if matte is not None:
        outside = _heal(outside, matte, contrast)
    holes, unsure = _openings(ground, tone, ~outside)
    if holes.any():                                                 # they may lie in shadow: measure the ground there
        ground.mask = (ground.mask & outside) | holes
        near = _widen(holes, _disc(8))
        hole_cover, hole_contrast, hole_rim, _ = _coverage(ground)
        cover = np.where(near, hole_cover, cover)
        contrast = np.where(near, hole_contrast, contrast)
        rim = np.where(near, hole_rim, rim)
        outside = outside | _creep(holes, (cover < 0.5) & ~outside, 4)
    inside = _tidy(~outside, contrast, ground.tolerance)
    confidence *= _stands_out(ground, rim, inside)
    if (confidence < SURE and not force) or inside.mean() <= 0.001:
        return None, dict(confidence=confidence)
    maybe_frame = _maybe_frame(inside, look.colour)
    return _outline(inside, cover), dict(source="plain", confidence=confidence, unsure=unsure, maybe_frame=maybe_frame)


def _cut_by_matte(matte):
    """Outline of a matte, without its dust and pin holes."""
    inside = _tidy(matte > 0.5, matte * 255, 0)
    _, labels, stats, _ = _parts(~inside, connectivity=4)
    pin_hole = stats[:, cv2.CC_STAT_AREA] < 3e-5 * inside.size
    pin_hole[0] = False
    return _outline(inside | pin_hole[labels], matte)


def _read_matte(ai_mask, size):
    """A mask of any size, 0..1 or 0..255, as 0..1 at the wanted size."""
    matte = np.nan_to_num(np.asarray(ai_mask, np.float32))
    if matte.max() > 1.5:
        matte = matte / 255
    larger = matte.shape[0] < size[1]
    return np.clip(_resize(matte, size, cv2.INTER_CUBIC if larger else cv2.INTER_AREA), 0, 1)


def by_mask(mask):
    """Coverage with a smooth outline from the mask of a background-removal network (HxW, 0..1); None when the
    mask holds nothing or everything."""
    h, w = mask.shape
    k = WORK_SIZE / max(h, w) if max(h, w) > LARGE else 1
    size = (max(1, round(w * k)), max(1, round(h * k)))
    matte = _read_matte(mask, size)
    if min(size) < 8 or not 0.002 < (matte > 0.5).mean() < 0.998:
        return None
    return _paint(_cut_by_matte(matte), (h, w), (w / size[0], h / size[1]))


def subject(rgb, ai_mask=None, mode="auto"):
    """Find the subject in the picture of a relief (uint8, height x width x 3).

    ai_mask: optional mask of a background-removal network (any size, 0..1 or 0..255). It is used as it is when the
    ground is not plain, and to mend dark places when it is. mode: 'auto', 'plain' = always remove the tone of the
    border, 'full' = keep the whole picture.
    Returns the coverage (float32 0..1, smooth outline) and a dict:
      full_bleed   no ground was found (or wanted): the relief fills the picture, coverage 1 everywhere
      source       'plain' ground, 'ai_mask' or 'full'
      confidence   0..1 that the picture has a plain ground
      unsure       number of flat fields that may be openings, but were kept
      maybe_frame  the border was removed, but it may be a frame that belongs to the relief
      area         share of the picture that is subject"""
    if mode not in ("auto", "plain", "full"):
        raise ValueError(f"mode must be 'auto', 'plain' or 'full', not {mode!r}")
    h, w = rgb.shape[:2]
    full = np.ones((h, w), np.float32)
    info = dict(full_bleed=True, source="full", confidence=0.0, unsure=0, maybe_frame=False, area=1.0)
    k = WORK_SIZE / max(h, w) if max(h, w) > LARGE else 1           # scale of the copy that is searched
    size = (max(1, round(w * k)), max(1, round(h * k)))
    if mode == "full" or min(size) < 8:
        return full, info

    picture = _resize(np.asarray(rgb, np.float32), size)
    red, green, blue = cv2.split(picture)
    if np.abs(red - green).max() < 6 and np.abs(green - blue).max() < 6:
        picture = ((red + green + blue) / 3)[..., None]             # a grey picture needs one channel only
    matte = None if ai_mask is None else _read_matte(ai_mask, size)
    border = _read_border(picture)
    outline = None
    for look in _ground_tones(picture, border):
        if look.share > 0.13 or look.certain or mode == "plain":    # a small share of an ordinary tone is no ground
            outline, found = _cut_plain(picture, border, look, matte, mode == "plain")
            info.update(found)
            if outline is not None:
                break
    if outline is None and matte is not None and 0.002 < (matte > 0.5).mean() < 0.998:
        outline = _cut_by_matte(matte)
        info["source"] = "ai_mask"
    if outline is None:
        return full, info
    sil = _paint(outline, (h, w), (w / size[0], h / size[1]))
    info.update(full_bleed=False, area=float(sil.mean()))
    return sil, info


# ---------------------------------------------------------------- upsample
def _nearest(values, known):
    """Every pixel takes the value of the nearest known pixel."""
    unknown = (~known).astype(np.uint8)
    _, labels = cv2.distanceTransformWithLabels(unknown, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
    table = np.zeros(labels.max() + 1, np.float32)
    table[labels[known]] = values[known]
    return table[labels]


def _planes(values, weights):
    """Fit a plane to the weighted neighbours of every pixel and read it there; returned with the weight found."""
    # unlike a mean, a plane goes on downhill where the relief falls towards its outline
    d = np.arange(-3, 4, dtype=np.float32)
    bell = np.exp(-d * d / 2)                                       # Gaussian window, sigma 1 px
    bell /= bell.sum()
    powers = [bell, bell * d, bell * d * d]

    def moment(picture, x, y):
        """Sum of picture · dx^x · dy^y in the window."""
        return cv2.sepFilter2D(picture, cv2.CV_32F, powers[x], powers[y], borderType=cv2.BORDER_CONSTANT)

    weight = moment(weights, 0, 0)
    some = np.maximum(weight, 1e-6)
    x = moment(weights, 1, 0) / some                                # centre of the neighbours
    y = moment(weights, 0, 1) / some
    mean = moment(weights * values, 0, 0) / some
    stiff = 0.35                                                    # damps slopes that are poorly known
    xx = moment(weights, 2, 0) / some - x * x + stiff
    yy = moment(weights, 0, 2) / some - y * y + stiff
    xy = moment(weights, 1, 1) / some - x * y
    xv = moment(weights * values, 1, 0) / some - x * mean
    yv = moment(weights * values, 0, 1) / some - y * mean
    det = np.maximum(xx * yy - xy * xy, 1e-6)
    slope_x = (yy * xv - xy * yv) / det
    slope_y = (xx * yv - xy * xv) / det
    return mean - slope_x * x - slope_y * y, weight


def _extend(height, sil):
    """The heights as if the relief went on beyond its outline, so no wall is enlarged together with the plate."""
    # Pixels on the outline lose the plate that is mixed into them, the outside carries on the slope of the relief.
    # It is a smooth surface, not the nearest pixel, as that would print the pixel grid into the edge.
    core = sil > 0.995
    part = (sil > 0.2) & ~core                                      # pixels on the outline that tell something
    if not (core | part).any():
        return height
    near = _nearest(height, core) if core.any() else np.zeros_like(height)
    test = part & (sil < 0.8) & (near > 0.02)
    values = height
    if not test.any() or np.median(height[test] / near[test]) < 0.8:
        values = np.where(core, height, height / np.maximum(sil, 0.2))              # the plate is mixed in: undo it
    top = cv2.dilate(np.where(core, height, 0).astype(np.float32), SQUARE_5)
    lone = top <= 0                                                 # thin parts: no full pixel near
    values = np.where(core | lone, values, np.minimum(values, top)).astype(np.float32)
    if test.any() and np.median(np.abs(values - near)[test]) < 5e-4 * top.max():
        part &= lone                                                # they only repeat their neighbour: no news
    weights = np.where(core, 1, np.where(part, sil ** 2, 0)).astype(np.float32)
    known = weights > 0

    planes, weight = _planes(values, weights)
    high = cv2.dilate(np.where(known, values, -1).astype(np.float32), SQUARE_5)
    low = cv2.erode(np.where(known, values, 9).astype(np.float32), SQUARE_5)
    lowest = np.maximum(low - 0.5 * (high - low), 0)                # a slope may go on by half of what it fell
    planes = np.minimum(np.maximum(planes, lowest), high)
    far = weight < 0.02
    planes[far] = 0
    own = np.where(core, 1, np.where(part, _rise(sil, 0.25, 0.6), 0))               # how far a pixel keeps its value
    surface = (planes + own * (values - planes)).astype(np.float32)
    if far.any():
        surface = np.where(far, _blur(_nearest(surface, ~far), 1.5), surface)
    return surface


def _spline(old, new, margin):
    """Cubic B-spline along one axis: the sparse matrix from `old` factors (with a margin) to `new` samples."""
    # returned with it: the number of the old pixel before every sample. Pixel areas stay aligned.
    at = (np.arange(new) + 0.5) * old / new - 0.5
    before = np.floor(at).astype(np.int64)
    t = at - before
    u = 1 - t
    weights = np.stack([u ** 3, 3 * t ** 3 - 6 * t ** 2 + 4, 3 * u ** 3 - 6 * u ** 2 + 4, t ** 3], axis=1) / 6
    columns = before[:, None] + margin + np.arange(-1, 3)
    entries = (weights.astype(np.float32).ravel(), columns.ravel(), 4 * np.arange(new + 1))
    return sparse.csr_matrix(entries, shape=(new, old + 2 * margin)), before


def _of_four(x, pick):
    """Smallest or largest of every four neighbouring pixels (pick = np.minimum or np.maximum)."""
    return pick(pick(x[:-1, :-1], x[:-1, 1:]), pick(x[1:, :-1], x[1:, 1:]))


def _enlarge(height, size):
    """Cubic spline without ringing: smooth slopes get no facets, flat fields stay exactly flat."""
    margin = 8                                                      # the spline looks a few pixels beyond the picture
    across, left = _spline(height.shape[1], size[0], margin)
    down, above = _spline(height.shape[0], size[1], margin)
    factors = np.pad(height.astype(np.float64), margin, mode="edge")
    factors = ndimage.spline_filter(factors, 3, output=np.float32, mode="mirror")
    out = down @ np.ascontiguousarray((across @ factors.T).T)

    # the limit: between four pixels the result may leave their range only as far as a smooth bump explains
    around = np.pad(height, 1, mode="edge")
    low = _of_four(around, np.minimum)
    high = _of_four(around, np.maximum)
    bend_x = np.diff(np.pad(height, ((1, 1), (2, 2)), mode="edge"), n=2, axis=1)
    bend_y = np.diff(np.pad(height, ((2, 2), (1, 1)), mode="edge"), n=2, axis=0)
    for bend in (bend_x, bend_y):
        low -= 0.2 * np.maximum(_of_four(bend, np.minimum), 0)      # all four bend upwards: a hollow
        high += 0.2 * np.maximum(_of_four(-bend, np.minimum), 0)    # all four bend downwards: a bump
    for row, at in zip(out, above + 1):
        np.clip(row, low[at, left + 1], high[at, left + 1], out=row)
    return out


def upsample(H, sil, size):
    """Bring a relief to another size (width, height). Returns (H, sil), float32, the plate exactly 0.

    H: heights 0..1, the plate 0; sil: coverage 0..1. Pixels on the outline may be multiplied by the coverage or not.
    Larger: the outline is drawn anew as a smooth curve, the heights follow a spline without ringing, and the two are
    joined only at the end. Smaller: means over the new pixels. The same size: returned unchanged."""
    # a single NaN would spread over the whole relief in the spline
    height = np.nan_to_num(np.asarray(H, np.float32), nan=0, posinf=1, neginf=0)
    sil = np.nan_to_num(np.asarray(sil, np.float32), nan=0, posinf=1, neginf=0)
    old = height.shape[::-1]
    size = (int(size[0]), int(size[1]))
    if size == old:
        return height, sil
    if size[0] <= old[0] and size[1] <= old[1]:
        smaller = np.clip(_resize(sil, size), 0, 1)
        return np.where(smaller > 0, _resize(_extend(height, sil) * sil, size), 0).astype(np.float32), smaller
    if sil.min() > 0.995:                                           # the relief fills the picture
        larger = np.ones(size[::-1], np.float32)
        out = _enlarge(height, size)
    else:
        larger = _paint(_smooth(_trace(sil)), size[::-1], (size[0] / old[0], size[1] / old[1]))
        out = _enlarge(_extend(height, sil), size)
    return np.clip(out, 0, height.max(), out=out) * larger, larger
