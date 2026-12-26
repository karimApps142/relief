# Frontend guide (`web/`)

Vite + React 18 + TypeScript. No router, no state library, no UI kit. Light theme only. Verified against `web/src` on 2026-12-09.

**After any `web/src` change:** `cd web && npx tsc --noEmit -p . && npm run build`, then commit `web/dist/` with the source. `vite build` does not typecheck; `tsc` passes today, keep it that way.

## 1. Files

| File | Role |
|---|---|
| `main.tsx` | Mounts `<App/>` in StrictMode, imports `index.css` |
| `App.tsx` | Shell: rail, header, `section` (`'studio' \| 'chat'`), `comfyReady` gate, main grid |
| `studio.tsx` | `useStudio()`: all studio state, polling, run state machine, history rerun |
| `Controls.tsx` | Left panel: uploads (`DropField`: click or drop a file; `PicturePreview`: chosen picture with name and Replace, also takes a drop), schema-driven `ParamField`, `LoraField`, guide panel, clarity estimator/presets, img2img style-ref installer |
| `Results.tsx` | Right panel: idle/running/error/result views, artifact cards, before/after compare, metadata |
| `panels.tsx` | `ComfyWizard` (setup gate), `SystemPanel` (drawer), `HistoryPanel`, `LiteBanner`, `Toasts` |
| `api.ts` | Types + fetch wrappers for every `/api` route |
| `ds.tsx` | Design-system primitives: `Button`, `Switch`, `Slider`, `Segmented`, `Select` |
| `icons.tsx` | `Icon`, `featureIcon`, `STROKE` path table |
| `Chat.tsx`, `useChat.ts` | Local LLM chat (threads in localStorage, SSE streaming) |
| `markdown.tsx` | Hand-rolled markdown renderer (no raw HTML) |
| `index.css` | `--hf-*` tokens, keyframes, `.rs-hover` classes |

## 2. Data flow

1. Boot: `getFeatures()` → `features` in registry order; active = `features[0]`; `values[f.id] = defaults` for every feature. `getJobs()` once.
2. Rail: one button per feature (`featureIcon(f.icon)`, tooltip `f.name`), then Chat, VRAM bar, System.
3. Main: Chat if `section==='chat'`; `ComfyWizard` if `active.engine==='comfy' && !comfyReady`; otherwise `Controls` | `LiteBanner + Results`.
4. Per-feature state (`values`, `files`, `previews`, `files2`, `previews2`) is keyed by feature id, so uploads survive tab switches.
5. Generate → `runFeature(id, file, params, signal, file2, clientRun)` → multipart `file`, `file2`, `params` (JSON), `client_run` (a random token per run, so this browser recognises its own job in the live view). HTTP 409 = box busy (shown as a run error).

### Run state machine (`useStudio`)
- `idle → submitting → running → result | error`. `running` starts on the first `progress.active` or after 700 ms.
- Polls: `/api/progress` every 400 ms and elapsed every 100 ms while running; **every 1 s while not running** into `live` (the box's current job, any browser's); comfy/models/system status every 2.8 s **always** (also in Chat). Jobs list only at boot and after a successful run.
- Live re-tune (`studio.tsx`): with a relief result made in mode `clay` or `photo_relief`, changing a slider listed in `CLAY_LIVE` (`clay_*`, `ft_*`, `flat_areas`, `groove`, `low_relief`, …) calls `retuneRelief(job, values, false)` after 120 ms (shaded preview) and `retuneRelief(..., true)` 900 ms after the last change (heightmap + STL, record replaced; `relief_depth_mm`/`pixel_mm` trigger only the final). One request at a time, the latest settings win, 409 retries after 400 ms. `s.tuning` drives the "Updating…" chip. Artifact `shaded` is labelled "Shaded preview".
- Picture prompts (`ClayPrompts.tsx`, in `Controls.tsx` right under relief's Mode when it is Clay picture): button + modal listing `/api/clay-prompts` with Copy (falls back to `execCommand('copy')` because the box is plain http, where `navigator.clipboard` is unavailable).
- Clay result view (`Results.tsx` `ClayResultView`, shown when a relief record has `relief3d`, or `preview3d` with `meta.params.mode === 'clay'`): a large `ReliefViewer` (three.js, lazy-loaded chunk; decodes `relief3d.png` R/G into 16-bit heights and builds the plate mesh in the browser, falls back to GLB for old records; camera kept across live updates; relief surface only, no base slab; two looks, toggled by a button and remembered in localStorage `relief.viewStyle`: `color` (default, CNC-software style: a colour texture from `heightColors`, teal background gradient, green → copper by height RANK within the subject, steep walls darkened as outlines, glossy Phong, no tone mapping) and `gold` (metallic MeshStandard + RoomEnvironment); the camera starts straight on with the plate filling the view and is kept across live updates; depth = `relief_depth_mm` ÷ (`meta.input_width` × `pixel_mm`), falling back to the width in `meta.dimensions`), the Geometry Fine Tune panel on the right (`ft_*` params, group `hidden` so they are not in the left panel; rendered with `Controls.ParamField`; Reset sets them to 0), and small download buttons (PNG 16-bit, TIFF 16-bit, BMP 8-bit, STL, Image). Other image cards are not shown for Clay results.
- Cancel: aborts the fetch, calls `comfyInterrupt()` and `cancelRun()` (`POST /api/cancel`) unconditionally, drops the late result. Local jobs stop only if the feature registered a cancel hook (Vectorize does).

## 3. How a schema becomes controls (`Controls.tsx`)

- Uploads come from `needs_image` (label `input_labels.image` or "Input image"), `needs_image2` (`input_labels.image2` or "Second image"), `needs_mesh` (fixed "3D model", shares the `file` slot), `needs_audio` (fixed "Reference voice", shares the `file` slot, hidden when `values.mode` is `design`/`preset`, never blocks Generate).
- Generate is disabled when `(needs_image || needs_mesh) && !file` or `needs_image2 && !file2`.
- Params: `group==='basic'` shown, `'advanced'` in a collapsible section, anything else never rendered. `depends_on` = strict equality to one value or to one of a list, and the parent param must itself be visible (nested hiding, e.g. relief Clay mode hides Depth model and so DA3 variant).

| `control` | Renders | Notes |
|---|---|---|
| `slider` | `ds.Slider` | missing min/max/step → 0/1/0.01; badge shows value + `suffix` |
| `stepper` | `<input type=number>` + **Randomize** button | treat as seed-only |
| `seg` | `ds.Segmented` | |
| `select` | `ds.Select` | |
| `switch` | `ds.Switch` | |
| `textarea` | `<textarea rows=4>` | only control using `placeholder` |
| `lora` | `LoraField` | ignores the spec, reads/writes `values.loras`; the param **must** be named `loras` |
| anything else | label + help only, no input | |

- `choices`: `string[]` or `{value,label,desc?}[]` (normalised by `choiceList`). Compared as strings. If any choice has `desc`, `ChoiceNotes` (Controls.tsx) lists every option's description under a seg/select, the selected one highlighted; clicking a line selects it.
- `guide: [{h,b}]` → "How it works & tuning tips" panel.

To add a new control type: extend the `control` union in `api.ts` `ParamSpec`, add a branch in `ParamField`, put the component in `ds.tsx`, and (if it needs a value badge) extend `valueText`.

## 4. How results render (`Results.tsx`)

- **Viewer by file extension (`kindOf`)**: `.glb/.gltf` → `<model-viewer>`; png/jpg/jpeg/webp/svg → `<img>` (SVG in `<img>` never runs scripts; `image2svg` also sanitizes); wav/mp3/flac/ogg/m4a → `<audio>`; else → "download to open" card.
- **Label by key (`ARTLABEL`)**: heightmap, preview3d, stl, image, depth_16bit, depth_preview, normal, relief_heat, depth_heat, heat3d, audio, depth_map, relief_16bit, svg, svg_original. Other keys show raw.
- **Layout**: 2 columns for `relief`, `depthmap`, `relief_ai`; else 1 column (max 520 px).
- **Compare**: ids `upscale, clarity, img2img, image_edit, room_mockup, apply_texture` with the upload still in memory → before/after slider on the first image artifact, **all other artifacts hidden**. Fullscreen overlay closes on Esc.
- **Running view**: comfy shows Time left / Node / Elapsed; local shows Phase / Tiles / Elapsed and a phase stepper. `p.preview` card shows `p.preview_label` (falls back to relief_ai's caption); the `<img>` reloads whenever the URL changes, so a live preview just publishes new URLs.
- **Meta rows**: Duration, Dimensions, File size, Seed, Model. `meta.params` is not shown. `meta.notice` (from `params["_notice"]`) shows as a warning banner.
- **Open-ended progress** (`p.open_ended`, e.g. Vectorize's token budget): shows the token count and "runs until the design is finished" instead of % and ETA.
- **History**: clicking a job only re-applies its params to the feature (no reopening of old artifacts).
- **Live on the box** (`watching` = not running here and `live.job` exists and isn't this browser's `client_run`): idle pane → full `RunView` of that job with a `LiveBanner` (feature, who started it, elapsed, input thumbnail); result/error on screen → compact banner with **Watch**. Cancel there asks for confirmation, then `cancelRun()` + `comfyInterrupt()`. Generate shows **Box busy** (disabled). When the job ends: if the pane was idle, its record opens (switching to its feature; `record.input` = its input so compare doesn't use this browser's upload), else a toast; no record → "stopped (failed or cancelled)" toast.

## 5. Every place a feature id is hardcoded

| Location | Ids | Purpose | New feature needs it? |
|---|---|---|---|
| `App.tsx` `comfyReady` | relight/portrait → `iclight`+`relight_models`; image3d → `hy3dwrap`+`hunyuan3d_models`; clarity → `usdu`+`clarity_models`; image_edit/room_mockup/apply_texture/relief_ai → `gguf`+`qwen_edit_models`; else → all `comfy.models` (Krea core) | Setup gate | **Yes** for a comfy feature with its own models/nodes |
| `panels.tsx` `ComfyWizard` (`isRelight`, `isImage3d`, `isClarity`, `isImageEdit`, `nodeKey`, step text, sizes) | same groups | Setup steps and checklist | **Yes**, keep in sync with `comfyReady` |
| `api.ts` `ComfyStatus` | status keys | Types | **Yes** if you add a `status()` key |
| `panels.tsx` `SystemPanel` model list | models + hunyuan3d + clarity only | Status display | Optional |
| `Results.tsx` `compareArt` | upscale, clarity, img2img, image_edit, room_mockup, apply_texture | Before/after | For image → image features |
| `Results.tsx` grid | relief, depthmap, relief_ai | 2-column | Optional |
| `Results.tsx` preview caption | relief_ai text (default) | Mid-run preview | No: pass `label` to `set_preview` |
| `Results.tsx` `ARTLABEL` | artifact keys | Labels | Optional |
| `App.tsx` rail dot, `panels.tsx` `LiteBanner`, `Controls.tsx` `liteRelief`, "Final STL size" | relief | Lite-mode hints | No |
| `Controls.tsx` `CLARITY_PRESETS`, `clarityRuns`, `clarityEstimateSec`, `calibrateClarity` | clarity | Presets, time estimate (mirrors `features/clarity._estimate_runs`) | No |
| `Controls.tsx` style-ref installer | img2img `style_ref`, `krea2_edit_models`, `nodes.krea2edit` | Add-on installer | Only for a similar add-on |
| `Controls.tsx` `needs_audio` block | param `mode` = design/preset | Hides voice upload | Beware if your audio feature has a `mode` param |

No hardcoding for `mesh_relief`, `text2img`, `cutout`, `face_restore`, `text2speech`. Note `Object.values({}).every(...)` is `true`, so a missing model map counts as ready.

## 6. Design system

- Styling is inline `style={{...}}` with CSS variables. Classes: `.rs-hover`, `.rs-hover-border`. Keyframes: `rs-pulse, rs-shimmer, rs-spin, rs-rise, rs-blink`.
- Tokens in `index.css :root`: `--hf-bg`, `--hf-surface-1/2/3/inset`, `--hf-border(-subtle/-strong/-focus)`, `--hf-text-primary/secondary/tertiary/disabled/inverse`, `--hf-action(-hover/-active/-fg/-disabled)`, `--hf-accent(-hover/-dim/-fg)`, `--hf-success/warning/danger/info` (+`-dim`), `--hf-fill-soft/medium/strong`, `--hf-shadow-xs…xl`, `--hf-font-sans/mono`. Note `--hf-white` is near-black (`#16191F`), remapped from a dark theme.
- `ds.tsx`: `Button({variant:'primary'|'secondary'|'ghost', size:'sm'|'md'|'lg', block, loading, disabled})`, `Switch({checked,onChange})`, `Slider({value,min,max,step,onChange})`, `Segmented({options,value,onChange})`, `Select({options,value,onChange})`. No Input/Card/Modal: copy the inline styles from a neighbour.
- Tailwind is installed but generates nothing (no `@tailwind` directives). Don't use utility classes.
- Icons: add `name: ['<path d>', …]` to `STROKE` in `icons.tsx` (24×24, stroke `currentColor`), then set `icon = "name"` on the Feature. Unknown → `cube`.
- Fonts (Geist) and `<model-viewer>` load from the network; offline they fail.

## 7. `api.ts` exports

- Types: `Choice`, `ParamSpec`, `FeatureSchema`, `RunMeta`, `RunRecord`, `Progress`, `SystemInfo`, `ModelsStatus`, `ComfyStatus`, `LlmModel`, `LlmSampling`, `LlmProgress`, `LlmStatus`, `ChatMessage`, `ChatDelta`, `ChatTimings`, `UploadProgress`.
- Studio: `getFeatures`, `runFeature(id,file,params,signal?,file2?)`, `getProgress`, `getSystem`, `getJobs`.
- Models/ComfyUI: `getModelsStatus` (returns `{installed:false}` on error), `modelsDownload`, `getComfyStatus`, `comfyInstall`, `comfyDownload`, `comfyInstallKrea2Edit`, `comfyStart`, `comfyRestart`, `comfyInterrupt`.
- LoRA: `getLoras`, `uploadLora(file,onProgress)` (XHR).
- LLM: `getLlmStatus`, `llmInstallPrebuilt`, `llmInstall`, `llmDownload`, `llmStart`, `llmStop`, `streamChat`.
- Helpers: `choiceList`, `choiceLabel`, `fmtDur`, `relativeTime`.

## 8. Dev

- `npm run dev` → :5173, proxies `/api` to `RELIEF_API` or `http://localhost:8000` (run `./start.sh` too).
- Prod: `server.py` mounts `web/dist` at `/` if it exists at import.
- localStorage keys: `relief.chat.threads.v1` (max 40), `relief.chat.settings.v1`, `relief.clarity.secPerPixelStep`.
- No lint, tests or formatter configured.
