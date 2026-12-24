"""test_outline.py: relief_outline on self-made pictures whose true outline is known. CPU only, no files.
Run: python test_outline.py"""
import cv2
import numpy as np

import relief_outline
from relief_outline import subject, upsample

cv2.setNumThreads(2)                                                # more only cost time on pictures of this size
W, H = 720, 560
yy, xx = np.mgrid[0:H, 0:W].astype(np.float32) + 0.5                # pixel centres
r = np.hypot(xx - 360, yy - 280)                                    # distance from the middle
disc = np.clip(180.5 - r, 0, 1)                                     # coverage of a round plaque
rng = np.random.default_rng(1)
grain = rng.normal(0, 0.8, (H, W))                                  # noise of a picture
texture = 118 + 45 * np.sin(xx / 17 + 2 * np.sin(yy / 31)) * np.sin(yy / 13) + 30 * np.sin((xx + yy) / 41) + 4 * grain


# ---------------------------------------------------------------- pictures and shapes with a known outline
def blur(x, sigma):
    """Gaussian blur."""
    return cv2.GaussianBlur(x, (0, 0), sigma, borderType=cv2.BORDER_REPLICATE)


def rgb(grey):
    """Grey levels as the RGB picture that subject() takes."""
    return np.repeat(np.clip(np.round(grey), 0, 255).astype(np.uint8)[..., None], 3, axis=2)


def circle(x, y, radius):
    """Polygon with 120 corners."""
    a = np.linspace(0, 2 * np.pi, 120, endpoint=False)
    return np.stack([x + radius * np.cos(a), y + radius * np.sin(a)], axis=1)


def star(x, y, radius):
    """Seven tips; every second corner is a tip."""
    a = 0.2 + np.arange(14) * np.pi / 7
    reach = np.where(np.arange(14) % 2, 0.55, 1) * radius
    return np.stack([x + reach * np.cos(a), y + reach * np.sin(a)], axis=1)


def bar(x0, y0, x1, y1, wide):
    """Straight stem from one point to another."""
    side = np.array([y0 - y1, x1 - x0]) * wide / 2 / np.hypot(x1 - x0, y1 - y0)
    return np.array([[x0, y0] + side, [x1, y1] + side, [x1, y1] - side, [x0, y0] - side])


def true_cover(parts, holes=(), w=W, h=H):
    """How much of every pixel the polygons fill, counted on 8 x 8 points."""
    fine = np.zeros((h * 8, w * 8), np.uint8)
    for polygons, value in ((parts, 255), (holes, 0)):
        for polygon in polygons:
            cv2.fillPoly(fine, [np.round((polygon * 8 - 0.5) * 16).astype(np.int32)], value, shift=4)
    return cv2.resize(fine, (w, h), interpolation=cv2.INTER_AREA).astype(np.float32) / 255


def outline_shift(sil, truth):
    """How far the outline is off on average (px), and the same with a sign (+ = the subject is too large)."""
    length = np.hypot(*np.gradient(truth)).sum()
    return np.abs(sil - truth).sum() / length, (sil - truth).sum() / length


# 1. The painter is exact, also for sides on a pixel line or one rounding error beside it (that once left streaks).
#    The curve through the pixel stairs of a hard mask comes close to the true outline.
worst = 0
for _ in range(400):
    x0, x1 = np.sort(rng.integers(0, 41, 2))
    y0, y1 = np.sort(rng.integers(0, 31, 2))
    corners = np.array([[x0, y0], [x0, y1], [x1, y1], [x1, y0]], float)
    corners += np.spacing(np.maximum(corners, 1)) * rng.integers(-2, 3, (4, 2))
    want = np.zeros((30, 40))
    want[y0:y1, x0:x1] = 1
    worst = max(worst, np.abs(relief_outline._paint([corners], (30, 40), (1, 1)) - want).max())
assert worst < 1e-6, worst
shape = star(300, 270, 200)[::-1]
x, y = shape.T
area = 0.5 * np.sum(np.roll(x, -1) * y - x * np.roll(y, -1))
assert abs(relief_outline._paint([shape], (H, W), (1, 1)).sum() - area) < 0.1
assert abs(relief_outline._paint([shape], (2 * H, 3 * W), (3, 2)).sum() - 6 * area) < 0.6
truth = true_cover([shape])
stairs = (truth > 0.5).astype(np.float32)
curve = relief_outline._paint(relief_outline._smooth(relief_outline._trace(stairs)), (H, W), (1, 1))
before, _ = outline_shift(stairs, truth)
after, _ = outline_shift(curve, truth)
assert after < 0.5 * before and after < 0.12, (before, after)
print(f"1 curves ok (pixel stairs {before:.2f} px off, curve {after:.2f} px)")


# 2. One relief on seven grounds: star tips, a thin stem, beads on a string, an opening, a dark pupil, a part that is
#    cut by the picture border, and dust that does not belong to it.
STAR = (240, 216, 150)
PUPIL = (240, 216, 6)
HOLE = (552, 144, 24)
STEM = (376, 240, 552, 144)
BEADS = [(448 + 32 * k, 376 + 0.9 * (k - 3) ** 2) for k in range(7)]
STRINGS = list(zip(BEADS, BEADS[1:]))
DUST = [(56, 48), (656, 496), (512, 488), (72, 416)]

solid = [star(*STAR), circle(552, 144, 66), bar(*STEM, 4.5), bar(240, 300, 266, H + 40, 60)]
solid += [bar(330, 290, *BEADS[0], 5)]
solid += [circle(x, y, 11) for x, y in BEADS]
solid += [bar(*a, *b, 3.4) for a, b in STRINGS]
truth = true_cover(solid, [circle(*HOLE)])
rim = np.sqrt(np.clip(cv2.distanceTransform((truth > 0.5).astype(np.uint8), cv2.DIST_L2, 5) / 26, 0, 1))
tone = (78 + 130 * rim) * (1 + 0.1 * np.sin(xx / 23) * np.sin(yy / 19))             # dark rims, bright bodies
tone[np.hypot(xx - PUPIL[0], yy - PUPIL[1]) < PUPIL[2]] = 0
near = blur(truth, 9)                                               # where a glow or shadow of the relief falls


def ground(kind):
    """Levels of the ground (in its strongest channel)."""
    noise = rng.standard_normal((H, W))
    if kind == "black":
        return 0 * noise
    if kind == "noisy":
        return rng.uniform(3, 18, (H, W))
    if kind == "glow":
        return 3 + 26 * np.exp(-((xx / W - 0.5) ** 2 + (yy / H - 0.5) ** 2) / 0.09) + 22 * near + noise
    if kind == "shadow":
        return (246 - 14 * yy / H) * (1 - 0.35 * near) + 0.8 * noise
    if kind == "grey":
        return 56 + 18 * xx / W + 1.5 * noise
    if kind == "blue":
        return 253 + 0 * noise
    return 150 + 1.2 * noise                                        # navy


def picture(kind, quality):
    """The relief on a ground, with dust, lens blur and JPEG."""
    hue = {"blue": [0, 0.01, 1], "navy": [0.23, 0.48, 1]}.get(kind, [1, 1, 1])      # blue: as in cut-out pictures
    clay = [1, 0.97, 0.9] if kind == "navy" else [1, 1, 1]
    p = (tone * truth)[..., None] * np.array(clay) + (ground(kind) * (1 - truth))[..., None] * np.array(hue)
    for x, y in DUST:
        p[y - 1:y + 1, x - 1:x + 1] = 0.5 * p[y - 1:y + 1, x - 1:x + 1] + 70
    p = np.clip(np.round(blur(p, 0.7)), 0, 255).astype(np.uint8)
    _, jpeg = cv2.imencode(".jpg", p[..., ::-1], [cv2.IMWRITE_JPEG_QUALITY, quality])
    return cv2.imdecode(jpeg, cv2.IMREAD_COLOR)[..., ::-1]


def between(a, b, share):
    """Point on the way from a (share 0) to b (share 1)."""
    return a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share


def highest(sil, point):
    """Largest coverage within 2 px of a point."""
    x, y = int(point[0]), int(point[1])
    return sil[y - 2:y + 3, x - 2:x + 3].max()


tips = [between(tip, STAR, 4 / STAR[2]) for tip in star(*STAR)[::2]]                # 4 px inside of the star tips
stem = [between(STEM[:2], STEM[2:], share) for share in np.arange(0.12, 0.62, 0.02)]
# kind of ground, JPEG quality, how far the outline may be off (px)
for kind, quality, most in (("black", 70, 0.25), ("noisy", 82, 0.25), ("glow", 82, 0.4), ("shadow", 82, 0.7),
                            ("grey", 90, 0.25), ("blue", 90, 0.25), ("navy", 80, 0.25)):
    sil, info = subject(picture(kind, quality))
    assert sil.shape == (H, W) and sil.dtype == np.float32 and sil.min() == 0 and sil.max() == 1
    assert not info["full_bleed"] and info["source"] == "plain" and info["confidence"] > 0.8, (kind, info)
    assert abs(info["area"] - sil.mean()) < 1e-6
    if kind in ("glow", "shadow"):                                  # known limit: the opening has another tone there
        pocket = np.hypot(xx - HOLE[0], yy - HOLE[1]) < HOLE[2] + 3
        off, bias = outline_shift(np.where(pocket, truth, sil), truth)
    else:
        off, bias = outline_shift(sil, truth)
        assert highest(sil, HOLE[:2]) == 0, (kind, "opening filled")
    assert off < most, (kind, off, bias)
    assert sil[PUPIL[1], PUPIL[0]] == 1, (kind, "dark pupil cut out")
    assert min(highest(sil, point) for point in tips) > 0.6, (kind, "star tips lost")
    assert min(highest(sil, point) for point in stem) > 0.6, (kind, "stem broken")
    assert min(highest(sil, bead) for bead in BEADS) > 0.9, (kind, "beads lost")
    assert min(highest(sil, between(a, b, 0.5)) for a, b in STRINGS) > 0.6, (kind, "string broken")
    assert max(highest(sil, speck) for speck in DUST) == 0, (kind, "dust kept")
    assert sil[-1, 250:270].min() > 0.95, (kind, "the part at the border is damaged")
    print(f"2 {kind} ground, JPEG {quality} ok (outline {off:.2f} px off, {bias:+.2f} with sign)")

# 3. A faint hair and a lone stamp in the corner are dust, a small bead is not. Every hole of a lattice is open, even if
#    it has a soft dark foot. A rim that is darker than a grey ground belongs to the bright body behind it. The faint
#    glow that JPEG leaves in front of a bright edge does not.
p = 150 * (r < 180)
p[279:281, 535:680] = 16
p[505:525, 675:695] = 160
p[np.hypot(xx - 360, yy - 50) < 6] = 150
sil, info = subject(rgb(p))
assert sil[270:290, 550:].max() == 0, "hair kept"
assert sil[480:, 640:].max() == 0, "stamp kept"
assert sil[50, 360] == 1, "bead lost"
holes = [(260 + 40 * i, 180 + 40 * k) for i in range(6) for k in range(6)]
from_hole = np.min([np.hypot(xx - x, yy - y) for x, y in holes], axis=0)
board = (np.abs(xx - 360) < 130) & (np.abs(yy - 280) < 130)
sil, info = subject(rgb(150 * board * np.clip((from_hole - 8) / 7, 0, 1)))
assert max(sil[y, x] for x, y in holes) == 0, "hole of the lattice filled"
assert sil[board & (from_hole > 16)].min() > 0.95, "lattice damaged"
sil, info = subject(rgb(blur(np.where(r > 178, 80, 200) * disc + 110 * (1 - disc), 0.7) + grain))
off, _ = outline_shift(sil, disc)
assert off < 0.8, (off, "dark rim lost")
# JPEG leaves a faint glow in front of a strong edge, with a dark gap between. It must not become a box on the outline.
glow = (r > 183.5) & (r < 188) & (np.sin(8 * np.arctan2(yy - 280, xx - 360)) > 0.8)
sil, info = subject(rgb(250 * disc + 13 * glow))
assert np.abs(sil - disc).max() < 0.5 and outline_shift(sil, disc)[0] < 0.2, "JPEG glow became a part of the subject"
print("3 dust, lattice, dark rim, JPEG glow ok")

# 4. Soft slopes belong to the relief, glow does not. A relief that fills its picture is not cut, not even where a flat
#    field of it reaches the border. A light border may be a frame of the relief, a black one is none.
dome = 150 * np.sqrt(np.clip(1 - (r / 210) ** 2, 0, 1))
bump = 200 * np.exp(-r * r / 2 / 64 ** 2)
plate = 90 * np.clip((225 - r) / 60, 0, 1) + 90 * (np.hypot(np.abs(xx - 360) - 80, yy - 280) < 30)
for name, soft in (("dome", dome), ("bump", bump), ("plate", plate)):
    sil, info = subject(rgb(soft + grain))
    edge = soft[(sil > 0.2) & (sil < 0.8)]
    assert not info["full_bleed"] and np.median(edge) < 9 and sil[280, 360] == 1, (name, "soft slope cut off")
sil, info = subject(rgb(np.where(r < 160, 130, 34 * np.exp(-np.maximum(r - 160, 0) / 22)) + grain))
assert abs(sil.sum() / (np.pi * 160 ** 2) - 1) < 0.01, "glow was kept as subject"
for full in (texture, np.where(xx < 90, 60 + grain, texture + 60)):
    sil, info = subject(rgb(full))
    assert info["full_bleed"] and info["source"] == "full" and info["area"] == 1 and sil.min() == 1, info
border = (np.abs(xx - 360) > 310) | (np.abs(yy - 280) > 230)
for level, frame in ((200, True), (0, False)):
    sil, info = subject(rgb(np.where(border, level, 90 + 80 * (r < 120)) + grain))
    assert not info["full_bleed"] and info["maybe_frame"] == frame, (level, info)
print("4 soft slopes, glow, full pictures, frame ok")

# 5. Mask of a background-removal network: used as it is on a busy ground, on a plain ground only to mend dark places.
busy = rgb(np.where(r < 180, 150 + 0.3 * (180 - r) + grain, 0.8 * texture))
mask = cv2.resize(blur(disc, 2), (W // 2, H // 2), interpolation=cv2.INTER_AREA)
sil, info = subject(busy, ai_mask=mask)
assert info["source"] == "ai_mask" and not info["full_bleed"] and outline_shift(sil, disc)[0] < 0.4, info
sil8, _ = subject(busy, ai_mask=np.round(255 * mask).astype(np.uint8))
assert np.abs(sil8 - sil).mean() < 0.002, "a mask of 0..255 must do the same"
shade = np.clip((np.hypot(xx - 200, yy - 280) - 30) / 60, 0, 1)     # black at the rim: the ground runs into the disc
bitten, _ = subject(rgb(150 * disc * shade))
mended, info = subject(rgb(150 * disc * shade), ai_mask=disc)
assert info["source"] == "plain" and outline_shift(bitten, disc)[0] > 1.5
assert outline_shift(mended, disc)[0] < 0.3, "dark place not mended"
print("5 mask ok")

# 6. Modes, odd and large sizes.
sil, info = subject(rgb(150 * disc), mode="full")
assert info["full_bleed"] and info["source"] == "full" and sil.min() == 1
sil, info = subject(rgb(np.where(r < 180, 150, 60 + 0.4 * texture)), mode="plain")
assert not info["full_bleed"] and sil[r < 160].min() == 1
try:
    subject(rgb(texture), mode="other")
except ValueError:
    pass
else:
    raise AssertionError("an unknown mode must be refused")
for grey in (np.zeros((60, 80)), np.full((60, 80), 255), rng.integers(0, 256, (90, 70)), np.full((12, 12), 90),
             np.zeros((3, 200))):
    sil, info = subject(rgb(grey))
    assert sil.shape == grey.shape and sil.min() == 1 and info["full_bleed"], grey.shape
narrow = np.zeros((8, 1000))
narrow[:, 300:700] = 150
sil, info = subject(rgb(narrow))
assert not info["full_bleed"] and abs(sil.sum() / (8 * 400) - 1) < 0.01
large = true_cover([star(400, 950, 360)], w=800, h=1900)            # searched on a smaller copy, drawn at full size
grey = 180 * large
grey[200:205, 640:645] = 100
sil, info = subject(rgb(grey))
off, _ = outline_shift(sil, large)
assert sil.shape == (1900, 800) and off < 0.15, off
assert sil[190:215, 630:655].max() == 0, "speck kept"
print("6 modes and sizes ok")


# 7. Enlarging a dome and a flat plate with a step and a wave from 480 x 360 to three times that size.
def model(k):
    """Heights without the outline, and the coverage, at k times the size."""
    y, x = (np.mgrid[0:360 * k, 0:480 * k] + 0.5) / k
    corners = np.array([[290.0, 60], [440, 90], [440, 300], [290, 300]])
    cover = true_cover([k * circle(140, 180, 110), k * corners], (), 480 * k, 360 * k)
    dome = 0.25 + 0.6 * np.sqrt(np.clip(1 - (np.hypot(x - 140, y - 180) / 150) ** 2, 0, 1))
    plate = 0.4 + 0.3 * (np.abs(x - 365) < 30) * (np.abs(y - 190) < 60) + 0.06 * np.sin(y / 9) * (y < 120)
    return np.where(x < 265, dome, plate).astype(np.float32), cover


def slope_error(height, true, where):
    """Mean error of the slope: facets and ringing show up here first."""
    return np.hypot(*(np.array(np.gradient(height)) - np.array(np.gradient(true))))[where].mean()


whole, cover = model(1)
low = whole * cover
true, true_sil = model(3)
high, sil = upsample(low, cover, (1440, 1080))
assert high.shape == sil.shape == (1080, 1440) and high.dtype == sil.dtype == np.float32
assert high.min() == 0 and high[sil == 0].max() == 0 and high.max() <= low.max(), "plate or top is not exact"
assert np.ptp(high[600:700, 1188:1290]) < 1e-6, "the flat field beside the step is not flat"
off, bias = outline_shift(sil, true_sil)
assert off < 0.2 and abs(bias) < 0.15, (off, bias)                  # px of the large picture
cubic = cv2.resize(low, (1440, 1080), interpolation=cv2.INTER_CUBIC)
inside = cv2.erode((true_sil > 0.99).astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
assert np.abs(high - true)[inside].mean() <= 1.02 * np.abs(cubic - true)[inside].mean(), "heights are shifted"
assert slope_error(high, true, inside) <= 1.02 * slope_error(cubic, true, inside)
edge = (true_sil > 0.95) & ~inside                                  # full height is wanted right up to the outline
drop = np.abs(high - true * true_sil)[edge].mean()
drop_cubic = np.abs(cubic - true * true_sil)[edge].mean()
assert drop < 0.1 * drop_cubic, (drop, drop_cubic)
print(f"7 enlarge ok (outline {off:.2f} px off, heights beside it {drop:.4f} off, with plain cubic {drop_cubic:.4f})")

# 8. Heights may be multiplied by the coverage or not. Every size, broken values, a full picture, an empty one.
again, _ = upsample(np.where(cover > 0, whole, 0), cover, (1440, 1080))
assert np.abs(again - high).mean() < 5e-4
for size in ((1000, 400), (481, 361), (240, 180), (333, 360), tuple(np.array([960, 720]))):
    a, s = upsample(low, cover, size)
    assert a.shape == s.shape == size[::-1] and a[s == 0].max() == 0 and 0 < a.max() <= low.max(), size
    assert abs(s.mean() - cover.mean()) < 0.002, size
a, s = upsample(low, cover, (480, 360))
assert np.array_equal(a, low) and np.array_equal(s, cover)
broken = low.copy()
broken[180, 140] = np.nan
broken[100, 350] = np.inf
a, s = upsample(broken, cover, (960, 720))
assert np.isfinite(a).all() and a.max() <= 1 and a[480, 280] > 0.75, "a broken value has spread"
a, s = upsample(np.full((90, 120), 0.3), np.ones((90, 120)), (300, 225))
assert s.min() == 1 and np.ptp(a) < 1e-6 and abs(a.mean() - 0.3) < 1e-6
a, s = upsample(np.zeros((90, 120)), np.zeros((90, 120)), (300, 225))
assert a.max() == 0 and s.max() == 0
box = np.zeros((90, 120))
box[20:70, 30:100] = 1                                              # straight walls on pixel lines: no streaks beside
box[10, 10] = 1                                                     # a single pixel must not break the curves
for k in (2, 3):
    a, s = upsample(0.5 * box, box, (120 * k, 90 * k))
    want = np.kron(box, np.ones((k, k)))
    assert outline_shift(s, want)[0] < 0.1 and s[blur(want, 1.5) == 0].max() == 0, k
print("8 every size ok")
print("ALL OUTLINE TESTS PASSED")
