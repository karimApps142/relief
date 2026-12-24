"""test_relief_windows.py: reading a large picture as a whole and in close-up windows, with a stand-in for the
network that gives every window its own wrong level. CPU only. Run: python test_relief_windows.py"""
import cv2
import numpy as np

import relief_windows as rw

H, W = 1200, 1600
yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)

# 1. the windows cover a side without gaps, overlap, and end at the edge
for n in (700, 768, 769, 1025, 1500, 2048, 3000):
    starts = rw.places(n)
    assert starts[0] == 0 and starts[-1] == max(0, n - rw.WINDOW), (n, starts)
    assert all(0 < b - a <= rw.WINDOW * rw.STRIDE + 1 for a, b in zip(starts, starts[1:])), (n, starts)
assert rw.windows(np.ones((1024, 900), np.float32)) == [], "a small picture is read once, as a whole"
corner = np.zeros((H, W), np.float32)
corner[:300, :300] = 1
assert len(rw.windows(corner)) == 1 and len(rw.windows(np.ones((H, W), np.float32))) == 6
assert rw.windows(np.zeros((H, W), np.float32)) == []
print("1 windows ok")

# a relief with fields at fixed levels, steps, domes and one field of fine grooves
true = np.full((H, W), 0.3, np.float32)
true[100:1100, 100:1500] = 0.5
true[200:1000, 200:1400] = 0.35
true[200:1000, 780:820] = 0.6
for cx, cy, r in ((500, 600, 180), (1100, 600, 180), (330, 330, 40)):
    true = np.maximum(true, 0.35 + 0.4 * np.sqrt(np.clip(1 - ((xx - cx) ** 2 + (yy - cy) ** 2) / r ** 2, 0, 1)))
true[250:400, 900:1300] += 0.01 * np.sin(xx[250:400, 900:1300] / 3)
sil = np.zeros((H, W), np.float32)
sil[60:1140, 60:1540] = 1
true *= sil
rng = np.random.default_rng(0)
asked = []


def network(grey, cover, side):
    """The whole picture: right levels, but soft. A window: sharp, but stretched, shifted and slightly tilted."""
    asked.append((grey.shape, side))
    h, w = grey.shape
    if (h, w) == (H, W):
        size = (round(w * side / max(h, w)), round(h * side / max(h, w)))
        return cv2.GaussianBlur(cv2.resize(grey, size, interpolation=cv2.INTER_AREA), (0, 0), 1.5)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    k, shift, ty, tx = rng.uniform(0.75, 1.25), *rng.uniform(-0.05, 0.05, 3)
    return (grey * k + shift + ty * y / h + tx * x / w) * cover


# 2. levels of the whole, detail of the windows, no seams
got = rw.read(true, sil, network, rw.windows(sil))
assert asked[0] == ((H, W), rw.WHOLE) and asked[1:] == [((768, 768), 768)] * 6, asked
assert got.shape == (H, W) and got[sil == 0].max() == 0
inside = cv2.erode(sil, np.ones((9, 9))) > 0
soft = cv2.resize(network(true, sil, rw.WHOLE), (W, H), interpolation=cv2.INTER_CUBIC)
error, before = np.abs(got - true)[inside], np.abs(soft - true)[inside]
assert np.percentile(error, 99) < 0.012 < np.percentile(before, 99) / 3, (np.percentile(error, 99), np.percentile(before, 99))
grooves = np.s_[300:350, 1000:1200]
fine = lambda a: float((a - cv2.GaussianBlur(a, (0, 0), 8))[grooves].std())
assert fine(got) > 0.85 * fine(true) and fine(soft) < 0.75 * fine(true), (fine(got), fine(soft), fine(true))
flat = inside[:, 1:] & (cv2.dilate(np.abs(np.diff(true, axis=1)), np.ones((9, 9))) < 1e-6)
jump = np.abs(np.diff(got, axis=1))[flat]
assert flat.sum() > 300000 and jump.max() < 0.0006, ("a seam between two windows", float(jump.max()))
print("2 joining ok: error %.4f, the whole picture alone %.4f" % (error.mean(), before.mean()))

# 3. small pictures, and a network that had to work at a smaller size because memory was short
asked.clear()
small = cv2.resize(true, (800, 600), interpolation=cv2.INTER_AREA)
once = rw.read(small, np.ones_like(small), lambda g, s, side: asked.append(side) or g, [])
assert asked == [800] and np.array_equal(once, small)
half = rw.read(true, sil, lambda g, s, side: cv2.resize(network(g, s, side), None, fx=0.5, fy=0.5), rw.windows(sil))
assert half.shape == (H, W) and np.abs(half - true)[inside].mean() < 0.01
print("3 sizes ok")
print("ALL PASSED")
