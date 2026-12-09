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
import time
from pathlib import Path

from PIL import Image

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
    est_runtime = "~20 s – 2 min"
    vram = "~13.6 GB peak (GPU must be free)"
    output_kinds = ["SVG (CNC-ready)", "SVG (model original)"]
    guide = [
        {"h": "What works", "b": "Flat logos, icons, line drawings, clip-art and sign designs. "
                                 "Photos and shaded images come out as soft gradient blobs: "
                                 "use Relief for those."},
        {"h": "Styles", "b": "Flat: gradients become one solid colour, blur and faint overlays "
                             "are removed (best for CAM). Outline: every shape becomes a thin "
                             "black line with no fill (laser cutting, V-carve). Original: the "
                             "model's SVG as generated."},
        {"h": "Size", "b": "The SVG is written in millimetres at the width you set, cropped to "
                           "the image's own aspect, so it imports to scale in CAM software."},
        {"h": "Speed", "b": "About 25 tokens/s after a ~12 s start. A simple logo takes ~10 s, "
                            "a detailed drawing ~1 min; the drawing appears live while it "
                            "generates. Max tokens caps very long outputs. "
                            "Cancel does not stop a run that has started."},
        {"h": "Text", "b": "Lettering may come out as <text> elements that need the font, or "
                           "as paths. Check before cutting."},
    ]
    params = [
        ParamSpec("style", "select", "flat", "Style", control="seg",
                  choices=[{"value": "flat", "label": "Flat"},
                           {"value": "outline", "label": "Outline"},
                           {"value": "original", "label": "Original"}],
                  help="Flat: solid colours for CAM. Outline: lines only, for laser / V-carve."),
        ParamSpec("width_mm", "number", 200, "Output width", 10, 3000, 5, suffix=" mm",
                  help="Physical width of the SVG; height follows the image aspect."),
        ParamSpec("remove_background", "bool", True, "Remove background",
                  help="Drop the full-canvas background box the model paints."),
        ParamSpec("stroke_mm", "number", 0.3, "Outline width", 0.05, 3, 0.05, suffix=" mm",
                  group="advanced", depends_on={"param": "style", "value": "outline"}),
        ParamSpec("max_tokens", "number", 8000, "Max tokens", 1000, 30000, 500,
                  group="advanced",
                  help="Caps generation length (~25 tokens/s). Raise for very detailed drawings."),
    ]

    def run(self, inputs, params, out_dir):
        import relief_progress
        out_dir = Path(out_dir)
        py = _python()
        if not py.exists() or not _worker_script().exists():
            raise RuntimeError(_SETUP_HINT)
        src = inputs["image"]
        with Image.open(src) as im:
            src_w, src_h = im.size
        max_tokens = int(params.get("max_tokens") or 8000)

        _free_gpu()
        raw_path = out_dir / "image2svg_raw.txt"
        partial_path = out_dir / "image2svg_partial.txt"
        live = _LivePreview(out_dir, src_w, src_h)
        relief_progress.start(["Generate SVG", "Clean up"], tiles_total=max_tokens)
        tail, done, proc = [], 0, None
        try:
            proc = subprocess.Popen(
                [str(py), "-u", str(_worker_script()), "--image", str(src),
                 "--out", str(raw_path), "--max-tokens", str(max_tokens),
                 "--partial", str(partial_path)],
                cwd=str(_REPO), env=_worker_env(), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
            for line in proc.stdout:
                line = line.strip()
                if line.startswith("TOK "):
                    n = int(line.split()[1])
                    relief_progress.tick_tile(n - done); done = n
                elif line.startswith("PARTIAL "):
                    live.update(partial_path, done)
                elif line.startswith("DONE"):
                    pass
                elif line and line != "LOADED":
                    tail.append(line); tail = tail[-12:]
            proc.wait()
            if proc.returncode == 2:
                raise RuntimeError(f"{_SETUP_HINT} ({' | '.join(tail[-2:])})")
            if proc.returncode == 3:
                raise RuntimeError("The SVG environment can't see the GPU (CUDA unavailable).")
            if proc.returncode != 0 or not raw_path.exists():
                raise RuntimeError("SVG worker failed: " + (" | ".join(tail[-6:]) or f"exit {proc.returncode}"))

            relief_progress.phase(1)
            raw = raw_path.read_text("utf-8", "replace")
            if "</svg>" not in raw:
                raise RuntimeError(f"The model stopped before finishing the SVG ({done} tokens). "
                                   "Raise Max tokens, or simplify the image.")
            common = dict(src_w=src_w, src_h=src_h, width_mm=params["width_mm"],
                          stroke_mm=params["stroke_mm"],
                          drop_background=bool(params["remove_background"]))
            arts = {}
            main = out_dir / "image2svg.svg"
            main.write_text(_svg.clean_svg(raw, style=params["style"], **common), "utf-8")
            arts["svg"] = str(main)
            if params["style"] != "original":
                orig = out_dir / "image2svg_original.svg"
                orig.write_text(_svg.clean_svg(raw, style="original", **common), "utf-8")
                arts["svg_original"] = str(orig)
            return arts
        finally:
            if proc is not None and proc.poll() is None:     # never leave the worker on the GPU
                proc.kill()
            relief_progress.set_preview(None)
            live.cleanup()
            partial_path.unlink(missing_ok=True)
            relief_progress.stop()
