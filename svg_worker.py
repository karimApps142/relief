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
    PARTIAL <n>        --partial file rewritten with the text so far (at most once a second)
    LIMIT <n>          effective max new tokens (request capped to the model's context)
    STAGE <text>       what the worker is doing now, for the UI (load steps, image encoding)
    LOOP <n>           stopped early: the output started repeating itself
    DONE <n>           finished, <n> tokens; raw model text written to --out
    ERROR <text>       generation crashed; --partial holds the text up to that point (exit 1)
Exit codes: 0 ok · 2 environment/weights missing · 3 no CUDA · 1 other error.

Loading and preprocessing mirror upstream infer_hf.py (MIT, Copyright (c) 2026 Baidu).
"""
import argparse
import os
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

REPO = "baidu/Unlimited-SVG"


T0 = time.monotonic()


def say(line):
    print(line, flush=True)


def took(t):
    return f"{time.monotonic() - t:.1f}s"


def _is_looping(text, min_repeats=6):
    """True if the tail is one block of 1–12 lines repeated >= min_repeats times in a row.
    Greedy decoding (do_sample=False, repetition_penalty=1, as upstream) can fall into
    emitting the same element forever; that would burn the whole budget (~30 min)."""
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    if len(lines) < min_repeats:
        return False
    if len(lines) >= 2:
        lines = lines[:-1]                       # last line may be half-written
    for k in range(1, 13):
        if len(lines) < k * min_repeats:
            break
        block = lines[-k:]
        if all(ln.startswith("</") for ln in block) or sum(map(len, block)) < 20:
            continue                             # nested closing tags / tiny lines are legit
        if all(lines[-(i + 1) * k: len(lines) - i * k] == block for i in range(min_repeats)):
            return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-tokens", type=int, default=0, help="0 = as many as the context allows")
    ap.add_argument("--partial", default="")
    a = ap.parse_args()

    say("STAGE Starting the SVG engine")
    try:
        import torch
        from PIL import Image, ImageOps
        from huggingface_hub import snapshot_download
        from safetensors import safe_open
        from safetensors.torch import load_file
        from transformers import AutoModel, AutoTokenizer
        from transformers.generation.streamers import BaseStreamer
        from transformers import StoppingCriteria, StoppingCriteriaList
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
    say(f"python + torch ready after {took(T0)}")

    tokenizer = AutoTokenizer.from_pretrained(model_path, trust_remote_code=True)
    options = {"low_cpu_mem_usage": True}
    weights = list(Path(model_path).glob("model*.safetensors"))
    if len(weights) == 1:
        with safe_open(weights[0], framework="pt", device="cpu") as shard:
            if shard.metadata() is None:
                say("STAGE Loading model: reading weights from disk")
                t = time.monotonic()
                options = {"low_cpu_mem_usage": False, "state_dict": load_file(weights[0])}
                gb = weights[0].stat().st_size / 1e9
                dt = max(time.monotonic() - t, 1e-3)
                say(f"weights read: {gb:.1f} GB in {dt:.1f}s ({gb * 1000 / dt:.0f} MB/s)")
    say("STAGE Loading model: building it in memory")
    t = time.monotonic()
    model = AutoModel.from_pretrained(
        model_path, trust_remote_code=True, use_safetensors=True,
        torch_dtype=torch.bfloat16, attn_implementation="eager", **options,
    ).eval()
    options.clear()
    say(f"model built in {took(t)}")
    say("STAGE Loading model: moving it to the GPU")
    t = time.monotonic()
    model = model.cuda()
    free, total = torch.cuda.mem_get_info()
    say(f"moved to GPU in {took(t)}; VRAM free {free / 2**30:.1f} of {total / 2**30:.1f} GB")
    say(f"model loaded, {took(T0)} since start")
    say("LOADED")

    partial = Path(a.partial) if a.partial else None

    class Counter(BaseStreamer):
        """Counts generated tokens (first put() is the prompt and is skipped) and, with
        --partial, rewrites the decoded text so far for the live preview."""
        def __init__(self):
            self.n, self.prompt_seen, self.last, self.last_dump = 0, False, 0, 0.0
            self.ids = []
            self.loop = False
            self.last_loop_check = 0
            self.t_prompt = time.monotonic()

        def put(self, value):
            if not self.prompt_seen:
                self.prompt_seen = True
                self.t_prompt = time.monotonic()
                return
            ids = value.reshape(-1).tolist()
            if not self.ids:
                say(f"first token {took(self.t_prompt)} after the image went in (image encoding)")
                say("STAGE Drawing")
            self.ids.extend(ids)
            self.n += len(ids)
            if self.n - self.last >= 32:
                self.last = self.n
                say(f"TOK {self.n}")
            now = time.monotonic()
            if partial is not None and now - self.last_dump >= 1.0:   # time-based: O(n) per second, not per token
                self.last_dump = now
                self.dump()
            if self.n - self.last_loop_check >= 256:
                self.last_loop_check = self.n
                if _is_looping(tokenizer.decode(self.ids[-4096:], skip_special_tokens=True)):
                    self.loop = True
                    say(f"LOOP {self.n}")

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

    class StopOnLoop(StoppingCriteria):
        def __call__(self, input_ids, scores, **kw):
            return torch.full((input_ids.shape[0],), counter.loop, dtype=torch.bool,
                              device=input_ids.device)

    cfg = model.config
    ctx = (getattr(cfg, "max_position_embeddings", None)
           or getattr(getattr(cfg, "language_config", None), "max_position_embeddings", None)
           or 32768)
    if isinstance(getattr(cfg, "language_config", None), dict):
        ctx = cfg.language_config.get("max_position_embeddings", ctx)

    def generate(*args, **kwargs):
        kwargs.pop("temperature", None)
        ids = kwargs.get("input_ids", args[0] if args else None)
        prompt_len = int(ids.shape[-1]) if hasattr(ids, "shape") else 1100
        room = max(256, int(ctx) - prompt_len - 8)          # the model cannot see past its context
        limit = min(a.max_tokens, room) if a.max_tokens > 0 else room
        say(f"LIMIT {limit}")
        say("STAGE Reading the image")
        stops = kwargs.get("stopping_criteria") or StoppingCriteriaList()
        stops = StoppingCriteriaList(list(stops) + [StopOnLoop()])
        kwargs.update(max_new_tokens=limit, no_repeat_ngram_size=0, do_sample=False,
                      repetition_penalty=1, streamer=counter, stopping_criteria=stops)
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
        try:
            with torch.inference_mode():
                raw = model.infer(tokenizer, prompt="<image> SVG:", image_file=str(prepared),
                                  output_path=d, base_size=2048, image_size=2048,
                                  crop_mode=False, eval_mode=True) or ""
        except Exception as e:                   # e.g. CUDA out of memory deep into a long design
            if partial is not None and counter.ids:
                counter.dump()                   # the newest text, for the app to salvage
            import traceback
            traceback.print_exc()
            say(f"ERROR {type(e).__name__}: {str(e).splitlines()[0][:300] if str(e) else ''}")
            return 1
    if counter.loop and "</svg>" in raw[-64:]:
        counter.loop = False                     # it closed the SVG anyway
    out.write_text(raw, encoding="utf-8")
    say(f"generation finished, {took(T0)} since start")
    say(f"DONE {counter.n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
