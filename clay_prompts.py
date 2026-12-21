"""clay_prompts.py — text prompts for making Clay-mode inputs with an AI image editor
(ChatGPT, Nano Banana, ...): paste the prompt with a photo, load the grey result in
Image → Relief (Clay render).

BUILTIN holds our own prompts (in the repo). Reference prompts that must not be
published (e.g. a competitor's, kept for comparison) live only in the git-ignored
data/clay_prompts.json: a JSON list of {"id", "name", "text", "note"} objects.
"""
import json
from pathlib import Path

LOCAL_FILE = Path(__file__).parent / "data" / "clay_prompts.json"

V2 = """Redraw this image as a grayscale height map of a sculpted bas-relief, ready for CNC carving.

Height rule: the brightness of every pixel is its height. Pure white = the highest points, the parts closest to the viewer (tip of the nose, forehead, cheekbones). Mid greys = the main body of the relief, and most of the image should sit in these mid greys. Darker greys = recessed areas (eye sockets, under the chin, deep folds). Pure black (RGB 0,0,0) = the flat background only. Use smooth, gradual tone changes across the whole grey range.

Surface: one smooth, solid, matte material like moulded resin or plastic. No colour, no paint, no texture, no pores, no stone or metal look, no shine, no reflections, no transparency.

No lighting: do not add light sources, cast shadows, highlights, rim light or airbrush shading. A tone may only change because the height changes.

Shapes: keep the subject's likeness, proportions and expression exactly. Build the forms from broad, rounded, smoothly connected volumes with long gentle slopes. Make small details (eyes, lips, ears, hair, fabric folds) thicker and simpler: a few bold volumes, never thin lines or fine surface texture. Where parts overlap (collar over jacket, arm in front of body), separate them with a clear step in grey so the layers read.

Background and framing: everything outside the subject, and every gap inside it, is pure black. Centre the subject with an even black margin of about 8-10 % on every side; nothing touches the image edge.

No text, logos, frames, borders, plinths, vignettes or noise.

Output: square, between 1024 x 1024 and 2048 x 2048 pixels."""

BUILTIN = [
    {"id": "v2", "name": "Relief Studio v2",
     "note": "Ours. Grey height map (brightness = height, no lighting) on pure black. "
             "Untested: compare against the reference prompt. Try Shading mix 0.4-0.6 "
             "with these images.",
     "text": V2},
]


def load():
    """Built-in prompts, then the local ones (a bad or missing file is ignored)."""
    out = [dict(p, source="builtin") for p in BUILTIN]
    try:
        local = json.loads(LOCAL_FILE.read_text(encoding="utf-8"))
        for p in local if isinstance(local, list) else []:
            if isinstance(p, dict) and isinstance(p.get("text"), str):
                out.append({"id": str(p.get("id") or len(out)), "name": str(p.get("name") or "Prompt"),
                            "note": str(p.get("note") or ""), "text": p["text"], "source": "local"})
    except (OSError, ValueError):
        pass
    return out
