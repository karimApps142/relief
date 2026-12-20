"""features/relief.py — image -> smooth depth-map relief heightmap + STL.

Thin wrapper around the existing pipeline.generate_relief (no math change): it
exposes the relief params as a UI schema and adapts run() to the Feature contract.
"""
from pathlib import Path
from .base import Feature, ParamSpec


class ReliefFeature(Feature):
    id = "relief"
    name = "Image → Relief"
    description = ("High-resolution TILED monocular-depth heightmap (16-bit PNG) + STL. "
                   "Tiling recovers facial detail a single depth pass smooths away. "
                   "Clay-render mode turns a grey relief render on black into a crisp carve.")
    inputs = ["image"]
    engine = "local"
    icon = "box"
    est_runtime = "~5 s – 4 min"
    vram = "~2–4 GB"
    output_kinds = ["Heightmap PNG", "STL mesh", "Shaded + 3D preview (Clay mode)"]
    params = [
        ParamSpec("mode", "select", "photo", "Mode", control="seg",
                  help="Pick by what you upload. Tap an option below for details.",
                  choices=[{"value": "photo", "label": "Photo",
                            "desc": "For normal photos. Tiled depth recovers facial detail "
                                    "from a real picture."},
                           {"value": "clay", "label": "Clay render",
                            "desc": "For an image that already looks like a grey clay or stone "
                                    "relief on a black background (for example one made with "
                                    "ChatGPT or Nano Banana). Depth gives the form and the image's "
                                    "own shading gives crisp carved detail. Not for normal photos: "
                                    "skin colour and lighting would turn into bumps."}]),
        ParamSpec("clay_model", "select", "v2l", "Depth model", control="seg",
                  depends_on={"param": "mode", "value": "clay"},
                  help="Which AI model reads the 3D form. Tap an option for details.",
                  choices=[{"value": "v2l", "label": "Depth Anything V2 L",
                            "desc": "Best detail on clay renders (tested). 10 s, 3 GB. "
                                    "Licence: non-commercial (CC-BY-NC 4.0)."},
                           {"value": "da3mono", "label": "Depth Anything 3 Mono",
                            "desc": "Slightly softer detail, about as fast. Licence: Apache-2.0, "
                                    "safe for commercial work."}]),
        ParamSpec("clay_tiles", "select", "off", "Depth tiling",
                  depends_on={"param": "clay_model", "value": "v2l"},
                  help="Runs depth on overlapping tiles (focused on the face) for crisper eyes, "
                       "nose and lips. Slower; Off is one pass.",
                  choices=[{"value": "off", "label": "Off · 1 pass"}, {"value": "low", "label": "Low · 60 passes"},
                           {"value": "medium", "label": "Medium · 148 passes (~1.5 min)"},
                           {"value": "high", "label": "High · 276 passes"}]),
        ParamSpec("clay_profile", "select", "full", "Profile", control="seg",
                  depends_on={"param": "mode", "value": "clay"},
                  help="Full keeps the natural height curve; High speed deepens valleys for a bolder carve.",
                  choices=[{"value": "full", "label": "Full relief",
                            "desc": "Natural height curve. Best default."},
                           {"value": "high_speed", "label": "High speed",
                            "desc": "Gamma lift inside the subject: deeper valleys, bolder form, "
                                    "reads well on fast shallow cuts."}]),
        ParamSpec("clay_mix", "number", 0.25, "Shading mix", 0.0, 0.6, 0.05, control="slider",
                  depends_on={"param": "mode", "value": "clay"},
                  help="How much of the image's brightness goes straight into the height. "
                       "Higher = more surface texture, lower = smoother form from depth."),
        ParamSpec("clay_detail", "number", 0.5, "Carved detail", 0.0, 1.0, 0.05, control="slider",
                  depends_on={"param": "mode", "value": "clay"},
                  help="Adds the image's medium-size shading (folds, petals, hat texture) "
                       "that the depth model smooths away."),
        ParamSpec("clay_smooth", "number", 0.5, "Smoothness", 0.0, 1.0, 0.05, control="slider",
                  depends_on={"param": "mode", "value": "clay"},
                  help="Removes surface noise (skin grain, JPEG specks) while keeping carved "
                       "edges. Raise it if faces look bumpy; lower it for sharper texture."),
        ParamSpec("clay_pit", "number", 0.3, "Pit limiter", 0.0, 1.0, 0.05, control="slider",
                  depends_on={"param": "mode", "value": "clay"},
                  help="Stops dark spots (pupils, deep shadows) from carving holes. "
                       "Higher = shallower eyes and creases."),
        ParamSpec("clay_curve", "number", 1.0, "Height curve", 0.6, 1.6, 0.05, control="slider",
                  depends_on={"param": "mode", "value": "clay"},
                  help="Above 1 deepens the valleys for a bolder carve; below 1 flattens the "
                       "relief so low areas rise."),
        ParamSpec("ft_brightness", "number", 0, "Brightness", -100, 100, 1, control="slider", group="hidden",
                  depends_on={"param": "mode", "value": "clay"},
                  help="Fine tune · Raises (+) or lowers (−) the whole relief. Updates live after a result."),
        ParamSpec("ft_contrast", "number", 0, "Contrast", -100, 100, 1, control="slider", group="hidden",
                  depends_on={"param": "mode", "value": "clay"},
                  help="Fine tune · Spreads heights apart around mid-height (+) or pulls them together (−). Updates live after a result."),
        ParamSpec("ft_intensity", "number", 0, "Intensity", -100, 100, 1, control="slider", group="hidden",
                  depends_on={"param": "mode", "value": "clay"},
                  help="Fine tune · Scales all heights: stronger (+) or softer (−) relief. Updates live after a result."),
        ParamSpec("ft_highlights", "number", 0, "Highlights", -100, 100, 1, control="slider", group="hidden",
                  depends_on={"param": "mode", "value": "clay"},
                  help="Fine tune · Lifts (+) or lowers (−) only the highest parts. Updates live after a result."),
        ParamSpec("ft_shadows", "number", 0, "Shadows", -100, 100, 1, control="slider", group="hidden",
                  depends_on={"param": "mode", "value": "clay"},
                  help="Fine tune · Lifts (+) or lowers (−) only the lowest parts. Updates live after a result."),
        ParamSpec("ft_midtones", "number", 0, "Midtones", -100, 100, 1, control="slider", group="hidden",
                  depends_on={"param": "mode", "value": "clay"},
                  help="Fine tune · Lifts (+) or lowers (−) only the middle heights. Updates live after a result."),
        ParamSpec("clay_res", "select", "1260", "Depth resolution", group="advanced",
                  depends_on={"param": "mode", "value": "clay"},
                  help="Working size of the single depth pass. Drops to a smaller size "
                       "automatically if the GPU runs out of memory.",
                  choices=[{"value": "1260", "label": "1260 px"}, {"value": "1036", "label": "1036 px"},
                           {"value": "770", "label": "770 px"}]),
        ParamSpec("depth_model", "select", "depth-anything", "Depth model", control="seg",
                  depends_on={"param": "mode", "value": "photo"},
                  help="Monocular-depth model that estimates 3D shape from one photo.",
                  choices=[{"value": "depth-anything", "label": "Depth-Anything"},
                           {"value": "depth-anything-3", "label": "DA3"},
                           {"value": "sapiens", "label": "Sapiens"}]),
        ParamSpec("tile_detail", "select", "medium", "Tile detail",
                  depends_on={"param": "mode", "value": "photo"},
                  help="Finer tiling recovers facial detail. Off = 1 pass, Max = 144 tiles (slower). "
                       "Each tile now runs at higher resolution for a crisper carve.",
                  choices=[{"value": "off", "label": "Off · 1 pass"}, {"value": "low", "label": "Low · 9"},
                           {"value": "medium", "label": "Medium · 36"}, {"value": "high", "label": "High · 64"},
                           {"value": "ultra", "label": "Ultra · 100"}, {"value": "max", "label": "Max · 144"}]),
        ParamSpec("face_crop", "bool", True, "Face crop",
                  depends_on={"param": "mode", "value": "photo"},
                  help="Auto-detect the face and concentrate the tile budget there (sharper + faster)."),
        ParamSpec("da3_variant", "select", "DA3MONO-LARGE", "DA3 variant",
                  help="Model size — only for Depth-Anything-3.",
                  depends_on={"param": "depth_model", "value": "depth-anything-3"},
                  choices=[{"value": "DA3MONO-LARGE", "label": "DA3MONO-LARGE"},
                           {"value": "DA3-LARGE", "label": "DA3-LARGE"}, {"value": "DA3-GIANT", "label": "DA3-GIANT"},
                           {"value": "DA3-BASE", "label": "DA3-BASE"}, {"value": "DA3-SMALL", "label": "DA3-SMALL"}]),
        ParamSpec("relief_depth_mm", "number", 8.0, "Relief depth", 2, 20, 0.5, control="slider",
                  suffix=" mm", help="Physical carve depth of the relief."),
        ParamSpec("pixel_mm", "number", 0.1, "Pixel size", 0.02, 0.5, 0.01, control="slider",
                  suffix=" mm/px", help="Real-world size of one pixel of the uploaded image → sets "
                                        "the plate size. Output size does not change it."),
        ParamSpec("out_size", "select", "original", "Output size", control="seg",
                  help="Pixel size of the heightmap PNG (long side). The plate keeps the same mm size; "
                       "only the detail per mm changes. Tap an option for details.",
                  choices=[{"value": "original", "label": "Original",
                            "desc": "Same pixels as the uploaded image. Fastest."},
                           {"value": "2k", "label": "2K",
                            "desc": "2048 px long side. Smoother curves and finer tool paths."},
                           {"value": "4k", "label": "4K",
                            "desc": "4096 px long side, for large plates and fine finishing passes. "
                                    "Slower: each rebuild after a slider change takes ~10 s. Clay mode re-fuses "
                                    "the image's shading at 4K. For truly new detail, upscale the image first."}]),
        ParamSpec("stl_full", "bool", False, "Full-size STL",
                  help="Off: the STL keeps the uploaded image's size (small file, same as before) and only "
                       "the heightmap PNG gets 2K/4K. On: the STL follows Output size up to 2048 px "
                       "(a 2K STL is about 400 MB)."),
    ]

    def run(self, inputs, params, out_dir):
        from pipeline import generate_relief, ReliefParams
        fields = ReliefParams.__dataclass_fields__
        rp = ReliefParams(**{k: v for k, v in params.items() if k in fields})
        rp.clay_res = int(rp.clay_res or 1260)
        rp.colormap = "off"        # heat-map view removed from this feature
        rp.make_preview = rp.mode == "clay"   # Clay: 3D preview (updates live); Photo: PNG + STL only
        rp.surface_smooth = 0.0    # no polish blur — the tiled depth IS the detail; the hidden
                                   # 0.3 bilateral (sigmaSpace ~5px) was softening the carve
        return generate_relief(inputs["image"], str(out_dir), rp, backend="auto")
