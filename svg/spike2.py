"""
svg/spike2.py — second Unlimited-SVG measurement: load ONCE, report weight dtypes and
memory after load, then time generation alone per image.

Why: spike 1 showed a constant 13.6 GB peak on a 12 GB card (= 3.35B params x 4 bytes,
i.e. float32 weights spilling into system RAM?). This finds out.

    python spike2.py <asis|bf16> <results_dir> <image> [<image> ...]

asis = load exactly like upstream infer_hf.py; bf16 = additionally force every
parameter/buffer to bfloat16 before moving to the GPU.
Loading and preprocessing mirror upstream infer_hf.py (MIT, Copyright (c) 2026 Baidu).
Writes <results_dir>/<mode>/<stem>/output.svg|txt, summary.txt and all_svgs.txt.
"""
import collections
import gc
import re
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

import torch
from PIL import Image, ImageOps
from huggingface_hub import snapshot_download
from safetensors import safe_open
from safetensors.torch import load_file
from transformers import AutoModel, AutoTokenizer

GB = 1e9


def flatten_alpha(image):
    if image.mode not in ("RGBA", "LA", "PA") and "transparency" not in image.info:
        return image.convert("RGB")
    rgba = image.convert("RGBA")
    white = Image.new("RGB", rgba.size, (255, 255, 255))
    white.paste(rgba, mask=rgba.getchannel("A"))
    return white


def dtype_report(model):
    c = collections.Counter()
    for p in model.parameters():
        c[str(p.dtype).replace("torch.", "")] += p.numel()
    for b in model.buffers():
        c["buf:" + str(b.dtype).replace("torch.", "")] += b.numel()
    return ", ".join(f"{k} {v / 1e9:.3f}B" for k, v in sorted(c.items()))


def main():
    mode = sys.argv[1]
    assert mode in ("asis", "bf16"), mode
    results = Path(sys.argv[2]).resolve() / mode
    results.mkdir(parents=True, exist_ok=True)
    images = [Path(p).resolve() for p in sys.argv[3:]]
    log = []

    def say(s):
        print(s, flush=True); log.append(s)

    free, total = torch.cuda.mem_get_info()
    say(f"mode={mode} | torch {torch.__version__} | {torch.cuda.get_device_name(0)} "
        f"| free {free / GB:.2f} / total {total / GB:.2f} GB")

    model_path = snapshot_download("baidu/Unlimited-SVG")
    tokenizer = AutoTokenizer.from_pretrained(model_path, trust_remote_code=True)
    options = {"low_cpu_mem_usage": True}
    weights = list(Path(model_path).glob("model*.safetensors"))
    meta_none = None
    if len(weights) == 1:
        with safe_open(weights[0], framework="pt", device="cpu") as shard:
            meta_none = shard.metadata() is None
        if meta_none:
            options = {"low_cpu_mem_usage": False, "state_dict": load_file(weights[0])}
    say(f"weights: {len(weights)} file(s) | safetensors metadata is None: {meta_none} "
        f"| low_cpu_mem_usage={options['low_cpu_mem_usage']}")

    t0 = time.time()
    model = AutoModel.from_pretrained(
        model_path, trust_remote_code=True, use_safetensors=True,
        torch_dtype=torch.bfloat16, attn_implementation="eager", **options,
    ).eval()
    options.clear(); gc.collect()
    say(f"CPU dtypes after from_pretrained: {dtype_report(model)}")
    if mode == "bf16":
        model = model.to(torch.bfloat16)
        say(f"CPU dtypes after .to(bf16):       {dtype_report(model)}")
    model = model.cuda()
    torch.cuda.synchronize()
    alloc = torch.cuda.memory_allocated()
    say(f"load {time.time() - t0:.1f}s | GPU allocated after load {alloc / GB:.2f} GB"
        + ("  ** EXCEEDS PHYSICAL VRAM -> spilling to system RAM (slow) **" if alloc > total else ""))

    original_generate = model.generate

    def generate(*args, **kwargs):
        kwargs.pop("temperature", None)
        kwargs.update(max_new_tokens=30000, no_repeat_ngram_size=0,
                      do_sample=False, repetition_penalty=1)
        return original_generate(*args, **kwargs)

    model.generate = generate

    rows, svgs = [], []
    for img in images:
        if not img.exists():
            say(f"skip (missing): {img}"); continue
        out = results / img.stem; out.mkdir(exist_ok=True)
        gc.collect(); torch.cuda.empty_cache(); torch.cuda.reset_peak_memory_stats()
        err, raw = "", ""
        with TemporaryDirectory(dir=str(out)) as d:
            prepared = Path(d) / "input.png"
            with Image.open(img) as im:
                ImageOps.pad(flatten_alpha(ImageOps.exif_transpose(im)), (2048, 2048),
                             method=Image.Resampling.BICUBIC, color=(127, 127, 127)).save(prepared)
            torch.cuda.synchronize(); t1 = time.time()
            try:
                with torch.inference_mode():
                    raw = model.infer(tokenizer, prompt="<image> SVG:", image_file=str(prepared),
                                      output_path=d, base_size=2048, image_size=2048,
                                      crop_mode=False, eval_mode=True) or ""
            except Exception as e:
                err = f"{type(e).__name__}: {e}"
            torch.cuda.synchronize(); dt = time.time() - t1
        peak = torch.cuda.max_memory_allocated() / GB
        ntok = len(tokenizer.encode(raw, add_special_tokens=False)) if raw else 0
        (out / "output.txt").write_text(raw, "utf-8")
        m = re.search(r"<svg\b.*?</svg>", raw, re.DOTALL)
        status = "no <svg>"
        if m:
            try:
                ElementTree.fromstring(m.group())
                status = "valid"
                (out / "output.svg").write_text(m.group(), "utf-8")
                svgs.append(f"==== {img.name} ====\n{m.group()}\n")
            except ElementTree.ParseError as e:
                status = f"XML error: {e}"
        rows.append(f"{img.name:24s} gen {dt:6.1f}s  {ntok:6d} tok  {ntok / max(dt, 1e-6):5.1f} tok/s  "
                    f"peak {peak:5.2f} GB  {status} {err}")
        say(rows[-1])

    (results / "summary.txt").write_text("\n".join(log) + "\n", "utf-8")
    (results / "all_svgs.txt").write_text("\n".join(svgs), "utf-8")
    say(f"\nwrote {results / 'summary.txt'} and all_svgs.txt")


if __name__ == "__main__":
    main()
