"""
model_manager.py: the models of the relief tools. What is there, and the "Download" button of the UI.

  BiRefNet          cuts out the subject. Its presence switches the program from `lite` to `full` (CORE_REPOS)
  relief engine     our own network for clay pictures. Trained by us, copied by hand, on no hub and not in git
  Depthue Relief 2  reads ordinary photos
"""
import threading
from pathlib import Path
from huggingface_hub import snapshot_download

CORE_REPOS = {"birefnet": "ZhengPeng7/BiRefNet"}      # the switch lite -> full: changing it affects existing boxes
# Our own relief network: relief_net.pt + da2s/. Without it Clay mode says so and Photo mode has less fine detail.
RELIEF_NET = Path(__file__).resolve().parent / "data" / "models" / "relief_net"

# Photo mode of the relief engine (relief_photo.py): Depthue Relief 2, about 100 MB, Apache-2.0. Fetched on first use
# into data/, at a fixed version. LICENSE and NOTICE must stay beside the weights.
DEPTHUE = Path(__file__).resolve().parent / "data" / "models" / "depthue"
DEPTHUE_REPO, DEPTHUE_VERSION = "depthue/depthue-relief-2", "7033bab9c4e1b611dd98299cc33d510753b45cdd"
DEPTHUE_FILES = ["config.json", "preprocessor_config.json", "model.safetensors", "LICENSE", "NOTICE"]

_lock = threading.Lock()
_task = {"running": False, "log": [], "error": None, "done": False}


# --------------------------------------------------------------------------- status
def _repo_present(repo) -> bool:
    try:
        snapshot_download(repo, local_files_only=True)
        return True
    except Exception:
        return False


def relief_net_present() -> bool:
    return (RELIEF_NET / "relief_net.pt").is_file() and (RELIEF_NET / "da2s" / "config.json").is_file()


def fetch_depthue() -> Path:
    """Folder of the photo model; downloads what is missing."""
    if not _depthue_present():
        snapshot_download(DEPTHUE_REPO, revision=DEPTHUE_VERSION, local_dir=DEPTHUE, allow_patterns=DEPTHUE_FILES)
    return DEPTHUE


def models_present() -> bool:
    """True once the CORE weights are cached."""
    return all(_repo_present(r) for r in CORE_REPOS.values())


def _depthue_present() -> bool:
    return all((DEPTHUE / name).is_file() for name in DEPTHUE_FILES)


def status() -> dict:
    return {
        "installed": models_present(),
        "models": {"Relief engine (our own)": relief_net_present(), "Depthue Relief 2, reads photos": _depthue_present(),
                   "BiRefNet, removes backgrounds": models_present()},
        "busy": _task["running"],
        "log": _task["log"][-40:],
        "error": _task["error"],
        "done": _task["done"],
    }


# ------------------------------------------------------------------------- download
def download_models(progress=print):
    """Download everything that is on a hub: CORE into the local HF cache, Depthue into data/."""
    for name, repo in CORE_REPOS.items():
        progress(f"downloading {name} ({repo}) …")
        snapshot_download(repo)
    progress("downloading Depthue Relief 2 …")
    fetch_depthue()
    progress("done")


def _log(msg):
    with _lock:
        _task["log"].append(str(msg).rstrip())
        del _task["log"][:-200]


def download_async() -> bool:
    """Kick off a background download of the relief weights. Returns False if a
    download is already running."""
    with _lock:
        if _task["running"]:
            return False
        _task.update(running=True, error=None, done=False, log=[])
    threading.Thread(target=_download_thread, daemon=True).start()
    return True


def _download_thread():
    try:
        download_models(progress=_log)
        with _lock:
            _task.update(running=False, done=True)
    except Exception as e:
        _log(f"ERROR: {e}")
        with _lock:
            _task.update(running=False, error=str(e), done=True)
