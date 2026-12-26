"""test_relief_photo.py: Photo mode of the relief engine (relief_photo + pipeline mode="photo_relief"). CPU, no models.
Run: python test_relief_photo.py"""
import json
import os

os.environ["RELIEF_BACKEND"] = "lite"
os.environ["RELIEF_OUT_ROOT"], os.environ["RELIEF_LOG_FILE"] = "out/jobs", "out/server.log"      # not the app's own history and log
import cv2
import numpy as np
from PIL import Image

import backends
import pipeline
import relief_photo as ph
import relief_picture as rp
from pipeline import ReliefParams, clay_retune, generate_relief

os.makedirs("out", exist_ok=True)
H, W = 900, 1100
yy, xx = np.mgrid[:H, :W].astype(np.float32)
disc = lambda x, y, r: np.clip(r + 0.5 - np.hypot(xx - x, yy - y), 0, 1)
head, leaf, shadow = disc(450, 450, 260), disc(880, 450, 90), disc(450, 800, 60)
dome = np.sqrt(np.maximum(0, 1 - ((xx - 450) ** 2 + (yy - 450) ** 2) / 260 ** 2))
heights = 40 + 100 * (0.3 + 0.7 * dome) * head + 35 * leaf                     # its own scale, the ground at 40
rng = np.random.default_rng(0)
stripes = 0.04 * np.sin(xx / 2.5) * head
colour = np.dstack([0.25 + 0.5 * head + stripes, 0.45 + 0.2 * head + stripes, 0.25 + 0.1 * head + stripes])
colour = colour * (1 - leaf[..., None]) + np.array([0.7, 0.8, 0.2]) * leaf[..., None]
colour *= 1 - 0.7 * shadow[..., None]
rgb = np.clip(colour * 255 + rng.normal(0, 1, colour.shape), 0, 255).astype(np.uint8)
Image.fromarray(rgb).save("out/photo.png")
pic = rp.open_picture("out/photo.png")

# 1. cut-out: the AI mask knows the head only. The leaf stands up and comes back, the shadow lies flat and stays out
sil, info = ph.cut_out(pic, heights, "auto", lambda: head)
assert info == {"full_bleed": False, "source": "ai_mask"} and sil.shape == (H, W)
assert sil[450, 450] == 1 and sil[450, 880] > 0.95 and sil[800, 450] < 0.02 and sil[50, 50] == 0, (sil[450, 880], sil[800, 450])
assert np.abs(sil - np.maximum(head, leaf)).mean() < 0.01
only, _ = ph.cut_out(pic, 40 + 100 * dome * head, "auto", lambda: head)        # the leaf is flat paint here
assert only[450, 880] < 0.02
print("1 cut-out ok")

# 2. a photo that is relief all over is kept whole, on request always; an empty or full mask cuts nothing
waves = 50 + 30 * np.sin(xx / 60) * np.sin(yy / 60)
for args in ((waves, "auto", lambda: head), (heights, "keep", lambda: head), (heights, "auto", lambda: head * 0),
             (heights, "auto", lambda: np.ones((H, W)))):
    s, i = ph.cut_out(pic, *args)
    assert i["full_bleed"] and s.min() == 1
assert not ph.cut_out(pic, waves, "remove", lambda: head)[1]["full_bleed"]
print("2 whole photo ok")

# 3. transparent file: its own cut-out counts, the AI one is not asked
clear = np.dstack([rgb, np.round(head * 255).astype(np.uint8)])
Image.fromarray(clear).save("out/photo_alpha.png")
s, i = ph.cut_out(rp.open_picture("out/photo_alpha.png"), heights, "auto", lambda: 1 / 0)
assert i["source"] == "alpha" and s[450, 880] == 0
print("3 transparency ok")

# 4. reading: plate 0, shape between PLATE and 1, fine part small and without the big form, sizes as in relief_net
got = ph.read(pic, lambda x: cv2.resize(heights, (770, 630)), lambda g, s: (dome + stripes) * s, "auto", lambda: head)
raw, fine, s = got["raw"], got["fine"], got["sil"]
assert raw.shape == fine.shape == s.shape == (H, W) and raw.dtype == fine.dtype == np.float32
assert raw[s == 0].max() == 0 and 0.98 < raw.max() <= 1 and abs(raw[s > 0.9].min() - ph.PLATE) < 0.05
assert np.abs(fine).max() <= ph.FINE_MAX and np.abs(fine[400:500, 400:500]).max() > 0.02 and abs(fine[350:550, 350:550].mean()) < 0.01
small = ph.read(rp.Picture(rgb[::3, ::3], pic.grey[::3, ::3]), lambda x: heights, None, "keep")
assert max(small["raw"].shape) == ph.WORK[0] and not small["fine"].any()
assert np.array_equal(ph.with_detail(raw, fine, s, 0), raw)
a, b = (np.abs(ph.with_detail(raw, fine, s, k) - raw)[s > 0.9].mean() for k in (0.5, 1.0))
assert 0 < a < b and ph.with_detail(raw, fine, s, 1.0)[s == 0].max() == 0
print("4 reading ok")


# 5. pipeline: the models run once, the sliders work live, missing parts are told
class Photo(backends.LiteBackend):
    name, net, calls = "full", True, []

    def has_relief_net(self):
        return self.net

    def photo_relief(self, x):
        self.calls.append("shape")
        return heights

    def relief_height(self, grey, sil, hint=-1.0):
        self.calls.append("fine")
        return (dome + stripes) * sil

    def remove_background(self, image, model=None):
        self.calls.append("mask")
        return head


real = backends.get_backend
backends.get_backend = lambda name=None: Photo()
pipeline._RAW_CACHE.clear()
kw = dict(mode="photo_relief", clay_model="v2l", colormap="off")                # a left-over engine choice does not matter
params = ReliefParams(**kw)
arts = generate_relief("out/photo.png", "out/photo_job", params)
hm = cv2.imread(arts["heightmap"], -1)
assert hm.dtype == np.uint16 and hm.shape == (H, W) and hm[10, 10] == 0 and hm.max() > 64000 and params.notes == []
assert {"relief3d", "shaded", "stl"} <= set(arts)
assert set(clay_retune("out/photo.png", "out/photo_job", ReliefParams(photo_detail=1.0, **kw))) == {"shaded", "relief3d"}
sharp, soft = (cv2.imread(clay_retune("out/photo.png", "out/photo_job", ReliefParams(photo_detail=d, clay_smooth=0, **kw),
                                      final=True)["heightmap"], -1).astype(int) for d in (1.0, 0.0))
assert np.abs(sharp - soft).max() > 300
assert sorted(Photo.calls) == ["fine", "mask", "shape"], Photo.calls
generate_relief("out/photo.png", "out/photo_job", ReliefParams(mode="clay", colormap="off"))
assert len(Photo.calls) == 4, "Clay and Photo results must not share the cache"
Photo.net = False
params = ReliefParams(**kw)
generate_relief("out/photo.png", "out/photo_job", params)
assert len(params.notes) == 1 and "finest details" in params.notes[0] and params.mode == "photo_relief"
backends.get_backend = real
print("5 pipeline ok")

# 6. settings and HTTP: the right sliders, the model label, live and final retune
from features.relief import ReliefFeature

names = {q.name: q for q in ReliefFeature.params}


def shown(name, **set_to):
    """The rule of Controls.tsx `visible`."""
    value = lambda n: set_to.get(n, names[n].default)

    def holds(c):
        if c.get("or") and holds(c["or"]):
            return True
        want = c["value"] if isinstance(c["value"], list) else [c["value"]]
        return shown(c["param"], **set_to) and value(c["param"]) in want
    return not names[name].depends_on or holds(names[name].depends_on)


for old in ("relief", "v2l"):
    now = dict(mode="photo_relief", clay_model=old)
    assert all(shown(n, **now) for n in ("photo_detail", "flat_areas", "clay_detail", "clay_smooth", "groove", "clay_base",
                                         "low_relief", "background", "ft_contrast")), old
    assert not any(shown(n, **now) for n in ("clay_model", "clay_tiles", "clay_mix", "clay_res", "picture_kind", "depth_model"))
assert shown("groove", mode="clay") and not shown("photo_detail", mode="clay") and not shown("groove", mode="clay", clay_model="v2l")
assert shown("tile_detail", mode="photo") and not shown("groove", mode="photo") and not shown("photo_detail", mode="photo")

from fastapi.testclient import TestClient
import server

c = TestClient(server.app)
r = c.post("/api/features/relief/run", files={"file": ("photo.png", open("out/photo.png", "rb").read(), "image/png")},
           data={"params": json.dumps({"mode": "photo_relief"})})
assert r.status_code == 200, r.text
rec = r.json()
assert "Depthue" in rec["meta"]["model"] and "Do not carve it" in rec["meta"]["notice"] and "relief3d" in rec["artifacts"], rec["meta"]
for final in "01":
    r = c.post("/api/relief/retune", data={"job": rec["job"], "params": json.dumps({"photo_detail": 0.9}), "final": final})
    assert r.status_code == 200, r.text
assert r.json()["meta"]["params"]["mode"] == "photo_relief" and r.json()["meta"]["params"]["photo_detail"] == 0.9
print("6 settings and routes ok")
