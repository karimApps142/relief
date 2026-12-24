"""test_clay.py — Clay mode the older way (relief_clay: Depth Anything + brightness), CPU, lite.
The relief engine, now the default, is tested in test_relief_picture.py.
Run: RELIEF_BACKEND=lite python test_clay.py"""
import os
os.environ.setdefault("RELIEF_BACKEND", "lite")
os.environ["RELIEF_OUT_ROOT"], os.environ["RELIEF_LOG_FILE"] = "out/jobs", "out/server.log"      # not the app's own history and log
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
import functools
from pipeline import generate_relief, ReliefParams as Params
ReliefParams = functools.partial(Params, clay_model="v2l")          # everything below: the older way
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
assert names["clay_mix"].depends_on == {"param": "clay_model", "value": ["v2l", "da3mono"]}
assert names["clay_model"].depends_on == {"param": "mode", "value": "clay"}
assert names["tile_detail"].depends_on == {"param": "mode", "value": "photo"}
for q in names.values():                                        # a misspelt value would hide a slider for good
    if q.depends_on:
        want = q.depends_on["value"]
        choices = {x["value"] for x in names[q.depends_on["param"]].choices}
        assert set(want if isinstance(want, list) else [want]) <= choices, (q.name, q.depends_on)
c = f.coerce({"mode": "clay", "clay_res": "999"})
assert c["clay_res"] == "1260" and c["mode"] == "clay"
print("9 schema ok")
# 10. smoothness removes fine noise but keeps the form
rng = np.random.default_rng(0)
noisy = np.clip(gray + np.where(inside, rng.normal(0, 0.03, gray.shape), 0), 0, 1)
noisy[~inside] = 0
nrgb = (np.repeat(noisy[..., None], 3, -1) * 255).astype(np.uint8)
def grain(hm):
    core = sil & (rcl.edge_protection(sil) > 0.99)
    return float(np.abs(hm - cv2.GaussianBlur(hm, (0, 0), 1.0))[core].mean())
rough, _ = rcl.clay_relief_heightmap(nrgb, depth, smooth=0.0)
clean, _ = rcl.clay_relief_heightmap(nrgb, depth, smooth=0.8)
assert grain(clean) < 0.7 * grain(rough), (grain(rough), grain(clean))
assert abs(clean[sil].mean() - rough[sil].mean()) < 0.08
print(f"10 smoothness ok (grain {grain(rough):.5f} -> {grain(clean):.5f})")

# 11. the summit is not clipped flat (the top 0.1 % used to be cut off)
clipped = int((h >= 1.0).sum())
def top_spread(x):
    return float(x[sil].max() - np.percentile(x[sil], 99.5))
g0 = rcl.despeckle(rcl.brightness(rgb)); e0 = rcl.exterior_black(g0)
dn = rcl._normalize_depth(rcl.level_depth(depth.astype(np.float32), g0, e0, sil), e0, sil)
spread = top_spread(h)
assert clipped <= 3 and spread > 0.1 * top_spread(dn), (clipped, spread, top_spread(dn))
print(f"11 no flat summit (clipped {clipped} px, top-0.5% spread {spread:.4f})")

# 12. fine tune: neutral = no-op; brightness lifts; highlights only move the top;
#     soft roll-off keeps peaks below 1 instead of a clipped plateau; background stays 0
z = {k: 0 for k in rcl.FINE_TUNE_KEYS}
assert np.array_equal(rcl.fine_tune(h, sil, **z), h)
up = rcl.fine_tune(h, sil, brightness=40)
assert up[sil].mean() > h[sil].mean() and np.all(up[~sil] == 0)
hi = rcl.fine_tune(h, sil, highlights=60)
low = sil & (h < 0.3)
assert np.allclose(hi[low], h[low], atol=1e-6) and hi[sil & (h > 0.8)].mean() > h[sil & (h > 0.8)].mean()
mod = rcl.fine_tune(h, sil, intensity=30)          # realistic push: summit keeps its slope
assert mod.max() <= 1.0 and top_spread(mod) > 0.1 * top_spread(h)
big = rcl.fine_tune(h, sil, intensity=100)         # extreme push: compressed, never reordered
o = np.argsort(h[sil])
assert big.max() <= 1.0 and np.all(np.diff(big[sil][o]) >= -1e-6)
print("12 fine tune ok")

# 13. clay_retune: live = small shaded preview only; final = full set, same size as input
from pipeline import clay_retune
live = clay_retune("out/clay_input.png", "out/clay", rp, backend="lite", final=False)
assert set(live) == {"shaded"} and cv2.imread(live["shaded"]).shape[:2] == (H, W)
rp_p = ReliefParams(mode="clay", colormap="off", make_preview=True, ft_brightness=30)
live2 = clay_retune("out/clay_input.png", "out/clay", rp_p, backend="lite", final=False)
assert set(live2) == {"shaded", "relief3d"}
p3 = np.asarray(Image.open(live2["relief3d"]).convert("RGB")).astype(np.int32)
assert max(p3.shape[:2]) == max(H, W) and p3[..., 2].max() == 0             # R=hi, G=lo, B=0
h3 = p3[..., 0] * 256 + p3[..., 1]
assert h3.max() > 30000 and h3.min() == 0                                    # relief + flat background
rp3 = ReliefParams(mode="clay", ft_contrast=30, colormap="off", make_preview=False)
fin = clay_retune("out/clay_input.png", "out/clay", rp3, backend="lite", final=True)
assert {"shaded", "heightmap", "stl"} <= set(fin)
assert cv2.imread(fin["heightmap"], cv2.IMREAD_UNCHANGED).shape == (H, W)
print("13 retune ok")

# 14. /api/relief/retune over HTTP: run a clay job, then live + final retunes
from fastapi.testclient import TestClient
import json, server
c = TestClient(server.app)
with open("out/clay_input.png", "rb") as fh:
    r = c.post("/api/features/relief/run", files={"file": ("clay.png", fh, "image/png")},
               data={"params": json.dumps({"mode": "clay", "clay_model": "v2l"})})
rec = r.json(); assert list(rec["artifacts"])[:2] == ["relief3d", "shaded"], rec["artifacts"]
r = c.post("/api/relief/retune", data={"job": rec["job"], "params": json.dumps({"clay_model": "v2l", "clay_smooth": 0.9}), "final": "0"})
assert r.status_code == 200 and set(r.json()["artifacts"]) == {"shaded", "relief3d"}, r.text
assert c.get(r.json()["artifacts"]["shaded"]).status_code == 200
r = c.post("/api/relief/retune", data={"job": rec["job"], "params": json.dumps({"clay_model": "v2l", "ft_brightness": 20}), "final": "1"})
d = r.json(); assert r.status_code == 200 and d["meta"]["params"]["ft_brightness"] == 20, r.text
assert c.post("/api/relief/retune", data={"job": "../etc", "params": "{}"}).status_code == 400
assert c.post("/api/relief/retune", data={"job": "deadbeef0000", "params": "{}"}).status_code == 404
print("14 retune route ok")
# 15. STL orientation: image top -> max Y (upright), surface faces point up (+Z)
import relief_core as rco
hm16 = np.zeros((40, 30), np.uint16); hm16[:10, :] = 60000   # tall band at the image TOP
for build in (rco.heightmap_to_surface, rco.heightmap_to_solid):
    m = build(hm16, 8.0, 1.0)
    V = np.asarray(m.vertices)
    tall = V[V[:, 2] > V[:, 2].max() - 0.01]
    assert tall[:, 1].mean() > V[:, 1].mean(), f"{build.__name__}: image top is not at max Y"
surf = rco.heightmap_to_surface(np.full((5, 5), 30000, np.uint16), 8.0, 1.0)
assert np.all(np.asarray(surf.face_normals)[:, 2] > 0.99), "surface normals must face +Z"
prev = rco.heightmap_to_preview(hm16, 8.0, 1.0)
PV = np.asarray(prev.vertices); ptall = PV[PV[:, 2] > PV[:, 2].max() - 0.01]
assert ptall[:, 1].mean() > PV[:, 1].mean(), "preview GLB must stay upright"
print("15 STL orientation ok")
# 16. depth model + tiling options: schema, pass counts, cache key, lite run
from pipeline import _count_passes
assert names["clay_tiles"].depends_on == {"param": "clay_model", "value": "v2l"}
assert _count_passes(ReliefParams(mode="clay")) == 1
assert _count_passes(ReliefParams(mode="clay", clay_tiles="medium")) == 148
assert _count_passes(ReliefParams(mode="clay", clay_model="da3mono", clay_tiles="high")) == 1
assert _count_passes(ReliefParams(mode="clay", clay_model="relief", clay_tiles="high")) == 1
for kw in (dict(clay_model="da3mono"), dict(clay_tiles="low")):
    a = generate_relief("out/clay_input.png", "out/clay_m", ReliefParams(mode="clay", colormap="off",
                        make_preview=False, **kw), backend="lite")
    assert os.path.exists(a["heightmap"]) and os.path.exists(a["shaded"])
assert server._model_label(f, f.coerce({"mode": "clay", "clay_model": "da3mono"})) == "Depth-Anything-3 Mono-L · clay"
assert server._model_label(f, f.coerce({"mode": "clay", "clay_model": "v2l", "clay_tiles": "low"})).endswith("tiled low")
assert server._model_label(f, f.coerce({"mode": "clay"})) == "Relief engine"
print("16 model + tiling options ok")
# 17. output size: 2K/4K heightmap keeps the plate's mm size; STL capped; fast wide blur
import trimesh, pipeline as pl
assert names["out_size"].default == "original"
base = generate_relief("out/clay_input.png", "out/clay_o", ReliefParams(mode="clay", colormap="off",
                       make_preview=False), backend="lite")
w0 = trimesh.load(base["stl"]).bounds[:, 0]
for size, L in (("2k", 2048), ("4k", 4096)):
    a = generate_relief("out/clay_input.png", "out/clay_" + size, ReliefParams(mode="clay", colormap="off",
                        make_preview=False, out_size=size), backend="lite")
    hm = cv2.imread(a["heightmap"], cv2.IMREAD_UNCHANGED)
    assert max(hm.shape) == L and hm.dtype == np.uint16, hm.shape
    st = trimesh.load(a["stl"]); wb = st.bounds[:, 0]
    assert abs((wb[1] - wb[0]) - (w0[1] - w0[0])) < 0.02 * (w0[1] - w0[0]), (wb, w0)   # same mm width
    assert os.path.getsize(a["stl"]) == os.path.getsize(base["stl"])                    # STL stays input size
b2 = generate_relief("out/clay_input.png", "out/clay_full", ReliefParams(mode="clay", colormap="off",
                     make_preview=False, out_size="4k", stl_full=True), backend="lite")
sf = trimesh.load(b2["stl"]); wf = sf.bounds[:, 0]
assert os.path.getsize(b2["stl"]) > 20 * os.path.getsize(base["stl"])                  # optional big STL
assert abs((wf[1] - wf[0]) - (w0[1] - w0[0])) < 0.02 * (w0[1] - w0[0])
assert len(sf.vertices) <= pl.STL_MAX ** 2 * 3                                           # capped
ph = generate_relief("out/clay_input.png", "out/photo_2k", ReliefParams(colormap="off", make_preview=False,
                     out_size="2k", tile_detail="off"), backend="lite")
assert max(cv2.imread(ph["heightmap"], cv2.IMREAD_UNCHANGED).shape) == 2048
x = np.random.default_rng(0).random((600, 500)).astype(np.float32)
x = cv2.GaussianBlur(x, (0, 0), 3)
for sg in (12, 40, 90):
    ref = cv2.GaussianBlur(x, (0, 0), sg, borderType=cv2.BORDER_REPLICATE)
    assert np.abs(rcl._blur(x, sg) - ref).max() < 0.05 * (ref.max() - ref.min()) + 1e-4, sg
with open("out/clay_input.png", "rb") as fh:
    r = c.post("/api/features/relief/run", files={"file": ("clay.png", fh, "image/png")},
               data={"params": json.dumps({"mode": "clay", "clay_model": "v2l", "out_size": "2k"})})
m = r.json()["meta"]; assert m["input_width"] == W and "2048" in m["dimensions"], m
print("17 output size ok")
# 18. clay prompts: ours first, always served; the local file is optional and validated
import clay_prompts
r = c.get("/api/clay-prompts"); assert r.status_code == 200
lst = r.json(); assert lst[0]["id"] == "v3-ornament" and lst[0]["source"] == "builtin" and "height" in lst[0]["text"]
assert all(p["source"] in ("builtin", "local") and isinstance(p["text"], str) for p in lst)
repair = next(p for p in lst if p.get("faults"))
assert repair["template"].count("{line}") == 1 and "{" not in repair["template"].replace("{line}", "")
assert all(f["line"].endswith(".") and "eep" in f["line"] for f in repair["faults"]), "every repair says what has to stay"
print("18 clay prompts ok")
print("ALL CLAY TESTS PASSED")
