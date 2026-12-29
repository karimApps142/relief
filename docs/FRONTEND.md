# Frontend guide (`web/`)

Vite + React 18 + TypeScript + three.js. No router, no state library, no UI kit. Light theme only. Rewritten with the redesign of 2026-12-29.

**After any `web/src` change:** `cd web && npx tsc --noEmit -p . && npm run build`, then commit `web/dist/` with the source. `vite build` does not typecheck; `tsc` passes today, keep it that way.

## 1. Files

| File | Role |
|---|---|
| `App.tsx` | Page frame: menu (groups from `tools.ts`), machine card, toasts, drop/paste anywhere, Ctrl/Cmd+Enter |
| `studio.tsx` | `useStudio()`: all studio state, polling, runs, history, live tuning |
| `tools.ts` | **Everything the UI knows about a tool beyond its schema**: menu group, plain name, button text, engine parts, compare view, "Use in…" order, relief sections, setting labels, artifact names |
| `Stage.tsx` | Middle: title bar with view switch, the window (start, progress, error, result), files bar, recent results |
| `Inspector.tsx` | Right panel: picture rows, settings rows, sections, the one main button |
| `ReliefViewer.tsx`, `ModelViewer.tsx` | 3D views, lazy-loaded (relief plate; any other GLB) |
| `Setup.tsx`, `System.tsx` | Missing engine parts; drawer behind the machine card |
| `ClayPrompts.tsx` | Picture prompts window and the four example pictures |
| `LoraField.tsx`, `estimate.ts` | LoRA stack with upload; time estimate and presets of Enlarge → **Add detail** |
| `Chat.tsx`, `useChat.ts`, `markdown.tsx` | Local LLM chat (threads in localStorage, SSE), own markdown renderer (no raw HTML) |
| `ui.tsx`, `icons.tsx`, `index.css` | Shared controls, icons, all styling |
| `api.ts` | Types and fetch wrappers for every `/api` route |

## 2. State and data flow (`useStudio`)

1. Boot: `getFeatures()`; the open tool comes from the address (`#relief`, `#chat`), else the first feature. Back/Forward work.
2. `values`, `inputs`, `inputs2`, `records`, `errors` are keyed by feature id, so changing tools loses nothing. An input is `{file, url, name}`; `file` is null for a picture that is still on the box (opened from history) and is fetched when a run starts.
3. `generate()` sends `file`, `file2`, `params`, `client_run`. The run belongs to `runId`, not to the open tool. Stop or an error brings the previous result back. A run that ends while another tool is open gives a toast with **Open**.
4. Polls: `/api/progress` every 400 ms while running, else every 1 s into `live`; system/comfy/models every 2.8 s. A poll gives up after 10 s, and the next one waits for the last. Two failed polls set `offline` (banner, button disabled); it reconnects by itself.
5. A new picture clears the shown result; the old one stays in Recent.
6. `openJob(rec)` shows an old result with its settings and its picture (`input`/`input2` from `/api/jobs`). `sendTo(id, url)` takes a result picture into another tool (`second: true` in `tools.ts` fills the second picture, for the room mockup).

**Old results of merged tools:** `homeOf` (`tools.ts` `MOVED`) says which tool shows them; `settingsFrom` drops settings and choices that no longer exist. Their other settings are not taken over (only `clarity` → `upscale` is). A record without `clay_model` but with `clay_mix` is from a removed model.

**Live tuning:** on a relief made by today's models (`isLive`), a change in `LIVE` calls `retuneRelief(job, values, false)` after 120 ms; 900 ms after the last change in `LIVE_FILES` the files are rebuilt (`final`). One request at a time, the latest wins, 409 retries after 1 s. `filesOld` greys the download buttons, `tuning` shows "Updating…".

**Another browser's job:** `watching` = the box runs a job that is not ours. An empty tool shows it live, otherwise a note with **Watch**. Stopping it asks first. The main button waits.

## 3. Settings (`Inspector.tsx`)

- Picture rows come from `needs_image` / `needs_image2` (names from `input_labels`), `needs_mesh`, `needs_audio` (only when the param `mode` is `clone`).
- `relief` has sections (`tools.ts` `sections`; a param not listed there still shows above them). Other tools: `basic` rows, then **More settings** (`advanced`). `hidden` params show only if a section lists them.
- `depends_on`: equal to one value or one of a list, optional `or`; the parent must be visible too (`isVisible`).
- A setting's name shows `help` and all choice `desc` texts on hover, focus or tap. A changed value is bold; double-click a slider or **Reset** for the normal value.
- `pixel_mm` is shown as real **Width** in mm (`pixel_mm` × picture width); for 3D models **Long side** (× `resolution`). A width the user set is kept for the next picture.
- The main button is copper when there is something to make, plain "Make again" when the result matches the settings, disabled with the reason below it otherwise (`must` in `tools.ts` = a text that may not be empty).

| `control` | Component |
|---|---|
| `slider` | `SliderRow` (name, slider, number to type) |
| `stepper` | `NumberBox` + random button (for seeds) |
| `seg` / `select` | `Segmented` / `Select` |
| `switch`, `textarea` | `Switch`, text box (uses `placeholder`, shows `help` below) |
| `lora` | `LoraField`, reads and writes `values.loras`: the param **must** be named `loras` |

New control type: `control` union in `api.ts`, a branch in `ParamRow`, component in `ui.tsx`.

## 4. Results (`Stage.tsx`)

- `viewsOf()` turns artifacts into views by file ending: `relief3d` and `preview3d` → `ReliefViewer`, other GLB → `ModelViewer`, pictures and SVG → image, audio → player, the rest only in the files bar. Tools with `compare` open on before/after. More than 5 views use a list instead of buttons.
- Files bar: with a `heightmap` artifact, one button per kind of CNC program (`.tif`/`.bmp` are made by the server from the PNG); else one per artifact.
- Pictures on screen use `small(url, w)` (`?w=`, a WebP made by the server); downloads always use the full file. While the 3D code and data load, `Poster` shows the small shaded picture. The full input picture is not fetched only to read its size (`known` in `Inspector.tsx`).
- `ReliefViewer`: decodes `relief3d.webp` (R/G = 16-bit height, up to 2048 px; `.png` in older results) or loads a GLB; shading, shadow (`lightMap`, from the heights only) and colours are textures of that size, the mesh has up to `MESH_MAX` points and a lighter copy for turning on slow graphics chips; colours by height RANK (so the legend has no mm), or gold (`localStorage relief.viewStyle`). The camera stays put during live updates. Depth = `relief_depth_mm` ÷ (`meta.input_width` × `pixel_mm`).
- Progress: percent, time left from the real percent, phase list, preview picture. `open_ended` runs show a count instead.
- `meta.notice` shows as a warning; `guide` opens from the **?** button; `plainError()` explains common errors in plain words.

## 5. Where feature ids are hardcoded

| Location | Needed for a new feature? |
|---|---|
| `tools.ts` `TOOLS` | Recommended: group, name, button text. Without it the tool lands in "More" with its server name |
| `tools.ts` `need` (`CORE`, `SHAPE`, `CLARITY`, `EDIT`), `needIf` when one choice of a setting needs other parts | **Yes** for a comfy feature with its own models or nodes, else it waits for the full Krea core. `Setup.tsx` and the main button both read it |
| `api.ts` `ComfyStatus`, `System.tsx` list | **Yes** if you add a `status()` key |
| `tools.ts` `LABELS`, `ART`, `ICONS` | Optional: plainer setting names, artifact names, menu icon |
| `Inspector.tsx`: `relief` mode, presets and time of `upscale` → `detail` | No |
| `Stage.tsx`: `relief` examples and lite note, `room_mockup` view name, `ORDER` | No |

An installed but stopped engine does not block: the server starts it with the run (up to about a minute).

## 6. Look

- One painted machine body (`--body`, `--panel`), one dark window for the work (`--win-1/2`), copper (`--copper`) only for the next step, petrol (`--petrol`) for selection. `--ramp` is the 3D view's height colours, used for the legend and progress.
- Font: Archivo variable (`@fontsource-variable/archivo`, bundled, works offline). Nothing loads from the internet.
- All classes are in `index.css`; inline styles only for one-off sizes. Below 900 px the page stacks and the menu becomes a drawer.
- Words: plain, short, no jargon in names; the technical text belongs in `help`.
- Icons: add `name: ['<path d>']` to `STROKE` in `icons.tsx` (24×24), then `icon = "name"` on the Feature.

## 7. Dev

- `npm run dev` → :5173, proxies `/api` to `RELIEF_API` or `http://localhost:8000`.
- localStorage: `relief.menuFolded`, `relief.sec.<tool>.<section>`, `relief.viewStyle`, `relief.clarity.secPerPixelStep`, `relief.chat.threads.v1` (max 40), `relief.chat.settings.v1`.
- No lint, tests or formatter configured.
