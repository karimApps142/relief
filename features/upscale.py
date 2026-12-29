"""features/upscale.py: make a picture larger, in one of two ways (both run in ComfyUI).

exact   the 4x-UltraSharp network enlarges about 4 times and invents nothing. Quick.
detail  redraws the picture tile by tile with Stable Diffusion 1.5 (Juggernaut Reborn) while a Tile ControlNet
        holds the structure, so fine detail (skin, hair, fabric, leaves) is invented. The recipe behind
        clarityai.co (philz1337x/clarity-upscaler). `add_detail` does the same for the result of another tool.

How "detail" works: a large source is made smaller first (`source_limit`), the scale is split into passes of at
most 2x, each with Ultimate SD Upscale, a half-tile pass on the last one removes seams, VAE decoding is tiled and
the output is limited to _MAX_OUTPUT_PX. Creativity = denoise, Resemblance = ControlNet strength, HDR = cfg.

Files on the box: comfy_manager.CLARITY_MODELS, the ComfyUI_UltimateSDUpscale node, 4x-UltraSharp (picture models).
"""
import random
from pathlib import Path
from PIL import Image

from .base import Feature, ParamSpec
from ._comfy import ComfyUIClient

_UPSCALE_MODEL = "4x-UltraSharp.pth"
_TILE_CONTROLNET = "control_v11f1e_sd15_tile.pth"
_POS_SUFFIX = "masterpiece, best quality, highres, sharp focus, fine detail, intricate texture"
_NEG = "blurry, lowres, low quality, worst quality, jpeg artifacts, oversharpened, noise, deformed"
_MAX_OUTPUT_PX = 8192          # hard cap on the output long edge → bounded VRAM / file size

_CHECKPOINT = "juggernaut_reborn.safetensors"
_LORA_STRENGTH = {"more_details.safetensors": 0.5, "add_detail.safetensors": 0.7}


def _exact_graph(image_name):
    return {
        "1": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "2": {"class_type": "UpscaleModelLoader", "inputs": {"model_name": _UPSCALE_MODEL}},
        "3": {"class_type": "ImageUpscaleWithModel", "inputs": {"upscale_model": ["2", 0], "image": ["1", 0]}},
        "4": {"class_type": "SaveImage", "inputs": {"filename_prefix": "upscale/u", "images": ["3", 0]}},
    }


def _estimate_runs(width, height, passes, tile, seam_fix):
    """Mirror UltimateSDUpscale's tiling to count sampler RUNS (each tile is one KSampler at
    `steps`). Used to predict total sampler steps so the progress bar fills once, cumulatively,
    instead of resetting per tile. Approximate — the cumulative % is capped at 99 until done."""
    import math
    w, h, runs, tiles = float(width), float(height), 0, 1
    for m in passes:
        w *= m; h *= m
        tiles = max(1, math.ceil(w / tile)) * max(1, math.ceil(h / tile))
        runs += tiles
    if seam_fix:
        runs += tiles                  # final-pass half-tile seam sweep ≈ one more tile pass
    return runs


def _calc_passes(scale):
    """Decompose the requested scale into successive ≤2× diffusion passes (the clarity
    recipe): 4×→[2,2], 3×→[2,1.5], 2×→[2], 1.5×→[1.5]. Each pass re-diffuses + re-details,
    which is far cleaner at high scale than one oversized pass."""
    s = float(scale)
    passes = []
    while s > 2.0 + 1e-6:
        passes.append(2.0)
        s /= 2.0
    passes.append(round(s, 4))
    return passes


def _detail_graph(image_name, pos, neg, creativity, resemblance, hdr,
                  passes, steps, seed, tile, detail_lora, detail_strength,
                  final_upscale, seam_fix, clamp_to):
    """Hand-authored API graph with a dynamic node count (multi-pass). Each pass applies the
    Tile ControlNet to its OWN input image (so the per-tile hint stays accurate), then runs
    Ultimate SD Upscale; the next pass chains off its output."""
    g = {}
    n = [0]

    def add(node):
        n[0] += 1
        g[str(n[0])] = node
        return str(n[0])

    ck = add({"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": _CHECKPOINT}})
    img0 = add({"class_type": "LoadImage", "inputs": {"image": image_name}})
    up = add({"class_type": "UpscaleModelLoader", "inputs": {"model_name": _UPSCALE_MODEL}})
    cn = add({"class_type": "ControlNetLoader", "inputs": {"control_net_name": _TILE_CONTROLNET}})

    model_ref, clip_ref = [ck, 0], [ck, 1]
    if detail_lora and detail_lora != "none":               # detail LoRA: extra micro-detail
        lr = add({"class_type": "LoraLoader", "inputs": {
            "model": [ck, 0], "clip": [ck, 1], "lora_name": detail_lora,
            "strength_model": float(detail_strength), "strength_clip": float(detail_strength)}})
        model_ref, clip_ref = [lr, 0], [lr, 1]

    pos_id = add({"class_type": "CLIPTextEncode", "inputs": {"text": pos, "clip": clip_ref}})
    neg_id = add({"class_type": "CLIPTextEncode", "inputs": {"text": neg, "clip": clip_ref}})

    cur, last = [img0, 0], len(passes) - 1
    for i, m in enumerate(passes):
        cna = add({"class_type": "ControlNetApplyAdvanced", "inputs": {
            "positive": [pos_id, 0], "negative": [neg_id, 0], "control_net": [cn, 0],
            "image": cur, "strength": float(resemblance), "start_percent": 0.0, "end_percent": 1.0}})
        sfx = "Half Tile" if (seam_fix and i == last) else "None"   # only seam-fix the final pass
        usdu = add({"class_type": "UltimateSDUpscale", "inputs": {
            "image": cur, "model": model_ref, "positive": [cna, 0], "negative": [cna, 1],
            "vae": [ck, 2], "upscale_by": float(m), "seed": int(seed), "steps": int(steps),
            "cfg": float(hdr), "sampler_name": "dpmpp_3m_sde", "scheduler": "karras",
            "denoise": float(creativity), "upscale_model": [up, 0], "mode_type": "Linear",
            "tile_width": int(tile), "tile_height": int(tile), "mask_blur": 8, "tile_padding": 32,
            "seam_fix_mode": sfx, "seam_fix_denoise": 0.3, "seam_fix_width": 64,
            "seam_fix_mask_blur": 8, "seam_fix_padding": 16, "force_uniform_tiles": True,
            "tiled_decode": True, "batch_size": 1}})        # tiled_decode → VAE never OOMs on big tiles
        cur = [usdu, 0]

    if final_upscale:                                        # closing 4x-UltraSharp crispen pass
        cur = [add({"class_type": "ImageUpscaleWithModel", "inputs": {
            "upscale_model": [up, 0], "image": cur}}), 0]
    if clamp_to:                                             # bound the output long edge
        cur = [add({"class_type": "ImageScale", "inputs": {
            "image": cur, "upscale_method": "lanczos",
            "width": int(clamp_to[0]), "height": int(clamp_to[1]), "crop": "disabled"}}), 0]

    add({"class_type": "SaveImage", "inputs": {"filename_prefix": "clarity/c", "images": cur}})
    return g


# The Preset quick-start values live in the UI (web/src/estimate.ts CLARITY_PRESETS); it fills
# the visible sliders, so the server just reads whatever the sliders hold — no override here.
DETAIL = {"param": "mode", "value": "detail"}


class UpscaleFeature(Feature):
    id = "upscale"
    name = "Enlarge"
    description = "Makes a picture larger: true to the original, or with new fine detail."
    needs_comfy = True
    engine = "comfy"
    icon = "upscale"
    est_runtime = "~5 s – 3 min"
    vram = "~2–8 GB"
    output_kinds = ["Image PNG"]
    inputs = ["image"]
    guide = [
        {"h": "Which way?",
         "b": "True to original: about 4 times larger, nothing is invented. Add detail: redraws the picture and "
              "invents skin, hair, fabric or leaves, so small things can change."},
        {"h": "More detail",
         "b": "Raise Creativity to 0.45 to 0.6 (above 0.65 faces change). Set Detail LoRA to Strong. Raise HDR to "
              "7 or 8. Describe the subject in the prompt."},
        {"h": "For a relief",
         "b": "Keep it moderate: Creativity about 0.4. Invented detail would be carved too."},
    ]
    params = [
        ParamSpec("mode", "select", "exact", "Way", control="seg",
                  choices=[{"value": "exact", "label": "True to original",
                            "desc": "About 4 times larger. Nothing is invented."},
                           {"value": "detail", "label": "Add detail",
                            "desc": "Invents fine detail while enlarging, so small things can change."}]),
        ParamSpec("preset", "select", "balanced", "Preset",
                  depends_on=DETAIL,
                  help="Quick-start — fills the Creativity / Resemblance / HDR sliders below. "
                       "Nudge any slider and this switches to Custom.",
                  choices=[{"value": "subtle", "label": "Subtle (faithful cleanup)"},
                           {"value": "balanced", "label": "Balanced"},
                           {"value": "creative", "label": "Creative (more invention)"},
                           {"value": "max", "label": "Max detail (heavy remaster)"},
                           {"value": "custom", "label": "Custom"}]),
        ParamSpec("prompt", "text", "", "Prompt (optional)",
                  depends_on=DETAIL,
                  placeholder="Describe the subject to steer the detail…",
                  help="Blank works fine — a hint like 'portrait of a woman' sharpens results."),
        ParamSpec("scale", "number", 2, "Scale", 1, 4, 0.5, control="slider", suffix="×",
                  depends_on=DETAIL,
                  help="Diffusion enlargement. Above 2× runs in multiple ≤2× passes for cleaner detail."),
        ParamSpec("final_upscale", "bool", False, "Final 4×-UltraSharp", control="switch",
                  depends_on=DETAIL,
                  help="Run 4×-UltraSharp on the finished image for extra crispness. "
                       "Multiplies the final size by 4 (so Scale 2× → 8× total). On to add it."),
        ParamSpec("creativity", "number", 0.35, "Creativity", 0.1, 1.0, 0.05, control="slider",
                  depends_on=DETAIL,
                  help="Denoise — higher invents more new detail; lower stays faithful to the source."),
        ParamSpec("resemblance", "number", 0.6, "Resemblance", 0.0, 2.0, 0.05, control="slider",
                  depends_on=DETAIL,
                  help="Tile-ControlNet strength — how tightly to keep the original structure. "
                       "Lower lets it drift; higher locks composition."),
        ParamSpec("hdr", "number", 6, "HDR / contrast", 1, 12, 0.5, control="slider", group="advanced",
                  depends_on=DETAIL,
                  help="CFG — higher = punchier contrast & micro-detail; too high looks 'fried'."),
        ParamSpec("detail_lora", "select", "more_details.safetensors", "Detail LoRA", group="advanced",
                  depends_on=DETAIL,
                  help="A small add-on that adds extra fine detail.",
                  choices=[{"value": "more_details.safetensors", "label": "Subtle"},
                           {"value": "add_detail.safetensors", "label": "Strong"},
                           {"value": "none", "label": "None"}]),
        ParamSpec("steps", "number", 18, "Steps", 8, 40, 1, control="slider", group="advanced",
                  depends_on=DETAIL,
                  help="More steps = finer detail, slower."),
        ParamSpec("tile", "select", "1024", "Tile size", control="seg", group="advanced",
                  depends_on=DETAIL,
                  help="Smaller = less VRAM & more fractal detail (more seams); larger = cleaner.",
                  choices=[{"value": "512", "label": "512"}, {"value": "768", "label": "768"},
                           {"value": "1024", "label": "1024"}, {"value": "1280", "label": "1280"}]),
        ParamSpec("seam_fix", "bool", True, "Seam fix", control="switch", group="advanced",
                  depends_on=DETAIL,
                  help="Half-tile pass on the final stage that removes faint tile seams."),
        ParamSpec("source_limit", "number", 1536, "Source limit", 768, 3072, 64, control="slider",
                  depends_on=DETAIL,
                  suffix=" px", group="advanced",
                  help="Big inputs are downscaled to this long edge before detailing — saves VRAM/time; "
                       "the upscale restores size. Raise to keep more of a large source."),
        ParamSpec("seed", "number", 0, "Seed", 0, 2_147_483_647, 1, control="stepper", group="advanced",
                  depends_on=DETAIL,
                  help="0 = random each run."),
    ]

    def run(self, inputs, params, out_dir):
        if params["mode"] == "detail":
            return self._add_detail(inputs["image"], params, Path(out_dir))
        client = ComfyUIClient()
        out = Path(out_dir) / "upscale.png"
        out.write_bytes(client.generate(_exact_graph(client.upload_image(inputs["image"])), label="upscale"))
        return {"image": str(out)}

    def _add_detail(self, image, params, out_dir):
        client = ComfyUIClient()
        # the sliders are authoritative; the UI 'preset' just pre-fills them client-side
        creativity = params["creativity"]
        resemblance = params["resemblance"]
        hdr = params["hdr"]
        detail_lora = params.get("detail_lora", "more_details.safetensors")
        detail_strength = _LORA_STRENGTH.get(detail_lora, 0.6)

        # VRAM/speed safety: detail a sanely-sized source, then upscale back
        src = Image.open(image).convert("RGB")
        limit = int(params.get("source_limit", 1536))
        if max(src.size) > limit:
            f = limit / max(src.size)
            src = src.resize((max(8, round(src.width * f)), max(8, round(src.height * f))), Image.LANCZOS)
        base = out_dir / "clarity_input.png"
        src.save(base)
        name = client.upload_image(str(base))

        scale = float(params["scale"])
        final_up = bool(params.get("final_upscale", False))
        passes = _calc_passes(scale)

        # predict the final long edge → clamp it if Scale × final pass would blow past the cap
        total = scale * (4 if final_up else 1)
        fw, fh = round(src.width * total), round(src.height * total)
        clamp_to = None
        if max(fw, fh) > _MAX_OUTPUT_PX:
            cf = _MAX_OUTPUT_PX / max(fw, fh)
            clamp_to = (max(8, round(fw * cf)), max(8, round(fh * cf)))

        user = (params.get("prompt") or "").strip()
        pos = f"{user}, {_POS_SUFFIX}" if user else _POS_SUFFIX
        seed = int(params.get("seed") or 0) or random.randint(1, 2_147_483_647)

        graph = _detail_graph(name, pos, _NEG, creativity, resemblance, hdr,
                              passes, params["steps"], seed, params["tile"], detail_lora,
                              detail_strength, final_up, bool(params.get("seam_fix", True)), clamp_to)
        # predict total sampler steps (tiles × passes × steps) so progress fills once, not per-tile
        runs = _estimate_runs(src.width, src.height, passes, int(params["tile"]),
                              bool(params.get("seam_fix", True)))
        total_steps = runs * int(params["steps"])

        out = out_dir / "clarity.png"
        out.write_bytes(client.generate(graph, label="clarity", max_wait=1200,
                                        total_steps=total_steps))
        return {"image": str(out)}


def add_detail(image, out_dir, **changes):
    """Finishing step of other tools: the picture 2x larger with added detail (preset Balanced)."""
    tool = UpscaleFeature()
    return tool.run({"image": str(image)}, tool.coerce({**changes, "mode": "detail"}), out_dir)
