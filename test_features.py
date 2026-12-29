"""test_features.py: the list of tools and the contract of each. CPU, no models, no ComfyUI.
Run: RELIEF_BACKEND=lite python test_features.py"""
import os

os.environ.setdefault("RELIEF_BACKEND", "lite")
os.environ["RELIEF_OUT_ROOT"], os.environ["RELIEF_LOG_FILE"] = "out/jobs", "out/server.log"      # not the app's own history and log
from pathlib import Path

import cv2
import numpy as np
import trimesh
from PIL import Image

import comfy_manager
import features.upscale as up
import server
from features import REGISTRY

# 1. one tool per job; the first one is the start page
assert list(REGISTRY) == ["relief", "mesh_relief", "cutout", "face_restore", "upscale", "image_edit", "text2img", "image3d",
                          "image2svg", "room_mockup", "apply_texture", "text2speech"]
for feat in REGISTRY.values():
    schema, names = feat.schema(), {p.name: p for p in feat.params}
    assert schema["id"] == feat.id and len(names) == len(feat.params), feat.id
    given = feat.coerce({})
    assert set(given) == set(names)
    assert bool(server._model_label(feat, given)) == (feat.id != "mesh_relief"), feat.id
    for p in feat.params:                       # a misspelt value would hide a setting for good
        if p.type == "select":
            assert p.default in [c["value"] if isinstance(c, dict) else c for c in p.choices], (feat.id, p.name)
        if p.depends_on and names[p.depends_on["param"]].type == "select":
            want, choices = p.depends_on["value"], names[p.depends_on["param"]].choices
            assert set(want if isinstance(want, list) else [want]) <= {c["value"] if isinstance(c, dict) else c for c in choices}, (feat.id, p.name)
print("1 tools ok")

# 2. coercion: clamps, fills defaults, reads string bools, and forgets settings of removed models
feat = REGISTRY["relief"]
p = feat.coerce({"relief_depth_mm": 999, "stl_full": "true", "mode": "photo", "clay_model": "v2l", "depth_model": "sapiens"})
assert p["relief_depth_mm"] == 20.0 and p["stl_full"] is True and p["mode"] == "clay"
assert "clay_model" not in p and "depth_model" not in p
print("2 settings ok")

# 3. relief and 3D model to relief, the whole way
img = np.full((160, 160), 40, np.uint8)
cv2.circle(img, (80, 80), 55, 210, -1)
out = Path("out/features")
out.mkdir(parents=True, exist_ok=True)
Image.fromarray(img).convert("RGB").save(out / "src.png")
trimesh.creation.icosphere(subdivisions=3).export(out / "ball.stl")
for fid, source, given in (("relief", "src.png", {}), ("relief", "src.png", {"mode": "photo_relief"}), ("mesh_relief", "ball.stl", {"resolution": 256})):
    feat = REGISTRY[fid]
    res = feat.run({"image": str(out / source)}, feat.coerce(given), out)
    assert np.asarray(Image.open(res["heightmap"])).dtype == np.uint16 and len(trimesh.load(res["stl"]).faces) > 1000, fid
cut = REGISTRY["cutout"].run({"image": str(out / "src.png")}, REGISTRY["cutout"].coerce({}), out)
assert Image.open(cut["cutout"]).mode == "RGBA"
print("3 local tools ok")


# 4. Enlarge: both ways, and as the last step of other tools. Only models that the setup downloads are used
class Comfy:
    graphs = []

    def upload_image(self, path):
        assert os.path.exists(path)
        return "in.png"

    def free(self):
        pass

    def generate(self, graph, **kw):
        self.graphs.append(graph)
        return open(out / "src.png", "rb").read()


files = {path.rsplit("/", 1)[-1] for part in (comfy_manager.MODELS, comfy_manager.CLARITY_MODELS, comfy_manager.QWEN_EDIT_MODELS,
                                              comfy_manager.HUNYUAN3D_MODELS) for _, path, _ in part.values()}
used = lambda g: {v for n in g.values() for v in n["inputs"].values() if isinstance(v, str) and v.endswith((".pth", ".safetensors", ".gguf"))}
kinds = lambda g: [n["class_type"] for n in g.values()]
import features.apply_texture as at
import features.image_edit as ie
import features.room_mockup as rm
import features.text2img as ti

for module in (up, at, ie, rm, ti):
    module.ComfyUIClient = Comfy


def run(fid, **given):
    Comfy.graphs = []
    feat, pic = REGISTRY[fid], str(out / "src.png")
    res = feat.run({"image": pic, "image2": pic}, feat.coerce(given), out)
    assert os.path.exists(res["image"])
    assert all(used(g) and used(g) <= files for g in Comfy.graphs), [used(g) - files for g in Comfy.graphs]
    return Comfy.graphs


g, = run("upscale")
assert "ImageUpscaleWithModel" in kinds(g) and "KSampler" not in kinds(g) and "UltimateSDUpscale" not in kinds(g)
for lora in ("more_details.safetensors", "add_detail.safetensors", "none", "detail_slider_v4.safetensors"):      # the last one is gone
    g, = run("upscale", mode="detail", detail_lora=lora, scale=4)
    assert kinds(g).count("UltimateSDUpscale") == 2 and "ControlNetApplyAdvanced" in kinds(g)
    assert ("LoraLoader" in kinds(g)) == (lora != "none")
for fid, given in (("image_edit", {"preset": "evenlight"}), ("room_mockup", {"cutout_design": False}), ("apply_texture", {})):
    assert len(run(fid, clarity_upscale=False, **given)) == 1
    first, last = run(fid, clarity_upscale=True, **given)
    assert "UltimateSDUpscale" in kinds(last), fid
g, = run("image_edit", preset="evenlight", clarity_upscale=False)
assert any("shadows" in str(n["inputs"].get("prompt")) for n in g.values())
run("text2img", prompt="a lion", quant="Q6_K")                       # a size that was never downloaded is ignored
print("4 picture tools ok")
print("ALL FEATURE TESTS PASSED")
