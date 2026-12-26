# Backend runtime guide

What happens at runtime around a feature: the job flow, GPU memory, progress, lite vs full, models, env. Verified against the code on 2026-12-09.

## 1. Job flow: `server.run_feature` (`POST /api/features/{fid}/run`)

1. `REGISTRY.get(fid)`. Unknown → 404. `json.loads(params)` failure → 400.
2. **Busy guard:** if `server._CURRENT` is set (a job is running), HTTP 409 `{error: "The box is busy: <name> has been running for …"}`. Otherwise `job = uuid4().hex[:12]` and `_CURRENT = {id, feature, name, icon, engine, started_at, from, client_run, input}` (check-and-set with no `await` between: atomic). `from` = `"the box"` for localhost, else the client IP. `client_run` = the browser's run token (form field). Cleared in `finally`. The rest runs in `_run_job`; `out_dir = OUT_ROOT/job` (a `Path`).
3. Uploads (read fully into memory):
   - `file` → `input_<safe name>`, stored at `inputs[feat.inputs[0]]` (or `"image"` if `inputs` is empty), plus `inputs.setdefault("image", path)`. If it is an image, `_CURRENT["input"]` = its URL (shown in other browsers' live view).
   - `file2` → `input2_<safe name>`, always `inputs["image2"]`.
4. `coerced = feat.coerce(raw)`: **outside the try block**. A bad value gives a plain-text 500 and leaves an orphan job folder.
5. `relief_progress.set_preview(None)`.
6. `_execute()` in `run_in_threadpool`:
   - `needs_comfy`: `_free_relief_vram()` (`models.unload_all()`), `set_resident("image", label)`, `comfy_manager.ensure_running()` (never raises, can block up to 60 s, may return while ComfyUI is still warming).
   - otherwise: `set_resident("relief", label)`. **Nothing is freed.**
   - `feat.run(inputs, coerced, out_dir)`.
7. Exception → `traceback.print_exc()` (just a `[job] cancelled` line for `RuntimeError("Cancelled.")`), HTTP 500 `{job, error: "<Type>: <msg>  ·  <last File line>"}`. No `job.json`.
8. Success:
   - `artifacts = {k: "/api/jobs/<job>/<basename>"}`. Only the basename: files in subfolders 404.
   - `_build_meta`: `dimensions` from `heightmap`, else `image`, else first png/jpg/webp; `file_size` sum (duplicate paths counted twice); `model` = `_model_label`; `seed` = `coerced["seed"]`; `params` = `coerced`.
   - `thumb` = `heightmap` URL, else `image`, else first image URL.
   - `job.json` = `{job, feature, name, icon, engine, created_at, duration_s, artifacts, thumb, meta}`.

**One job at a time:** the busy guard refuses a second feature run while one is going (they would share VRAM, progress state and `pipeline._RAW_CACHE`). Chat (`/api/llm/*`) and ComfyUI setup routes are not guarded.

**Every browser sees the running job:** `/api/progress` always carries `job` (`_job_info()`: `_CURRENT` + `elapsed_s`, or null). The UI shows it as "Live on the box".

**Log lines:** `[job] start|done|failed|cancelled …` around each run; see the log file in §8.

### `_model_label` (only server edit a feature needs)
Branches by `feat.id`: `text2speech` (stale Chatterbox/Parler names), `upscale` (model_name), `clarity` (checkpoint), Qwen-Edit family; **comfy fallback "Krea-2-Turbo <quant>"** (wrong for relight, portrait, image3d); local fallback `_DEPTH_LABEL[depth_model]` (empty for cutout, face_restore, mesh_relief). `engine` picks the label; `needs_comfy` picks the VRAM path: keep them consistent.

### Warning the user about a result
Set `params["_notice"] = "…"` in `run()`; `_build_meta` pops it into `meta.notice` and the UI shows it as a warning banner on the result (e.g. Vectorize stopped early but kept what it drew).

### Recording the real seed
`coerced` is the same dict `_build_meta` reads after `run()`. Write the resolved seed back: `params["seed"] = seed`. No feature does this yet, so random runs record `0`.

## 2. GPU memory (12 GB RTX 3060)

| Caller | Frees | Does not free |
|---|---|---|
| `server._free_relief_vram` (comfy features only) | `models.unload_all()` | TTS, LLM |
| `models.unload_all` | `cache_clear()` on its hard-coded loader tuple, `gc`, `empty_cache` | `models_tts` |
| `ComfyUIClient().free()` | ComfyUI models (`POST /free`) | — |
| `models_tts._load` / `synthesize_mms` | previous TTS model + `models.unload_all()` | ComfyUI, LLM |
| `llm_manager._free_vram` (on `start()`) | `models.unload_all()` + `comfy_manager.stop()` (only a ComfyUI it started) | TTS, external ComfyUI |
| `room_mockup._cutout_design` | `models.unload_all()` in `finally` | — |

Facts:
- Nothing stops the chat LLM (~7–8.4 GB) before a feature runs.
- `models_tts.unload_tts()` has no callers: a TTS model stays resident.
- Local features never free ComfyUI (a prior Qwen run can hold ~10 GB).
- After the first in-process CUDA op the server keeps a ~0.5–1 GB CUDA context for life. `relief_ai` avoids this by running depth in `depth_worker.py` (subprocess, stdout `TILE` per pass then `DONE`, exit 2 = weights missing).
- ComfyUI starts with `--lowvram` (`COMFYUI_VRAM`).
- `system_info.set_resident` is telemetry only and is never reset after a job.

**Rules for a new GPU feature**
1. Import torch / `models` / `models_tts` inside `run()`, never at module level (the Mac has no torch; `features/__init__` imports every feature).
2. Every loader is `@functools.lru_cache(maxsize=1)` and listed in `models.unload_all()`.
3. Local GPU feature: start `run()` with `ComfyUIClient().free()` (it swallows errors when ComfyUI is down).
4. Comfy feature: the server already ran `unload_all`. Call `client.free()` before a heavy graph if an earlier graph may hold different weights.
5. Model needs different torch/transformers pins: give it its own venv inside the repo (git-ignored) and a subprocess worker with a stdout protocol; redirect every cache into that folder with process-local env vars. Template: `svg/setup_env.bat`, `svg/_env.bat`, `svg_worker.py`, `features/image_to_svg.py`. Never install conflicting pins into `.venv` (ComfyUI shares it).
6. Local stage then ComfyUI stage: put the torch stage in a subprocess (`depth_worker.py`), or `unload_all()` + `client.free()` between stages.
7. Don't assume the LLM is down. For peaks over ~4 GB consider checking `llm_manager.is_running()` and failing with a clear message.

## 3. Lite vs full (`backends.py`)

- `get_backend(name)`: `name or RELIEF_BACKEND or "lite"`; `"auto"` → `full` if `model_manager.models_present()` (BiRefNet + DA-V2 in the HF cache, no torch import), checked per call.
- **All `/api` features pass `"auto"`**, so `RELIEF_BACKEND` only matters when `backend` is None.

| `LiteBackend` method | Behaviour |
|---|---|
| `remove_background` | all-ones mask (no cutout) |
| `estimate_normals` | Sobel of bilateral-filtered luminance |
| `estimate_depth` | Gaussian-blurred luminance (σ=8), calls `on_tile()` once |
| `estimate_parts` | `None` |
| `has_relief_net` / `relief_height` | `True` / a crude height from brightness (stand-in for our network) |

On the Mac: `relief`, `depthmap`, `mesh_relief`, `cutout` (no-op mask) run. `face_restore`, TTS, `relief_ai`, all comfy features fail with a message. A new backend method needs a cheap CPU stub in `LiteBackend` with the same signature (accept `**_`).

## 4. Progress (`relief_progress.py`)

```python
start(phases, tiles_total=0, open_ended=False)   # percent = 80*done/total in phase 0; open_ended → UI shows the count, no %/ETA
set_tiles(total); tick_tile(n=1)
phase(idx)                     # percent = 80 + 20*idx/len(phases)
label(text)                    # rename the current phase (sub-step text shown as the UI phase)
on_cancel(fn); cancelled()     # Cancel button → POST /api/cancel → cancel(): flag + call hooks; start() clears both
stop()                         # 100%, active=False — always in finally
set_preview(url, label=None)   # url of an ALREADY-WRITTEN /api/jobs/<job>/<file>; label = card caption
get(); preview_url()
```
- `start()` with `tiles_total=0` shows 80% immediately. `_state["feature"]` is always `"relief"`.
- `out_dir.name` is the job id: `set_preview(f"/api/jobs/{Path(out_dir).name}/{file}")`.
- The preview card caption is `label` (falls back to relief_ai's text). For a live-updating preview, alternate two files and add `?v=<n>` to bust the cache (see `image_to_svg._LivePreview`).
- `GET /api/progress`: ComfyUI progress if active (`engine: "comfy"`), else local (`engine: "local"`), else inactive; `preview` always attached. In a local→comfy handoff call `relief_progress.stop()` before `client.generate` (as `relief_ai` does).
- `pipeline.generate_relief` calls `start`/`stop` itself.

## 5. Relief pipeline (`pipeline.py`, `relief_core.py`)

- `generate_relief(image_path, out_dir, params: ReliefParams, backend)` → depth (single-entry `_RAW_CACHE`) → optional normals (`normal_detail=True`, `normal_source`) → `remove_background` → `rc.tiled_relief_heightmap` → `relief_heightmap.png` (16-bit) → optional `relief_heat.png` → `relief.stl` → optional `preview.glb`, `heat3d.glb`.
- Clay mode takes its own way: [RELIEF_ENGINE.md](RELIEF_ENGINE.md).
- The `relief` feature sets `colormap="off"`, `surface_smooth=0.0`; the older Photo mode returns `heightmap` + `stl`, Clay and Photo mode also `relief3d` and `shaded`.
- Add a relief param: field in `ReliefParams` → use in `_generate_relief` / `tiled_relief_heightmap` → `ParamSpec` in `features/relief.py` (its `run` copies only `ReliefParams` fields) → keep `app_gradio.py`/`service.py` in sync or accept they're legacy.
- Legacy fields ignored: `tiling, refine, depth_smooth, depth_compress, normals, facial_detail`. Only `tile_detail` tiles.

## 6. Models

- **Local (`models.py`)**: lazy `lru_cache` loaders, `DEVICE = cuda|cpu`, outputs numpy in [0,1] at input size (depth: larger = nearer). Template in FEATURE_PLAYBOOK §5.
- **Relief engine**: `data/models/relief_net/` (not in git), checked by `model_manager.relief_net_present()`; missing files → Clay mode falls back to DA-V2-L with a note. Photo mode also needs `data/models/depthue/`, fetched on first use (`fetch_depthue`).
- **Core gate (`model_manager.py`)**: `CORE_REPOS` = BiRefNet + DA-V2. `status()` reports only these. Other HF models download silently on first use.
- **ComfyUI weights**: `comfy_manager` `*_MODELS` dicts → `COMFY_DIR/models/<subdir>/`. See FEATURE_PLAYBOOK §3.2.
- **TTS (`models_tts.py`)**: Qwen3-TTS 1.7B (design/preset/clone) + MMS (hin/urd/eng). Hindi/Urdu route to MMS first. To add an MMS language: `_MMS_REPO`, `_MMS_NAME`, `text_to_speech._MMS_LANGUAGES`, and replace the `"hi" if Hindi else "ur"` ternary.
- **Chat LLM (`llm_manager.py`)**: entries in `MODELS` (`label, repo, file, size_gb, tag, blurb`). `chat_stream` sends only `temperature, top_p, top_k, max_tokens`.

## 7. Adding an HTTP route

- In `server.py`, **above** the `_DIST` mount at the end of the file (or it's shadowed by the static UI).
- Client wrapper in `web/src/api.ts` (its `j()` helper loses backend error detail; throw on `data.error` like `runFeature` if you need it).
- Any file-serving route needs a path containment check: resolve the path and test that the root is one of its parents, as `get_artifact` does.
- Update ARCHITECTURE.md §5.

## 8. Env vars, paths, ports

| Var | Default | Used by |
|---|---|---|
| `RELIEF_BACKEND` | `lite` | `backends.get_backend` (ignored when callers pass `"auto"`) |
| `RELIEF_OUT_ROOT` | `data/jobs` (server), `data/relief_jobs` (service); relative to cwd | job dirs |
| `RELIEF_LOG_FILE` | `data/server.log`; `""` turns it off | copy of everything printed to the server window (stdout/stderr tee + `uvicorn.error`, no access log), time-stamped, rotated to `.1` at 5 MB on start. Follow over SSH: `powershell -NoProfile -Command "Get-Content F:\relief\data\server.log -Wait -Tail 40"` |
| `COMFYUI_DIR` | `<repo-parent>/ComfyUI` | `comfy_manager` |
| `COMFYUI_URL` | `127.0.0.1:8188` | `comfy_manager`, `_comfy.ComfyUIClient` (read separately) |
| `COMFYUI_VRAM` | `lowvram` (`novram/normalvram/highvram`) | `comfy_manager.start` |
| `HY3D_WORKFLOW_API` | `data/hy3d_workflow_api.json` | `image_to_3d` (read at import) |
| `LLAMA_CPP_DIR` | `<repo-parent>/llama.cpp-prism` | `llm_manager` |
| `LLM_MODELS_DIR` | `<repo-parent>/llm-models` | `llm_manager` |
| `LLM_URL` / `LLM_CTX` / `LLM_DOWNLOAD_SEGMENTS` | `127.0.0.1:8899` / `8192` / `8` | `llm_manager` |
| `SVG_PYTHON` | `svg/env/.venv/Scripts/python.exe` (Windows) | `features/image_to_svg` worker interpreter |
| `RELIEF_API` | `http://localhost:8000` | `web/vite.config.ts` dev proxy |

Runtime data: `data/jobs/<job>/` (inputs, artifacts, `job.json`), `data/hy3d_*.json`, `out/` (tests, Gradio), `~/.cache/huggingface`, torch hub dir, `COMFY_DIR/comfy.log(.prev)`, `COMFY_DIR/models/loras`, `LLAMA_DIR/llama-server.log`.

Ports: API 8000 · Gradio 7860 · ComfyUI 8188 · llama-server 8899 · Vite 5173.

## 9. Testing

- `RELIEF_BACKEND=lite python test_geom.py`: geometry round-trip, uint16 + watertight STL.
- `python test_pipeline.py`: `generate_relief(backend="lite")`, 16-bit PNG + watertight STL.
- `python test_features.py`: the `relief` feature through the registry. It resolves `"auto"`, so it runs full models on the box.
- `python test_outline.py`, `test_polish.py`, `test_relief_windows.py`, `test_relief_picture.py`, `test_relief_photo.py`, `RELIEF_BACKEND=lite python test_clay.py`: Clay and Photo mode.
- Not testable on the Mac: torch models, ComfyUI, TTS, CUDA llama.cpp, VRAM, texture bake. Verify on the box.
