"""test_clay.py — Clay-render relief mode (relief_clay + pipeline mode="clay"). CPU, lite.
Run: RELIEF_BACKEND=lite python test_clay.py"""
import os
os.environ.setdefault("RELIEF_BACKEND", "lite")
import numpy as np
import cv2
from PIL import Image
import relief_clay as rcl

H, W = 240, 200
yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)

# ---- synthetic "clay render": a shaded dome with grooves on a black background ----
r = np.sqrt(((xx - 100) / 70) ** 2 + ((yy - 120) / 90) ** 2)
inside = r < 1.0
dome = np.sqrt(np.clip(1 - r ** 2, 0, 1))
shade = 0.35 + 0.55 * dome + 0.08 * np.sin(xx / 4.0)          # fine carved texture
gray = np.where(inside, np.clip(shade, 0.05, 1), 0.0)
rgb = (np.repeat(gray[..., None], 3, -1) * 255).astype(np.uint8)
depth = np.where(inside, 0.3 + 0.7 * dome, 0.0) + 0.002 * xx    # tilted like a real model

# 1. silhouette comes from the black background
ext = rcl.exterior_black(rcl.brightness(rgb))
assert rcl.has_black_background(rgb)
sil_true = inside
agree = (~ext == sil_true).mean()
assert agree > 0.99, f"silhouette agreement {agree:.3f}"
print(f"1 silhouette ok ({agree:.4f})")

# 2. full pipeline contract
h, sil = rcl.clay_relief_heightmap(rgb, depth)
assert h.dtype == np.float32 and h.shape == (H, W)
assert h.min() >= 0 and h.max() <= 1
assert np.all(h[~sil] == 0), "background must be exactly 0"
assert h[sil].mean() > 0.2, "subject should stand above the plate"
print(f"2 contract ok (subject mean {h[sil].mean():.3f}, max {h.max():.3f})")

# 3. tilt removed: left/right halves of the subject rim should be level
rim = sil & (cv2.erode(sil.astype(np.uint8), np.ones((9, 9), np.uint8)) == 0)
lft, rgt = h[rim & (xx < 100)].mean(), h[rim & (xx >= 100)].mean()
assert abs(lft - rgt) < 0.05, f"rim tilt {lft:.3f} vs {rgt:.3f}"
print(f"3 levelling ok (rim L {lft:.3f} / R {rgt:.3f})")

# 4. carved texture transferred: shading mix + detail raise the fine sine in the height
def texture(hm):
    core = sil & (rcl.edge_protection(sil) > 0.99)
    hp = hm - cv2.GaussianBlur(hm, (0, 0), 3)
    return float(np.abs(hp[core]).mean())
h0, _ = rcl.clay_relief_heightmap(rgb, depth, mix=0.0, detail=0.0)
assert texture(h) > 1.5 * texture(h0), (texture(h), texture(h0))
print(f"4 detail ok (texture {texture(h0):.5f} -> {texture(h):.5f})")

# 5. edge protection: 0 on the outline, 1 deep inside, monotone-ish ramp
p = rcl.edge_protection(sil)
assert p[~sil].max() == 0 and p[120, 100] == 1.0
print("5 edge protection ok")

# 6. high-speed profile keeps the top and lowers mid-heights
hs, _ = rcl.clay_relief_heightmap(rgb, depth, profile="high_speed")
assert hs[sil].mean() < h[sil].mean() and abs(hs.max() - h.max()) < 0.02
print(f"6 high speed ok (mean {h[sil].mean():.3f} -> {hs[sil].mean():.3f})")

# 7. no black background -> mask fallback
photo = np.full((H, W, 3), 180, np.uint8)
photo[inside] = 90
assert not rcl.has_black_background(photo)
m = inside.astype(np.float32)
h7, sil7 = rcl.clay_relief_heightmap(photo, depth, mask=m)
assert (sil7 == inside).mean() > 0.99 and np.all(h7[~sil7] == 0)
print("7 mask fallback ok")

# 8. pipeline end-to-end in clay mode (lite backend), cached re-tune
from pipeline import generate_relief, ReliefParams
os.makedirs("out", exist_ok=True)
Image.fromarray(rgb).save("out/clay_input.png")
rp = ReliefParams(mode="clay", colormap="off", make_preview=False)
arts = generate_relief("out/clay_input.png", "out/clay", rp, backend="lite")
hm = cv2.imread(arts["heightmap"], cv2.IMREAD_UNCHANGED)
assert hm.dtype == np.uint16 and hm.shape == (H, W) and hm[0, 0] == 0 and hm.max() > 30000
assert os.path.getsize(arts["stl"]) > 1000
rp2 = ReliefParams(mode="clay", clay_mix=0.5, colormap="off", make_preview=False)
arts2 = generate_relief("out/clay_input.png", "out/clay2", rp2, backend="lite")
assert arts2["heightmap"].endswith("relief_heightmap.png")
print("8 pipeline clay mode ok")

# 9. feature schema: clay params only show in clay mode; coercion keeps clay_res a choice
from features.relief import ReliefFeature
f = ReliefFeature()
names = {p.name: p for p in f.params}
assert names["clay_mix"].depends_on == {"param": "mode", "value": "clay"}
assert names["tile_detail"].depends_on == {"param": "mode", "value": "photo"}
c = f.coerce({"mode": "clay", "clay_res": "999"})
assert c["clay_res"] == "1260" and c["mode"] == "clay"
print("9 schema ok")
print("ALL CLAY TESTS PASSED")
