"""test_relief_picture.py: the relief engine of Clay mode from picture to files, with the lite stand-in for the
network. CPU only. Run: RELIEF_BACKEND=lite python test_relief_picture.py"""
import functools
import io
import json
import os

os.environ["RELIEF_BACKEND"] = "lite"
os.environ["RELIEF_OUT_ROOT"], os.environ["RELIEF_LOG_FILE"] = "out/jobs", "out/server.log"      # not the app's own history and log
import cv2
import numpy as np
from PIL import Image

import backends
import pipeline
import relief_picture as rp
from pipeline import ReliefParams, clay_retune, generate_relief

os.makedirs("out", exist_ok=True)
H, W = 300, 400
yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)


def disc(cx, cy, r):
    return np.clip(r + 0.5 - np.hypot(xx - cx, yy - cy), 0, 1)


# a round plaque with a flat field, a raised ring and two domes: grey on black
cover = disc(200, 150, 120)
grey = 0.55 + 0.25 * np.clip(6 - np.abs(np.hypot(xx - 200, yy - 150) - 100), 0, 6) / 6
for cx in (165, 235):
    grey = np.maximum(grey, 0.55 + 0.4 * np.sqrt(np.clip(1 - (np.hypot(xx - cx, yy - 150) / 28) ** 2, 0, 1)))
grey = grey.astype(np.float32)
clay = np.round(255 * grey * cover).astype(np.uint8)
clay3 = np.repeat(clay[..., None], 3, 2)
inside = cover > 0.99


# 1. opening: 8-bit, 16-bit grey, transparency (hidden colour must not show), palette, camera turn
Image.fromarray(clay3).save("out/p_rgb.png")
p = rp.open_picture("out/p_rgb.png")
assert p.alpha is None and np.array_equal(p.rgb, clay3) and p.grey.max() <= 1
cv2.imwrite("out/p_16.png", np.round(65535 * grey * cover).astype(np.uint16))
p16 = rp.open_picture("out/p_16.png")
assert np.abs(p16.grey - grey * cover).max() < 2e-5, "16-bit grey must keep its fine steps"
assert np.abs(p16.rgb.astype(int) - clay3).max() <= 1
rgba = np.dstack([np.where(cover[..., None] > 0, clay3, (0, 60, 255)), np.round(cover * 255)]).astype(np.uint8)
Image.fromarray(rgba, "RGBA").save("out/p_alpha.png")
pa = rp.open_picture("out/p_alpha.png")
assert pa.alpha is not None and pa.rgb[0, 0].max() == 0, "hidden colour shows"
assert np.abs(pa.rgb[inside].astype(int) - clay3[inside]).max() <= 1
Image.fromarray(np.dstack([clay3, np.full((H, W), 255, np.uint8)]), "RGBA").save("out/p_opaque.png")
assert rp.open_picture("out/p_opaque.png").alpha is None, "a fully opaque file has no outline of its own"
Image.fromarray(rgba, "RGBA").quantize(64).save("out/p_palette.png")                # palette with see-through entries
pp = rp.open_picture("out/p_palette.png")
assert pp.alpha is not None and pp.rgb[0, 0].max() == 0, "hidden palette colour shows"
turned = Image.fromarray(clay3)
tag = turned.getexif()
tag[274] = 6
turned.save("out/p_turned.jpg", exif=tag, quality=95)
assert rp.open_picture("out/p_turned.jpg").grey.shape == (W, H)
raw = bytearray(open("out/p_turned.jpg", "rb").read())
raw[raw.index(b"Exif\0\0") + 6:raw.index(b"Exif\0\0") + 16] = b"\xff" * 10            # damaged camera data
open("out/p_exif.jpg", "wb").write(raw)
assert rp.open_picture("out/p_exif.jpg").grey.size == H * W
deep = Image.fromarray(np.round(65535 * grey * cover).astype(np.uint16)).transpose(Image.Transpose.ROTATE_90)
tag = Image.Exif()
tag[274] = 6
deep.save("out/p_turned.tif", exif=tag)                                             # stored on its side, tag says so
pt = rp.open_picture("out/p_turned.tif")
assert pt.grey.shape == (H, W) and np.abs(pt.grey - grey * cover).max() < 1e-3 and rp.upright("out/p_turned.tif").width == W
print("1 opening ok")

# 2. outline: plain ground, transparency, keep, and the AI mask only when it is really needed
asked = []


def ai_mask():
    asked.append(1)
    return (cover > 0.5).astype(np.float32)


sil, info = rp.outline(p, "auto", ai_mask)
assert not info["full_bleed"] and np.abs(sil - cover).mean() < 0.004 and not asked
sil_a, info_a = rp.outline(pa, "remove", ai_mask)
assert info_a["source"] == "alpha" and np.abs(sil_a - cover).mean() < 0.004 and not asked
for spot in (np.s_[-40:-10, -60:-10], np.s_[:, :5], np.s_[0, 0]):                     # erased watermark, strip, one pixel
    see = np.full((H, W), 255, np.uint8)
    see[spot] = 0
    Image.fromarray(np.dstack([clay3, see]), "RGBA").save("out/p_spot.png")
    sil_s, info_s = rp.outline(rp.open_picture("out/p_spot.png"), "auto", ai_mask)
    assert np.abs(sil_s - cover).mean() < 0.004, "a transparent spot must not turn the black ground into relief"
Image.fromarray(np.dstack([clay3, np.zeros((H, W), np.uint8)]), "RGBA").save("out/p_nothing.png")
assert np.array_equal(rp.open_picture("out/p_nothing.png").rgb, clay3), "transparent everywhere says nothing"
sil_k, info_k = rp.outline(p, "keep", ai_mask)
assert info_k["full_bleed"] and sil_k.min() == 1 and not asked
rng = np.random.default_rng(1)
busy = cv2.GaussianBlur(rng.random((H, W)).astype(np.float32), (0, 0), 4)
busy = 0.2 + 0.6 * (busy - busy.min()) / np.ptp(busy)
mixed = np.round(255 * (grey * cover + busy * (1 - cover))).astype(np.uint8)
pb = rp.Picture(np.repeat(mixed[..., None], 3, 2), mixed / np.float32(255))
assert rp.outline(pb, "auto", ai_mask)[1]["full_bleed"] and not asked
sil_b, info_b = rp.outline(pb, "remove", ai_mask)
assert len(asked) == 1 and not info_b["full_bleed"] and np.abs(sil_b - cover).mean() < 0.02
print("2 outline ok")

# 3. light ground: the outline must not get a bright fringe of ground colour
white = (grey * cover + 0.98 * (1 - cover)).astype(np.float32)
on = rp._on_black(white, cover)
rim = (cover > 0.05) & (cover < 0.95)
assert np.abs(on[rim] - (grey * cover)[rim]).max() < 0.06 and on[cover == 0].max() == 0
assert np.array_equal(rp._on_black(p.grey, cover)[inside], p.grey[inside])
print("3 light ground ok")

# 4. finish: plate 0, top 1, any size, fine tune leaves the plate alone
raw = backends.LiteBackend().relief_height(p.grey, sil)
for size in ((W, H), (W // 2, H // 2), (W * 3, H * 3)):
    h, s = rp.finish(raw, sil, size)
    assert h.shape == s.shape == (size[1], size[0]) and h.dtype == np.float32
    assert h[s == 0].max() == 0 and 0.97 < h.max() <= 1 and h.min() >= 0, (size, h.max())
h, s = rp.finish(raw, sil, (W, H))
h2, _ = rp.finish(raw, sil, (W, H), tune={"brightness": 40, "contrast": 0})
assert h2[s == 0].max() == 0 and h2[inside].mean() > h[inside].mean() + 0.05
edge = (s > 0.02) & (s < 0.1)
assert h2[edge].max() < 0.1, "fine tune must not lift the soft edge into a wall"
low, high = (rp.finish(raw, sil, (W, H), base=b)[0][inside].min() for b in (0.0, 0.5))
assert low < 0.05 and high > 0.45, (low, high)
print("4 finish ok")

# 5. hints: a colour photo is noticed, a clay picture or an evenly tinted one is not
hue = (np.dstack([xx / W, yy / H, 1 - xx / W]) * 255).astype(np.uint8)
photo = rp.Picture(hue, hue.mean(2).astype(np.float32) / 255)
full = np.ones((H, W), np.float32)
assert any("photo" in n for n in rp.advice(photo, full, {}))
gold = np.round(clay3 * np.array([1.0, 0.8, 0.45])).astype(np.uint8)
for pic in (p, rp.Picture(gold, gold.mean(2).astype(np.float32) / 255)):
    assert not any("photo" in n for n in rp.advice(pic, sil, info))
big = rp.Picture(np.zeros((1500, 1500, 3), np.uint8), np.zeros((1500, 1500), np.float32))
assert rp.advice(big, np.ones((1500, 1500), np.float32), {}) == []
assert any("border" in n for n in rp.advice(big, np.ones((1500, 1500), np.float32), {"maybe_frame": True}))
print("5 hints ok")


# 6. pipeline: the network runs once per picture, however many sliders move
class Counting(backends.LiteBackend):
    calls = 0
    net = True

    def has_relief_net(self):
        return self.net

    def relief_height(self, grey, sil, hint=-1.0):
        Counting.calls += 1
        Counting.hint = hint
        return super().relief_height(grey, sil, hint)


real_backend = backends.get_backend
backends.get_backend = lambda name=None: Counting()
pipeline._RAW_CACHE.clear()
AS_READ = dict(deepen=0.0, clean_outline=False)      # same pixels as the picture, no bolder details: checked on its own below
ReliefParams = functools.partial(pipeline.ReliefParams, **AS_READ)
kw = dict(mode="clay")
arts = generate_relief("out/p_rgb.png", "out/engine", ReliefParams(**kw))
hm = cv2.imread(arts["heightmap"], cv2.IMREAD_UNCHANGED)
assert hm.dtype == np.uint16 and hm.shape == (H, W) and hm[0, 0] == 0 and hm.max() > 64000
assert list(arts)[:2] == ["relief3d", "shaded"] and os.path.getsize(arts["stl"]) > 1000
live = clay_retune("out/p_rgb.png", "out/engine", ReliefParams(groove=0.9, **kw))
assert set(live) == {"shaded", "relief3d"}
full_set = clay_retune("out/p_rgb.png", "out/engine", ReliefParams(low_relief=0.5, out_size="2k", **kw), final=True)
assert max(cv2.imread(full_set["heightmap"], cv2.IMREAD_UNCHANGED).shape) == 2048
assert Counting.calls == 1, Counting.calls
generate_relief("out/p_rgb.png", "out/engine", ReliefParams(picture_kind="height", **kw))
assert Counting.calls == 2 and Counting.hint == 1.0
sunk = generate_relief("out/p_alpha.png", "out/engine", ReliefParams(carve_side="sunk", **kw))
assert cv2.imread(sunk["heightmap"], cv2.IMREAD_UNCHANGED)[0, 0] == 65535
print("6 pipeline ok")

# 7. every slider of the engine changes the result (the plaque has no narrow valleys for groove) ...
first = cv2.imread(generate_relief("out/p_rgb.png", "out/engine", ReliefParams(**kw))["heightmap"], -1).astype(int)
for change in (dict(flat_areas=0.0), dict(clay_detail=0.9), dict(clay_smooth=1.0), dict(clay_base=0.5), dict(clay_curve=1.4),
               dict(low_relief=0.8), dict(ft_contrast=40)):
    other = clay_retune("out/p_rgb.png", "out/engine", ReliefParams(**kw, **change), final=True)
    moved = np.abs(cv2.imread(other["heightmap"], -1).astype(int) - first).max()
    assert moved > 60, (change, moved)

# ... and reaches the clean-up under its own name with its own value (test_polish.py tests what each one does)
passed = {}
polish, low_relief = rp.relief_polish.polish, rp.relief_polish.low_relief
rp.relief_polish.polish = lambda h, sil, **given: passed.update(given) or h
rp.relief_polish.low_relief = lambda h, sil, amount: passed.update(low_relief=amount) or h
clay_retune("out/p_rgb.png", "out/engine", ReliefParams(
    flat_areas=0.11, clay_smooth=0.22, clay_detail=0.33, groove=0.44, clay_base=0.15, clay_curve=1.3, low_relief=0.66, **{**kw, "deepen": 0.77}))
rp.relief_polish.polish, rp.relief_polish.low_relief = polish, low_relief
assert passed == dict(flat=0.11, smoothing=0.22, details=0.33, groove=0.44, base=0.15, curve=1.3, low_relief=0.66, deepen=0.77), passed
print("7 sliders ok")

# 8. on the GPU PC without the network's files: a plain message, no result from something else
Counting.net, Counting.name = False, "full"
try:
    generate_relief("out/p_rgb.png", "out/engine", ReliefParams(**kw))
    raise SystemExit("a missing engine must be told")
except pipeline.EngineMissing as e:
    assert e.plain and "not installed" in str(e) and "Photo" in str(e)
backends.get_backend = real_backend
print("8 missing engine ok")

# 9. over HTTP: run, live and final retune, notice, BMP input
from fastapi.testclient import TestClient
import server

c = TestClient(server.app)


def run(name, data, **params):
    r = c.post("/api/features/relief/run", files={"file": (name, data, "image/png")},
               data={"params": json.dumps({**AS_READ, **params})})
    assert r.status_code == 200, r.text
    return r.json()


rec = run("plaque.png", open("out/p_alpha.png", "rb").read())
assert rec["meta"]["model"] == "Relief engine" and rec["meta"]["params"]["mode"] == "clay"
assert rec["meta"]["input_width"] == W and "small" in rec["meta"]["notice"], rec["meta"]
assert "Do not carve it" in rec["meta"]["notice"], "the lite stand-in must not pass for the real engine"
bmp = io.BytesIO()
Image.fromarray(clay3).save(bmp, "BMP")
rec = run("plaque.bmp", bmp.getvalue())
for final in "01":
    r = c.post("/api/relief/retune", data={"job": rec["job"], "params": json.dumps({"flat_areas": 0.2}), "final": final})
    assert r.status_code == 200, r.text
assert r.json()["meta"]["params"]["flat_areas"] == 0.2
turned = run("turned.jpg", open("out/p_turned.jpg", "rb").read())
assert turned["meta"]["input_width"] == H and turned["meta"]["dimensions"].startswith(str(H)), turned["meta"]
print("9 routes ok")

# 10. files for the machine: mirrored mould, 16-bit TIFF, 8-bit BMP, real size; nothing outside the jobs folder is served
lop = clay.copy()
lop[60:100, 120:150] = 255                                      # one mark on the left only
Image.fromarray(np.repeat(lop[..., None], 3, 2)).save("out/p_left.png")
pics = {s: cv2.imread(generate_relief("out/p_left.png", "out/" + s, ReliefParams(carve_side=s, **kw))["heightmap"], -1).astype(int)
        for s in ("raised", "mould")}
assert np.abs(pics["mould"] - (65535 - pics["raised"][:, ::-1])).max() <= 2, "a mould is sunk and mirrored"
whole = cv2.imread(generate_relief("out/p_left.png", "out/keep", ReliefParams(background="keep", clay_base=0.5, **kw))["heightmap"], -1)
assert whole.min() < 0.05 * 65535, "a picture that fills its frame stands on no plate"
url = rec["artifacts"]["heightmap"]
png, tif, bmp8 = (Image.open(io.BytesIO(c.get(url.replace(".png", e)).content)) for e in (".png", ".tif", ".bmp"))
v = np.asarray(png).astype(np.uint16)
assert np.array_equal(np.asarray(tif).astype(np.uint16), v), "TIFF must keep all 16 bits"
assert bmp8.mode == "L" and (np.asarray(bmp8)[v > 0] > 0).all(), "in 8 bits no part of the relief may fall to the plate"
assert abs(png.info["dpi"][0] - 254) < 1 and abs(tif.info["dpi"][0] - 254) < 1, "0.1 mm per pixel = 254 dpi"
assert c.get("/api/jobs/%2e%2e/p_rgb.png").status_code == 404, "a job file route must not leave the jobs folder"
print("10 machine files ok")

# 10b. history: small pictures, the job's own input, and a console that cannot print every character
r = c.get(url + "?w=160")
tiny = Image.open(io.BytesIO(r.content))
assert r.headers["content-type"] == "image/webp" and max(tiny.size) == 160 and len(r.content) < 20000, tiny.size
g = np.asarray(tiny.convert("L")).astype(int)
assert g.max() > 200 and g.min() < 20, "a 16-bit height map must not turn white or black when made small"
assert c.get("/api/jobs/%2e%2e/p_rgb.png?w=160").status_code == 404
listed = next(j for j in c.get("/api/jobs").json() if j["job"] == rec["job"])
assert c.get(listed["input"]).content == bmp.getvalue(), "the history must know the picture a job was made from"
old = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
assert server._Tee(old, server._LogFile("out/tee.log")).write("Image → Relief") and server._CURRENT is None
print("10b history ok")

# 11. STL: the surface for CNC, a closed body for 3D printing, never larger than STL_MAX
import trimesh

open_stl = trimesh.load(generate_relief("out/p_rgb.png", "out/engine", ReliefParams(**kw))["stl"])
rec = run("plaque.png", open("out/p_alpha.png", "rb").read(), make_solid=True, carve_side="mould")
r = c.post("/api/relief/retune", data={"job": rec["job"], "final": "1", "params": json.dumps(
    {"make_solid": True, "carve_side": "mould", "groove": 0.8})})
solid = trimesh.load(io.BytesIO(c.get(r.json()["artifacts"]["stl"]).content), file_type="stl")
assert solid.is_watertight and not open_stl.is_watertight and len(solid.faces) > 2 * len(open_stl.faces)
pipeline.STL_MAX = 100
for full in (False, True):
    small = trimesh.load(generate_relief("out/p_rgb.png", "out/engine", ReliefParams(stl_full=full, out_size="2k", **kw))["stl"])
    assert len(small.vertices) == 100 * 75 and abs(np.ptp(small.bounds[:, 0]) - W * 0.1) < 0.5, len(small.vertices)
print("11 STL ok")
pipeline.STL_MAX = 2048

# 12. the settings that are on by default: a small picture comes out twice as large and with bolder small shapes, the
#     plate and the STL keep their size, and switched off everything is as read
assert pipeline.ReliefParams().deepen > 0 and pipeline.ReliefParams().clean_outline
pic = rp.open_picture("out/p_alpha.png")
twice = rp.enlarge(pic)
assert twice.grey.shape == (2 * H, 2 * W) and twice.alpha.shape == twice.rgb.shape[:2] and twice.scale == 2
assert twice.grey.dtype == np.float32 and 0 <= twice.grey.min() and twice.grey.max() <= 1 and twice.rgb.dtype == np.uint8
assert rp.small_size(twice) == rp.small_size(pic) == f"{W} × {H}", "the hint names the size of the file"
large = rp.Picture(np.zeros((1200, 2048, 3), np.uint8), np.zeros((1200, 2048), np.float32))
middle = rp.Picture(np.zeros((900, 1800, 3), np.uint8), np.zeros((900, 1800), np.float32))
assert rp.enlarge(large) is large and rp.enlarge(middle).grey.shape == (1536, 3072)
on = generate_relief("out/p_rgb.png", "out/engine", pipeline.ReliefParams(**kw))
hm = cv2.imread(on["heightmap"], -1)
assert hm.shape == (2 * H, 2 * W) and abs(Image.open(on["heightmap"]).info["dpi"][0] - 508) < 1, "same mm, twice the pixels"
stl = trimesh.load(on["stl"])
assert len(stl.vertices) == H * W and np.allclose(np.ptp(stl.bounds, axis=0)[:2], np.ptp(open_stl.bounds, axis=0)[:2], atol=0.2)
print("12 clean outline ok")
print("ALL RELIEF PICTURE TESTS PASSED")
