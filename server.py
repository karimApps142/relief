"""
server.py — modular feature API (Phase 2 backend).

One generic router serves EVERY registered feature, so the frontend is built once
and new features appear automatically:
  GET  /api/features                 -> [feature schema, ...] (UI renders from this)
  POST /api/features/{id}/run        -> {job, artifacts:{name:url}}  (multipart: file + params JSON)
  GET  /api/jobs/{job}/{name}        -> the artifact file (PNG/STL/GLB/…)

Run: uvicorn server:app --host 0.0.0.0 --port 8000
(The legacy service.py and app_gradio.py still work during the migration.)
"""
import functools
import io
import os
import re
import sys
import json
import time
import uuid
import logging
import threading
from pathlib import Path
from urllib.parse import quote


def _safe_name(name):
    """Strip characters Windows forbids in filenames (: ? * < > | " / \\, control chars),
    so saving an uploaded file never fails with [Errno 22] Invalid argument."""
    base = os.path.basename(name or "upload")
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip(" .")
    return (base or "upload")[:120]

from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Body, Request
from fastapi.responses import JSONResponse, FileResponse, Response, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.concurrency import run_in_threadpool

from features import REGISTRY
import model_manager
import comfy_manager
import llm_manager
import system_info
import relief_export
import relief_progress

_DEPTH_LABEL = {"depth-anything": "Depth-Anything-V2", "depth-anything-3": "Depth-Anything-3",
                "sapiens": "Sapiens depth"}

app = FastAPI(title="Relief Studio API")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
                   allow_headers=["*"])
OUT_ROOT = Path(os.environ.get("RELIEF_OUT_ROOT", "data/jobs"))
OUT_ROOT.mkdir(parents=True, exist_ok=True)


# ---- server log file -------------------------------------------------------------
# Everything printed to the server window also goes to data/server.log (time-stamped),
# so it can be followed over SSH:
#   powershell -NoProfile -Command "Get-Content F:\relief\data\server.log -Wait -Tail 40"
# Rotated to server.log.1 at 5 MB on start. RELIEF_LOG_FILE="" turns it off.
class _LogFile:
    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > 5 * 2**20:
            path.replace(path.with_name(path.name + ".1"))
        self.f = open(path, "a", encoding="utf-8", errors="replace")
        self.bol, self.lock = True, threading.Lock()

    def __call__(self, text):
        with self.lock:
            out = []
            for part in str(text).splitlines(keepends=True):
                if self.bol:
                    out.append(time.strftime("%m-%d %H:%M:%S  "))
                out.append(part)
                self.bol = part.endswith("\n")
            try:
                self.f.write("".join(out)); self.f.flush()
            except Exception:
                pass


class _Tee:
    """sys.stdout / sys.stderr that also writes to the log file."""
    def __init__(self, stream, sink):
        self._stream, self._sink = stream, sink

    def write(self, text):
        try:
            n = self._stream.write(text) if self._stream else len(text)
        except UnicodeEncodeError:               # a console or log file in an old Windows code page
            enc = getattr(self._stream, "encoding", None) or "ascii"
            n = self._stream.write(text.encode(enc, "replace").decode(enc))
        self._sink(text)
        return n

    def flush(self):
        if self._stream:
            self._stream.flush()

    def __getattr__(self, name):
        return getattr(self._stream, name)


class _LogHandler(logging.Handler):
    def __init__(self, sink):
        super().__init__()
        self._sink = sink

    def emit(self, record):
        self._sink(self.format(record) + "\n")


def _install_log_file():
    path = os.environ.get("RELIEF_LOG_FILE", "data/server.log")
    if not path or getattr(sys, "_relief_log", None):
        return
    try:
        sink = _LogFile(path)
    except OSError:
        return
    sys._relief_log = sink
    sys.stdout, sys.stderr = _Tee(sys.stdout, sink), _Tee(sys.stderr, sink)
    # uvicorn's own logger holds the original stderr; copy its startup lines and errors.
    # Access logs are left out: the UI polls several times a second.
    logging.getLogger("uvicorn.error").addHandler(_LogHandler(sink))
    print(f"[server] started · log file {Path(path).resolve()}", flush=True)


_install_log_file()


# ---- the running job ----------------------------------------------------------------
# One job at a time (one GPU). Every browser sees it through /api/progress → job, and a
# second run is refused with 409 while it runs.
_CURRENT = None


def _job_info():
    c = _CURRENT
    if c is None:
        return None
    return {**c, "elapsed_s": round(time.time() - c["started_at"], 1)}


def _client_label(request):
    host = request.client.host if request and request.client else ""
    return "the box" if host in ("127.0.0.1", "::1", "localhost", "") else host


def _fmt_secs(sec):
    sec = int(sec)
    return f"{sec // 60}m {sec % 60:02d}s" if sec >= 60 else f"{sec}s"


@app.get("/api/health")
def health():
    return {"ok": True, "features": list(REGISTRY)}


@app.get("/api/features")
def list_features():
    return [f.schema() for f in REGISTRY.values()]


@app.get("/api/models/status")
def models_status():
    return model_manager.status()


@app.post("/api/models/download")
def models_download():
    """Download the CORE relief weights (BiRefNet + Depth-Anything-V2) in the
    background; the next relief run then uses the full GPU backend (no restart)."""
    return {"started": model_manager.download_async(), **model_manager.status()}


# ---- ComfyUI engine: install / download / launch, all driven from the UI ----
@app.get("/api/comfy/status")
def comfy_status():
    return comfy_manager.status()


@app.post("/api/comfy/install")
def comfy_install():
    return {"started": comfy_manager.install_async(), **comfy_manager.status()}


@app.post("/api/comfy/download")
def comfy_download():
    return {"started": comfy_manager.download_async(), **comfy_manager.status()}


@app.post("/api/comfy/install-krea2-edit")
def comfy_install_krea2_edit():
    """Add-on installer for Image → Image 'Style reference' (ostris node + LoRA). Separate
    from /install because the setup wizard is unreachable once the engine is ready."""
    return {"started": comfy_manager.install_krea2_edit_async(), **comfy_manager.status()}


@app.post("/api/comfy/start")
def comfy_start():
    return comfy_manager.start()


@app.post("/api/comfy/restart")
def comfy_restart():
    return {"started": comfy_manager.restart_async(), **comfy_manager.status()}


@app.post("/api/comfy/interrupt")
def comfy_interrupt():
    """Cancel the in-flight ComfyUI generation (stops the GPU work)."""
    return comfy_manager.interrupt()


@app.get("/api/comfy/progress")
def comfy_progress():
    """Live generation progress (sampler steps) for the in-flight ComfyUI job."""
    from features._comfy import get_progress
    return get_progress()


# ---- Chat LLM: build the PrismML llama.cpp fork, fetch weights, serve + stream ----
@app.get("/api/llm/status")
def llm_status():
    return llm_manager.status()


@app.post("/api/llm/install-prebuilt")
def llm_install_prebuilt():
    """Install Prism's prebuilt llama.cpp for this platform (background) — the default path.
    Needs no CMake/Visual Studio/CUDA Toolkit; the Windows CUDA pack bundles the runtime."""
    return {"started": llm_manager.install_prebuilt_async(), **llm_manager.status()}


@app.post("/api/llm/install")
def llm_install():
    """Clone + build the PrismML llama.cpp fork from source (background). Fallback for
    platforms with no published binary. The Bonsai GGUFs use a custom `dspark` architecture
    that stock llama.cpp cannot load, so the fork is required either way."""
    return {"started": llm_manager.install_async(), **llm_manager.status()}


@app.post("/api/llm/download")
def llm_download(payload: dict = Body(default={})):
    """Download the selected chat weights (background). Body: {"models": ["ternary-q2"]};
    omit to fetch every model in the catalog."""
    return {"started": llm_manager.download_async(payload.get("models")), **llm_manager.status()}


@app.post("/api/llm/start")
def llm_start(payload: dict = Body(default={})):
    """Load a model into llama-server. Body: {"model": "ternary-q2", "ctx": 8192}."""
    return {"started": llm_manager.start_async(payload.get("model"), payload.get("ctx")),
            **llm_manager.status()}


@app.post("/api/llm/stop")
def llm_stop():
    """Unload the model and free the VRAM for the image/relief engines."""
    return {"stopped": llm_manager.stop(), **llm_manager.status()}


@app.post("/api/llm/chat")
def llm_chat(payload: dict = Body(...)):
    """Stream a chat completion as SSE, proxied from llama-server.

    The body is {"messages": [{role, content}, …], "params": {temperature, top_p, top_k,
    max_tokens}}. Kept as a raw passthrough of llama-server's OpenAI-format chunks so the
    client owns the token assembly — and so a client disconnect closes the upstream socket,
    which is what makes the UI's Stop button actually halt generation on the GPU.
    """
    messages = payload.get("messages") or []
    if not isinstance(messages, list) or not messages:
        raise HTTPException(400, "messages must be a non-empty list")
    if not llm_manager.is_running():
        raise HTTPException(409, "no model is loaded — start one from the Chat panel first")
    return StreamingResponse(
        llm_manager.chat_stream(messages, payload.get("params")),
        media_type="text/event-stream",
        # SSE through a proxy needs both: no buffering, no transform.
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


# ---- Custom LoRAs: list / drag-drop upload / remove (drop-in, no restart) ----
@app.get("/api/loras")
def loras_list():
    """Custom LoRA files available to text2img/img2img (ComfyUI/models/loras/*.safetensors)."""
    return {"loras": comfy_manager.list_loras()}


@app.post("/api/loras")
async def loras_upload(file: UploadFile = File(...)):
    """Save an uploaded .safetensors LoRA so the next Generate can use it (no restart)."""
    try:
        saved = comfy_manager.save_lora(file.filename, await file.read())
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"saved": saved, "loras": comfy_manager.list_loras()}


@app.delete("/api/loras/{name}")
def loras_delete(name: str):
    comfy_manager.delete_lora(name)
    return {"loras": comfy_manager.list_loras()}


@app.get("/api/progress")
def progress():
    """Unified live progress: ComfyUI sampler steps OR relief phase stepper, whichever
    is active (one workflow runs at a time). `preview` (a mid-run intermediate image, e.g.
    the 2.5D-Relief depth map) rides ALL branches — including inactive, because there's a
    real gap between the local stage stopping and ComfyUI's first progress tick."""
    from features._comfy import get_progress
    pv = {"preview": relief_progress.preview_url(), "preview_label": relief_progress.preview_label(),
          "job": _job_info()}
    cp = get_progress()
    if cp.get("active"):
        return {"active": True, "engine": "comfy", **cp, **pv}
    rp = relief_progress.get()
    if rp.get("active"):
        return {"active": True, "engine": "local", **rp, **pv}
    return {"active": False, "engine": None, **pv}


@app.post("/api/cancel")
def cancel_run():
    """Cancel button: stop the running job's GPU work where the feature supports it
    (Vectorize kills its worker). ComfyUI jobs are stopped by /api/comfy/interrupt."""
    return {"cancelled": relief_progress.cancel()}


@app.get("/api/system")
def system():
    """Real GPU/host telemetry for the System & health panel (nvidia-smi + disk)."""
    return system_info.system()


def _job_inputs(job_dir):
    """URLs of the pictures a job was made from: {"input": …, "input2": …}. Not stored in job.json,
    so old jobs have them too."""
    out = {}
    for key in ("input", "input2"):
        f = next((p for p in sorted(job_dir.glob(key + "_*"))
                  if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp")), None)
        if f is not None:
            out[key] = f"/api/jobs/{job_dir.name}/{quote(f.name)}"
    return out


@app.get("/api/jobs")
def list_jobs(limit: int = 24):
    """Recent generations (most recent first) for the history panel — read from the
    persisted job.json under each data/jobs/<id>/."""
    items = []
    for d in OUT_ROOT.iterdir() if OUT_ROOT.exists() else []:
        jf = d / "job.json"
        if jf.exists():
            try:
                items.append((jf.stat().st_mtime, json.loads(jf.read_text())))
            except Exception:
                pass
    items.sort(key=lambda x: x[0], reverse=True)
    return [{**r, **_job_inputs(OUT_ROOT / r.get("job", "?"))} for _, r in items[:limit]]


def _free_relief_vram():
    """Unload our in-process depth/matting models so ComfyUI (separate process)
    can claim the 12 GB. Best-effort; harmless if nothing is loaded."""
    try:
        import models
        models.unload_all()
    except Exception:
        pass


def _human_size(nbytes):
    n = float(nbytes)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def _model_label(feat, coerced):
    if feat.id == "image2svg":
        return "Unlimited-SVG 3B (BF16)"
    if feat.id == "text2speech":
        return {"clone": "Chatterbox (clone)", "design": "Indic Parler-TTS",
                "preset": "Indic Parler-TTS"}.get(coerced.get("mode"), "Text-to-Speech")
    if feat.engine == "comfy":
        if feat.id == "upscale":
            return coerced.get("model_name", "")
        if feat.id == "clarity":
            return "Clarity · " + coerced.get("checkpoint", "").replace(".safetensors", "")
        if feat.id in ("image_edit", "room_mockup", "apply_texture", "relief_ai"):
            return "Qwen-Image-Edit-2511 Q3"
        return "Krea-2-Turbo " + coerced.get("quant", "Q4_K_M")
    if feat.id == "relief" and coerced.get("mode") == "photo_relief":
        return "Depthue Relief 2 + relief engine"
    if feat.id == "relief" and coerced.get("mode") == "clay":
        if coerced.get("clay_model") == "relief":
            return "Relief engine"
        if coerced.get("clay_model") == "da3mono":
            return "Depth-Anything-3 Mono-L · clay"
        tiles = coerced.get("clay_tiles", "off")
        return "Depth-Anything-V2-L · clay" + ("" if tiles in (None, "off") else f" · tiled {tiles}")
    return _DEPTH_LABEL.get(coerced.get("depth_model"), coerced.get("depth_model", ""))


def _build_meta(feat, coerced, artifacts, duration):
    """Real per-run metadata read off the produced files (dims, size) + params."""
    img_path = next((artifacts[k] for k in ("heightmap", "image") if k in artifacts), None)
    if img_path is None:
        img_path = next((v for v in artifacts.values()
                         if str(v).lower().endswith((".png", ".jpg", ".jpeg", ".webp"))), None)
    dims = ""
    if img_path:
        try:
            from PIL import Image
            with Image.open(img_path) as im:
                dims = f"{im.width} × {im.height}"
        except Exception:
            pass
    total = sum(os.path.getsize(v) for v in artifacts.values() if os.path.exists(v))
    notice = coerced.pop("_notice", None)          # a feature's warning about this result
    extra = {}
    if feat.id == "relief" and img_path:           # plate width = input width x pixel_mm
        try:                                       # (the heightmap may be 2K/4K-resampled)
            from relief_picture import upright
            inp = next(iter(sorted(Path(img_path).parent.glob("input_*"))), None)
            if inp is not None:
                extra["input_width"] = upright(inp).width
        except Exception:
            pass
    return {
        **extra,
        "notice": notice,
        "duration_s": round(duration, 1),
        "dimensions": dims,
        "file_size": _human_size(total) if total else "",
        "model": _model_label(feat, coerced),
        "seed": coerced.get("seed"),
        "params": coerced,
    }


@app.post("/api/features/{fid}/run")
async def run_feature(fid: str, request: Request, file: UploadFile = File(None),
                      file2: UploadFile = File(None), params: str = Form("{}"),
                      client_run: str = Form("")):
    global _CURRENT
    feat = REGISTRY.get(fid)
    if feat is None:
        raise HTTPException(404, f"unknown feature: {fid}")
    try:
        raw = json.loads(params or "{}")
    except json.JSONDecodeError:
        raise HTTPException(400, "params must be a JSON object")

    # check-and-set with no await in between: atomic on the event loop
    if _CURRENT is not None:
        c = _CURRENT
        return JSONResponse(status_code=409, content={"error": (
            f"The box is busy: {c['name']} has been running for "
            f"{_fmt_secs(time.time() - c['started_at'])} (started from {c['from']}). "
            "Wait for it to finish, or cancel it from its live view.")})
    job = uuid.uuid4().hex[:12]
    _CURRENT = {"id": job, "feature": fid, "name": feat.name, "icon": feat.icon,
                "engine": feat.engine, "started_at": time.time(),
                "from": _client_label(request), "client_run": client_run[:64], "input": None}
    try:                                         # everything after this line frees the box again
        print(f"[job] start {feat.name} ({fid}) · job {job} · from {_CURRENT['from']}", flush=True)
        return await _run_job(feat, fid, job, raw, file, file2)
    finally:
        _CURRENT = None


async def _run_job(feat, fid, job, raw, file, file2):
    out_dir = OUT_ROOT / job
    out_dir.mkdir(parents=True, exist_ok=True)

    inputs = {}
    if file is not None:
        dst = out_dir / f"input_{_safe_name(file.filename)}"
        dst.write_bytes(await file.read())
        # key by the feature's declared input kind (image | mesh | audio | …) and keep an
        # "image" alias so existing image/mesh features that read inputs["image"] still work.
        kind = feat.inputs[0] if getattr(feat, "inputs", None) else "image"
        inputs[kind] = str(dst)
        inputs.setdefault("image", str(dst))
        if _CURRENT is not None and dst.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
            _CURRENT["input"] = f"/api/jobs/{job}/{dst.name}"
    if file2 is not None:                                  # second image (e.g. Room Mockup design)
        dst2 = out_dir / f"input2_{_safe_name(file2.filename)}"
        dst2.write_bytes(await file2.read())
        inputs["image2"] = str(dst2)

    coerced = feat.coerce(raw)
    relief_progress.set_preview(None)                      # clear any stale mid-run preview

    def _execute():
        # Runs in a worker thread (run_in_threadpool) so the event loop stays free to
        # serve /api/progress + /api/system polls during a long generation.
        if getattr(feat, "needs_comfy", False):           # ComfyUI-backed feature
            _free_relief_vram()                           # free the 12 GB for ComfyUI
            system_info.set_resident("image", _model_label(feat, coerced))
            comfy_manager.ensure_running()                # auto-start if installed & down
        else:
            system_info.set_resident("relief", _model_label(feat, coerced))
        return feat.run(inputs, coerced, out_dir)

    t0 = time.monotonic()
    try:
        artifacts = await run_in_threadpool(_execute)
    except Exception as e:  # surface the error to the client instead of a 500 page
        import traceback
        took = _fmt_secs(time.monotonic() - t0)
        if str(e) == "Cancelled.":                         # user pressed Cancel: not an error
            print(f"[job] cancelled {feat.name} after {took}", flush=True)
        else:
            traceback.print_exc()                          # full traceback → server console
            print(f"[job] failed {feat.name} after {took}: {e}", flush=True)
        tb = traceback.format_exc().rstrip().splitlines()
        where = next((ln.strip() for ln in reversed(tb) if ln.strip().startswith("File ")), "")
        plain = getattr(e, "plain", False)                 # written for the user: no Python around it
        return JSONResponse(status_code=400 if plain else 500, content={
            "job": job, "error": str(e) if plain else f"{type(e).__name__}: {e}  ·  {where}"})

    duration = time.monotonic() - t0
    print(f"[job] done {feat.name} in {_fmt_secs(duration)} · job {job}", flush=True)
    urls = {k: f"/api/jobs/{job}/{Path(v).name}" for k, v in artifacts.items()}
    meta = _build_meta(feat, coerced, artifacts, duration)
    thumb = next((urls[k] for k in ("heightmap", "image") if k in urls),
                 next((u for u in urls.values()
                       if u.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".svg"))), None))
    record = {"job": job, "feature": fid, "name": feat.name, "icon": feat.icon,
              "engine": feat.engine, "created_at": time.time(), "duration_s": meta["duration_s"],
              "artifacts": urls, "thumb": thumb, "meta": meta}
    try:
        (out_dir / "job.json").write_text(json.dumps(record))
    except Exception:
        pass
    return record


_RETUNE_LOCK = threading.Lock()


@app.get("/api/clay-prompts")
def clay_prompts_list():
    """Prompts for making Clay-mode inputs: built-in + local-only (data/clay_prompts.json)."""
    import clay_prompts
    return clay_prompts.load()


@app.post("/api/relief/retune")
async def relief_retune(job: str = Form(...), params: str = Form("{}"), final: str = Form("0")):
    """Live re-tune of a relief job (Clay picture, or Photo with the relief engine): re-runs only the last steps on the cached model
    results and overwrites that job's files. final=0 -> quick shaded preview; final=1 ->
    full heightmap + shaded + STL, and the job's record is updated."""
    if not re.fullmatch(r"[0-9a-f]{6,32}", job or ""):
        raise HTTPException(400, "bad job id")
    out_dir = OUT_ROOT / job
    try:
        rec = json.loads((out_dir / "job.json").read_text())
    except Exception:
        raise HTTPException(404, "job not found")
    own = (rec.get("meta") or {}).get("params") or {}      # the job's own settings are the base
    if rec.get("feature") != "relief" or own.get("mode") not in ("clay", "photo_relief"):
        raise HTTPException(400, "not a relief job with live settings")
    inp = next(iter(sorted(out_dir.glob("input_*"))), None)
    if inp is None:
        raise HTTPException(404, "job input image not found")
    feat = REGISTRY["relief"]
    try:                                         # before the lock: a bad value must never leave it locked
        coerced = feat.coerce({**own, **json.loads(params or "{}"), "mode": own["mode"]})
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(400, "params must be a JSON object with valid values")
    if _CURRENT is not None:
        return JSONResponse(status_code=409, content={"error": "The box is busy with another job."})
    if not _RETUNE_LOCK.acquire(blocking=False):
        return JSONResponse(status_code=409, content={"error": "retune in progress"})
    is_final = final in ("1", "true", "yes")

    def _work():
        from pipeline import ReliefParams, clay_retune
        fields = ReliefParams.__dataclass_fields__
        rp = ReliefParams(**{k: v for k, v in coerced.items() if k in fields})
        rp.clay_res = int(rp.clay_res or 1260)
        rp.colormap, rp.make_preview, rp.surface_smooth = "off", True, 0.0
        arts = clay_retune(str(inp), str(out_dir), rp, backend="auto", final=is_final)
        coerced["clay_model"] = rp.clay_model    # what really ran
        return arts

    t0 = time.monotonic()
    try:
        arts = await run_in_threadpool(_work)
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": f"{type(e).__name__}: {e}"})
    finally:
        _RETUNE_LOCK.release()
    v = int(time.time() * 1000)
    urls = {k: f"/api/jobs/{job}/{Path(p).name}?v={v}" for k, p in arts.items()}
    if not is_final:
        return {"artifacts": urls}
    rec["artifacts"] = {k: f"/api/jobs/{job}/{Path(p).name}" for k, p in arts.items()}
    meta = rec.get("meta") or {}
    new = _build_meta(feat, coerced, arts, meta.get("duration_s") or 0)
    rec["meta"] = {**meta, **{k: new[k] for k in ("dimensions", "file_size", "model", "params")}}
    try:
        (out_dir / "job.json").write_text(json.dumps(rec))
    except Exception:
        pass
    print(f"[retune] relief {job} in {_fmt_secs(time.monotonic() - t0)}", flush=True)
    return {**rec, "artifacts": urls}


# Explicit types: FileResponse guesses from Python's mimetypes, which on Windows reads the
# registry and can map .svg to text/xml or nothing. An <img> then shows a blank SVG.
_MEDIA_TYPES = {".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg", ".webp": "image/webp", ".bmp": "image/bmp", ".glb": "model/gltf-binary",
                ".stl": "model/stl", ".wav": "audio/wav", ".json": "application/json",
                ".txt": "text/plain; charset=utf-8"}


@functools.lru_cache(maxsize=256)
def _small_picture(path: str, mtime_ns: int, width: int) -> bytes:
    """A WebP at most `width` px on its long side (a 16-bit height map becomes 8-bit grey)."""
    from PIL import Image, ImageOps
    with Image.open(path) as im:
        if im.mode.startswith("I") or im.mode == "F":
            import numpy as np
            im = Image.fromarray((np.asarray(im).astype("float32") / 257).clip(0, 255).astype("uint8"))
        im = ImageOps.exif_transpose(im)
        im.thumbnail((width, width))
        if im.mode not in ("RGB", "RGBA", "L"):
            im = im.convert("RGBA" if "transparency" in im.info else "RGB")
        buf = io.BytesIO()
        im.save(buf, "WEBP", quality=86)
        return buf.getvalue()


@app.get("/api/jobs/{job}/{name}")
def get_artifact(job: str, name: str, w: int = 0):
    """A file of a job. X.tif / X.bmp are made on the fly from a stored 16-bit X.png;
    ?w=160 gives a small WebP of a picture for the history strip."""
    if re.search(r"[/\\\\:\x00]", job + name) or len(name) > 200:      # no path parts, drives or network shares
        raise HTTPException(404, "artifact not found")
    root, path = OUT_ROOT.resolve(), (OUT_ROOT / job / name).resolve()
    ext, png = path.suffix.lower(), path.with_suffix(".png").resolve() if path.suffix else path
    ok = lambda p: root in p.parents and p.is_file()       # never leave the jobs folder, not by a link either
    if ext in relief_export.CONVERTED and not path.exists() and ok(png):
        data = relief_export.convert(png, ext)
        if data is not None:
            return Response(data, media_type=relief_export.CONVERTED[ext])
    if not ok(path):
        raise HTTPException(404, "artifact not found")
    headers = {"Cache-Control": "no-cache"}      # a re-tune rewrites the file under the same address
    if 0 < w <= 1600 and ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
        try:
            return Response(_small_picture(str(path), path.stat().st_mtime_ns, w), media_type="image/webp", headers=headers)
        except Exception:
            pass                                 # not a picture PIL can read: send the file itself
    if ext == ".svg":
        headers["Content-Security-Policy"] = "script-src 'none'"
    return FileResponse(str(path), media_type=_MEDIA_TYPES.get(ext), headers=headers)


# Serve the built React UI (web/dist) at "/" when present — single-process prod
# deploy (uvicorn server:app serves both the API and the UI). Mounted last so the
# /api/* routes above take precedence. In dev, run Vite separately (it proxies /api).
_DIST = Path(__file__).parent / "web" / "dist"
if _DIST.exists():
    # compressed: the 3D code is 0.6 MB, seconds over a remote link. Only the UI files, not /api.
    app.mount("/", GZipMiddleware(StaticFiles(directory=str(_DIST), html=True), compresslevel=6), name="web")
