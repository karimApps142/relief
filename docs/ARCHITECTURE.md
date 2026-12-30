# Architecture map

On-demand reference. Read only the section you need. Symbols are named, not line-numbered. **unclear** = not verified.
For building features use [FEATURE_PLAYBOOK.md](FEATURE_PLAYBOOK.md); runtime rules in [BACKEND_RUNTIME.md](BACKEND_RUNTIME.md); UI in [FRONTEND.md](FRONTEND.md); bugs in [KNOWN_ISSUES.md](KNOWN_ISSUES.md).

## 1. Overview and tech stack

Local, GPU-backed studio. Core job: photo (or mesh) → 16-bit heightmap PNG + CNC/3D-print STL + GLB previews. Also ComfyUI image features, a local chat LLM and TTS.

- **Backend:** Python, FastAPI (`server.py`, uvicorn :8000). numpy, scipy, OpenCV, trimesh, Pillow, scikit-image.
- **GPU stack:** `requirements-gpu.txt` pins torch `2.5.1+cu121`. `requirements.txt` is torch-free (lite).
- **Frontend:** Vite + React 18 + TypeScript in `web/`. No router, no state library. Built to `web/dist` (committed); FastAPI serves it at `/`.
- **Managed externals:** ComfyUI (:8188, `comfy_manager`), llama.cpp server (:8899, `llm_manager`), Hugging Face weights.
- **Modes:** `lite` = CPU, no models. `full` = GPU models. `auto` = full if core weights present. All `/api` features pass `"auto"`; `RELIEF_BACKEND` (default `lite`) only applies when no backend is passed.

## 2. Repo layout

| Path | Role |
|---|---|
| `server.py` | Main FastAPI app. All `/api/*` routes. Mounts `web/dist` last (gzip for the UI files only, not `/api`). |
| `pipeline.py` | `generate_relief` orchestrator, `ReliefParams`, `_RAW_CACHE` (the network's reading of the last picture). |
| `relief_picture.py` | Clay mode, the relief engine: open the picture, outline, heights, clean-up, hints. See [RELIEF_ENGINE.md](RELIEF_ENGINE.md). |
| `relief_photo.py` | Photo mode of the relief engine: Depthue Relief 2 for the shape, AI cut-out, fine detail from our network. |
| `relief_outline.py` | Outline of the subject in a clay picture as a smooth curve; enlarging a relief (CPU). |
| `relief_net.py` | Our picture → height network (GPU). torch at the top: import it inside functions only. |
| `relief_polish.py` | Clean-up of the network's heights: flat fields, ripples, detail, grooves, low relief (CPU). |
| `relief_clay.py` | Small helpers of the engine (CPU): `brightness`, `soft_top`, `fine_tune`, `shade`. |
| `relief_export.py` | Files for CNC programs: real size in the PNG, TIFF/BMP, raised / sunk / mould. |
| `backends.py` | `get_backend` → `LiteBackend` / `FullBackend`. |
| `relief_core.py` | Pure numpy/OpenCV/trimesh geometry. |
| `relief_progress.py` | Process-global progress for local jobs. |
| `system_info.py` | Telemetry (nvidia-smi, disk); `set_resident` (VRAM owner). |
| `svg_worker.py` | Unlimited-SVG subprocess, runs in the isolated `svg/env` venv (used by `image2svg`). |
| `svg/` | `setup_env.bat` (isolated Python 3.12 venv, torch 2.6, weights, all inside `svg/env/`, git-ignored), `_env.bat` (process-local cache redirects), `spike*.py/bat` (GPU measurements). |
| `models.py` | Lazy GPU model loaders. |
| `model_manager.py` | CORE weight status/download; lite→full gate. |
| `models_tts.py` | Qwen3-TTS and MMS, in-process. |
| `llm_manager.py` | Build/download/run/proxy llama.cpp chat server. |
| `comfy_manager.py` | ComfyUI install, weights, custom nodes, start/stop, LoRA files. |
| `features/` | Feature registry, one file per feature. `base.py`, `__init__.py`, `_comfy.py` (ComfyUI client), `_lora.py`, `_hy3d.py`. |
| `web/` | React UI. `src/` source; `dist/` committed build. |
| `docs/` | Notes. This file. |
| `test_*.py` | Root-level tests (§9). |
| `start.bat`, `start.sh`, `comfy.bat` | Launchers. |
| `trellis2/setup_env.bat` | Separate ComfyUI/TRELLIS.2 env at `F:\trellis2`. Link to app **unclear**. |
| `Dockerfile` | Runs `server:app` (page and API). Not tried since the change; no ComfyUI in it. |
| `data/` | Runtime output: `data/jobs/<job>/`, HY3D workflow caches. |
| `.claude/settings.json` | Claude Code permission allowlist. Not app config. |

## 3. Request lifecycle (one feature job)

1. **UI** (`studio.tsx` `generate` → `api.ts` `runFeature`): `POST /api/features/{fid}/run`, multipart `file`, optional `file2`, `params` (JSON string).
2. **`server.run_feature`:** job id `uuid4().hex[:12]`, dir `OUT_ROOT/<job>`. Uploads saved as `input_<safe>` / `input2_<safe>`. Stored at `inputs[feat.inputs[0]]`, `"image"` alias via setdefault, `file2` → `inputs["image2"]`. Unknown `fid` → 404. Malformed `params` JSON → 400.
3. **`feat.coerce(raw)`** runs outside the try block. Bad params → uncaught 500.
4. **`_execute`** in `run_in_threadpool`. If `needs_comfy`: `_free_relief_vram()`, `set_resident("image")`, `comfy_manager.ensure_running()` (never raises, may block 60 s). Else `set_resident("relief")` and nothing is freed. Then `feat.run(inputs, coerced, out_dir)` → `{artifact: path}`.
5. **Failure:** `{job, error}`, HTTP 500. **Success:** `job.json` written (§5); artifacts become `/api/jobs/<job>/<file>`.
6. **Progress:** UI polls `GET /api/progress` (400 ms while running). `engine` is `comfy` (ComfyUI progress) or `local` (`relief_progress.get`), plus `preview`.
7. **Relief inside `feat.run`:** `features/relief.py` → `pipeline.generate_relief(backend="auto")` → `_clay_inputs` (outline + our network, or `relief_photo.read` in Photo mode; cached) → `_clay_finish` → `_export_relief` ([RELIEF_ENGINE.md](RELIEF_ENGINE.md)). Returns `relief3d`, `shaded`, `heightmap`, `stl` in both modes.

## 4. Subsystems

### 4.1 Server and API
- **Symbols:** `server.app`, `run_feature` (nested `_execute`), `get_artifact`, `list_jobs`, `progress`, `system`, `_build_meta`, `_model_label`, `_free_relief_vram`, `_safe_name`.
- **Contracts:** routes in §5. `meta{duration_s, dimensions, file_size, model, seed, params}`. Artifact keys: `heightmap`, `stl`, `preview3d`, `relief_heat`, `heat3d`, plus feature keys.
- **Gotchas:**
  - New routes go above the `_DIST` mount or are shadowed.
  - `get_artifact` serves only files below the jobs folder (resolved path is checked). `X.tif` / `X.bmp` are made on the fly from a stored 16-bit `X.png` (`relief_export.convert`). CORS `allow_origins=["*"]`.
  - `run_feature` takes no lock; overlapping runs share progress state.
  - `_model_label`: one line per tool in `_MODELS`, plus the tools whose model depends on a setting. Random seeds are recorded as 0.

### 4.2 Feature framework
- **Symbols:** `base.Feature` (attrs `id, name, description, inputs, input_labels, params, needs_comfy, engine, est_runtime, vram, output_kinds, icon, guide`), `base.ParamSpec` (`name, type, default, label, min, max, step, choices, control, group, help, suffix, placeholder, depends_on`), `Feature.run`, `schema()`, `coerce()`, `features.REGISTRY`, `register()`.
- **Contracts:** `run(inputs, params, out_dir) -> {artifact: path}`; thumbnail uses `heightmap` or `image`. `coerce`: numbers clamped to min/max; select falls back to default; `lora` passes through. `schema()` derives `needs_image`, `needs_image2`, `needs_mesh`, `needs_audio` from `inputs`.
- **Gotchas:**
  - `group` and `depends_on` are UI-only (`ParamSpec` has no `hidden` field). A param whose `depends_on` parent is hidden is hidden too (nested). An optional `"or"` holds a second condition that shows it as well.
  - Unknown `control` renders only label + help (no input). `control="lora"` is bound to a param named `loras`.
  - `coerce` returns numbers as float (cast with `int()`); unknown keys dropped.
  - `mesh_relief` reads `inputs.get("image")`; works because the server aliases the first upload to `image`.

### 4.3 Relief (CPU parts)
- **The engine, step by step:** [RELIEF_ENGINE.md](RELIEF_ENGINE.md).
- **Symbols (`pipeline.py`):** `ReliefParams` (dataclass), `generate_relief(image_path, out_dir, params, backend)`, `_check_engine`, `EngineMissing`, `_clay_inputs`, `_clay_finish`, `clay_retune`, `_target_size`, `_px_mm`, `_export_relief`, `_RAW_CACHE`.
- **Symbols (`relief_core.py`):** `to_heightmap_16bit`, `mesh_to_heightmap`, `seat_on_plate`, `heightmap_to_surface`, `heightmap_to_solid`, `heightmap_to_packed`, `heightmap_to_preview`.
- **Contracts:**
  - `mode` is `clay` or `photo_relief`. Settings this program no longer has are dropped by `coerce`, so an old saved request still runs.
  - Heights are float 0..1; `to_heightmap_16bit` clips and gives uint16. `heightmap_to_solid` has a 2.0 mm floor (`base_mm`).
  - `relief3d.webp` (`heightmap_to_packed`): the 16-bit height as R = high byte, G = low byte, B = 0. The browser builds the mesh.
  - **Output size** (`out_size`: original, 2k, 4k → long side 2048/4096): the finished height is enlarged. The STL stays at the input size unless `stl_full` is on; it is never larger than `STL_MAX` = 2048 px (420 MB). `make_solid` adds walls and a floor for 3D printing.
  - **Clean outline** (`clean_outline`, on): `_open` enlarges a picture below 2048 px first, so the "original" PNG is up to twice the input size. `Picture.scale` keeps the plate's size in mm and the STL's pixel size as without it.
  - **Settings added later:** `server._LATER_SETTINGS` names their "off" values. Results made before a setting existed are shown and retuned with it off, so they never change by themselves. Add an entry there for every new relief setting that changes the output by default.
  - `pixel_mm` is mm per *input* pixel; `_px_mm` keeps the plate's size in mm at every output size. `meta.input_width` = width of the uploaded picture.
  - `clay_retune(final=False)` writes a small preview, `final=True` all files. Both reuse the cached reading.
- **Gotchas:**
  - Clay mode without our network's files stops with `EngineMissing` and a plain message. Photo mode runs, without the fine detail and with a note.
  - `_RAW_CACHE` is a single-entry process global.
  - Results made by the models removed on 2026-12-29 stay in the history. The server refuses to retune them (their files would be overwritten by another model): `clay_model` other than `relief`, or `clay_mix` without `clay_model`.
  - STL orientation: `heightmap_to_surface` / `heightmap_to_solid` put image row 0 at max Y (upright in CAM and slicers, surface normals +Z).

### 4.4 Local AI models (GPU)
- **Symbols (`models.py`):** `remove_background(image)` (BiRefNet, the only one), `photo_relief` (Depthue Relief 2), `restore_faces` (GFPGAN), `unload_all()`. Loaders are `@lru_cache(maxsize=1)`. `DEVICE = cuda if available else cpu`. Our own network is in `relief_net.py`.
- **Symbols (`model_manager.py`):** `CORE_REPOS` (BiRefNet), `models_present()` (HF cache check, no torch import), `relief_net_present()`, `fetch_depthue`, `status()`, `download_models`, `download_async`.
- **Contracts:** `GET /api/models/status` → `installed, models{name: present}, busy, log, error, done`. `POST /api/models/download` gets BiRefNet and Depthue (0.5 GB).
- **Gotchas:**
  - GFPGAN and its face finder download on first use and are not in the status.
  - `llm_manager._ensure_repo` (llama.cpp clone) on a non-empty path runs `git reset --hard FETCH_HEAD`, overwriting modified tracked files.

### 4.5 ComfyUI integration and image features
- **Role:** headless ComfyUI at `127.0.0.1:8188`, managed as a dependency. Each image feature hand-builds one API-format graph.
- **Symbols (`comfy_manager.py`):** `status`, `install_async`/`_install`, `download_async`/`_download`, `list_loras`, `save_lora`, `delete_lora`, `start`, `stop`, `restart`, `interrupt`, `ensure_running`, `install_rasterizer`. Dicts: `MODELS` (engine gate), `CLARITY_MODELS`, `QWEN_EDIT_MODELS`, `HUNYUAN3D_MODELS`.
- **Symbols (`features/_comfy.py`):** `ComfyUIClient.generate(graph, label, max_wait, total_steps)` → PNG bytes; `generate_file(graph, exts, prefer, …)`; `upload_image`; `free`; `get_history`; `get_object_info`. Module: `get_progress`, `_set_progress`, `_clear_progress`, `ComfyUIError`.
- **Job flow:** `_submit` (`POST /prompt`, once) → watch `/ws?clientId=` via `_run_ws`. Done = `execution_success`, or `executing` with node None, for that prompt_id. `execution_error` → `ComfyUIError`. Other exceptions → `_poll_until_done` (`/history/{pid}`). Then `/view`. `_clear_progress` in `finally`. Without `websockets`: polling only.
- **Contracts:**
  - `status()` keys: `installed, running, dir, url, models, hunyuan3d_models, clarity_models, qwen_edit_models, nodes, busy, action, log, error, done`. Node flags: `hy3dwrap, usdu, gguf, essentials`.
  - Weights → `COMFY_DIR/models/<subdir>/<basename>` via `.part` then `os.replace`. Present = exists and non-empty.
  - Launch: `sys.executable -u main.py --listen HOST --port PORT --<vram>` in `COMFY_DIR`. Log `COMFY_DIR/comfy.log` (prior kept as `.log.prev`).
  - Node ids are per-graph (no global reservation); family conventions in FEATURE_PLAYBOOK §3.1. User LoRA nodes use `lora<N>`.
  - Output: `{"image": path}`, except `image3d` (`model_*`, `preview3d`).
- **Gotchas:**
  - `stop()` kills only `_proc` it started. `restart()` on external instance returns `already_running`.
  - `start()`/`ensure_running()` not under `_begin`; concurrent starts can orphan `_proc`. `_progress`/`_task` process-global: one job at a time.
  - Progress messages not filtered by prompt_id. `execution_interrupted` not handled (behaviour after `/interrupt` unverified).
  - Windows-only: `RASTERIZER_WHEEL` cp311 win_amd64; `_align_torchaudio` uses cu121 index; start error hardcodes `F:\ComfyUI\comfy.log`.
  - Presets of Enlarge → Add detail only in `web/src/estimate.ts` (`CLARITY_PRESETS`); server defaults (0.35/0.6/6/more_details) equal UI "Balanced". Server ignores `preset`.
  - `image_edit`, `apply_texture` and `room_mockup` call `client.free()`, unloading ComfyUI models.
  - `_newest_output_on_disk` works only when ComfyUI is on the same box.

### 4.6 3D features
- **Symbols:** `image_to_3d.ImageTo3DFeature` (`id="image3d"`, comfy, inputs `["image"]`), `_autobuild_workflow`, `_build_geometry_workflow`, `_load_workflow`, `_learn_workflow_from_history`, `_repair_combos`, `_repair_numbers`, `_rasterizer_available`, `_is_texture_error`. `apply_texture.ApplyTextureFeature` (`id="apply_texture"`, inputs `["image","image2"]`). `_hy3d.py`: `convert_ui_to_api`, `pick_textured_export`, `pick_untextured_export`, `build_textured_prompt`, `build_untextured_prompt`.
- **Contracts:** outputs `model_glb`, `preview3d` (same file), plus `model_obj`/`model_stl`/`model_ply` per `formats`. Caches `data/hy3d_workflow_api.json`, `data/hy3d_workflow_geometry_api.json`. `HY3D_WORKFLOW_API` read at import.
- **Gotchas:**
  - `want_texture = mode == "on" or …`, so the `mode == "on"` raise is unreachable. Forced Textured still runs shape gen if rasterizer missing.
  - Geometry fallback only on keyword match in `_is_texture_error`.
  - `Image.open(...).convert("RGB")` drops alpha; image3d dims empty.
  - Rasterizer wheel is Windows cp311 only. Mac cannot bake textures.
  - `apply_texture` `high` quality hides `steps` in UI; server then uses 20.
  - `apply_texture` imports `_UNET`, `_CLIP`, `_VAE`, `_LIGHTNING` from `image_edit`; changes affect both.
  - `_hy3d.py` re-implements ComfyUI UI→API conversion; depends on `/object_info` widget order.
  - `studio.generate` gates on `needs_image`/`needs_image2`, not `needs_mesh`.

### 4.7 Text to speech
- **Symbols (`models_tts.py`):** `synthesize_design`, `synthesize_preset`, `synthesize_clone`, `synthesize_mms`, `write_wav`, `_load(kind)`, `_mms`. `unload_tts`, `LANGUAGES`, `SPEAKERS` unused. `features/text_to_speech.TextToSpeechFeature` (`id="text2speech"`).
- **Flow:** `run()` routes by language first (Hindi/Urdu → `synthesize_mms(text, "hi"|"ur")`), else by mode. `_load` clears `_mms`, calls `models.unload_all()`, evicts previous Qwen checkpoint. Output `out_dir/speech.wav` → `{"audio": path}`.
- **Params:** `text, mode (design|clone|preset), language, instruct, speaker, ref_text, seed`. Clone reads `inputs["audio"]` (falls back to `inputs["image"]`).
- **Gotchas:** language mapping is `"hi" if language == "Hindi" else "ur"`; a third MMS language silently becomes Urdu. `llm_manager._free_vram()` does not unload Qwen TTS (**intent unclear**).

### 4.8 Local chat LLM
- **Symbols (`llm_manager.py`):** `MODELS` (entries `label, repo, file, size_gb, tag, blurb`), `DEFAULT_MODEL`, `status`, `install_prebuilt_async`, `install_async`, `download_async(keys)`, `start_async`/`start`, `stop`, `is_running`, `chat_stream`, `_free_vram`, `_pick_assets`, `server_bin`.
- **Flow:** install-prebuilt (or install) → download → start. `start()` calls `_free_vram()`, then `server_bin() -m <gguf> --host --port -c <ctx> -ngl 99 --jinja`; polls `/health` up to 120 s. `chat` proxies SSE from `/v1/chat/completions`.
- **Contracts:** `GET /api/llm/status` → `built, running, loaded, ctx, catalog, models, progress, toolchain, defaults, busy, action, log, error, done` (also `models_dir, dir, url`). Chat: 400 bad messages, 409 not running.
- **Env:** `LLAMA_CPP_DIR` (`<repo-parent>/llama.cpp-prism`), `LLM_MODELS_DIR` (`<repo-parent>/llm-models`), `LLM_URL` (127.0.0.1:8899), `LLM_CTX` (8192), `LLM_DOWNLOAD_SEGMENTS` (8). Log `LLAMA_DIR/llama-server.log`.
- **Gotchas:** `status()` calls `_migrate_legacy_models()`, which moves files (side effect in GET). One `_task` + lock per module; `_begin()` refuses a second action (start fails during download). `_loaded` is in-memory: a surviving server reads `running` with `loaded: null`. Foreign process on port **unclear**. `status()` runs `toolchain()` (nvidia-smi, cached). macOS picks `bin-macos-*`; CUDA if NVIDIA; else CPU. Chat `params` mapping in `chat_stream` **unclear**.

### 4.9 Progress and telemetry
- `relief_progress.py`: `start`, `set_tiles`, `tick_tile`, `phase`, `stop`, `get`, `set_preview`, `preview_url`; globals `_state`, `_preview`.
- `system_info.py`: `system()`, `set_resident(engine, model)`, `_nvidia_smi`, `_disk_free_gb`. Off-box: `available=False`, UI shows "unavailable off-box".

### 4.10 Web UI
- **Stack:** Vite + React 18 + TS, `strict: false`. `vite build` does **not** typecheck. No tests or lint.
- **Files:** `App.tsx` (menu, drop/paste), `studio.tsx` (`useStudio`: state, polling, runs, live tuning), `tools.ts` (names, groups, engine parts per tool), `Stage.tsx` (window, views, files, history), `Inspector.tsx` (settings, main button), `Setup.tsx`, `System.tsx`, `ReliefViewer.tsx`/`ModelViewer.tsx` (three.js), `Chat.tsx` + `useChat.ts`, `api.ts`, `ui.tsx`, `index.css`. Details: FRONTEND.md.
- **Dev vs prod:** `npm run dev` on :5173 proxies `/api` to `RELIEF_API` or `http://localhost:8000`. Prod: `server.py` mounts `web/dist` at `/` if present at import.
- **localStorage:** `relief.chat.threads.v1` (max 40), `relief.chat.settings.v1`, `relief.clarity.secPerPixelStep`.
- **Gotchas:**
  - Any `src/` change needs `npm run build` and committing `dist/`. Nothing enforces it.
  - Tailwind/PostCSS configured but unused. Styling is `index.css`.
  - Per-tool UI facts live in `tools.ts`; a few by-id branches in `Inspector.tsx` and `Stage.tsx`. `estimate.ts` mirrors `features/upscale._estimate_runs` (backend **unverified**).
  - `getModelsStatus` returns `{installed:false}` on error, so "Lite mode" shows when API is down.
  - `useStudio` polls progress every 400 ms (running) or 1 s, status every 2.8 s (also in Chat). Stop aborts the fetch and calls `comfyInterrupt` and `cancelRun`; local jobs without a cancel hook keep running server-side.
  - Full list of hardcoded feature ids: FRONTEND.md §5.

## 5. HTTP API

| Method | Route | Handler / notes |
|---|---|---|
| GET | `/api/health` | `server.py` (unused by UI) |
| GET | `/api/features` | `list_features` → schemas |
| POST | `/api/features/{fid}/run` | `run_feature`; multipart `file`, `file2`, `params`; 500 → `{job, error}` |
| GET | `/api/progress` | `progress`; `engine` comfy/local, `preview`, `job` (the running job for every browser, or null) |
| GET | `/api/clay-prompts` | Prompts for making Clay-mode inputs with ChatGPT / Nano Banana: `clay_prompts.BUILTIN` (ours: ornament, figure, repair, v2) + local-only `data/clay_prompts.json` (list of `{id,name,note,text}`; holds reference prompts of others, never commit it: the repo is public). |
| POST | `/api/relief/retune` | Form `job, params, final`. Live re-tune of a relief job in mode `clay` or `photo_relief` (id `[0-9a-f]{6,32}`, needs `job.json` feature relief + an `input_*` image). 400 for a result of a removed model. 409 while another job runs or a retune is in flight. final=0 → `{artifacts:{shaded, relief3d}}`; final=1 → updated record (also written to `job.json`, `meta.params` merged). URLs carry `?v=` for cache busting. |
| POST | `/api/cancel` | `cancel_run`; `relief_progress.cancel()` (runs registered hooks, e.g. Vectorize kills its worker) |
| GET | `/api/system` | `system` |
| GET | `/api/jobs?limit=24` | `list_jobs`; records carry `input`/`input2` (URLs of the uploaded pictures) |
| GET | `/api/jobs/{job}/{name}` | `get_artifact`; `?w=1..1600` gives a small WebP of a picture |
| GET | `/api/models/status` | `models_status` |
| POST | `/api/models/download` | `models_download` |
| GET | `/api/comfy/status` | `comfy_status` |
| GET | `/api/comfy/progress` | unused by UI |
| POST | `/api/comfy/{install,download,start,restart,interrupt}` | `comfy_install`, `comfy_download`, `comfy_start`, `comfy_restart`, `comfy_interrupt` |
| GET | `/api/loras` | `loras_list` → `{loras}` |
| POST | `/api/loras` | `loras_upload` (multipart `file`) → `{saved, loras}` |
| DELETE | `/api/loras/{name}` | unused by UI |
| GET | `/api/llm/status` | `llm_status` |
| POST | `/api/llm/{install-prebuilt,install,stop}` | `llm_install_prebuilt`, `llm_install`, `llm_stop` |
| POST | `/api/llm/download` | `llm_download` `{models?}` |
| POST | `/api/llm/start` | `llm_start` `{model?, ctx?}` |
| POST | `/api/llm/chat` | `llm_chat` SSE `{messages, params?}`; 400/409 |

`job.json`: `{job, feature, name, icon, engine, created_at, duration_s, artifacts{name:url}, thumb, meta}`.

## 6. Feature catalog

Backend: **geo** CPU/numpy · **local** in-process torch/CPU models · **comfy** ComfyUI graph · **proc** subprocess.

| id | File | Backend | Models needed |
|---|---|---|---|
| `relief` | `features/relief.py` | local (`auto`) → geo | Clay mode: our network + Depth-Anything-V2-Small in `data/models/relief_net`; Photo mode: Depthue Relief 2 in `data/models/depthue` + BiRefNet + our network (lite needs none) |
| `mesh_relief` | `features/mesh_relief.py` | geo (trimesh) | none |
| `text2img` | `features/text2img.py` | comfy | Krea-2-Turbo GGUF Q4_K_M, Qwen3-VL 4B |
| `image_edit` | `features/image_edit.py` | comfy | Qwen-Image-Edit-2511 GGUF Q3_K_M, Qwen2.5-VL 7B fp8, Qwen VAE, Lightning 4-step |
| `room_mockup` | `features/room_mockup.py` | comfy + local BiRefNet cutout | Qwen-Image-Edit set |
| `upscale` | `features/upscale.py` | comfy | `mode` = `exact`: 4x-UltraSharp. `mode` = `detail`: `CLARITY_MODELS` (Tile ControlNet, Juggernaut Reborn, two detail LoRAs) + 4x-UltraSharp; also run at the end of `image_edit`, `room_mockup`, `apply_texture` through `add_detail` |
| `cutout` | `features/cutout.py` | local | BiRefNet |
| `face_restore` | `features/face_restore.py` | local (`models.restore_faces`) | GFPGAN v1.4, retinaface |
| `image3d` | `features/image_to_3d.py` | comfy (Hunyuan3D; texture needs rasterizer) | `Kijai/Hunyuan3D-2_safetensors` dit-v2-0 fp16; paint/delight fetched by wrapper nodes |
| `apply_texture` | `features/apply_texture.py` | comfy | Qwen-Image-Edit set |
| `image2svg` | `features/image_to_svg.py` (+ `_svg.py` clean-up) | proc (`svg_worker.py` in isolated `svg/env` venv) | `baidu/Unlimited-SVG` (3B MoE, BF16 6.7 GB) |
| `text2speech` | `features/text_to_speech.py` | local (`models_tts`) | Qwen3-TTS 1.7B (3 variants), MMS hin/urd/eng |

12 tools registered in `features/__init__.py`. Registration order = UI rail order; the first (`relief`) is the default tab.

**One tool per job.** Six tools that did the same job as another were removed or merged on 2026-12-29: `portrait`, `depthmap`, `relief_ai` → `relief`; `clarity` → `upscale` (`mode` = `detail`); `relight`, `img2img` → `image_edit` (preset **Even out the light**). Their old results stay in the history and open in the tool that took over (`MOVED` in `web/src/tools.ts`).

## 7. Models and external services

- **Core (gates lite→full):** `ZhengPeng7/BiRefNet`.
- **Relief engine (Clay mode):** own `relief_net.pt` + `depth-anything/Depth-Anything-V2-Small-hf` (Apache-2.0) in `data/models/relief_net/`, copied there by hand, not in git.
- **On first use:** `depthue/depthue-relief-2` (also in **Download models**), GFPGAN v1.4, facexlib `retinaface_resnet50`.
- **ComfyUI weights** (`repo` → files):
  - `vantagewithai/Krea-2-Turbo-GGUF` → `krea2_turbo-Q4_K_M.gguf`
  - `Comfy-Org/Qwen3-VL` → `qwen3vl_4b_fp8_scaled.safetensors`
  - `Comfy-Org/Qwen-Image_ComfyUI` → `qwen_image_vae.safetensors`, `qwen_2.5_vl_7b_fp8_scaled.safetensors`
  - `unsloth/Qwen-Image-Edit-2511-GGUF` → `qwen-image-edit-2511-Q3_K_M.gguf`
  - `lightx2v/Qwen-Image-Edit-2511-Lightning` → `Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors`
  - `lokCX/4x-Ultrasharp` → `4x-UltraSharp.pth`
  - `lllyasviel/ControlNet-v1-1` → `control_v11f1e_sd15_tile.pth`
  - `dantea1118/juggernaut_reborn` → `juggernaut_reborn.safetensors`
  - `philz1337x/loras` → `more_details`, `add_detail`
  - `Kijai/Hunyuan3D-2_safetensors` → `hunyuan3d-dit-v2-0-fp16.safetensors` (`diffusion_models/hy3dgen`); paint/delight models downloaded at runtime by the wrapper's DownloadAndLoad nodes.
- **Custom nodes (git):** `city96/ComfyUI-GGUF`, `ssitu/ComfyUI_UltimateSDUpscale`, `kijai/ComfyUI-Hunyuan3DWrapper`, `cubiq/ComfyUI_essentials`.
- **Vectorize:** `baidu/Unlimited-SVG` (single `model-00001-of-000001.safetensors`, 6.67 GB) in `svg/env/cache/hf/hub`, isolated venv torch 2.6.0+cu124 / transformers 4.46.3.
- **TTS:** `Qwen/Qwen3-TTS-12Hz-1.7B-{VoiceDesign,CustomVoice,Base}`, `facebook/mms-tts-{hin,urd-script_arabic,eng}`; packages `qwen-tts`, `uroman`.
- **Chat LLM:** `prism-ml/Ternary-Bonsai-27B-gguf` (`Ternary-Bonsai-27B-Q2_0.gguf`); llama.cpp fork `github.com/PrismML-Eng/llama.cpp`.
- **Tools:** nvidia-smi, cmake, git, pip. Rasterizer wheel from HF `doang/ComfyUI-Wheels`.

## 8. Deployment and environments

| | Mac (dev) | Windows GPU box |
|---|---|---|
| Launch | `./start.sh` (uvicorn :8000) | `start.bat` |
| Backend | `lite`, no torch | `full`, CUDA |
| Git | none | `git pull --ff-only` (failure does not stop launch) |
| Port 8000 | not managed | kills LISTENING process first |
| Python | `.venv/bin/python` if present, else `python3` | requires `.venv\Scripts\python.exe` |
| ComfyUI | cannot run comfy features | `comfy.bat` in own console (piped stdout breaks nodes); expects `..\ComfyUI` |
| Path | repo | `F:\relief` |
| Access | localhost | the box's Tailscale address, port 8000 |

- **Docker:** `Dockerfile` (`nvidia/cuda:12.1.1-cudnn8-runtime-ubuntu22.04`) runs `server:app`: page and API, no ComfyUI, and the relief engine's files must be mounted at `data/models/relief_net`. Sets `RELIEF_BACKEND=auto`. **Not tried.**
- **Env:** `RELIEF_BACKEND` (lite), `RELIEF_OUT_ROOT` (`data/jobs`), `COMFYUI_DIR` (`<repo-parent>/ComfyUI`), `COMFYUI_URL` (127.0.0.1:8188, host:port), `COMFYUI_VRAM` (`lowvram`), LLM vars (§4.8), `HY3D_WORKFLOW_API`, `RELIEF_API` (Vite dev), `SVG_PYTHON` (default `svg/env/.venv` python), `RELIEF_LOG_FILE` (`data/server.log`).
- **Ports:** API 8000, ComfyUI 8188, llama-server 8899, Vite 5173.

## 9. Testing

- `test_geom.py`: 16-bit export, 3D model → height map, plate, surface and solid STL (watertight, right way up). Writes `test_relief.png`, `test_relief.stl` into cwd (git-ignored).
- `test_pipeline.py`: `generate_relief` with `backend="lite"`. Asserts 16-bit PNG and watertight STL. Writes `sample_input.png`, `out/`.
- `test_features.py`: the tool list, `coerce`, the local tools, and every ComfyUI graph with a stand-in client: each model file a graph names must be one that `comfy_manager` downloads.
- `test_outline.py`, `test_polish.py`, `test_relief_windows.py`, `test_relief_picture.py`, `test_relief_photo.py`, `test_clay.py`: Clay and Photo mode ([RELIEF_ENGINE.md](RELIEF_ENGINE.md)).
- Run each as a plain script from repo root: `python test_geom.py`, `python test_pipeline.py`, `python test_features.py`. Not pytest tests (no pytest config or dependency). `test_pipeline` forces lite.
- Not covered: web UI, ComfyUI, GPU models, LLM, TTS. Verify manually on the box.

## 10. How-to recipes

**Add a feature:** full checklist and templates in [FEATURE_PLAYBOOK.md](FEATURE_PLAYBOOK.md). Summary:
1. `features/<name>.py`: subclass `Feature` with `id, name, description, inputs, engine, needs_comfy, params=[ParamSpec(...)], guide`; implement `run(inputs, params, out_dir)`.
2. `features/__init__.py`: import and `register(NewFeature())`.
3. ComfyUI: use `_comfy.ComfyUIClient`, unique node ids; add a `server._model_label` branch.
4. New weights: add `(repo, path, subdir)` to a `comfy_manager` `*_MODELS` dict, merge into `_download` `all_models`, add `status()` key. New node: `_install` clone + `_nodes_status` flag.
5. Comfy feature with own models/nodes: `web/src/tools.ts` `need`, `api.ts` `ComfyStatus`; rebuild `dist`.

**Add a relief parameter:** field in `ReliefParams` (`pipeline.py`) → use in `_clay_finish` or `_export_relief` → `ParamSpec` in `features/relief.py` (run filters to `ReliefParams` fields) → test.

**Add a model:** `@lru_cache` loader in `models.py`, listed in `unload_all()`; add to `CORE_REPOS` only to gate `full` (changes existing boxes). Chat LLM: entry in `llm_manager.MODELS`. MMS language: `models_tts._MMS_REPO`, `_MMS_NAME`, `text_to_speech._MMS_LANGUAGES`, replace Hi/Ur ternary.

**Add an API route:** in `server.py` above `_DIST` mount. Client wrapper in `web/src/api.ts`. Rebuild and commit `dist`.

**Change the UI:** edit `web/src/`, then `cd web && npm run build`, commit `web/dist/` with source. New `control` type: union in `api.ts`, branch in `Inspector.tsx` `ParamRow`, component in `ui.tsx`.

## 11. Stale docs (verify before trusting)

- All of them name tools, models, `app_gradio.py` or `service.py` that were removed on 2026-12-29.
- `docs/DEV_WORKFLOW_AND_HANDOVER.md`: treats `service.py` as main app; says `LiteBackend.estimate_depth` returns None (returns blurred luminance); `estimate_normals` default `"stable"` (code: `"sapiens"`).
- `docs/REMOTE_ACCESS_AND_DOCKER.md`: quick start runs Gradio :7860; box runs `start.bat` :8000. `gr.mount_gradio_app` not implemented.
- `docs/WINDOWS_SETUP.md`: tuning table lists `compress_beta`, `flip_y`, `detail_gain` (not `ReliefParams` fields); `normals=marigold` legacy.
- `docs/UI_UX_DATA_SPEC.md`: says 4 features (12 exist); says `/api/jobs` must be built (exists); omits llm, loras, system, progress routes.
- `docs/TEXT2IMG_KREA_PLAN.md`: `ComfyUIClient` location wrong; names `ComfyGate.tsx`, `FeaturePanel.tsx` (now `web/src/Setup.tsx`).
- `docs/cnc-bas-relief-build-plan.md`, `docs/parts/*`, `appendix-comfyui-prototype.md`: obsolete code; parts 03–05 predate tiled engine; progress tracker outdated. Rationale only.
- `docs/RELIEF_QUALITY_RESEARCH.md`: research from before our own network; the pipeline it describes is gone.
- `.claude/settings.json` references `system_info.snapshot` (does not exist).
- Two setup sources in `docs/` (`WINDOWS_SETUP.md`, `parts/`). Prefer `README.md` and `start.bat`.
