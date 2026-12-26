# Feature playbook

How to add or change a feature. Read this before writing a new `features/<name>.py`.
Companion docs: [BACKEND_RUNTIME.md](BACKEND_RUNTIME.md) (job flow, VRAM, progress, lite mode), [FRONTEND.md](FRONTEND.md) (UI touchpoints), [KNOWN_ISSUES.md](KNOWN_ISSUES.md) (traps), [ARCHITECTURE.md](ARCHITECTURE.md) (code map).

## 0. Decide the feature type first

| Type | Runs where | Copy this template | Example features |
|---|---|---|---|
| **Local CPU** (numpy/OpenCV/trimesh) | in-process | §2 local template | `mesh_relief` |
| **Local GPU** (torch model in `models.py`) | in-process | §2 local template + §5 loader | `face_restore`, `cutout`, `depthmap` |
| **ComfyUI** (one hand-built graph) | ComfyUI on :8188 | §3 comfy template | `upscale`, `relight`, `text2img` |
| **Mixed** (local stage, then ComfyUI) | subprocess + ComfyUI | read `features/relief_ai.py` | `relief_ai`, `portrait` |
| **Isolated env** (model needs other torch/transformers pins) | subprocess in its own venv under the repo | read `features/image_to_svg.py` + `svg_worker.py` + `svg/setup_env.bat` | `image2svg` |
| **Chain** (run another feature at the end) | either | §4.6 chaining | `image_edit` → `clarity` |

## 1. Touchpoint checklist

Tick every row that applies. Rows marked **always** are needed for every feature.

| # | File | Change | When |
|---|---|---|---|
| 1 | `features/<name>.py` | `Feature` subclass | always |
| 2 | `features/__init__.py` | import + `register(...)`. **Registration order is the UI rail order**; the first one is the default tab | always |
| 3 | `server.py` `_model_label` | add a branch by `feat.id` so history/meta shows the right model. Without it, comfy features show "Krea-2-Turbo Q4_K_M" and local features show `""` | always (for correct meta) |
| 4 | `comfy_manager.py` | new `*_MODELS` dict, merge it into `_download` `all_models`, add a `status()` key | comfy feature with new weights |
| 5 | `comfy_manager.py` | `*_GIT` const, clone block in `_install`, flag in `_nodes_status()` | comfy feature with a new custom node |
| 6 | `web/src/api.ts` `ComfyStatus` | add the new `status()` key to the type | if row 4 or 5 |
| 7 | `web/src/App.tsx` `comfyReady` | add a branch by feature id checking your node flag + model group. **Without it the feature is gated on the full Krea core (~11.7 GB)** | if row 4 or 5 |
| 8 | `web/src/panels.tsx` `ComfyWizard` | matching `isX` flag, models, `nodeKey`, step labels/sizes. Must agree with row 7 | if row 4 or 5 |
| 9 | `web/src/Results.tsx` `compareArt` id list | add the id for a before/after slider (hides every other artifact) | image → image features |
| 10 | `web/src/Results.tsx` `ARTLABEL` | pretty label for a new artifact key | new artifact keys (optional) |
| 11 | `web/src/Results.tsx` grid id list | 2-column layout | multi-artifact features (optional) |
| 12 | `web/src/icons.tsx` `STROKE` | new SVG path, 24×24, Lucide style | only if no existing icon fits (§4.8) |
| 13 | `models.py` | `@lru_cache(maxsize=1)` loader **and** add it to the `unload_all()` tuple | local GPU feature with a new model |
| 14 | `backends.py` | method on both `FullBackend` and `LiteBackend` (cheap CPU stub) | only if the relief pipeline needs it |
| 15 | `test_<name>.py` | schema/coerce/run smoke test (§6) | always |
| 16 | `docs/ARCHITECTURE.md` | §6 feature catalog row; §7 models; §5 if a route was added | always |
| 17 | `web/` | `npm run build`, commit `web/dist/` with the source | if any `web/src` file changed |

**A local feature with only number/bool/select/text params needs rows 1–3, 15, 16 and zero frontend changes.**

## 2. Local feature template

Based on `features/face_restore.py`, corrected to return the `image` key.

```python
"""features/my_feature.py — one-line purpose."""
from pathlib import Path
from PIL import Image
from .base import Feature, ParamSpec


class MyFeature(Feature):
    id = "my_feature"                 # URL + registry key; snake_case, never rename once shipped
    name = "My Feature"               # rail tooltip + header
    description = "What it does, in one sentence."
    inputs = ["image"]                # [] | ["image"] | ["image","image2"] | ["mesh"] | ["audio"]
    input_labels = {}                 # {"image": "Room photo", "image2": "Design"} for 2-image features
    engine = "local"                  # must agree with needs_comfy
    needs_comfy = False
    icon = "sparkle"                  # any name in web/src/icons.tsx STROKE
    est_runtime = "~3–15 s"
    vram = "~2 GB"                    # or "CPU only"
    output_kinds = ["Image PNG"]      # human labels, shown on the idle screen
    guide = []                        # optional [{"h": "Heading", "b": "Body"}] → "How it works" panel
    params = [
        ParamSpec("strength", "number", 0.5, "Strength", 0.0, 1.0, 0.05,
                  help="Shown under the control."),
        ParamSpec("mode", "select", "fast", "Mode", control="seg",
                  choices=[{"value": "fast", "label": "Fast"}, {"value": "best", "label": "Best"}]),
        ParamSpec("seed", "number", 0, "Seed", 0, 2_147_483_647, 1,
                  control="stepper", group="advanced", help="0 = random each run."),
    ]

    def run(self, inputs, params, out_dir):
        img = Image.open(inputs["image"]).convert("RGB")
        try:
            import models                      # torch import stays INSIDE run (Mac has no torch)
            rgb = models.my_model(img, strength=float(params["strength"]))
        except ImportError as e:
            raise RuntimeError(f"My Feature needs the GPU box ({e}).")
        out = Path(out_dir) / "my_feature.png"  # flat in out_dir, unique basename
        Image.fromarray(rgb).save(out)
        return {"image": str(out)}              # "image" key → thumbnail + dimensions in meta
```

For a feature that uses the relief backends (works in lite mode on the Mac), copy `features/cutout.py`: it calls `backends.get_backend("auto")`.

## 3. ComfyUI feature template

Based on `features/upscale.py` (smallest) with the seed/resize pattern from `features/relight.py`.

```python
"""features/my_comfy.py"""
import random
from pathlib import Path
from PIL import Image
from .base import Feature, ParamSpec
from ._comfy import ComfyUIClient

_MODEL = "my_model.safetensors"      # basename as it sits in COMFY_DIR/models/<subdir>/


def _build_graph(image_name, prompt, seed, steps):
    """Pure function: API-format graph. Ids are strings, local to this graph."""
    return {
        "1": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        # ... loader / encode / KSampler nodes, referencing ["<id>", <output_index>] ...
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "mycomfy/m", "images": ["8", 0]}},
    }


class MyComfyFeature(Feature):
    id = "my_comfy"
    name = "My Comfy Feature"
    description = "..."
    inputs = ["image"]
    engine = "comfy"
    needs_comfy = True                # server frees local models + starts ComfyUI before run()
    icon = "image"
    est_runtime = "~10–40 s"
    vram = "~4–6 GB"
    output_kinds = ["Image PNG"]
    params = [
        ParamSpec("prompt", "text", "", "Prompt", placeholder="Describe the result…"),
        ParamSpec("steps", "number", 20, "Steps", 4, 50, 1, group="advanced"),
        ParamSpec("seed", "number", 0, "Seed", 0, 2_147_483_647, 1,
                  control="stepper", group="advanced", help="0 = random each run."),
    ]

    def run(self, inputs, params, out_dir):
        out_dir = Path(out_dir)
        # 1. pre-flight checks BEFORE any upload/VRAM work; raise actionable RuntimeError
        # 2. resize: SD1.5 ≤1024 px, multiple of 8; Krea multiple of 16
        img = Image.open(inputs["image"]).convert("RGB")
        img.thumbnail((1024, 1024))
        img = img.resize((img.width // 8 * 8, img.height // 8 * 8))
        src = out_dir / "my_comfy_input.png"; img.save(src)

        seed = int(params.get("seed") or 0) or random.randint(1, 2_147_483_647)
        params["seed"] = seed          # write back so job.json records the real seed

        client = ComfyUIClient()
        client.free()                  # only if a previous graph may hold other big weights
        name = client.upload_image(str(src))
        graph = _build_graph(name, params["prompt"], seed, int(params["steps"]))
        out = out_dir / "my_comfy.png"
        out.write_bytes(client.generate(graph, label="my_comfy", max_wait=600))
        return {"image": str(out)}
```

- Files rather than images (GLB etc.): `client.generate_file(graph, exts=(".glb",), max_wait=1800)`.
- Multi-pass jobs: pass `total_steps=` to `generate` so the progress bar fills cumulatively (see `clarity.py`).
- User LoRAs: a param named exactly `loras` (`ParamSpec("loras", "lora", [], "LoRAs", control="lora")`), then
  `graph[SAMPLER]["inputs"]["model"] = _lora.model_ref_with_loras(graph, base_model_ref, params.get("loras"))`.
  LoRA nodes get ids `lora0, lora1…`.
- On-demand weight fetch inside `run`: copy `comfy_manager.ensure_upscaler`.

### 3.1 Graph id conventions (reuse when extending a family)

- **Krea** (text2img, img2img): `16` UnetLoaderGGUF, `18` CLIPLoader(krea2), `4` VAELoader, `6` positive, `8` negative/zero-out, `10` EmptyLatentImage, `11` LoadImage, `12` VAEEncode, `2` KSampler, `3` VAEDecode, `22` SaveImage; style mode `20`, `21`.
- **Qwen-Edit** (image_edit, room_mockup, apply_texture, relief_ai): `1` unet, `2` clip, `3` vae, `4` ModelSamplingAuraFlow, `6` Lightning LoRA (inserted later), `7` LoadImage, `8` FluxKontextImageScale, `9` VAEEncode, `10`/`11` text encode +/-, `12` KSampler (inserted last), `13` VAEDecode, `14` SaveImage, `15` second LoadImage. Model constants `_UNET, _CLIP, _VAE, _LIGHTNING` live in `image_edit.py` and are imported by the others; changing them changes all four features.
- **IC-Light** (relight) `1`–`10`; **upscale** `1`–`4`; **clarity** builds ids with an `add()` counter.
- `SaveImage.filename_prefix` = `"<subdir>/<letter>"`.

### 3.2 Adding ComfyUI weights and nodes (`comfy_manager.py`)

1. `MY_MODELS = {"My group · label (~2 GB)": (hf_repo, path_in_repo, subdir_under_models)}` next to the other `*_MODELS` dicts. Only the basename lands in `COMFY_DIR/models/<subdir>/`.
2. Merge into `_download`'s `all_models`.
3. `status()`: `"my_models": {label: _path_ok(_dest(sub, p)) for label, (_, p, sub) in MY_MODELS.items()}`.
4. Do **not** add to `MODELS` (that is the Krea engine gate).
5. New node: `MY_GIT` const, `git clone --depth 1` block in `_install` (plus `pip install -r requirements.txt`), flag in `_nodes_status()`. Nodes load at ComfyUI boot; `_install` restarts it.
6. Add-on installable after the engine is "ready": copy `install_krea2_edit_async` + its `/api/comfy/install-krea2-edit` route + `api.ts` wrapper.
7. Then frontend rows 6–8 of §1.

## 4. Conventions

### 4.1 Params (`features/base.py` `ParamSpec`)
- Positional order: `name, type, default, label, min, max, step`, then keywords `choices, control, group, help, suffix, placeholder, depends_on`.
- A choice may carry `"desc"` (`{"value", "label", "desc"}`): the UI shows one line per option under the control. Use it when the user must know what each option is for (e.g. image2svg `style`, `background`).
- Long local work should be cancellable: register `relief_progress.on_cancel(fn)` (e.g. `proc.kill`) and/or poll `relief_progress.cancelled()`, then raise `RuntimeError("Cancelled.")`.
- `type`: `number | bool | select | text | lora`. Default `control`: number→`slider`, bool→`switch`, select→`select`, text→`textarea`.
- `control` values the UI renders: `slider, stepper, seg, select, switch, textarea, lora`. **Any other value renders a label with no input.**
- `stepper` always gets a "Randomize" button: use it for seeds only.
- `group`: `basic` or `advanced` only. Anything else is never rendered.
- `depends_on={"param": "mode", "value": "clone"}`: shown only when that param strictly equals that value (or one of them: `"value": ["a", "b"]`) and that param is itself visible. Add `"or": {"param": …, "value": …}` for a second condition that shows it too.
- `suffix` shows only on slider/stepper value badges; `placeholder` only on textarea.
- `coerce()` output: numbers are **floats** (cast with `int()`), clamped to min/max; bool strings parsed; a select value outside `choices` → default; unknown keys dropped; other types pass through.
- `coerce` runs outside the server's try block: a bad value gives a plain-text 500. Validate in `run()` and raise `ValueError("…")` for user mistakes.

### 4.2 Inputs
- The first upload is stored at `inputs[feat.inputs[0]]` and also aliased to `inputs["image"]`. The second upload is always `inputs["image2"]`.
- Values are file paths (str). Open images with `Image.open(p).convert("RGB")`.
- Two-image features still check `if not inputs.get("image2"): raise RuntimeError("X needs BOTH images — …")`.
- `["mesh"]` accepts `.obj .stl .glb .gltf .ply .off .3mf`. `["audio"]` shows an optional uploader that never blocks Generate and hides when a `mode` param is `design` or `preset`.
- `inputs = []` → no upload (text-only features).

### 4.3 Outputs
- Return `{key: str(path)}`. Every file **directly in `out_dir`** (URLs use the basename only), with a unique basename (chained features share `out_dir`). Name files after the feature: `my_feature.png`.
- Put the main image under `image` (or `heightmap`): it drives the job thumbnail and `meta.dimensions`.
- The UI picks the viewer from the **file extension**: `.glb/.gltf` → 3D viewer; png/jpg/jpeg/webp → image; wav/mp3/flac/ogg/m4a → audio player; everything else → download card.
- Keys in use: `image`, `heightmap, stl, preview3d, relief_heat, heat3d`, `relit`, `depth_16bit, depth_preview, depth_heat, normal`, `cutout, mask`, `restored`, `depth_map, relief_16bit`, `model_glb, model_obj, model_stl, model_ply`, `audio`.
- Intermediate files (resized inputs) are saved into `out_dir` too. That's fine; they're downloadable but not listed unless returned.

### 4.4 Errors
- Partial success beats failure: if you can still return something useful, return it and set `params["_notice"]` to explain what is missing (see `image_to_svg.py`).
- Raise `RuntimeError` with one actionable sentence naming the tab/button to use ("open the Relief tab and click Download models"). The UI shows `"<Type>: <msg> · File …"`.
- ComfyUI errors arrive as `ComfyUIError` (subclass of `RuntimeError`).
- Optional sub-steps: `try/except` and `print("[my_feature] … skipped")`, don't fail the job.

### 4.5 Progress
- ComfyUI features: automatic inside `client.generate`.
- Local features with phases: `relief_progress.start([...], tiles_total=N)` → `tick_tile()` → `phase(i)` → `stop()` in `finally`. With `tiles_total=0` the bar jumps to 80% at once. Details in [BACKEND_RUNTIME.md §4](BACKEND_RUNTIME.md).
- Don't call `pipeline.generate_relief` inside your own `relief_progress.start`; it resets the state.

### 4.6 Chaining another feature
```python
from .clarity import ClarityFeature          # lazy import inside run()
cf = ClarityFeature()
return cf.run({"image": str(out)}, cf.coerce({"creativity": 0.2}), out_dir)   # replace result
# or merge: return {**arts, **cf.run(...)}
```
`cf.coerce({})` gives clarity's "Balanced" preset (server defaults == UI preset). To reuse only a graph, import the builder: `from .upscale import _build_graph`.

### 4.7 VRAM (12 GB RTX 3060)
Rules are in [BACKEND_RUNTIME.md §2](BACKEND_RUNTIME.md). Short version: lazy torch imports; every loader in `unload_all()`; local GPU features call `ComfyUIClient().free()` first; heavy local stages before a ComfyUI stage go in a subprocess (`depth_worker.py` pattern); the chat LLM may still be loaded.

### 4.8 Icons
Names in use: `box, portrait, scissors, layers, mountain, face, mesh, cube, text, image, pencil, frame, texture, upscale, sparkle, sun, speech`. Also available: `relief, waveform, mic, chat, brain, sliders, panel, layers, shuffle, download, upload, clock, check, warning`. An unknown name falls back to `cube`.

## 5. Adding a local model (`models.py`)

```python
@functools.lru_cache(maxsize=1)
def _my_model():
    from transformers import AutoModel            # lazy import
    return AutoModel.from_pretrained("org/repo").to(DEVICE).eval()

def my_model(image, strength=0.5) -> np.ndarray:
    model = _my_model()
    with torch.inference_mode():
        ...
    return out_uint8_rgb
```
- Add `_my_model` to the tuple in `unload_all()`, or it's never freed.
- Weights download silently on first use into the HF cache; `model_manager.status()` won't show them. Don't add to `CORE_REPOS` (it changes the lite→full gate on existing boxes).

## 6. Test template (`test_<id>.py`, plain assert script, run from repo root)

```python
import os; os.environ.setdefault("RELIEF_BACKEND", "lite")
from pathlib import Path
import numpy as np, cv2
from PIL import Image
from features import REGISTRY

feat = REGISTRY["my_feature"]
sch = feat.schema(); assert sch["id"] == "my_feature"
p = feat.coerce({"strength": 99, "mode": "bogus"})
assert p["strength"] == 1.0 and p["mode"] == "fast"

out = Path("out/my_feature"); out.mkdir(parents=True, exist_ok=True)   # out/ is git-ignored
img = np.full((128, 128), 40, np.uint8); cv2.circle(img, (64, 64), 40, 210, -1)
src = out / "src.png"; Image.fromarray(img).convert("RGB").save(src)

GPU_ONLY = False          # True if run() needs torch models or ComfyUI
import model_manager
if not GPU_ONLY or (feat.engine == "local" and model_manager.models_present()):
    res = feat.run({"image": str(src)}, p, out)
    for k, v in res.items():
        assert Path(v).exists() and Path(v).parent == out, k
print("OK")
```
- On the Mac, test schema + coerce always, and `run()` only for CPU paths. ComfyUI and GPU paths are verified on the box.
- HTTP check: `curl -F file=@x.png -F 'params={}' http://127.0.0.1:8000/api/features/<id>/run`, then inspect `data/jobs/<job>/job.json`.

## 7. Done checklist

- [ ] `python -c "import features"` works on the Mac (no top-level torch import).
- [ ] `RELIEF_BACKEND=lite python test_geom.py`, `python test_pipeline.py`, new test pass.
- [ ] `_model_label` branch added; `engine` and `needs_comfy` agree.
- [ ] Artifacts flat in `out_dir`, main one under `image`/`heightmap`, seed written back.
- [ ] Comfy feature: `comfyReady` + `ComfyWizard` + `ComfyStatus` updated, or it's deliberately gated on Krea.
- [ ] Any `web/src` change: `cd web && npx tsc --noEmit -p . && npm run build`, commit `web/dist`.
- [ ] `docs/ARCHITECTURE.md` §6/§7 updated.
- [ ] GPU/ComfyUI behaviour verified on the Windows box (`F:\relief`, `start.bat`).
