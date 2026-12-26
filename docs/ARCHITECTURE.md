# Architecture map

On-demand reference. Read only the section you need. Symbols are named, not line-numbered. **unclear** = not verified.
For building features use [FEATURE_PLAYBOOK.md](FEATURE_PLAYBOOK.md); runtime rules in [BACKEND_RUNTIME.md](BACKEND_RUNTIME.md); UI in [FRONTEND.md](FRONTEND.md); bugs in [KNOWN_ISSUES.md](KNOWN_ISSUES.md).

## 1. Overview and tech stack

Local, GPU-backed studio. Core job: photo (or mesh) → 16-bit heightmap PNG + CNC/3D-print STL + GLB previews. Also ComfyUI image features, a local chat LLM and TTS.

- **Backend:** Python, FastAPI (`server.py`, uvicorn :8000). numpy, scipy, OpenCV, trimesh, Pillow, scikit-image.
- **GPU stack:** `requirements-gpu.txt` pins torch `2.5.1+cu121`. `requirements.txt` is torch-free (lite).
- **Frontend:** Vite + React 18 + TypeScript in `web/`. No router, no state library. Built to `web/dist` (committed); FastAPI serves it at `/`.
- **Managed externals:** ComfyUI (:8188, `comfy_manager`), llama.cpp server (:8899, `llm_manager`), Hugging Face weights.
- **Legacy front-ends on same engine:** `app_gradio.py` (Gradio :7860), `service.py` (`/relief`).
- **Modes:** `lite` = CPU, no models. `full` = GPU models. `auto` = full if core weights present. All `/api` features pass `"auto"`; `RELIEF_BACKEND` (default `lite`) only applies when no backend is passed.

## 2. Repo layout

| Path | Role |
|---|---|
| `server.py` | Main FastAPI app. All `/api/*` routes. Mounts `web/dist` last. |
| `service.py` | Legacy API (`/relief`, `/health`, `/models/*`). |
| `app_gradio.py` | Legacy Gradio UI. Writes to literal `out/`. |
| `pipeline.py` | `generate_relief` orchestrator, `ReliefParams`, depth cache. |
| `relief_picture.py` | Clay mode, the relief engine: open the picture, outline, heights, clean-up, hints. See [RELIEF_ENGINE.md](RELIEF_ENGINE.md). |
| `relief_photo.py` | Photo mode of the relief engine: Depthue Relief 2 for the shape, AI cut-out, fine detail from our network. |
| `relief_outline.py` | Outline of the subject in a clay picture as a smooth curve; enlarging a relief (CPU). |
| `relief_net.py` | Our picture → height network (GPU). torch at the top: import it inside functions only. |
| `relief_polish.py` | Clean-up of the network's heights: flat fields, ripples, detail, grooves, low relief (CPU). |
| `relief_clay.py` | The older Clay way (depth + image-brightness fusion, CPU); also `brightness`, `fine_tune`, `shade`, used by both. |
| `relief_export.py` | Files for CNC programs: real size in the PNG, TIFF/BMP, raised / sunk / mould. |
| `backends.py` | `get_backend` → `LiteBackend` / `FullBackend`. |
| `relief_core.py` | Pure numpy/OpenCV/trimesh geometry. |
| `relief_progress.py` | Process-global progress for local relief engine. |
| `system_info.py` | Telemetry (nvidia-smi, disk); `set_resident` (VRAM owner). |
| `depth_worker.py` | Depth-stage subprocess (used by `relief_ai`). |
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
| `Dockerfile` | Image runs `service:app` only (legacy). |
| `data/` | Runtime output: `data/jobs/<job>/`, HY3D workflow caches. |
| `.claude/settings.json` | Claude Code permission allowlist. Not app config. |

## 3. Request lifecycle (one feature job)

1. **UI** (`studio.tsx` `generate` → `api.ts` `runFeature`): `POST /api/features/{fid}/run`, multipart `file`, optional `file2`, `params` (JSON string).
2. **`server.run_feature`:** job id `uuid4().hex[:12]`, dir `OUT_ROOT/<job>`. Uploads saved as `input_<safe>` / `input2_<safe>`. Stored at `inputs[feat.inputs[0]]`, `"image"` alias via setdefault, `file2` → `inputs["image2"]`. Unknown `fid` → 404. Malformed `params` JSON → 400.
3. **`feat.coerce(raw)`** runs outside the try block. Bad params → uncaught 500.
4. **`_execute`** in `run_in_threadpool`. If `needs_comfy`: `_free_relief_vram()`, `set_resident("image")`, `comfy_manager.ensure_running()` (never raises, may block 60 s). Else `set_resident("relief")` and nothing is freed. Then `feat.run(inputs, coerced, out_dir)` → `{artifact: path}`.
5. **Failure:** `{job, error}`, HTTP 500. **Success:** `job.json` written (§5); artifacts become `/api/jobs/<job>/<file>`.
6. **Progress:** UI polls `GET /api/progress` (400 ms while running). `engine` is `comfy` (ComfyUI progress) or `local` (`relief_progress.get`), plus `preview`.
7. **Relief inside `feat.run`:** `features/relief.py` → `pipeline.generate_relief(backend="auto")` → `_generate_relief`: `mode="clay"` or `"photo_relief"` → `_clay_inputs` (outline + our network, `relief_photo.read`, or the older depth pass; cached) → `_clay_finish` ([RELIEF_ENGINE.md](RELIEF_ENGINE.md)); else `_photo_height`: depth (cached in `_RAW_CACHE`) → optional normals → `remove_background` → `rc.tiled_relief_heightmap` → `relief_heightmap.png` (16-bit) → optional `relief_heat.png` → `relief.stl` (`heightmap_to_surface` or `heightmap_to_solid`) → `preview.glb`, `heat3d.glb`. Photo mode returns `heightmap` + `stl`; Clay mode returns `relief3d`, `shaded`, `heightmap`, `stl`.
8. **AI relief:** `relief_ai` runs `depth_worker.py` via `subprocess.Popen(sys.executable, …)`, reads `TILE`/`DONE` from stdout, then runs a Qwen edit in ComfyUI.

## 4. Subsystems

### 4.1 Server and API
- **Symbols:** `server.app`, `run_feature` (nested `_execute`), `get_artifact`, `list_jobs`, `progress`, `system`, `_build_meta`, `_model_label`, `_free_relief_vram`, `_safe_name`.
- **Contracts:** routes in §5. `meta{duration_s, dimensions, file_size, model, seed, params}`. Artifact keys: `heightmap`, `stl`, `preview3d`, `relief_heat`, `heat3d`, plus feature keys.
- **Gotchas:**
  - New routes go above the `_DIST` mount or are shadowed.
  - `get_artifact` serves only files below the jobs folder (resolved path is checked). `X.tif` / `X.bmp` are made on the fly from a stored 16-bit `X.png` (`relief_export.convert`). CORS `allow_origins=["*"]`.
  - `run_feature` takes no lock; overlapping runs share progress state.
  - `_model_label` falls back to "Krea-2-Turbo" for comfy features without a branch (wrong for `relight`, `portrait`, `image3d`); local features without `depth_model` get `""`. Random seeds are recorded as 0.
- **Legacy `service.py`:** `POST /relief` (form `file`, `relief_depth_mm=8.0`, `pixel_mm=0.1`, `normals`, `make_solid`, `backend="auto"`) returns local paths, not URLs.

### 4.2 Feature framework
- **Symbols:** `base.Feature` (attrs `id, name, description, inputs, input_labels, params, needs_comfy, engine, est_runtime, vram, output_kinds, icon, guide`), `base.ParamSpec` (`name, type, default, label, min, max, step, choices, control, group, help, suffix, placeholder, depends_on`), `Feature.run`, `schema()`, `coerce()`, `features.REGISTRY`, `register()`.
- **Contracts:** `run(inputs, params, out_dir) -> {artifact: path}`; thumbnail uses `heightmap` or `image`. `coerce`: numbers clamped to min/max; select falls back to default; `lora` passes through. `schema()` derives `needs_image`, `needs_image2`, `needs_mesh`, `needs_audio` from `inputs`.
- **Gotchas:**
  - `group` and `depends_on` are UI-only (`ParamSpec` has no `hidden` field). A param whose `depends_on` parent is hidden is hidden too (nested). An optional `"or"` holds a second condition that shows it as well.
  - Unknown `control` renders only label + help (no input). `control="lora"` is bound to a param named `loras`.
  - `coerce` returns numbers as float (cast with `int()`); unknown keys dropped.
  - `mesh_relief` reads `inputs.get("image")`; works because the server aliases the first upload to `image`.

### 4.3 Relief geometry (CPU)
- **Symbols (`relief_core.py`):** `tiled_relief_heightmap` (main path), `solve_poisson_neumann` (DCT), `integrate_normals`, `fuse_depth_normals`, `to_heightmap_16bit`, `mesh_to_heightmap`, `heightmap_to_surface`, `heightmap_to_solid`, `heightmap_to_preview`, `colorize_height` (display only), `tiled_depth`, `tiled_depth_facecrop`, `detect_face_box`.
- **Symbols (`pipeline.py`):** `ReliefParams` (dataclass), `generate_relief(image_path, out_dir, params, backend)`, `_generate_relief`, `_photo_height`, `_check_engine` (network files missing → `v2l`), `_clay_inputs`, `_clay_finish`, `clay_retune`, `_clay_depth` (older way, OOM fallback 1260→1036→770), `_count_passes`, `_GRIDS` (low, medium, high, ultra, max), `_RAW_CACHE`.
- **Contracts:** `to_heightmap_16bit` → uint16; `normalize=False` clips to [0,1]. Tiled output in `[base, base+fig_span]`: pipeline 0.50/0.45; depthmap 0.12/0.88 with `bg=0.0`. `heightmap_to_solid` base defaults to 2.0 mm (`base_mm`). Defaults: `depth_model="depth-anything"`, `tile_detail="medium"`, `normal_source="sapiens"`, `surface_smooth=0.3`, `make_preview=True`, `normal_detail=False`.
- **Gotchas:**
  - Legacy `ReliefParams` fields `tiling`, `refine`, `depth_smooth`, `depth_compress`, `normals`, `facial_detail` are silently ignored. Only `tile_detail` tiles. `app_gradio` controls "Edge refine", "Depth smoothing", "Depth range", "Hi-res tiling" do nothing.
  - `normals` is a str; `normal_detail` (bool) is the real switch.
  - `app_gradio` defaults `depth_model="sapiens"`, which never tiles.
  - `_RAW_CACHE` is a single-entry process global.
  - `integrate_normals` must use backward differences to match `solve_poisson_neumann`; central differences break round-trip (~0.46 correlation, per comment).
  - `mesh_to_heightmap` speed (per-triangle loop) is **unclear**. `clean_generated_mesh` is never called.
  - Dead: `compose_relief`, `compose_relief_perpart`, `hair_anisotropic`, `normalize_local`, `_clahe_tiles`, `compose_onto_base`, `depth_to_heightmap`, `guided_refine_depth`, `clean_generated_mesh`. `bas_relief_compress`, `enhance_detail`, `flatten_background` only used by `test_geom.py`.
  - Tile choices differ: `relief` off–max, `relief_ai` off–high, `portrait` medium–max.
  - STL orientation: `heightmap_to_surface` / `heightmap_to_solid` put image row 0 at max Y (upright in CAM/slicers; surface normals +Z). `heightmap_to_preview` no longer flips Y itself. Before this fix every STL opened upside down.
- **Clay mode, relief engine (default):** [RELIEF_ENGINE.md](RELIEF_ENGINE.md).
- **Clay mode, the older way (`relief_clay.py`, `clay_model` = `v2l` or `da3mono`):** for inputs that are already a grey clay/relief render on black. `clay_relief_heightmap(rgb, depth, mask, mix, detail, profile, smooth, pit, curve, tune)` → (height [0,1], background exactly 0; silhouette). Steps: brightness (mean RGB, despeckle) → `denoise_brightness` (guided filter, strength `smooth`) → silhouette = not black-background-connected-to-border (else AI mask via `remove_background`) → `level_depth` (plane on background, slope on bright outer band) → `_normalize_depth` (top = blurred max, no percentile clip) → `depth + 1.2·mix·shading_detail` (brightness minus broad lighting > size/40, fine band cored, dark dips × (1-pit)) → `convex_lift` → `edge_preserving_smooth` (Perona-Malik, 5+15·smooth passes) → `detail_transfer` (band-pass σ size/200–size/40) → optional `high_speed_profile` (γ 1.2) → rescale with `soft_top` (peak lands on 1, no plateau) → `curve` power → `fine_tune` (brightness, contrast, intensity, highlights, shadows, midtones; −100..100). `edge_protection` fades every step near the outline. `shade(height)` = lit RGB render, saved as `relief_shaded.png` (artifact `shaded`). Params `mode, clay_model (v2l|da3mono), clay_tiles (off|low|medium|high, v2l only; face-crop tiler, 60/148/276 passes), clay_mix (0.25), clay_detail (0.5), clay_profile (full|high_speed), clay_smooth (0.5), clay_pit (0.3), clay_curve (1.0), ft_* (0), clay_res (1260; DA3 capped at 1008 via `models.estimate_depth_da3(process_res=)`)`. Clay results carry `relief3d` (`relief3d.png`, from `relief_core.heightmap_to_packed_png`: the 16-bit height packed as R = high byte, G = low byte, B = 0, ≤1536 px final / ≤512 px live; the browser builds the mesh, so no GLB) instead of `preview3d`; artifact order relief3d, shaded, heightmap, stl. Model comparison on the box (clay bust): DA-V2-L 1260 cleanest; tiled slightly crisper; DA3MONO @1008 softer, Apache-2.0; DA3-GIANT-1.1 grid artifacts (7.8 GB, 35 s); Sapiens checker artifacts, so neither is offered in clay mode. Live re-tune: `pipeline.clay_retune(image_path, out_dir, params, final)` reuses the cached depth (`_clay_inputs`); `final=False` writes a ≤800 px shaded preview plus a coarse (512 px) `relief3d.png`, `final=True` rebuilds heightmap + shaded + STL via `_export_relief`. Measured on the box: DA-V2-L at 1260 px = 10.5 s, 3.1 GB peak; fusion ~1.4 s for 1254². Not for normal photos (skin tone and lighting become bumps). **Output size** (`out_size`: original | 2k | 4k → long side 2048/4096, both modes): `pipeline._target_size`; clay resamples the image (Lanczos), depth and mask to that size before fusion (`_clay_at_size`, also in the final retune; live stays ≤800 px), photo resamples the finished height. `pixel_mm` is mm per *input* pixel, so `_export_relief(px_mm=_px_mm(...))` keeps the plate's mm size. The STL stays at the input size by default (only the PNG grows); `stl_full` ("Full-size STL") builds it at the output size. Both are capped at `STL_MAX` = 2048 px long side (420 MB). `make_solid` ("Solid STL") adds walls and a 2 mm floor for 3D printing. `relief_clay._blur` runs blurs with sigma > 8 px on a replicate-padded, area-downscaled copy (≤0.5 % of range off the exact blur): clay fusion 1.2 s original / 2.1 s 2K / ~11 s 4K on the Mac (was 48 s at 4K). Relief `meta.input_width` = uploaded image width (the viewer's plate mm width = input_width × pixel_mm).

### 4.4 Depth, normals, background models (GPU)
- **Symbols (`models.py`):** `remove_background(image, model="birefnet")`, `estimate_depth`, `estimate_depth_sapiens`, `estimate_depth_da3`, `estimate_normals_stable`, `estimate_normals_marigold`, `estimate_normals_sapiens`, `parse_regions`, `restore_faces`, `unload_all()`. Loaders are `@lru_cache(maxsize=1)`. `DEVICE = cuda if available else cpu`.
- **Symbols (`model_manager.py`):** `HF_REPOS`, `CORE_REPOS` (birefnet, depth_anything), `models_present()` (HF cache check, no torch import), `status()`, `download_models`, `download_async`.
- **Contracts:** `GET /api/models/status` → `installed, models{birefnet, depth_anything}, busy, log, error, done`. `POST /api/models/download`.
- **Gotchas:**
  - `DEFAULT_BG_MODEL="lucida"` is unused; default is BiRefNet. Only `cutout` passes `"lucida"`.
  - Sapiens, DA3, StableNormal, face-parsing, GFPGAN download on first use and are invisible to status. `lucida` and `marigold_normals` are in `HF_REPOS` but not CORE.
  - `llm_manager._ensure_repo` (llama.cpp clone) on a non-empty path runs `git reset --hard FETCH_HEAD`, overwriting modified tracked files.
- **`depth_worker.py`:** `main()`, `_tweak_depth` (its docstring says it mirrors `relief_ai._tweak_depth`, which does not exist). Args `--image --out --tile --boost --contrast`. Stdout `TILE` per pass, then `DONE`. Exit 2 = weights missing. Hard-codes `model="depth-anything"`; `depth_model` ignored in `relief_ai`.

### 4.5 ComfyUI integration and image features
- **Role:** headless ComfyUI at `127.0.0.1:8188`, managed as a dependency. Each image feature hand-builds one API-format graph.
- **Symbols (`comfy_manager.py`):** `status`, `install_async`/`_install`, `install_krea2_edit_async`, `download_async`/`_download`, `ensure_upscaler`, `list_loras`, `save_lora`, `delete_lora`, `start`, `stop`, `restart`, `interrupt`, `ensure_running`, `install_rasterizer`. Dicts: `MODELS` (engine gate), `RELIGHT_MODELS`, `CLARITY_MODELS`, `UPSCALE_MODELS`, `QWEN_EDIT_MODELS`, `KREA2_EDIT_MODELS`, `HUNYUAN3D_MODELS`.
- **Symbols (`features/_comfy.py`):** `ComfyUIClient.generate(graph, label, max_wait, total_steps)` → PNG bytes; `generate_file(graph, exts, prefer, …)`; `upload_image`; `free`; `get_history`; `get_object_info`. Module: `get_progress`, `_set_progress`, `_clear_progress`, `ComfyUIError`.
- **Job flow:** `_submit` (`POST /prompt`, once) → watch `/ws?clientId=` via `_run_ws`. Done = `execution_success`, or `executing` with node None, for that prompt_id. `execution_error` → `ComfyUIError`. Other exceptions → `_poll_until_done` (`/history/{pid}`). Then `/view`. `_clear_progress` in `finally`. Without `websockets`: polling only.
- **Contracts:**
  - `status()` keys: `installed, running, dir, url, models, relight_models, hunyuan3d_models, clarity_models, upscale_models, qwen_edit_models, krea2_edit_models, nodes, busy, action, log, error, done`. Node flags: `iclight, hy3dwrap, usdu, gguf, krea2edit, essentials`.
  - Weights → `COMFY_DIR/models/<subdir>/<basename>` via `.part` then `os.replace`. Present = exists and non-empty.
  - Launch: `sys.executable -u main.py --listen HOST --port PORT --<vram>` in `COMFY_DIR`. Log `COMFY_DIR/comfy.log` (prior kept as `.log.prev`).
  - Node ids are per-graph (no global reservation); family conventions in FEATURE_PLAYBOOK §3.1. User LoRA nodes use `lora<N>`.
  - Output: `{"image": path}`, except `portrait` (`relit` + relief keys), `relief_ai` (`image, depth_map, relief_16bit`), `image3d` (`model_*`, `preview3d`).
- **Gotchas:**
  - Quant mismatch: text2img/img2img offer Q3/Q5/Q6 but only `krea2_turbo-Q4_K_M.gguf` is downloaded.
  - `stop()` kills only `_proc` it started. `restart()` on external instance returns `already_running`.
  - `start()`/`ensure_running()` not under `_begin`; concurrent starts can orphan `_proc`. `_progress`/`_task` process-global: one job at a time.
  - Progress messages not filtered by prompt_id. `execution_interrupted` not handled (behaviour after `/interrupt` unverified).
  - Windows-only: `RASTERIZER_WHEEL` cp311 win_amd64; `_align_torchaudio` uses cu121 index; start error hardcodes `F:\ComfyUI\comfy.log`.
  - Clarity presets only in `web/src/Controls.tsx` (`CLARITY_PRESETS`); server defaults (0.35/0.6/6/more_details) equal UI "Balanced". Server ignores `preset`.
  - `room_mockup._cutout_design` calls `remove_background(img)` with no model (BiRefNet).
  - `image_edit`, `apply_texture`, `room_mockup`, `relief_ai` (twice) and `portrait` call `client.free()`, unloading ComfyUI models.
  - `_newest_output_on_disk` works only when ComfyUI is on the same box.
  - Dead: `model_ref_with_lora`, `_LORA_NODE`, `krea2_edit_ready`.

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
- **Gotchas:** language mapping is `"hi" if language == "Hindi" else "ur"`; a third MMS language silently becomes Urdu. `llm_manager._free_vram()` does not unload Qwen TTS (**intent unclear**). Stale Parler/Chatterbox labels in the comment at the top of `features/__init__.py` and in `server._model_label` (which shows "Chatterbox (clone)" / "Indic Parler-TTS").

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
- **Files:** `App.tsx` (rail, header, `section`, `comfyReady` gate), `studio.tsx` (`useStudio`: state, polling, run state machine), `Controls.tsx` (schema-driven `ParamField`, `LoraField`, Clarity presets), `Results.tsx` (cards, before/after), `Chat.tsx` + `useChat.ts` (threads, `streamChat`), `api.ts` (types, fetch wrappers), `panels.tsx` (`ComfyWizard`, `SystemPanel`), `ds.tsx`, `markdown.tsx` (no raw HTML), `index.css` (`--hf-*`, light only).
- **Dev vs prod:** `npm run dev` on :5173 proxies `/api` to `RELIEF_API` or `http://localhost:8000`. Prod: `server.py` mounts `web/dist` at `/` if present at import.
- **localStorage:** `relief.chat.threads.v1` (max 40), `relief.chat.settings.v1`, `relief.clarity.secPerPixelStep`.
- **Gotchas:**
  - Any `src/` change needs `npm run build` and committing `dist/`. Nothing enforces it.
  - Tailwind/PostCSS configured but unused.
  - Feature logic hardcoded by id in `App.tsx` `comfyReady` and `panels.tsx` `ComfyWizard` (duplicate node/model map), `Results.tsx` (`compareArt`), `Controls.tsx` (Clarity, img2img `style_ref`, relief size, voice). `clarityRuns` mirrors `features/clarity._estimate_runs` (backend **unverified**).
  - `getModelsStatus` returns `{installed:false}` on error, so "Lite mode" shows when API is down.
  - `useStudio` polls 400 ms progress (while running) and 2.8 s status (always, including in Chat). Jobs are not polled. Cancel aborts the fetch and calls `comfyInterrupt`; local jobs keep running server-side.
  - Full list of hardcoded feature ids: FRONTEND.md §5.
  - `<model-viewer>` loaded unpinned from unpkg; GLB previews fail offline. `LiteBanner` hardcodes "2.3 GB".

## 5. HTTP API

| Method | Route | Handler / notes |
|---|---|---|
| GET | `/api/health` | `server.py` (unused by UI) |
| GET | `/api/features` | `list_features` → schemas |
| POST | `/api/features/{fid}/run` | `run_feature`; multipart `file`, `file2`, `params`; 500 → `{job, error}` |
| GET | `/api/progress` | `progress`; `engine` comfy/local, `preview`, `job` (the running job for every browser, or null) |
| GET | `/api/clay-prompts` | Prompts for making Clay-mode inputs with ChatGPT / Nano Banana: `clay_prompts.BUILTIN` (ours: ornament, figure, repair, v2) + local-only `data/clay_prompts.json` (list of `{id,name,note,text}`; holds reference prompts of others, never commit it: the repo is public). |
| POST | `/api/relief/retune` | Form `job, params, final`. Live re-tune of a relief job in mode `clay` or `photo_relief` (id `[0-9a-f]{6,32}`, needs `job.json` feature relief + an `input_*` image). 409 while another job runs or a retune is in flight. final=0 → `{artifacts:{shaded, relief3d}}`; final=1 → updated record (also written to `job.json`, `meta.params` merged). URLs carry `?v=` for cache busting. |
| POST | `/api/cancel` | `cancel_run`; `relief_progress.cancel()` (runs registered hooks, e.g. Vectorize kills its worker) |
| GET | `/api/system` | `system` |
| GET | `/api/jobs?limit=24` | `list_jobs` |
| GET | `/api/jobs/{job}/{name}` | `get_artifact` |
| GET | `/api/models/status` | `models_status` |
| POST | `/api/models/download` | `models_download` |
| GET | `/api/comfy/status` | `comfy_status` |
| GET | `/api/comfy/progress` | unused by UI |
| POST | `/api/comfy/{install,download,install-krea2-edit,start,restart,interrupt}` | `comfy_install`, `comfy_download`, `comfy_install_krea2_edit`, `comfy_start`, `comfy_restart`, `comfy_interrupt` |
| GET | `/api/loras` | `loras_list` → `{loras}` |
| POST | `/api/loras` | `loras_upload` (multipart `file`) → `{saved, loras}` |
| DELETE | `/api/loras/{name}` | unused by UI |
| GET | `/api/llm/status` | `llm_status` |
| POST | `/api/llm/{install-prebuilt,install,stop}` | `llm_install_prebuilt`, `llm_install`, `llm_stop` |
| POST | `/api/llm/download` | `llm_download` `{models?}` |
| POST | `/api/llm/start` | `llm_start` `{model?, ctx?}` |
| POST | `/api/llm/chat` | `llm_chat` SSE `{messages, params?}`; 400/409 |

Legacy `service.py`: `GET /health`, `GET /models/status`, `POST /models/download`, `POST /relief`.

`job.json`: `{job, feature, name, icon, engine, created_at, duration_s, artifacts{name:url}, thumb, meta}`.

## 6. Feature catalog

Backend: **geo** CPU/numpy · **local** in-process torch/CPU models · **comfy** ComfyUI graph · **proc** subprocess.

| id | File | Backend | Models needed |
|---|---|---|---|
| `relief` | `features/relief.py` | local (`auto`) → geo | Clay mode: our network + Depth-Anything-V2-Small in `data/models/relief_net`; Photo mode: Depthue Relief 2 in `data/models/depthue` + BiRefNet + our network; Photo (older): BiRefNet, Depth-Anything-V2 (lite needs none) |
| `relief_ai` | `features/relief_ai.py` | proc (`depth_worker`) + comfy (Qwen edit) | Depth-Anything; Qwen-Image-Edit 2511 set |
| `portrait` | `features/portrait_relief.py` | comfy (IC-Light, upscale) + local `generate_relief` | IC-Light, 4x-UltraSharp, Sapiens normal 1B (HF, on first use) |
| `mesh_relief` | `features/mesh_relief.py` | geo (trimesh) | none |
| `depthmap` | `features/depthmap.py` | local (`auto`) | depth, BiRefNet |
| `text2img` | `features/text2img.py` | comfy | Krea-2-Turbo GGUF Q4_K_M, Qwen3-VL 4B |
| `img2img` | `features/img2img.py` | comfy (denoise or style_ref) | Krea-2-Turbo; Krea-2 style reference |
| `image_edit` | `features/image_edit.py` | comfy | Qwen-Image-Edit-2511 GGUF Q3_K_M, Qwen2.5-VL 7B fp8, Qwen VAE, Lightning 4-step |
| `clarity` | `features/clarity.py` | comfy (chained by image_edit, img2img, apply_texture, room_mockup, relief_ai) | `CLARITY_MODELS` (ControlNet tile, Juggernaut, detail LoRAs) + 4x-UltraSharp; optional SD1.5 |
| `relight` | `features/relight.py` | comfy | IC-Light SD1.5 FC, SD1.5 base |
| `room_mockup` | `features/room_mockup.py` | comfy + local BiRefNet cutout | Qwen-Image-Edit set |
| `upscale` | `features/upscale.py` | comfy (UpscaleModelLoader + ImageUpscaleWithModel) | 4x-UltraSharp |
| `cutout` | `features/cutout.py` | local | lucida |
| `face_restore` | `features/face_restore.py` | local (`models.restore_faces`) | GFPGAN v1.4, retinaface |
| `image3d` | `features/image_to_3d.py` | comfy (Hunyuan3D; texture needs rasterizer) | `Kijai/Hunyuan3D-2_safetensors` dit-v2-0 fp16; paint/delight fetched by wrapper nodes |
| `apply_texture` | `features/apply_texture.py` | comfy | Qwen-Image-Edit set |
| `image2svg` | `features/image_to_svg.py` (+ `_svg.py` clean-up) | proc (`svg_worker.py` in isolated `svg/env` venv) | `baidu/Unlimited-SVG` (3B MoE, BF16 6.7 GB) |
| `text2speech` | `features/text_to_speech.py` | local (`models_tts`) | Qwen3-TTS 1.7B (3 variants), MMS hin/urd/eng |

18 classes registered in `features/__init__.py`. Registration order = UI rail order; the first (`relief`) is the default tab.

## 7. Models and external services

- **Core (gates lite→full):** `ZhengPeng7/BiRefNet`, `depth-anything/Depth-Anything-V2-Large-hf`.
- **Relief engine (Clay mode):** own `relief_net.pt` + `depth-anything/Depth-Anything-V2-Small-hf` (Apache-2.0) in `data/models/relief_net/`, copied there by hand, not in git.
- **Relief, on first use:** `egeorcun/lucida`, `depth-anything/DA3-LARGE` (`depth_anything_3`), `facebook/sapiens-{depth,normal}-1b-torchscript`, `prs-eth/marigold-normals-v1-1`, `Stable-X/StableNormal` (torch.hub), `jonathandinu/face-parsing`, GFPGAN v1.4, facexlib `retinaface_resnet50`.
- **ComfyUI weights** (`repo` → files):
  - `vantagewithai/Krea-2-Turbo-GGUF` → `krea2_turbo-Q4_K_M.gguf`
  - `Comfy-Org/Qwen3-VL` → `qwen3vl_4b_fp8_scaled.safetensors`
  - `Comfy-Org/Qwen-Image_ComfyUI` → `qwen_image_vae.safetensors`, `qwen_2.5_vl_7b_fp8_scaled.safetensors`
  - `unsloth/Qwen-Image-Edit-2511-GGUF` → `qwen-image-edit-2511-Q3_K_M.gguf`
  - `lightx2v/Qwen-Image-Edit-2511-Lightning` → `Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors`
  - `lokCX/4x-Ultrasharp` → `4x-UltraSharp.pth`
  - `lllyasviel/ic-light` → `iclight_sd15_fc.safetensors`
  - `Comfy-Org/stable-diffusion-v1-5-archive` → `v1-5-pruned-emaonly-fp16.safetensors`
  - `lllyasviel/ControlNet-v1-1` → `control_v11f1e_sd15_tile.pth`
  - `dantea1118/juggernaut_reborn` → `juggernaut_reborn.safetensors`
  - `philz1337x/loras` → `more_details`, `add_detail`, `detail_slider_v4`, `add_sharpness`
  - `FacehugmanIII/4x_foolhardy_Remacri`, `lllyasviel/Annotators` (`RealESRGAN_x4plus.pth`)
  - `ostris/krea2_turbo_style_reference` → `krea2_style_reference.safetensors`
  - `Kijai/Hunyuan3D-2_safetensors` → `hunyuan3d-dit-v2-0-fp16.safetensors` (`diffusion_models/hy3dgen`); paint/delight models downloaded at runtime by the wrapper's DownloadAndLoad nodes.
- **Custom nodes (git):** `city96/ComfyUI-GGUF`, `kijai/ComfyUI-IC-Light`, `ssitu/ComfyUI_UltimateSDUpscale`, `ostris/ComfyUI-Krea2-Ostris-Edit`, `kijai/ComfyUI-Hunyuan3DWrapper`, `cubiq/ComfyUI_essentials`.
- **Vectorize:** `baidu/Unlimited-SVG` (single `model-00001-of-000001.safetensors`, 6.67 GB) in `svg/env/cache/hf/hub`, isolated venv torch 2.6.0+cu124 / transformers 4.46.3.
- **TTS:** `Qwen/Qwen3-TTS-12Hz-1.7B-{VoiceDesign,CustomVoice,Base}`, `facebook/mms-tts-{hin,urd-script_arabic,eng}`; packages `qwen-tts`, `uroman`.
- **Chat LLM:** `prism-ml/Ternary-Bonsai-27B-gguf` (`Ternary-Bonsai-27B-Q2_0.gguf`), `prism-ml/Bonsai-27B-gguf` (`Bonsai-27B-Q1_0.gguf`); llama.cpp fork `github.com/PrismML-Eng/llama.cpp`.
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

- **Docker:** `Dockerfile` (`nvidia/cuda:12.1.1-cudnn8-runtime-ubuntu22.04`) runs `service:app`: legacy `/relief` only, no `/api/*`, no UI, no ComfyUI. Sets `RELIEF_BACKEND=auto`. Build status **unclear**.
- **Env:** `RELIEF_BACKEND` (lite), `RELIEF_OUT_ROOT` (server `data/jobs`; service `data/relief_jobs`), `COMFYUI_DIR` (`<repo-parent>/ComfyUI`), `COMFYUI_URL` (127.0.0.1:8188, host:port), `COMFYUI_VRAM` (`lowvram`), LLM vars (§4.8), `HY3D_WORKFLOW_API`, `RELIEF_API` (Vite dev), `SVG_PYTHON` (default `svg/env/.venv` python), `RELIEF_LOG_FILE` (`data/server.log`).
- **Ports:** API 8000, Gradio 7860, ComfyUI 8188, llama-server 8899, Vite 5173.

## 9. Testing

- `test_geom.py`: hemisphere normals → integrate → helpers → `to_heightmap_16bit` → `heightmap_to_solid`. Asserts uint16 and watertight. Writes `test_relief.png`, `test_relief.stl` into cwd (git-ignored).
- `test_pipeline.py`: `generate_relief` with `backend="lite"`. Asserts 16-bit PNG and watertight STL. Writes `sample_input.png`, `out/`.
- `test_features.py`: `REGISTRY["relief"]`, `schema()`, `coerce()` clamp (999 → 20.0), `run()` in Photo mode. Clay mode over HTTP is in `test_relief_picture.py`.
- `test_outline.py`, `test_polish.py`, `test_relief_windows.py`, `test_relief_picture.py`, `test_relief_photo.py`, `test_clay.py`: Clay and Photo mode ([RELIEF_ENGINE.md](RELIEF_ENGINE.md)).
- Run each as a plain script from repo root: `python test_geom.py`, `python test_pipeline.py`, `python test_features.py`. Not pytest tests (no pytest config or dependency). `test_pipeline` forces lite; `test_features` resolves `"auto"` (full models on the box).
- Not covered: web UI, ComfyUI, GPU models, LLM, TTS. Verify manually on the box.

## 10. How-to recipes

**Add a feature:** full checklist and templates in [FEATURE_PLAYBOOK.md](FEATURE_PLAYBOOK.md). Summary:
1. `features/<name>.py`: subclass `Feature` with `id, name, description, inputs, engine, needs_comfy, params=[ParamSpec(...)], guide`; implement `run(inputs, params, out_dir)`.
2. `features/__init__.py`: import and `register(NewFeature())`.
3. ComfyUI: use `_comfy.ComfyUIClient`, unique node ids; add a `server._model_label` branch.
4. New weights: add `(repo, path, subdir)` to a `comfy_manager` `*_MODELS` dict, merge into `_download` `all_models`, add `status()` key. New node: `_install` clone + `_nodes_status` flag.
5. Comfy feature with own models/nodes: `web/src/App.tsx` `comfyReady`, `panels.tsx` `ComfyWizard`, `api.ts` `ComfyStatus`; rebuild `dist`.

**Add a relief parameter:** field in `ReliefParams` (`pipeline.py`) → use in `_generate_relief` / `tiled_relief_heightmap` → `ParamSpec` in `features/relief.py` (run filters to `ReliefParams` fields) → test.

**Add a model:** relief model: `@lru_cache` loader in `models.py`, call from `unload_all()`, repo in `HF_REPOS`; add to `CORE_REPOS` only to gate `full` (changes existing boxes). Chat LLM: entry in `llm_manager.MODELS`. MMS language: `models_tts._MMS_REPO`, `_MMS_NAME`, `text_to_speech._MMS_LANGUAGES`, replace Hi/Ur ternary.

**Add an API route:** in `server.py` above `_DIST` mount. Client wrapper in `web/src/api.ts`. Rebuild and commit `dist`.

**Change the UI:** edit `web/src/`, then `cd web && npm run build`, commit `web/dist/` with source. New `control` type: union in `api.ts`, branch in `Controls.tsx` `ParamField`, component in `ds.tsx`.

## 11. Stale docs (verify before trusting)

- `docs/DEV_WORKFLOW_AND_HANDOVER.md`: treats `service.py` as main app; says `LiteBackend.estimate_depth` returns None (returns blurred luminance); `estimate_normals` default `"stable"` (code: `"sapiens"`).
- `docs/REMOTE_ACCESS_AND_DOCKER.md`: quick start runs Gradio :7860; box runs `start.bat` :8000. `gr.mount_gradio_app` not implemented.
- `docs/WINDOWS_SETUP.md`: tuning table lists `compress_beta`, `flip_y`, `detail_gain` (not `ReliefParams` fields); `normals=marigold` legacy.
- `docs/UI_UX_DATA_SPEC.md`: says 4 features (17 exist); says `/api/jobs` must be built (exists); omits llm, loras, system, progress routes.
- `docs/TEXT2IMG_KREA_PLAN.md`: `ComfyUIClient` location wrong; names `ComfyGate.tsx`, `FeaturePanel.tsx` (gate is inline in `App.tsx`).
- `docs/cnc-bas-relief-build-plan.md`, `docs/parts/*`, `appendix-comfyui-prototype.md`: obsolete code; parts 03–05 predate tiled engine; progress tracker outdated. Rationale only.
- `docs/RELIEF_QUALITY_RESEARCH.md`: mostly current.
- `.claude/settings.json` references `system_info.snapshot` (does not exist).
- Two setup sources in `docs/` (`WINDOWS_SETUP.md`, `parts/`). Prefer `README.md` and `start.bat`.
