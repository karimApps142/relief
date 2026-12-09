"""
svg_worker.py — Unlimited-SVG (baidu/Unlimited-SVG) image → SVG, run as a subprocess.

Runs in the ISOLATED venv made by svg/setup_env.bat (torch 2.6 + transformers 4.46.3),
never in the app venv (torch 2.5.1, shared with ComfyUI). features/image_to_svg.py
launches it with the cache env vars pointing inside svg/env/. A subprocess also frees
the whole CUDA context (weights 6.8 GB + ~6.8 GB transient peak) when it exits.

    python svg_worker.py --image IN --out RAW_TXT [--max-tokens N] [--partial PARTIAL_TXT]

Stdout protocol (one per line; everything else is free-form log):
    LOADED             model on the GPU
    TOK <n>            tokens generated so far (every ~32 tokens)
    PARTIAL <n>        --partial file rewritten with the text so far (every ~48 tokens)
    DONE <n>           finished, <n> tokens; raw model text written to --out
Exit codes: 0 ok · 2 environment/weights missing · 3 no CUDA · 1 other error.

Loading and preprocessing mirror upstream infer_hf.py (MIT, Copyright (c) 2026 Baidu).
"""
import argparse
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

REPO = "baidu/Unlimited-SVG"


def say(line):
    print(line, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-tokens", type=int, default=8000)
    ap.add_argument("--partial", default="")
    a = ap.parse_args()

    try:
        import torch
        from PIL import Image, ImageOps
        from huggingface_hub import snapshot_download
        from safetensors import safe_open
        from safetensors.torch import load_file
        from transformers import AutoModel, AutoTokenizer
        from transformers.generation.streamers import BaseStreamer
    except ImportError as e:
        say(f"missing package: {e}")
        return 2
    if not torch.cuda.is_available():
        say("CUDA is not available in the SVG environment")
        return 3
    try:
        model_path = snapshot_download(REPO, local_files_only=True)
    except Exception as e:
        say(f"weights not found ({type(e).__name__}); run svg\\setup_env.bat")
        return 2

    tokenizer = AutoTokenizer.from_pretrained(model_path, trust_remote_code=True)
    options = {"low_cpu_mem_usage": True}
    weights = list(Path(model_path).glob("model*.safetensors"))
    if len(weights) == 1:
        with safe_open(weights[0], framework="pt", device="cpu") as shard:
            if shard.metadata() is None:
                options = {"low_cpu_mem_usage": False, "state_dict": load_file(weights[0])}
    model = AutoModel.from_pretrained(
        model_path, trust_remote_code=True, use_safetensors=True,
        torch_dtype=torch.bfloat16, attn_implementation="eager", **options,
    ).eval().cuda()
    options.clear()
    say("LOADED")

    partial = Path(a.partial) if a.partial else None

    class Counter(BaseStreamer):
        """Counts generated tokens (first put() is the prompt and is skipped) and, with
        --partial, rewrites the decoded text so far for the live preview."""
        def __init__(self):
            self.n, self.prompt_seen, self.last, self.last_dump = 0, False, 0, 0
            self.ids = []

        def put(self, value):
            if not self.prompt_seen:
                self.prompt_seen = True
                return
            ids = value.reshape(-1).tolist()
            self.ids.extend(ids)
            self.n += len(ids)
            if self.n - self.last >= 32:
                self.last = self.n
                say(f"TOK {self.n}")
            if partial is not None and self.n - self.last_dump >= 48:
                self.last_dump = self.n
                self.dump()

        def dump(self):
            tmp = partial.with_suffix(".tmp")
            try:
                tmp.write_text(tokenizer.decode(self.ids, skip_special_tokens=True), encoding="utf-8")
                os.replace(tmp, partial)       # atomic; may fail on Windows while being read
                say(f"PARTIAL {self.n}")
            except OSError:
                pass

        def end(self):
            pass

    counter = Counter()
    original_generate = model.generate

    def generate(*args, **kwargs):
        kwargs.pop("temperature", None)
        kwargs.update(max_new_tokens=a.max_tokens, no_repeat_ngram_size=0,
                      do_sample=False, repetition_penalty=1, streamer=counter)
        return original_generate(*args, **kwargs)

    model.generate = generate

    out = Path(a.out)
    with TemporaryDirectory(dir=str(out.parent)) as d:
        prepared = Path(d) / "input.png"
        with Image.open(a.image) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
                rgba = im.convert("RGBA")
                flat = Image.new("RGB", rgba.size, (255, 255, 255))
                flat.paste(rgba, mask=rgba.getchannel("A"))
                im = flat
            else:
                im = im.convert("RGB")
            ImageOps.pad(im, (2048, 2048), method=Image.Resampling.BICUBIC,
                         color=(127, 127, 127)).save(prepared)
        with torch.inference_mode():
            raw = model.infer(tokenizer, prompt="<image> SVG:", image_file=str(prepared),
                              output_path=d, base_size=2048, image_size=2048,
                              crop_mode=False, eval_mode=True) or ""
    out.write_text(raw, encoding="utf-8")
    say(f"DONE {counter.n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
