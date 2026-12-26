"""features/relief.py — image -> smooth depth-map relief heightmap + STL.

Thin wrapper around the existing pipeline.generate_relief (no math change): it
exposes the relief params as a UI schema and adapts run() to the Feature contract.
"""
from pathlib import Path
from .base import Feature, ParamSpec

# when a setting shows: Clay mode | Photo mode of the relief engine | either | Clay mode with our relief engine |
# that or Photo | Clay mode the way before it
CLAY = {"param": "mode", "value": "clay"}
PHOTO = {"param": "mode", "value": "photo_relief"}
LIVE = {"param": "mode", "value": ["clay", "photo_relief"]}
CLAY_ENGINE = {"param": "clay_model", "value": "relief"}
ENGINE = {**CLAY_ENGINE, "or": PHOTO}
OLDER = {"param": "clay_model", "value": ["v2l", "da3mono"]}


class ReliefFeature(Feature):
    id = "relief"
    name = "Image → Relief"
    description = ("Turns a picture into a 16-bit heightmap and an STL for CNC carving. Clay mode reads a grey "
                   "clay or stone relief picture with our own relief engine: flat fields, round ornaments, "
                   "clean walls. Photo mode makes the relief straight from a normal photo.")
    inputs = ["image"]
    engine = "local"
    icon = "box"
    est_runtime = "~5 s – 4 min"
    vram = "~2–4 GB"
    output_kinds = ["Heightmap PNG", "STL mesh", "Shaded + 3D preview"]
    guide = [
        {"h": "1. Make the picture", "b": "Open Picture prompts, copy one into ChatGPT or Nano Banana together "
                                          "with your photo, and download the result in the largest size. In a hurry: "
                                          "set Mode to Photo and use the photo itself."},
        {"h": "2. Check it", "b": "Good pictures are grey on black, seen straight from the front, with one even "
                                  "grey for every flat area. 1500 px or more gives the finest detail."},
        {"h": "3. Generate and tune", "b": "The sliders and the fine tune beside the 3D view update the relief live. "
                                           "Bumpy fields: raise Flat areas. Rough skin: raise Smoothness. "
                                           "Shallow job (coin, plaque): raise Low relief."},
        {"h": "4. Take the right file", "b": "Aspire, ArtCAM, Carveco: 16-bit TIFF. LightBurn: 16-bit PNG. VCarve, "
                                             "Fusion: STL. JDPaint, Mach3, EZCAD: BMP (only 256 height steps, for "
                                             "shallow work). 3D printing: turn on Solid STL, then take the STL."},
    ]
    params = [
        ParamSpec("mode", "select", "clay", "Mode", control="seg",
                  help="Pick by what you upload. Tap an option below for details.",
                  choices=[{"value": "clay", "label": "Clay picture",
                            "desc": "Best quality. For a grey picture that looks like a clay or stone "
                                    "relief on black. Make it from any photo with ChatGPT or Nano "
                                    "Banana and the picture prompts below."},
                           {"value": "photo_relief", "label": "Photo",
                            "desc": "For a normal photo of one person, animal, medal or carving. No clay "
                                    "picture needed. The background is removed. For panels, buildings and "
                                    "the sharpest detail, a clay picture is still better. Free for "
                                    "commercial work."},
                           {"value": "photo", "label": "Photo (older)",
                            "desc": "The photo way before that: estimated depth, less clean fields and "
                                    "edges, no live 3D view. Its standard model is licensed for "
                                    "non-commercial use only."}]),
        ParamSpec("clay_model", "select", "relief", "Engine", control="seg",
                  depends_on=CLAY,
                  help="Which AI reads the heights. Tap an option for details.",
                  choices=[{"value": "relief", "label": "Relief engine",
                            "desc": "Our own network, trained on made-up and hand-made carvings. Flat fields "
                                    "stay flat, ornaments are round, walls are clean. Free for commercial "
                                    "work."},
                           {"value": "v2l", "label": "Depth V2 L",
                            "desc": "The way before the relief engine: Depth Anything V2 Large mixed with "
                                    "the picture's shading. Licence: non-commercial (CC-BY-NC 4.0)."},
                           {"value": "da3mono", "label": "Depth 3 Mono",
                            "desc": "The same older way with Depth Anything 3 Mono, slightly softer detail. "
                                    "Licence: Apache-2.0, safe for commercial work."}]),
        ParamSpec("clay_tiles", "select", "off", "Depth tiling",
                  depends_on={"param": "clay_model", "value": "v2l"},
                  help="Runs depth on overlapping tiles (focused on the face) for crisper eyes, "
                       "nose and lips. Slower; Off is one pass.",
                  choices=[{"value": "off", "label": "Off · 1 pass"}, {"value": "low", "label": "Low · 60 passes"},
                           {"value": "medium", "label": "Medium · 148 passes (~1.5 min)"},
                           {"value": "high", "label": "High · 276 passes"}]),
        ParamSpec("clay_profile", "select", "full", "Profile", control="seg",
                  depends_on=OLDER,
                  help="Full keeps the natural height curve; High speed deepens valleys for a bolder carve.",
                  choices=[{"value": "full", "label": "Full relief",
                            "desc": "Natural height curve. Best default."},
                           {"value": "high_speed", "label": "High speed",
                            "desc": "Gamma lift inside the subject: deeper valleys, bolder form, "
                                    "reads well on fast shallow cuts."}]),
        ParamSpec("flat_areas", "number", 0.7, "Flat areas", 0.0, 1.0, 0.05, control="slider",
                  depends_on=ENGINE,
                  help="Makes fields that should be flat exactly flat, and puts equal fields on one "
                       "level. Lower it if a gentle curve gets flattened."),
        ParamSpec("photo_detail", "number", 0.5, "Photo detail", 0.0, 1.0, 0.05, control="slider",
                  depends_on=PHOTO,
                  help="How much fine detail is taken from the photo: feathers, fur, folds, lettering. Lower it "
                       "if stains or grain of the photo show in the relief."),
        ParamSpec("clay_mix", "number", 0.25, "Shading mix", 0.0, 0.6, 0.05, control="slider",
                  depends_on=OLDER,
                  help="How much of the image's brightness goes straight into the height. "
                       "Higher = more surface texture, lower = smoother form from depth."),
        ParamSpec("clay_detail", "number", 0.5, "Carved detail", 0.0, 1.0, 0.05, control="slider",
                  depends_on=LIVE,
                  help="Strength of the small shapes: folds, veins, hair, texture. "
                       "0.5 = as in the picture."),
        ParamSpec("clay_smooth", "number", 0.5, "Smoothness", 0.0, 1.0, 0.05, control="slider",
                  depends_on=LIVE,
                  help="Removes surface noise (ripples, grain, JPEG specks) while keeping carved "
                       "edges. Raise it if faces look bumpy; lower it for sharper texture."),
        ParamSpec("groove", "number", 0.5, "Groove depth", 0.0, 1.0, 0.05, control="slider",
                  depends_on=ENGINE,
                  help="Depth of the valleys between petals, leaves and ornaments. "
                       "0.5 = as in the picture."),
        ParamSpec("clay_pit", "number", 0.3, "Pit limiter", 0.0, 1.0, 0.05, control="slider",
                  depends_on=OLDER,
                  help="Stops dark spots (pupils, deep shadows) from carving holes. "
                       "Higher = shallower eyes and creases."),
        ParamSpec("clay_curve", "number", 1.0, "Height curve", 0.6, 1.6, 0.05, control="slider",
                  depends_on=LIVE,
                  help="Above 1 deepens the valleys for a bolder carve; below 1 flattens the "
                       "relief so low areas rise."),
        ParamSpec("clay_base", "number", 0.2, "Base height", 0.0, 0.6, 0.05, control="slider",
                  depends_on=ENGINE,
                  help="How far the lowest part of the subject stands above the plate, as a share of "
                       "the relief depth. Not used when the picture fills its whole frame."),
        ParamSpec("low_relief", "number", 0.0, "Low relief", 0.0, 1.0, 0.05, control="slider",
                  depends_on=ENGINE,
                  help="For coins, plaques and shallow cuts: flattens the big forms but keeps the fine "
                       "carving. Use it with a small relief depth."),
        ParamSpec("ft_brightness", "number", 0, "Brightness", -100, 100, 1, control="slider", group="hidden",
                  depends_on=LIVE,
                  help="Fine tune · Raises (+) or lowers (−) the whole relief. Updates live after a result."),
        ParamSpec("ft_contrast", "number", 0, "Contrast", -100, 100, 1, control="slider", group="hidden",
                  depends_on=LIVE,
                  help="Fine tune · Spreads heights apart around mid-height (+) or pulls them together (−). Updates live after a result."),
        ParamSpec("ft_intensity", "number", 0, "Intensity", -100, 100, 1, control="slider", group="hidden",
                  depends_on=LIVE,
                  help="Fine tune · Scales all heights: stronger (+) or softer (−) relief. Updates live after a result."),
        ParamSpec("ft_highlights", "number", 0, "Highlights", -100, 100, 1, control="slider", group="hidden",
                  depends_on=LIVE,
                  help="Fine tune · Lifts (+) or lowers (−) only the highest parts. Updates live after a result."),
        ParamSpec("ft_shadows", "number", 0, "Shadows", -100, 100, 1, control="slider", group="hidden",
                  depends_on=LIVE,
                  help="Fine tune · Lifts (+) or lowers (−) only the lowest parts. Updates live after a result."),
        ParamSpec("ft_midtones", "number", 0, "Midtones", -100, 100, 1, control="slider", group="hidden",
                  depends_on=LIVE,
                  help="Fine tune · Lifts (+) or lowers (−) only the middle heights. Updates live after a result."),
        ParamSpec("picture_kind", "select", "auto", "Picture type", control="seg", group="advanced",
                  depends_on=CLAY_ENGINE,
                  help="What the grey of the picture means. Auto is right for nearly all pictures.",
                  choices=[{"value": "auto", "label": "Auto", "desc": "The engine judges it itself."},
                           {"value": "clay", "label": "Clay",
                            "desc": "Shaded like a real clay or stone relief, with light and shadow."},
                           {"value": "height", "label": "Height map",
                            "desc": "Already a height map: lighter = higher, no light or shadow."}]),
        ParamSpec("background", "select", "auto", "Background", control="seg", group="advanced",
                  depends_on=ENGINE,
                  help="What becomes the empty plate around the relief. Tap an option for details.",
                  choices=[{"value": "auto", "label": "Auto",
                            "desc": "A plain background is removed (black is best). A picture that fills "
                                    "its frame is kept whole."},
                           {"value": "remove", "label": "Remove",
                            "desc": "Also cuts the subject out of a busy background."},
                           {"value": "keep", "label": "Keep",
                            "desc": "The whole picture becomes relief, with its border."}]),
        ParamSpec("clay_res", "select", "1260", "Depth resolution", group="advanced",
                  depends_on=OLDER,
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
        ParamSpec("relief_depth_mm", "number", 8.0, "Relief depth", 0.2, 20, 0.1, control="slider",
                  suffix=" mm", help="Physical carve depth of the relief."),
        ParamSpec("pixel_mm", "number", 0.1, "Pixel size", 0.02, 0.5, 0.01, control="slider",
                  suffix=" mm/px", help="Real-world size of one pixel of the uploaded image → sets "
                                        "the plate size. Output size does not change it."),
        ParamSpec("carve_side", "select", "raised", "Carve side", control="seg",
                  help="Which way the relief goes. Tap an option for details.",
                  choices=[{"value": "raised", "label": "Raised",
                            "desc": "The picture stands up from the plate. The normal choice."},
                           {"value": "sunk", "label": "Sunk",
                            "desc": "The picture is carved down into the plate."},
                           {"value": "mould", "label": "Mould",
                            "desc": "Sunk and mirrored, for casting or pressing: the copy you take out "
                                    "of it is raised and the right way round."}]),
        ParamSpec("out_size", "select", "original", "Output size", control="seg",
                  help="Pixel size of the heightmap PNG (long side). The plate keeps the same mm size; "
                       "only the detail per mm changes. Tap an option for details.",
                  choices=[{"value": "original", "label": "Original",
                            "desc": "Same pixels as the uploaded image. Fastest."},
                           {"value": "2k", "label": "2K",
                            "desc": "2048 px long side. Smoother curves and finer tool paths."},
                           {"value": "4k", "label": "4K",
                            "desc": "4096 px long side, for large plates and fine finishing passes. Slower: every "
                                    "slider change takes longer to rebuild. The relief engine reads the picture at "
                                    "up to 2048 px and enlarges the finished relief smoothly, so a picture larger "
                                    "than 2048 px gives no extra detail."}]),
        ParamSpec("stl_full", "bool", False, "Full-size STL",
                  help="Off: the STL keeps the size of the uploaded picture and only the heightmap gets 2K/4K. "
                       "On: the STL follows Output size. Both stop at 2048 px. A 1250 px STL is about 160 MB, "
                       "a 2048 px one about 420 MB."),
        ParamSpec("make_solid", "bool", False, "Solid STL (3D printing)",
                  help="Off: the STL is the carved surface only, as CNC programs want it. On: it gets walls and "
                       "a 2 mm floor, so a 3D printer can print it. The file becomes about twice as large."),
    ]

    def run(self, inputs, params, out_dir):
        from pipeline import generate_relief, ReliefParams
        fields = ReliefParams.__dataclass_fields__
        rp = ReliefParams(**{k: v for k, v in params.items() if k in fields})
        rp.clay_res = int(rp.clay_res or 1260)
        rp.colormap = "off"        # heat-map view removed from this feature
        rp.make_preview = rp.mode != "photo"  # 3D preview (updates live); the older Photo mode: PNG + STL only
        rp.surface_smooth = 0.0    # no polish blur — the tiled depth IS the detail; the hidden
                                   # 0.3 bilateral (sigmaSpace ~5px) was softening the carve
        rp.fig_span = 1.0 - rp.base_height         # Photo mode: the top is exactly the relief depth asked for
        arts = generate_relief(inputs["image"], str(out_dir), rp, backend="auto")
        params["clay_model"] = rp.clay_model       # what really ran: the engine may have been missing
        if rp.notes:
            params["_notice"] = " ".join(rp.notes)
        return arts
