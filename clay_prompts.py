"""clay_prompts.py — text prompts for making relief pictures with an AI image editor
(ChatGPT, Nano Banana, ...): paste the prompt with a photo, load the grey result in
Image → Relief (Clay picture).

Why they are worded this way: image editors follow a "pixel contract" (grey = height, lighter
= higher, how it is encoded) much better than adjectives; clay / sculpture words invite light
and shadow, which later carves as grooves; naming a thing we do not want tends to draw it.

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

ORNAMENT = """Turn the attached picture into a height map for relief carving. This is measurement data, not artwork: the grey of each pixel is the height of the surface at that spot, lighter is higher, darker is lower. Neutral greys only, and grey stands for height and nothing else.

KEEP
Same design, same parts, same proportions and positions as in the picture. Nothing is added and nothing is left out.
Straight front view: vertical edges vertical, horizontal edges level. Everything of the object that the picture shows is visible; where the picture cuts it off, it ends in one clean straight edge inside the margin.
If there is lettering, it is copied stroke by stroke: same letters, same order, same script.
Repeated parts are identical. A symmetrical design stays symmetrical.

FLAT LEVELS (one level = one solid grey, everywhere in the image)
#000000 empty space outside the object, and gaps that go right through it
#484848 lowest surface of the object itself: recessed panels, niches, doors, windows, the ground behind ornament
#707070 frames, steps, plinths, flat borders
#989898 raised flat faces and blocks
Fill each flat area from edge to edge with its one grey. Its corner, its middle and the spot right beside an ornament are the same number.

ROUNDED PARTS (always lighter than the surface they stand on)
Columns, arches and mouldings: #808080 along both sides, #A8A8A8 along the centre line; on a raised face both are lighter than that face.
Ornament, beads, ropes and figures: #B0B0B0 at the edge, lighter towards the middle, #FAFAFA only on the highest points.
Both sides of a rounded part get darker by the same amount.

EDGES
Where one part stands on another, the grey changes in one clean step along a smooth, sharp contour, and the lower surface keeps its own grey right up to that contour.

DETAIL
Fine ornament stays, as clean rounded shapes thick enough to carve. Stone grain, cracks, stains, paint and drawn outlines are not height: replace them with the plain grey of the surface they lie on.

CANVAS
One single image. Object centred on solid black with an even black margin of about 6 %. Same aspect ratio as the attached picture, largest size available, PNG.

No lighting, no shadows, no dark lines around parts, no glow, no added text."""

FIGURE = """Turn the attached photo into a shallow carved relief of the same person or animal, in one smooth matte grey material on black. The brightness of each pixel is the height of the surface: the nearer a surface is to the viewer, the lighter its grey.

KEEP THE LIKENESS
Same face shape, eyes, nose, mouth, expression, age, hairstyle, pose, hands and clothing as in the photo, seen from the same angle. Nothing is added.

HEIGHT
#F5F5F5 only at the nearest point, usually the tip of the nose, fading smoothly around it.
Light greys, about #D0D0D0: forehead, cheekbones, chin.
Middle greys, #909090 to #C8C8C8: cheeks, hair, chest, arms. Most of the figure lies here.
Dark greys, down to #484848: eye sockets, sides of the face, neck, far shoulder, deep folds.
Left and right match: two cheeks, eyes or shoulders that are equally near have the same grey.

FORMS
Skin is smooth and polished, with rounded cheeks, lips and chin. Each eyeball is one plain rounded dome, a little lighter towards its middle, framed by clear eyelids. Hair, fur and cloth folds are clean rounded locks and ridges, thick enough to carve, each rising clearly from the one beneath. Where one part covers another, the front part is one clear step lighter along a smooth edge.
Colour is not height: dark hair, brows, lips, skin tone and printed patterns take the grey of the surface they lie on.

CANVAS
Solid black #000000 all around, one clean smooth outline, an even black margin of about 8 %. Show as much of the figure as the photo shows; where the photo cuts it off, end it in one smooth curve inside the margin. Same aspect ratio as the photo, largest size available, PNG.

No side light, no shadows, no shiny spots, no bright rim, no drawn outlines, no added text."""

# one fault per message, in the same chat; {line} is one of FAULTS and says itself what has to stay
REPAIR = """Edit the image you just made. It is a height map: lighter is higher, and grey stands for height only.

Change only this: {line}

Same canvas size, PNG. Change nothing else."""

_KEEP = (" Keep the shape, size and position of every part, all other greys, every contour and the black background "
         "exactly as they are.")

FAULTS = [
    ("Flat areas are uneven", "every flat area becomes one solid grey from edge to edge and right up to the ornaments, and panels of the same height get the same grey. The lowest panels are #484848." + _KEEP),
    ("Background is not black", "everything outside the object becomes solid black #000000 right up to its outline, with no grey, gradient, floor or shadow. Keep the object itself exactly as it is."),
    ("Dark groove around shapes", "the lower surface keeps its own grey right up to every ornament, and the dark lines along the contours take that same grey." + _KEEP),
    ("Light comes from one side", "every rounded part is lightest along its centre line and gets darker by the same amount on both sides." + _KEEP),
    ("Bright glow on the edge", "the outer edge of the object takes the grey of the surface it belongs to." + _KEEP),
    ("Holes in the eyes", "each eyeball becomes one plain rounded dome, a little lighter towards its middle." + _KEEP),
    ("Grain or speckles", "all surfaces are perfectly smooth, and fine speckle takes the average grey of the spot it lies on." + _KEEP),
    ("Too much white", "only the very highest points are #FAFAFA, and the large white areas fall smoothly to #C8C8C8 at their edges." + _KEEP),
    ("Cut off at the border", "show the whole object a little smaller and centred, with an even black margin on all four sides. Keep its shapes, proportions and greys exactly as they are."),
    ("Wrong or invented letters", "every letter is exactly as in the photo: same letters, same order, same shapes. Letters that are not in the photo disappear, and their place takes the grey around it. Keep everything else exactly as it is."),
    ("Left and right differ", "the right half becomes an exact mirror image of the left half. Keep the left half and the black background exactly as they are."),
    ("Black holes inside", "black places inside the object that are not real gaps become #484848." + _KEEP),
    ("Gaps filled with grey", "gaps that go right through the object become solid black #000000, like the space outside." + _KEEP),
    ("Too little contrast", "spread the greys so the lowest panels are #484848 and the highest points #FAFAFA, with everything else in the same order between them. Keep every shape, size, position and contour and the black background exactly as they are."),
    ("Jagged outline", "redraw only the outer outline, clean and smooth; straight edges stay straight and corners stay sharp. Keep everything inside it and all greys exactly as they are."),
]

BUILTIN = [
    {"id": "v3-ornament", "name": "Ornament, buildings, panels, signs",
     "note": "Makes a height map: every flat area is one even grey, so panels come out flat. "
             "Try Nano Banana first, then ChatGPT.",
     "text": ORNAMENT},
    {"id": "v3-figure", "name": "People and animals",
     "note": "Smooth carved figure, nearer = lighter, no side light and no holes in the eyes.",
     "text": FIGURE},
    {"id": "v3-repair", "name": "Fix one fault",
     "note": "Send this in the same chat when the picture has a fault. One fault per message, twice at most; "
             "after that start a new chat.",
     "text": REPAIR.replace("{line}", FAULTS[0][1]), "template": REPAIR,
     "faults": [{"label": a, "line": b} for a, b in FAULTS]},
    {"id": "v2", "name": "Older prompt (v2)",
     "note": "Old version, only for comparison. Please use one of the first two prompts: this one leaves out frames and always makes a square picture.",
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
