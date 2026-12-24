# Known issues and traps

Verified in code on 2026-12-09. Ordered by how likely they are to bite someone adding a feature. Remove an entry when you fix it.

## Runtime / GPU
1. **No GPU arbitration.** The chat LLM is never stopped by feature runs; `models_tts.unload_tts()` has no callers; local features never free ComfyUI. Any of these can OOM a 12 GB card.
2. **No request lock.** Concurrent runs share VRAM, `relief_progress`, ComfyUI progress and `pipeline._RAW_CACHE`.
   On Windows a full card raises no error: torch spills into shared system memory and everything becomes many times slower. Test scripts beside another GPU job should set `torch.cuda.set_per_process_memory_fraction`.
3. **Permanent CUDA context** (~0.5–1 GB) after the first in-process torch op. Use a subprocess for torch stages before heavy ComfyUI graphs.
4. `comfy_manager.ensure_running()` swallows start failures and can return while ComfyUI is still warming; the first `/prompt` may fail.
5. `set_resident` is telemetry only and goes stale (never reset after a job).

## Server / job flow
6. Artifacts must be flat in `out_dir`; URLs use the basename only.
7. `feat.coerce` runs outside the try block: bad params → plain-text 500 + orphan job folder.
8. `_model_label` is wrong for `relight`, `portrait`, `image3d` (shows Krea) and empty for local features without `depth_model`. TTS labels are stale (shows Chatterbox/Parler; code uses Qwen3-TTS/MMS).
9. Random seeds are recorded as `0` in `job.json` (no feature writes the resolved seed back).
10. `file_size` double-counts duplicate artifact paths (`image3d` `model_glb` == `preview3d`).
11. CORS is `*`. (`get_artifact` path containment: fixed.)
12. `RELIEF_BACKEND=lite` does not force lite for features that pass `"auto"` (all `/api` features).

## Relief engine
13. The network's files (`data/models/relief_net/`) are not in git. A new machine has no relief engine until they are copied by hand; Clay mode then falls back to DA-V2-L (non-commercial licence) with a note. **Download models** (BiRefNet + DA-V2-L) is needed too: without it the program stays in lite mode, and Clay mode gives only a rough stand-in, also with a note.

## Frontend
14. Switching features mid-run doesn't bump `runId`: the old result shows under the newly selected feature. The rail isn't disabled while running.
15. Cancel interrupts ComfyUI and calls `POST /api/cancel`, which only stops jobs that register a hook (`relief_progress.on_cancel`). Vectorize does (kills its worker); other local jobs keep running server-side and the GPU stays busy.
16. Leaving Chat mid-stream loses the rest of the reply (no abort on unmount; server keeps generating).
17. A comfy feature without a `comfyReady` branch is gated on the full Krea core (~11.7 GB).
18. `Results.tsx` preview caption defaults to relief_ai text; pass a label via `relief_progress.set_preview(url, label)` (Vectorize does).
19. Compare mode hides every non-compare artifact.
20. History can only re-run params; it can't reopen old artifacts.
21. Every `stepper` control gets a seed "Randomize" button.
22. `Controls.tsx` comment says `s.values` holds only touched params; defaults are seeded at boot.
23. `<model-viewer>` (unpinned unpkg) and Geist fonts need network.
24. `LiteBanner` hardcodes "2.3 GB".

## Feature-specific
25. text2img/img2img offer quants Q3/Q5/Q6 but only `krea2_turbo-Q4_K_M.gguf` is downloaded.
26. `image3d`: `mode == "on"` raise is unreachable; forced Textured still runs shape gen when the rasterizer is missing. Rasterizer wheel is Windows cp311 only.
27. `apply_texture` imports `_UNET/_CLIP/_VAE/_LIGHTNING` from `image_edit`; so do `room_mockup` and `relief_ai`. Changing them changes all four.
28. `apply_texture` `high` quality hides `steps` in the UI; server then uses 20.
29. `text2speech`: any MMS language that isn't Hindi becomes Urdu (`"hi" if Hindi else "ur"`).
30. `models.DEFAULT_BG_MODEL="lucida"` is unused; default is BiRefNet.
31. `llm_manager.status()` moves files (`_migrate_legacy_models`) as a GET side effect. `_ensure_repo` runs `git reset --hard` on a non-empty llama.cpp dir.
32. Sapiens, DA3, StableNormal, face-parsing, GFPGAN download on first use and are invisible to model status.

33. `image2svg` peaks at 13.6 GB on the 12 GB card (weights 6.8 GB + fixed ~6.8 GB per image, likely the 2048² image encoder); the Windows driver spills ~1.6 GB to system RAM for ~2 s. It refuses to run while the chat LLM is loaded. Cancel kills its worker; a new run also kills any leftover worker and waits for the old run's cleanup.
34. `image2svg` is for logos/line art; photos come out as gradient boxes (spike 2026-12-09). Lettering untested.
35. `image2svg` hard limits from the model: total context 32,768 tokens (≈31.7k output after the ~1.1k image prompt) and input scaled to 2048 px. Longer designs are salvaged (complete shapes kept, notice shown) but are not finished; split dense designs into parts. Long-run speed beyond ~1k tokens is extrapolated, not measured.
36. A Vectorize run can take ~30 min as one HTTP request. Chrome waits; Firefox's default response timeout is 300 s. If the browser drops it, the job still finishes in `data/jobs/<job>/` but the UI can't reopen it (#20).
37. Every `image2svg` run starts a fresh worker that reloads the model (no warm model between runs). On the box (2026-12-10) the first run sat in loading for ~5 min with 0 tokens; the spike's "10 s load" excluded the disk read and torch import and had a warm file cache. The upstream load path (`load_file` state dict + `low_cpu_mem_usage=False`) holds ~2 copies (~13.6 GB) in system RAM. The worker now prints per-step timings to the server window (`[vectorize] ...`) and the UI shows the stage; fix the slow step once measured.
38. `image2svg` partial results: if the worker crashes mid-design (e.g. CUDA out of memory as a long design grows), it prints `ERROR …` and the app keeps the drawing from the partial file with a notice; malformed model SVG (duplicate attribute, stray `<`, HTML entity, misnested tags) is repaired by `_svg._parse_lenient` (rebalance tags, drop only the bad element). Only a crash before any token, or unrepairable output, fails the run.

## Dead code (safe to ignore, don't copy)
`relief_core`: `compose_relief`, `compose_relief_perpart`, `hair_anisotropic`, `normalize_local`, `_clahe_tiles`, `compose_onto_base`, `depth_to_heightmap`, `guided_refine_depth`, `clean_generated_mesh`. `_lora.model_ref_with_lora`, `_LORA_NODE`. `comfy_manager.krea2_edit_ready`. `ReliefParams` legacy fields `tiling, refine, depth_smooth, depth_compress, normals, facial_detail`.
