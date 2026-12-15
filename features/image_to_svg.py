"""
features/image_to_svg.py — Vectorize: logo / line art → clean, CNC-sized SVG.

Model: baidu/Unlimited-SVG (3B MoE on DeepSeek-OCR, BF16 6.7 GB), run by svg_worker.py in
an ISOLATED venv (svg/env, made by svg/setup_env.bat) because it pins torch 2.6 +
transformers 4.46.3, which would break the app venv that ComfyUI shares.

Measured on the RTX 3060 (2026-12-09, svg/spike2.py): 6.8 GB after load, 13.6 GB fixed
peak per image (spills ~1.6 GB to system RAM for ~2 s), ~25 tok/s, ~2 s + 10 s load
overhead. Good on logos and line art; photos come out as gradient blobs (use Relief).
So the GPU must be empty: ComfyUI and local models are freed, and a loaded chat LLM
is refused.
"""
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from PIL import Image, ImageOps

from .base import Feature, ParamSpec
from . import _svg

_REPO = Path(__file__).resolve().parent.parent
_ENV = _REPO / "svg" / "env"
_SETUP_HINT = ("Vectorize needs its own environment. On the GPU box run once: "
               "cd /d F:\\relief & svg\\setup_env.bat")


def _python():
    p = os.environ.get("SVG_PYTHON")
    if p:
        return Path(p)
    win = _ENV / ".venv" / "Scripts" / "python.exe"
    return win if os.name == "nt" else _ENV / ".venv" / "bin" / "python"


def _worker_script():
    return Path(os.environ.get("SVG_WORKER") or (_REPO / "svg_worker.py"))   # override: tests


def _worker_env():
    """Same process-local redirects as svg/_env.bat: every cache stays inside svg/env/."""
    env = dict(os.environ)
    tmp = _ENV / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    env.update({
        "PIP_CACHE_DIR": str(_ENV / "cache" / "pip"),
        "HF_HOME": str(_ENV / "cache" / "hf"),
        "HF_HUB_CACHE": str(_ENV / "cache" / "hf" / "hub"),
        "HF_HUB_OFFLINE": "1",
        "TORCH_HOME": str(_ENV / "cache" / "torch"),
        "CUDA_CACHE_PATH": str(_ENV / "cache" / "cuda"),
        "TEMP": str(tmp), "TMP": str(tmp),
        "PYTHONNOUSERSITE": "1", "PYTHONIOENCODING": "utf-8",
    })
    return env


def _free_gpu():
    """Empty the card. Only touches modules already imported (no torch import on the Mac)."""
    try:
        import llm_manager
        if llm_manager.is_running():
            raise RuntimeError("Vectorize needs the whole GPU (~13.6 GB peak). Stop the chat "
                               "model first (Chat tab → Stop), then run again.")
    except RuntimeError:
        raise
    except Exception:
        pass
    try:
        from ._comfy import ComfyUIClient
        ComfyUIClient().free()
    except Exception:
        pass
    for mod, fn in (("models", "unload_all"), ("models_tts", "unload_tts")):
        m = sys.modules.get(mod)
        if m is not None:
            try:
                getattr(m, fn)()
            except Exception:
                pass


_WORKER = None          # the running worker (one at a time: it needs the whole GPU)
_RUN_LOCK = threading.Lock()   # a new run waits for a killed run to finish its cleanup


def _start_worker(cmd, **kw):
    global _WORKER
    _WORKER = subprocess.Popen(cmd, **kw)
    return _WORKER


def _kill_worker(proc=None):
    """Kill `proc` (default: whichever worker is running). A finished run passes its own
    worker, so it can never kill the worker of a run that started after it."""
    global _WORKER
    proc = proc or _WORKER
    if proc is _WORKER:
        _WORKER = None
    if proc is not None and proc.poll() is None:
        proc.kill()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            pass


def _check_cancel():
    import relief_progress
    if relief_progress.cancelled():
        raise RuntimeError("Cancelled.")


def _cut_out_subject(src, dest):
    """Mask the main subject (the Cutout feature's model) and put it on white, so the
    model draws only the subject. Runs before the worker; _free_gpu() unloads the mask net."""
    import numpy as np
    from backends import get_backend
    with Image.open(src) as im:
        rgb = ImageOps.exif_transpose(im).convert("RGB")
    mask = np.clip(np.asarray(get_backend("auto").remove_background(rgb, "lucida"),
                              np.float32), 0.0, 1.0)
    alpha = Image.fromarray((mask * 255).astype(np.uint8), "L")
    if alpha.size != rgb.size:
        alpha = alpha.resize(rgb.size, Image.Resampling.BILINEAR)
    Image.composite(rgb, Image.new("RGB", rgb.size, (255, 255, 255)), alpha).save(dest)
    return str(dest)


class _LivePreview:
    """Publishes the half-generated SVG as the run's mid-run preview, at most once a second.

    Two files are alternated so the one being served is never the one being rewritten
    (os.replace over an open file fails on Windows); ?v= busts the browser cache.
    """
    INTERVAL = 1.0                     # seconds between preview updates

    def __init__(self, out_dir, src_w, src_h):
        self.out_dir, self.src_w, self.src_h = Path(out_dir), src_w, src_h
        self.k, self.last = 0, -1e9
        self.names = ("image2svg_live_a.svg", "image2svg_live_b.svg")

    def update(self, partial_path, tokens):
        import relief_progress
        now = time.monotonic()
        if now - self.last < self.INTERVAL:
            return
        try:
            svg, shapes = _svg.preview_svg(Path(partial_path).read_text("utf-8", "replace"),
                                           self.src_w, self.src_h)
            if not svg:
                return
            self.k += 1
            name = self.names[self.k % 2]
            (self.out_dir / name).write_text(svg, "utf-8")
        except OSError:
            return
        self.last = now
        relief_progress.set_preview(
            f"/api/jobs/{self.out_dir.name}/{name}?v={self.k}",
            f"Drawing live · {shapes} shape{'s' if shapes != 1 else ''} · {tokens} tokens")

    def cleanup(self):
        for n in self.names:
            (self.out_dir / n).unlink(missing_ok=True)


class ImageToSVGFeature(Feature):
    id = "image2svg"
    name = "Vectorize (SVG)"
    description = ("Logo, line art or sign design → clean SVG sized in mm for CNC, laser "
                   "and V-carve. Not for photos (use Relief).")
    inputs = ["image"]
    input_labels = {"image": "Logo or line art"}
    engine = "local"
    needs_comfy = False
    icon = "vector"
    est_runtime = "~20 s – 35 min (detail-dependent)"
    vram = "~13.6 GB peak (GPU must be free)"
    output_kinds = ["SVG (CNC-ready)", "SVG (model original)"]
    guide = [
        {"h": "What works", "b": "Flat logos, icons, line drawings, clip-art and sign designs. "
                                 "Photos and shaded images come out as soft gradient blobs: "
                                 "use Relief for those."},
        {"h": "Which style", "b": "CNC router (V-carve, pocket, profile): Flat. Laser engraving "
                                  "filled areas: Flat. Laser cutting or scoring along lines: "
                                  "Outline. Original is for viewing or editing in Inkscape / "
                                  "Illustrator, not for machines."},
        {"h": "Background", "b": "Remove backdrop drops the solid boxes the model paints behind "
                                 "the design (logos on a plain background). Cut out subject first "
                                 "masks the main subject with AI and erases everything behind it "
                                 "(photos, busy scenes), then vectorizes only the subject."},
        {"h": "Size", "b": "The SVG is written in millimetres at the width you set, cropped to "
                           "the image's own aspect, so it imports to scale in CAM software."},
        {"h": "Speed", "b": "The model loads first (phase \"Loading model\"; it has taken up "
                            "to ~5 min on the box). Then about 25 tokens/s and the drawing appears "
                            "live: simple logo ~10 s · detailed drawing (1–5k tokens) 1–4 min · "
                            "very dense design (10k) ~8–10 min · model maximum (~31k) roughly "
                            "25–35 min. Cancel stops the run and frees the GPU."},
        {"h": "Complete designs", "b": "Length limit Full lets the model run to its own maximum "
                                       "(~31,700 tokens). If it repeats itself or hits that "
                                       "maximum, everything drawn so far is kept and a notice "
                                       "explains what happened. Inputs are scaled to 2048 px, so "
                                       "detail finer than that is lost: crop dense designs into "
                                       "parts."},
        {"h": "Text", "b": "Lettering may come out as <text> elements that need the font, or "
                           "as paths. Check before cutting."},
    ]
    params = [
        ParamSpec("style", "select", "flat", "Style", control="seg",
                  choices=[{"value": "flat", "label": "Flat",
                            "desc": "Best for CNC routers (V-carve, pocket, profile) and laser "
                                    "engraving. Solid filled shapes in clean colours: gradients "
                                    "become one colour, shadows and glows are removed."},
                           {"value": "outline", "label": "Outline",
                            "desc": "Best for laser cutting and scoring. Every shape becomes a "
                                    "thin black line with no fill. Overlapping shapes all show, "
                                    "so check for double cuts."},
                           {"value": "original", "label": "Original",
                            "desc": "Exactly what the model drew, with gradients and "
                                    "transparency. For viewing or editing in Inkscape / "
                                    "Illustrator, not for machines."}]),
        ParamSpec("width_mm", "number", 200, "Output width", 10, 3000, 5, suffix=" mm",
                  help="Physical width of the SVG; height follows the image aspect."),
        ParamSpec("background", "select", "plain", "Background", control="seg",
                  choices=[{"value": "keep", "label": "Keep",
                            "desc": "Keep everything the model draws, backdrop included."},
                           {"value": "plain", "label": "Remove",
                            "desc": "Drop the solid backdrop the model paints behind the "
                                    "design. For logos and art on a plain background."},
                           {"value": "cutout", "label": "Cut out subject",
                            "desc": "For photos and busy scenes: AI masks the main subject "
                                    "and erases everything behind it before drawing."}]),
        ParamSpec("stroke_mm", "number", 0.3, "Outline width", 0.05, 3, 0.05, suffix=" mm",
                  group="advanced", depends_on={"param": "style", "value": "outline"}),
        ParamSpec("length_limit", "select", "full", "Length limit", group="advanced",
                  choices=[{"value": "full", "label": "Full (model max ≈31,700 tokens)"},
                           {"value": "16000", "label": "16,000 tokens (~12 min)"},
                           {"value": "8000", "label": "8,000 tokens (~6 min)"},
                           {"value": "4000", "label": "4,000 tokens (~3 min)"}],
                  help="Full never stops a design early except at the model's own context limit. "
                       "Simple logos finish in seconds either way; lower only to cap run time."),
        ParamSpec("drop_faint", "bool", True, "Remove faint shading",
                  group="advanced",
                  help="Flat/Outline: drop glows and shadows under 35% opacity. Turn off if real "
                       "parts of your design are semi-transparent. The original SVG is always kept."),
    ]

    def run(self, inputs, params, out_dir):
        import relief_progress
        out_dir = Path(out_dir)
        py = _python()
        if not py.exists() or not _worker_script().exists():
            raise RuntimeError(_SETUP_HINT)
        src = inputs["image"]
        with Image.open(src) as im:
            src_w, src_h = ImageOps.exif_transpose(im).size  # the worker rotates by EXIF too
        lim = str(params.get("length_limit") or "full")
        max_tokens = 0 if lim == "full" else int(lim)        # 0 = model context maximum
        background = params.get("background") or "plain"

        _kill_worker()                    # a worker left over from an earlier run holds the GPU
        if not _RUN_LOCK.acquire(timeout=60):
            raise RuntimeError("The previous Vectorize run is still stopping. Try again shortly.")
        raw_path = out_dir / "image2svg_raw.txt"
        partial_path = out_dir / "image2svg_partial.txt"
        live = _LivePreview(out_dir, src_w, src_h)
        relief_progress.start(["Loading model", "Generate SVG", "Clean up"],
                              tiles_total=max_tokens or 31000, open_ended=True)
        tail, done, proc, limit, looped = [], 0, None, max_tokens, False
        try:
            if background == "cutout":
                relief_progress.label("Cutting out the subject")
                src = _cut_out_subject(src, out_dir / "image2svg_input.png")
            _check_cancel()
            _free_gpu()
            relief_progress.label("Loading model")
            proc = _start_worker(
                [str(py), "-u", str(_worker_script()), "--image", str(src),
                 "--out", str(raw_path), "--max-tokens", str(max_tokens),
                 "--partial", str(partial_path)],
                cwd=str(_REPO), env=_worker_env(), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
            relief_progress.on_cancel(proc.kill)
            for line in proc.stdout:
                line = line.strip()
                if line and not line.startswith(("TOK ", "PARTIAL ")):
                    print(f"[vectorize] {line}", flush=True)     # timings show in the server window
                if line.startswith("STAGE "):
                    relief_progress.label(line[6:])
                elif line.startswith("TOK "):
                    n = int(line.split()[1])
                    relief_progress.tick_tile(n - done); done = n
                elif line.startswith("LIMIT "):
                    limit = int(line.split()[1])
                    relief_progress.phase(1)
                    relief_progress.set_tiles(limit)
                elif line.startswith("LOOP "):
                    looped = True
                elif line.startswith("PARTIAL "):
                    live.update(partial_path, done)
                elif line.startswith("DONE"):
                    pass
                elif line and line != "LOADED":
                    tail.append(line); tail = tail[-12:]
            proc.wait()
            _check_cancel()
            if proc.returncode == 2:
                raise RuntimeError(f"{_SETUP_HINT} ({' | '.join(tail[-2:])})")
            if proc.returncode == 3:
                raise RuntimeError("The SVG environment can't see the GPU (CUDA unavailable).")
            crash = None
            if proc.returncode != 0 or not raw_path.exists():
                why = next((ln[6:] for ln in reversed(tail) if ln.startswith("ERROR ")), "") \
                    or " | ".join(tail[-3:]) or f"exit {proc.returncode}"
                text = partial_path.read_text("utf-8", "replace") if partial_path.exists() else ""
                if not (done and _svg.close_partial_svg(text)):
                    raise RuntimeError("SVG worker failed: " + why)
                crash = why                       # keep what was drawn before it stopped
                raw_path.write_text(text, "utf-8")

            relief_progress.phase(2)
            raw = raw_path.read_text("utf-8", "replace")
            complete = "</svg>" in raw
            notice = None
            if crash:
                notice = (f"The SVG engine stopped unexpectedly after {done:,} tokens ({crash}). "
                          "Everything drawn up to that point is kept; the rest of the design is "
                          "missing. Run again, or vectorize the image in parts.")
            elif looped:
                notice = (f"The model started repeating the same shapes after {done:,} tokens, so "
                          "generation was stopped there. Everything drawn before the repeat is "
                          "kept and repeated copies were removed. Check the design is complete.")
            elif not complete:
                more = ("Set Length limit to Full and run again." if max_tokens else
                        "That is the model's maximum, so this design is too dense for one pass: "
                        "vectorize it in parts (crop the image) and combine them.")
                notice = (f"The design used the whole length budget ({(limit or done):,} tokens) before "
                          f"finishing. All complete shapes are kept; anything after that point "
                          f"is missing. {more}")
            if not complete:
                raw = _svg.close_partial_svg(raw) or ""
                if not raw:
                    raise RuntimeError(f"The model produced no usable SVG ({done} tokens).")
            if notice:
                params["_notice"] = notice
            common = dict(src_w=src_w, src_h=src_h, width_mm=params["width_mm"],
                          stroke_mm=params["stroke_mm"],
                          drop_background=background != "keep")
            arts = {}
            main = out_dir / "image2svg.svg"
            main.write_text(_svg.clean_svg(raw, style=params["style"],
                                           drop_faint=bool(params["drop_faint"]), **common), "utf-8")
            arts["svg"] = str(main)
            if params["style"] != "original":
                orig = out_dir / "image2svg_original.svg"
                orig.write_text(_svg.clean_svg(raw, style="original", **common), "utf-8")
                arts["svg_original"] = str(orig)
            return arts
        finally:
            if proc is not None:
                _kill_worker(proc)                           # never leave the worker on the GPU
            relief_progress.set_preview(None)
            live.cleanup()
            partial_path.unlink(missing_ok=True)
            relief_progress.stop()
            _RUN_LOCK.release()
