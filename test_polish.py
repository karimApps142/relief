"""test_polish.py: the last touch on a height map (relief_polish), on a made-up relief whose true heights are
known. CPU only. Run: python test_polish.py"""
import cv2
import numpy as np

import relief_polish as rp


def relief(n=1000):
    """True heights, coverage and named places of a relief n px wide: a plate with two raised fields, a frame,
    a dome, a carved line and a fluted field."""
    h, k = round(0.8 * n), n / 1000
    y, x = np.mgrid[0:h, 0:n].astype(np.float32) / k
    H = np.full((h, n), 0.30, np.float32)                                       # the plate
    box = lambda x0, x1, y0, y1: (x >= x0) & (x < x1) & (y >= y0) & (y < y1)
    H[box(40, 960, 40, 760) & ~box(80, 920, 80, 720)] = 0.60                    # frame
    H[box(130, 380, 130, 380)] = 0.50                                           # two fields of one height
    H[box(620, 870, 130, 380)] = 0.50
    H[box(150, 360, 250, 254)] -= 0.03                                          # a carved line, 4 px wide
    r = np.hypot(x - 500, y - 255) / 90
    H = np.maximum(H, np.where(r < 1, 0.30 + 0.60 * np.sqrt(np.clip(1 - r * r, 0, 1)), 0))      # dome
    r = np.hypot(x - 270, y - 570) / 140
    H = np.maximum(H, np.where(r < 1, 0.30 + 0.25 * np.clip(1 - r ** 6, 0, 1), 0))             # a loaf: calm on top, no walls
    flutes = box(600, 880, 450, 680)
    H[flutes] = (0.42 + 0.012 * np.sin(2 * np.pi * x / 14))[flutes]
    sil = cv2.GaussianBlur(box(40, 960, 40, 760).astype(np.float32), (0, 0), 0.7)
    inner = lambda b: cv2.erode(b.astype(np.uint8), np.ones((round(24 * k),) * 2, np.uint8)) > 0
    at = dict(plate=inner(box(420, 590, 390, 710)), left=inner(box(130, 380, 262, 380)), right=inner(box(620, 870, 130, 380)),
              frame=inner(box(80, 920, 40, 80)), dome=np.hypot(x - 500, y - 255) < 70, hill=np.hypot(x - 270, y - 570) < 130,
              flutes=inner(flutes), line=box(200, 320, 251, 253), beside=box(200, 320, 236, 242),
              step=box(612, 628, 200, 300))
    return cv2.GaussianBlur(H, (0, 0), 0.7 * k), sil, at


def levels(H, x, sil):
    """x put back on the scale of H: polish() stretches every relief to base..1."""
    on = sil > 0.99
    a, b = np.polyfit(x[on][::7], H[on][::7], 1)
    return a * x + b


H, sil, at = relief()
rng = np.random.default_rng(1)
yy, xx = np.mgrid[0:H.shape[0], 0:H.shape[1]].astype(np.float32)
top = float(H.max())
true = H * sil

# 1. a clean relief is only stretched: lowest field = base, highest point = 1, plate around it = 0
out = rp.polish(true, sil)
assert out.dtype == np.float32 and out.shape == H.shape and out[sil == 0].max() == 0
assert abs(out.max() - 1) < 1e-6 and abs(np.median(out[at["plate"]]) - 0.2) < 0.002, np.median(out[at["plate"]])
want = 0.2 + 0.8 * (H - 0.30) / (top - 0.30)
error = np.abs(out - want)[sil > 0.99]
assert np.percentile(error, 98) < 0.006, np.percentile(error, 98)
print("1 clean relief ok (98 %% of it within %.4f)" % np.percentile(error, 98))

# 2. what a network does wrong: ripples, sagging fields, two equal fields that differ, soft shadows at the walls
grain = cv2.GaussianBlur(rng.standard_normal(H.shape).astype(np.float32), (0, 0), 1.2)
near_wall = cv2.GaussianBlur((H > 0.45).astype(np.float32), (0, 0), 9) * (H < 0.31)
fault = 0.002 * np.sin(xx / 3.1) * np.sin(yy / 2.7) + 0.005 * grain                 # ripples
fault += 0.008 * np.sin(xx / 170 + 1) * np.cos(yy / 140)                            # sag
fault += 0.010 * ((xx > 610) & (xx < 880) & (yy > 120) & (yy < 390) & (H > 0.4))    # the right field too high
fault -= 0.05 * near_wall                                                           # shadows taken for depth
bad = (H + fault) * sil
good = levels(H, rp.polish(bad, sil), sil)
for name in ("plate", "left", "right", "frame"):
    f = at[name]
    before, after = float(np.std(bad[f])), float(np.std(good[f]))
    assert after < 0.0006 and after < before / 6, (name, before, after)
assert abs(np.median(good[at["left"]]) - np.median(good[at["right"]])) < 1e-4 < abs(np.median(bad[at["left"]]) - np.median(bad[at["right"]]))
foot = (cv2.dilate((H > 0.45).astype(np.uint8), np.ones((15, 15))) > 0) & (cv2.dilate((H > 0.31).astype(np.uint8), np.ones((7, 7))) == 0) & (sil > 0.99)
hollow = lambda a: 0.30 - float(np.percentile(a[foot], 3))
assert hollow(good) < 0.5 * hollow(bad), (hollow(good), hollow(bad))
print("2 ripples, sag, unequal levels and shadow hollows ok")

# 3. and what must stay: steps as steep, the dome and the hill round, the carved line, the flutes
climb = lambda a: float(np.abs(np.diff(a, axis=1))[at["step"][:, 1:]].max())
assert climb(good) > 0.85 * climb(H), (climb(good), climb(H))
for name in ("dome", "hill"):
    e = good[at[name]] - H[at[name]]
    assert np.std(e) < 0.007, (name, np.std(e))
depth = lambda a: float(a[at["beside"]].mean() - a[at["line"]].mean())
assert depth(good) > 0.8 * depth(H), (depth(good), depth(H))
wave = lambda a: float((a - cv2.GaussianBlur(a, (0, 0), 9))[at["flutes"]].std())
assert wave(good) > 0.8 * wave(H), (wave(good), wave(H))
faint = H.copy()
faint[450:680, 600:880] = 0.42 + 0.0015 * np.sin(xx / 2)[450:680, 600:880]          # a pattern as faint as a sag
texture = lambda a: float((a - cv2.GaussianBlur(a, (0, 0), 9))[490:640, 640:840].std())
assert texture(levels(faint, rp.polish(faint * sil, sil), sil)) > 0.8 * texture(faint)
storey = H.copy()
storey[560:680, 450:560] += 0.012                                                   # a small but crisp step in the plate
y = levels(storey, rp.polish(storey * sil, sil), sil)
step = float(np.median(y[580:660, 470:540]) - np.median(y[420:540, 440:580]))
assert 0.010 < step < 0.014, step
print("3 steps, round shapes, lines and patterns ok")

# 4. every slider does what its name says, 0.5 (details, groove) and 1 (curve) leave the shape alone
f = lambda **kw: rp.polish(bad, sil, **{**dict(base=0.2), **kw})
rough = lambda a: float((a - cv2.GaussianBlur(a, (0, 0), 3))[at["plate"]].std())
assert rough(f(smoothing=0, flat=0)) > 3 * rough(f(flat=0)) > 4 * rough(f(smoothing=1, flat=0))
uneven = lambda a: float(cv2.GaussianBlur(a, (0, 0), 3)[at["left"]].std())
assert uneven(f(flat=0)) > 1.5 * uneven(f(flat=0.35)) > 15 * uneven(f(flat=0.7))
assert depth(f(details=0)) < 0.75 * depth(f()) and depth(f(details=1)) > 1.3 * depth(f())
assert wave(f(details=0)) < 0.6 * wave(f()) and wave(f(details=1)) > 1.5 * wave(f())
assert depth(f(groove=0)) < 0.4 * depth(f()) and depth(f(groove=1)) > 1.5 * depth(f())
for base in (0.0, 0.2, 0.6):
    assert abs(np.median(rp.polish(true, sil, base=base)[at["plate"]]) - base) < 0.005, base
middle = lambda a: float(np.median(a[at["left"]]))
assert middle(f(curve=1.6)) < middle(f()) - 0.03 and middle(f(curve=0.6)) > middle(f()) + 0.03
# 4b. deepen: narrow shapes get bolder, flat fields, the ground beside a wall and faint marks stay, 0 changes nothing
assert np.array_equal(f(deepen=0), f())
bold = f(deepen=0.6)
carved = bad + 0.03 * np.sin(2 * np.pi * xx / 28) * cv2.GaussianBlur(at["flutes"].astype(np.float32), (0, 0), 4)
bolder = [wave(rp.polish(carved, sil, deepen=d)) for d in (0, 0.3, 0.6, 1)]
assert bolder[0] * 1.3 < bolder[2] and bolder == sorted(bolder), bolder
for name in ("plate", "left", "right", "frame"):
    assert bold[at[name]].std() < 0.004, (name, bold[at[name]].std())
foot = cv2.dilate((H > 0.45).astype(np.uint8), np.ones((21, 21), np.uint8)) > 0          # the ground 3 to 10 px from a wall
foot &= (cv2.dilate((H > 0.31).astype(np.uint8), np.ones((7, 7), np.uint8)) == 0) & (sil > 0.99)
moved = bold - f()
moved = moved - np.median(moved[at["plate"]])
assert np.percentile(np.abs(moved[foot]), 99) < 0.004, "no ditch around what stands on a flat ground"
top = bold[74:78, 100:900].mean(0)                            # along the inner rim of the frame
assert top.std() < 0.003, "the rim of a flat field stays even"
faint = np.full(H.shape, 0.5, np.float32) + 0.2 * np.hypot(xx - 500, yy - 400) / 700 + 0.002 * np.sin(xx / 6)
whole = np.ones(H.shape, np.float32)
assert np.abs(rp._deepen(faint, whole > 0, 1.0, np.zeros_like(faint)) - faint)[60:-60, 60:-60].max() < 0.002, "faint marks stay"

# 4c. even_rim: teeth along the outline go, the inside is untouched, a line too thin to have an inside stays
disc = np.hypot(xx - 500, yy - 400)
round_sil = np.clip(300.5 - disc, 0, 1)
teeth = np.where(disc < 299, 0.8, 0.8 - 0.3 * (np.sin(np.arctan2(yy - 400, xx - 500) * 90) > 0)).astype(np.float32) * (round_sil > 0)
rim = (disc < 299.5) & (disc > 296)
even = rp.even_rim(teeth, round_sil)
assert teeth[rim].std() > 0.05 and even[rim].std() < 0.005 and np.array_equal(even[disc < 290], teeth[disc < 290])
thin = np.zeros(H.shape, np.float32); thin[100:102, 100:900] = 0.7; thin[300:500, 300:500] = 0.4
assert np.array_equal(rp.even_rim(thin, (thin > 0).astype(np.float32))[100:102], thin[100:102])
print("4 sliders ok")

# 5. low relief: the big forms shrink, the fine carving keeps its size
low = rp.low_relief(true, sil, 1.0)
scale = wave(low) / wave(true)
big = (np.median(low[at["frame"]]) - np.median(low[at["plate"]])) / (0.60 - 0.30)
assert scale > 2 * big, (scale, big)
assert np.array_equal(rp.low_relief(true, sil, 0.0), true)
print("5 low relief ok (fine carving %.1f times as strong beside the big forms)" % (scale / big))

# 6. the size of the picture changes nothing; odd shapes, an empty and a full picture work
H2, sil2, at2 = relief(700)
fault2 = cv2.resize(fault, H2.shape[::-1], interpolation=cv2.INTER_AREA)
small = levels(H2, rp.polish((H2 + fault2) * sil2, sil2), sil2)
for name in ("plate", "left", "right", "frame", "dome"):
    assert abs(np.median(small[at2[name]]) - np.median(good[at[name]])) < 0.006, name
for shape in ((3, 3), (40, 900), (900, 7), (64, 64)):
    a = np.clip(rng.random(shape), 0.1, 1).astype(np.float32)
    b = rp.polish(a, np.ones(shape, np.float32))
    assert b.shape == shape and np.isfinite(b).all() and b.min() >= 0 and b.max() <= 1
    assert np.isfinite(rp.low_relief(a, np.ones(shape, np.float32), 0.5)).all()
assert not rp.polish(true, np.zeros_like(sil)).any()
one = rp.polish(np.full((200, 300), 0.4, np.float32), np.ones((200, 300), np.float32))
assert np.ptp(one) < 1e-6, "one single height stays one"
assert np.array_equal(rp.polish(bad, sil), rp.polish(bad, sil)), "the same input gives the same output"
print("6 sizes ok")
print("ALL POLISH TESTS PASSED")
