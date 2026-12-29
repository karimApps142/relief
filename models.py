"""
models.py — model wrappers. Each loader is lazy + cached. For a low-VRAM
local GPU, call unload_all() between stages so peak VRAM ≈ the single
heaviest model instead of the sum.

GPU box only — imported lazily by backends.FullBackend, never on the Mac.
Needs requirements-gpu.txt (torch/diffusers/transformers).
"""
import functools
import gc
import sys
import numpy as np
import cv2
import torch
from PIL import Image

DEVICE = "cuda" if torch.cuda.is_available() else "cpu"


def unload_all():
    """Free cached models + VRAM. Call between heavy stages on small GPUs."""
    for fn in (_birefnet, _depthue, _face_restore_model, _face_helper):
        fn.cache_clear()
    if "relief_net" in sys.modules:             # our own network, loaded by relief_net.py
        sys.modules["relief_net"].unload()
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


# ---------- Background removal (BiRefNet, MIT) ----------
@functools.lru_cache(maxsize=1)
def _birefnet():
    from transformers import AutoModelForImageSegmentation
    m = AutoModelForImageSegmentation.from_pretrained(
        "ZhengPeng7/BiRefNet", trust_remote_code=True
    ).to(DEVICE)
    # transformers >=5 loads the checkpoint in its native fp16; remove_background
    # feeds an fp32 tensor, so force fp32 to avoid "Input type (float) and bias
    # type (c10::Half) should be the same" in the first conv. fp32 BiRefNet is
    # only ~0.9 GB — fine on the 12 GB 3060, and keeps the mask in fp32 for cv2.
    return m.float().eval()


def remove_background(image: Image.Image) -> np.ndarray:
    """Return a soft foreground mask HxW in [0,1]."""
    from torchvision import transforms
    tf = transforms.Compose([
        transforms.Resize((1024, 1024)),
        transforms.ToTensor(),
        transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
    ])
    x = tf(image).unsqueeze(0).to(DEVICE)
    with torch.no_grad():
        pred = _birefnet()(x)[-1].sigmoid().cpu()[0, 0].numpy()
    return cv2.resize(pred, image.size)  # back to (W,H)


# ---------- Photo mode of the relief engine: Depthue Relief 2 (Apache-2.0) ----------
DEPTHUE_SIZE = 770                                       # long side it was trained and scored at


@functools.lru_cache(maxsize=1)
def _depthue():
    from transformers import AutoModelForDepthEstimation
    import model_manager
    path = str(model_manager.fetch_depthue())
    return AutoModelForDepthEstimation.from_pretrained(path, local_files_only=True).to(DEVICE).eval()


def photo_relief(rgb: np.ndarray) -> np.ndarray:
    """Heights of a photo (uint8 HxWx3) as a pressed relief: high = near, flat background, no fixed scale."""
    net = _depthue()
    H, W = rgb.shape[:2]
    k = DEPTHUE_SIZE / max(H, W)
    w, h = (max(14, round(n * k / 14) * 14) for n in (W, H))
    small = cv2.resize(rgb.astype(np.float32) / 255, (w, h), interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)
    small = (np.clip(small, 0, 1) - (0.485, 0.456, 0.406)) / (0.229, 0.224, 0.225)
    x = torch.from_numpy(small.astype(np.float32)).permute(2, 0, 1)[None].to(DEVICE)
    with torch.inference_mode():
        return net(pixel_values=x).predicted_depth[0].float().cpu().numpy()


# ---------- Face restoration (GFPGAN weights via spandrel + facexlib; NO basicsr) ----------
# basicsr breaks on torchvision>=0.17 (functional_tensor removed) and numpy 2, so we drive
# the GFPGAN network through spandrel (clean loader) and use facexlib for detect/align/paste
# — the same libraries ComfyUI uses. Faces are restored; the background is left untouched.
_GFPGAN_URL = "https://github.com/TencentARC/GFPGAN/releases/download/v1.3.0/GFPGANv1.4.pth"


@functools.lru_cache(maxsize=1)
def _face_restore_model():
    from pathlib import Path
    from spandrel import ModelLoader
    cache = Path(torch.hub.get_dir()) / "facerestore"
    cache.mkdir(parents=True, exist_ok=True)
    mp = cache / "GFPGANv1.4.pth"
    if not mp.exists():
        torch.hub.download_url_to_file(_GFPGAN_URL, str(mp))
    return ModelLoader().load_from_file(str(mp)).to(DEVICE).eval()


@functools.lru_cache(maxsize=1)
def _face_helper():
    from facexlib.utils.face_restoration_helper import FaceRestoreHelper
    return FaceRestoreHelper(upscale_factor=1, face_size=512, crop_ratio=(1, 1),
                             det_model="retinaface_resnet50", save_ext="png",
                             use_parse=True, device=DEVICE)


def restore_faces(image: Image.Image, weight: float = 0.5) -> np.ndarray:
    """Detect every face, restore it with GFPGAN, paste back onto the original image.
    `weight` 0..1 blends restored↔original (0 = full restoration, 1 = untouched).
    Returns an RGB ndarray. No-op (returns the input) if no face is detected."""
    helper = _face_helper()
    model = _face_restore_model()
    bgr = cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2BGR)
    helper.clean_all()
    helper.read_image(bgr)
    helper.get_face_landmarks_5(only_center_face=False, resize=640, eye_dist_threshold=5)
    helper.align_warp_face()
    for cropped in helper.cropped_faces:                  # BGR uint8 512x512
        t = (torch.from_numpy(cv2.cvtColor(cropped, cv2.COLOR_BGR2RGB))
             .float().div(255.0).permute(2, 0, 1).unsqueeze(0).to(DEVICE))
        with torch.inference_mode():
            out = _spandrel_call(model, t)
        rgb = (out.clamp(0, 1).squeeze(0).permute(1, 2, 0).cpu().numpy() * 255).astype(np.uint8)
        restored = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        if weight and weight > 0:                         # fidelity blend toward original
            restored = cv2.addWeighted(restored, 1.0 - weight, cropped, weight, 0)
        helper.add_restored_face(restored)
    helper.get_inverse_affine(None)
    result = helper.paste_faces_to_input_image()
    return cv2.cvtColor(result, cv2.COLOR_BGR2RGB)


def _spandrel_call(model, t):
    """Call a spandrel descriptor across versions (descriptor is callable; fall back to .model)."""
    try:
        return model(t)
    except Exception:
        return model.model(t)
