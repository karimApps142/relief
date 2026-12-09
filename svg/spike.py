"""
svg/spike.py — go/no-go measurement for baidu/Unlimited-SVG on the RTX 3060.

Runs the repo's own infer_hf.py (unchanged) once per test image, in this process, and
records wall time, peak VRAM and output size. Run via svg\\spike.bat (isolated venv).

    python spike.py <path\\to\\infer_hf.py> <results_dir> <image> [<image> ...]

Writes <results_dir>/<stem>/output.svg|output.txt and <results_dir>/summary.txt.
"""
import os
import re
import runpy
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path


def make_synthetic(dst: Path):
    """A flat logo and a line drawing: the cases the model is best at."""
    from PIL import Image, ImageDraw
    logo = Image.new("RGB", (1024, 1024), "white")
    d = ImageDraw.Draw(logo)
    d.ellipse((112, 112, 912, 912), fill=(20, 60, 140))
    d.polygon([(512, 230), (780, 720), (244, 720)], fill=(250, 190, 30))
    d.rectangle((420, 560, 604, 720), fill=(20, 60, 140))
    p_logo = dst / "synthetic_logo.png"; logo.save(p_logo)

    line = Image.new("RGB", (1024, 1024), "white")
    d = ImageDraw.Draw(line)
    for i, r in enumerate(range(80, 480, 60)):
        d.ellipse((512 - r, 512 - r, 512 + r, 512 + r), outline="black", width=6 if i % 2 else 3)
    d.line((60, 960, 960, 60), fill="black", width=8)
    d.arc((200, 600, 500, 900), 0, 270, fill="black", width=10)
    p_line = dst / "synthetic_lineart.png"; line.save(p_line)
    return [p_logo, p_line]


def svg_stats(text: str):
    m = re.search(r"<svg\b.*?</svg>", text, re.S)
    if not m:
        return "no <svg>", 0
    try:
        root = ET.fromstring(m.group(0))
        n = sum(1 for _ in root.iter())
        return "valid XML", n
    except ET.ParseError as e:
        return f"XML error: {e}", 0


def main():
    script = Path(sys.argv[1]).resolve()
    results = Path(sys.argv[2]).resolve(); results.mkdir(parents=True, exist_ok=True)
    images = [Path(p).resolve() for p in sys.argv[3:]] + make_synthetic(results)

    import torch
    print("torch", torch.__version__, "| GPU", torch.cuda.get_device_name(0),
          "| free/total GB %.1f/%.1f" % tuple(x / 1e9 for x in torch.cuda.mem_get_info()))
    rows = []
    for img in images:
        if not img.exists():
            print("skip (missing):", img); continue
        out = results / img.stem; out.mkdir(exist_ok=True)
        os.chdir(out)
        torch.cuda.empty_cache(); torch.cuda.reset_peak_memory_stats()
        print(f"\n=== {img.name} ===", flush=True)
        t0 = time.time(); err = ""
        try:
            sys.argv = [str(script), str(img)]
            runpy.run_path(str(script), run_name="__main__")
        except SystemExit:
            pass
        except Exception as e:  # keep going; record the failure
            err = f"{type(e).__name__}: {e}"
            print("FAILED:", err)
        dt = time.time() - t0
        peak = torch.cuda.max_memory_allocated() / 1e9
        resv = torch.cuda.max_memory_reserved() / 1e9
        txt = (out / "output.txt").read_text("utf-8", "ignore") if (out / "output.txt").exists() else ""
        status, elems = svg_stats(txt)
        rows.append(f"{img.name:28s} {dt:7.1f}s  peak {peak:5.2f} GB (reserved {resv:5.2f})  "
                    f"{len(txt):7d} chars  {elems:5d} elements  {status}  {err}")
        torch.cuda.empty_cache()

    summary = "\n".join(["image                          time   VRAM                               output"] + rows)
    print("\n" + summary)
    (results / "summary.txt").write_text(summary + "\n", "utf-8")
    print("\nNOTE: each time includes model load (infer_hf.py loads per run).")


if __name__ == "__main__":
    main()
