# The relief engine (Clay mode)

How a grey picture of a relief becomes a height map that is ready to carve. This is the default way of the
`relief` feature (`mode="clay"`). `mode="photo_relief"` (**Photo**) makes the relief straight from a photo, see below.
There are no other ways: the older depth models were removed on 2026-12-29.

The program does not make pictures. The client turns a photo into a grey clay picture with ChatGPT or Nano
Banana and one of our prompts (`clay_prompts.py`, shown under **Picture prompts**).

## Steps

| # | Step | Code | Runs on |
|---|---|---|---|
| 1 | Open: camera turn (`upright`, survives damaged camera data), 16-bit grey kept, transparent parts black. A file that is no picture gives `PictureError` with a plain message | `relief_picture.open_picture` | CPU |
| 2 | Outline of the subject as a smooth curve, or "the picture fills its frame" | `relief_picture.outline`, `relief_outline.subject` | CPU |
| 3 | The network reads the heights | `relief_picture.raw_height` → `backends.*.relief_height` → `relief_net.predict` (with `relief_windows`) | GPU |
| 4 | Clean-up: flat fields flat, no ripples, sliders | `relief_picture.finish` → `relief_polish.low_relief`, `polish` | CPU |
| 5 | Wanted size, geometry fine tune | `relief_outline.upsample`, `relief_clay.fine_tune` | CPU |
| 6 | Raised / sunk / mould, then the files | `pipeline._carve_side`, `_export_relief`, `relief_export` | CPU |

`pipeline._clay_inputs` keeps the result of steps 2 and 3 in `_RAW_CACHE`: a slider opens the file again and
repeats steps 4 to 6, never the network. While a slider moves, `clay_retune(final=False)` does them on a small copy (`LIVE_MAX`).

Heights are float32 0..1 everywhere: 0 is the plate, 1 the highest point. `sil` is the coverage of the subject.

## Settings

| Setting (`ReliefParams`) | UI | Goes to |
|---|---|---|
| `flat_areas` 0.7 | Flat areas | `polish(flat=)`: fields that are meant to be flat become exactly flat, equal fields share one level |
| `clay_detail` 0.5 | Carved detail | `polish(details=)`; 0.5 = as read from the picture |
| `deepen` 0.3 | Deeper details | `polish(deepen=)`: bolder feathers, scales, hair, petals; flat fields and the strip beside them stay. 0 = off |
| `clay_smooth` 0.5 | Smoothness | `polish(smoothing=)` |
| `groove` 0.5 | Groove depth | `polish(groove=)`; 0.5 = as read |
| `clay_curve` 1.0 | Height curve | `polish(curve=)` |
| `clay_base` 0.2 | Base height | `polish(base=)`; 0 when the picture fills its frame (no plate shows) |
| `clean_outline` on | Clean outline (advanced) | `relief_picture.enlarge` (long side below 2048 px: up to 2×, at most 3072 px) before reading, and `relief_polish.even_rim` after it (strip of `RIM_CLAY` or `RIM_PHOTO` px): no teeth along the outline. Off = read at the file's size |
| `low_relief` 0 | Low relief | `low_relief(amount)`: flattens the big forms, keeps the fine carving |
| `picture_kind` auto | Picture type | hint for the network: how much of the grey is height (`KIND_HINT`) |
| `background` auto | Background | `outline`: auto, remove (with the AI mask) or keep |
| `ft_*` 0 | Geometry Fine Tune | `relief_clay.fine_tune` |
| `carve_side` raised | Carve side | `relief_export.side`: raised, sunk, mould (sunk + mirrored) |

`relief_picture.advice` returns plain hints (colour photo, small picture, even border). They end up in
`params.notes` → `_notice` on the result card.

## The network

- `relief_net.ReliefNet`: U-Net with 31.8 M parameters. In: grey, coverage, depth guess, hint. Out: height at the
  size of the picture (long side 1024 to 2048 px, other pictures are resized to that range).
- **Large pictures are read twice** (`relief_windows.py`, no torch in it): once as a whole at 1024 px for the levels
  of the big parts, and once in overlapping close-up windows of 768 px for the fine relief. Each window is then
  stretched and shifted by smooth amounts until its broad levels agree with the whole picture. Every reading is
  averaged with that of the mirrored picture. The progress bar counts the windows.
- Next to it runs **Depth-Anything-V2-Small**, unchanged (Apache-2.0): it sees which parts lie in front.
- **Files:** `data/models/relief_net/relief_net.pt` and `data/models/relief_net/da2s/`. They are **not in git**
  (`data/` is ignored): copy them by hand. `model_manager.relief_net_present()` checks them; without them Clay
  mode stops with a message (`pipeline._check_engine`).
- **Core weights:** the engine also needs **Download models** (BiRefNet). Without it the whole program is in lite
  mode, and Clay mode gives a rough stand-in with the note "Do not carve it".
- **Licence:** our own weights plus Apache-2.0, so free for commercial work.
- **Memory:** about 1 GB per million pixels, so at most about 1.5 GB: one window or the whole at 1024 px at a time.
  On Windows a full graphics card does not raise an error, it spills into slow shared memory; `relief_net._sizes`
  therefore asks how much is free and reads that part at a smaller size.
- **Lite mode** (`LiteBackend.relief_height`) is a crude stand-in made from brightness, only for tests and UI work.

### Training

The training code, the made-up reliefs and the hand-made reliefs stay on the GPU box in
`F:\relief\_relieftrain\` (git-ignored, never commit them: this repo is public). Made-up reliefs (ornaments,
panels, figures, flowers, lettering) and hand-made carvings are rendered as clay pictures with random light, tone,
material grey, blur, grain and JPEG damage; the network learns the height behind the picture. To use a new
version, copy its `relief_net.pt` over the old file and restart the server.

## Photo mode (`mode="photo_relief"`, `relief_photo.py`)

For one person, animal, medal or carving in an ordinary photo. Clean-up, sliders, 3D view, retune and files are those
of the engine; only steps 2 and 3 differ:

1. **Shape:** `backends.*.photo_relief` → `models.photo_relief`: **Depthue Relief 2** reads the whole photo at 770 px.
   It gives smooth forms on a flat background and ignores stains, but fine lines come out soft.
2. **Cut-out** (`cut_out`): the BiRefNet mask, plus parts it left out that a plain ground sets apart *and* that stand up
   from the ground (leaves beside a head, not a shadow). With `background=auto` a photo whose surroundings are not flat
   is relief all over and is kept whole.
3. **Fine detail** (`with_detail`): `photo_detail` (0.5, slider **Photo detail**) times the small shapes our own network
   reads from the same photo. More brings feathers and lettering, but also stains and grain. It is live: both readings
   are cached.

On clay pictures our network alone is clearly better (test of 2026-12-26 on reliefs with known heights, correlation
.93 against .69 on made-up ones, .79 against .55 on hand-made ones), so Clay mode stays the default.

**Weights:** `depthue/depthue-relief-2` (99 MB, Apache-2.0) at a fixed version, fetched into `data/models/depthue/` on
first use (`model_manager.fetch_depthue`). Keep its `LICENSE` and `NOTICE` there. Without our own network the mode still
runs, without the fine detail and with a note.

## Files for the machine

`_export_relief` writes a 16-bit PNG with its real size (DPI) and the STL. `GET /api/jobs/<job>/<name>.tif` and
`.bmp` are made on the fly from the 16-bit PNG (`relief_export.convert`).

| Program | File |
|---|---|
| Aspire, ArtCAM, Carveco | 16-bit TIFF |
| LightBurn | 16-bit PNG |
| JDPaint, Mach3, EZCAD | 8-bit BMP (256 steps, only for shallow work) |
| VCarve, Fusion | STL (the carved surface, open at the back) |
| 3D printing | STL with **Solid STL** on (`make_solid`: walls and a 2 mm floor) |

## Tests

`python test_outline.py`, `python test_polish.py`, `python test_relief_windows.py`, `python test_relief_picture.py`
(the whole way with the lite stand-in), `python test_relief_photo.py` (Photo mode), `RELIEF_BACKEND=lite python test_clay.py` (fine tune, live changes, output size, old results, prompts). The network itself is only
tested on the box.
