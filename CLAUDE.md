# CNC-BRG

Local, GPU-backed bas-relief and image-AI studio. Input photo or mesh → 16-bit heightmap PNG, CNC/3D-print STL and GLB previews, plus ComfyUI image features, a local chat LLM and TTS. FastAPI backend (`server.py`, :8000) serves the React UI in `web/dist`. Develop on Mac in `lite` mode (no torch); run `full` on the Windows RTX 3060 box.

## Commands
- Mac dev: `./start.sh` (uvicorn `server:app` on :8000, lite backend)
- Windows box: `start.bat` (git pull, then uvicorn on :8000; needs `.venv\Scripts\python.exe`)
- UI build (required after any `web/src` change): `cd web && npm run build`
- UI dev: `cd web && npm run dev` (:5173, proxies `/api` to :8000)
- Tests (run from repo root, CPU): `RELIEF_BACKEND=lite python test_geom.py`, then `python test_pipeline.py`, `python test_features.py`, `python test_image2svg.py`, `python test_outline.py`, `python test_polish.py`, `python test_relief_windows.py`, `python test_relief_picture.py`, `python test_relief_photo.py` and `RELIEF_BACKEND=lite python test_clay.py`. Plain assert scripts; pytest is not configured.
- UI typecheck (build does not typecheck): `cd web && npx tsc --noEmit -p .`
- Legacy Gradio: `python app_gradio.py` (:7860)

## Where things live
| Task | File |
|---|---|
| HTTP routes, job flow | `server.py` |
| Feature registry | `features/__init__.py`, `features/base.py` |
| One feature | `features/<name>.py` |
| Relief orchestration, params | `pipeline.py` (`ReliefParams`, `generate_relief`) |
| Geometry math | `relief_core.py` |
| Relief engine (Clay mode, default) | `relief_picture.py`, `relief_outline.py`, `relief_net.py`, `relief_windows.py`, `relief_polish.py`; Photo mode `relief_photo.py`; read `docs/RELIEF_ENGINE.md` |
| The older Clay way | `relief_clay.py` (`clay_model` = `v2l`, `da3mono`) |
| CNC files: size in the PNG, TIFF/BMP, raised/sunk/mould | `relief_export.py` |
| Clay-input prompts (ours in code; reference ones local-only in `data/`) | `clay_prompts.py`, `web/src/ClayPrompts.tsx` |
| Lite vs full backend | `backends.py` |
| GPU models (lazy) | `models.py`; weight gate in `model_manager.py` |
| ComfyUI install, weights, start | `comfy_manager.py`; graph client `features/_comfy.py` |
| Chat LLM (llama.cpp) | `llm_manager.py`; UI `web/src/Chat.tsx` |
| TTS | `models_tts.py`, `features/text_to_speech.py` |
| Vectorize (image → SVG, isolated venv) | `features/image_to_svg.py`, `features/_svg.py`, `svg_worker.py`, `svg/` |
| Progress, VRAM telemetry | `relief_progress.py`, `system_info.py` |
| UI: frame, state, window, settings | `web/src/App.tsx`, `studio.tsx`, `Stage.tsx`, `Inspector.tsx` |
| UI: names, groups, engine parts per tool | `web/src/tools.ts` |
| Legacy API / Docker | `service.py`, `Dockerfile` |
| Architecture details | `docs/ARCHITECTURE.md` |
| Add/change a feature (checklist, templates) | `docs/FEATURE_PLAYBOOK.md` |
| Job flow, VRAM, progress, lite mode, env | `docs/BACKEND_RUNTIME.md` |
| UI internals, hardcoded feature ids | `docs/FRONTEND.md` |
| Known bugs and traps | `docs/KNOWN_ISSUES.md` |
| Docs index (which docs are stale) | `docs/README.md` |

## Critical rules
- `web/dist` is committed because the GPU box only git-pulls and runs uvicorn. After any UI edit, run `npm run build` in `web/` and commit the rebuilt `dist`. Never hand-edit `dist`.
- Before larger changes, read only the needed section of `docs/ARCHITECTURE.md` and prefer it over re-exploring the code.
- Add features by registering a `Feature` in `features/__init__.py` and follow the checklist in `docs/FEATURE_PLAYBOOK.md` §1. No `server.py` route is needed (the `/api/features` routes are generic); add a `server._model_label` branch so meta shows the right model. A ComfyUI feature with its own models/nodes also needs a `need` entry in `web/src/tools.ts`, or it is gated on the Krea core. Add a route only in `server.py`, above the `_DIST` mount.
- Keep torch, `models` and `models_tts` imports inside `run()`: `features/__init__` imports every feature and the Mac has no torch.
- Feature artifacts go flat in `out_dir` (URLs use the basename); return the main image under `image` or `heightmap`.
- When you add a feature, route or UI hardcoding, or fix a listed bug, update the matching doc in `docs/` (see `docs/README.md`).
- `ReliefParams` legacy fields (`tiling`, `refine`, `depth_smooth`, `depth_compress`, `normals`, `facial_detail`) are ignored. Only `tile_detail` controls tiling.
- Changing `model_manager.CORE_REPOS` changes the lite→full gate on existing boxes.
- ComfyUI, progress and `_RAW_CACHE` are process globals. Run one comfy job at a time.
- `stop()` in `comfy_manager` kills only the ComfyUI process it started. Do not assume it stops an external one.
- Tests write into the repo root (`test_relief.png`, `test_relief.stl`, `sample_input.png`, `out/`). These are git-ignored.
- `get_artifact` checks that the resolved path stays below the jobs folder. Do not expose new file routes without the same check.
- The relief network's weights (`data/models/relief_net/`) and all training material (`_relieftrain/` on the box) are not in git and must stay out: the repo is public.
- `relief_net.py` imports torch at the top: import it inside functions only.
- Mac cannot run ComfyUI, full relief, or texture bake. Verify those on the box.
- `image3d` rasterizer wheel is Windows cp311 only.
- Keep `app_gradio` and `service.py` in sync with `pipeline` changes, or accept they are legacy.
