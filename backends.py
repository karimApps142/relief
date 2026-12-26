"""
backends.py — pluggable inference backend.
  lite : pure CPU, NO models. Normals derived from image luminance.
         Runs on the MacBook. Crude quality — for testing the full
         pipeline + UI without downloading anything.
  full : real models (BiRefNet + StableNormal/Marigold + Depth Anything).
         Needs an NVIDIA GPU, requirements-gpu.txt, and downloaded weights.
Select with env var RELIEF_BACKEND=lite|full, or pass backend= explicitly.
"""
import os
import numpy as np
import cv2
from PIL import Image
import relief_core as rc


def get_backend(name=None):
    name = name or os.environ.get("RELIEF_BACKEND", "lite")
    if name == "auto":                          # full if weights present, else lite
        import model_manager                    # light dep (huggingface_hub), no torch
        name = "full" if model_manager.models_present() else "lite"
    return FullBackend() if name == "full" else LiteBackend()


# ---------------- LITE (CPU, no models, Mac-friendly) ----------------
class LiteBackend:
    name = "lite"

    def remove_background(self, image: Image.Image, model=None) -> np.ndarray:
        # no real segmentation in lite mode: whole image is foreground
        return np.ones((image.height, image.width), np.float32)

    def estimate_normals(self, image: Image.Image, strength=2.5, **_) -> np.ndarray:
        rgb = np.asarray(image.convert("RGB"))
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
        gray = cv2.bilateralFilter(gray, d=-1, sigmaColor=0.1, sigmaSpace=5)
        gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=5)
        gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=5)
        nx, ny, nz = -gx * strength, -gy * strength, np.ones_like(gray)
        n = np.stack([nx, ny, nz], -1)
        n /= (np.linalg.norm(n, axis=-1, keepdims=True) + 1e-8)
        return (n + 1.0) / 2.0                      # HxWx3 in [0,1]

    def estimate_depth(self, image: Image.Image, model="lite", tiling=False,
                       grids=None, da3_variant=None, face_crop=True, on_tile=None,
                       input_size=None):
        # crude luminance pseudo-depth so the Mac/lite path still yields a heightmap
        rgb = np.asarray(image.convert("RGB"))
        g = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
        if on_tile:
            on_tile()
        return cv2.GaussianBlur(g, (0, 0), 8)

    def estimate_parts(self, image: Image.Image):
        return None                                 # no face parsing in lite mode

    def has_relief_net(self):
        return True                                 # stand-in below, so the whole Clay flow runs on the Mac

    def relief_height(self, grey, sil, hint=-1.0):
        # crude: the brightness itself, its broad part taken inside the subject only
        broad = cv2.GaussianBlur(grey * sil, (0, 0), 8) / np.maximum(cv2.GaussianBlur(sil, (0, 0), 8), 1e-3)
        return ((0.6 * broad + 0.4 * grey) * sil).astype(np.float32)

    def photo_relief(self, rgb):
        return cv2.GaussianBlur(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255, (0, 0), 4)


# ---------------- FULL (GPU, real models) ----------------
class FullBackend:
    name = "full"

    def __init__(self):
        import models                               # <-- lazy: only imported here
        self._m = models

    def remove_background(self, image, model=None):
        # model=None keeps the historical default (classic BiRefNet) for the relief/mockup
        # callers that don't expose a picker; the Cutout feature passes one explicitly.
        return self._m.remove_background(image, model) if model \
            else self._m.remove_background(image)

    def estimate_normals(self, image, which="sapiens", **_):
        if which == "sapiens":                        # human-specialist, sharpest faces/hair
            return self._m.estimate_normals_sapiens(image)
        if which == "marigold":
            return self._m.estimate_normals_marigold(image)
        return self._m.estimate_normals_stable(image)

    def estimate_depth(self, image, model="depth-anything", tiling=False,
                       grids=((3, 3), (6, 6)), da3_variant="DA3MONO-LARGE", face_crop=True,
                       on_tile=None, input_size=None):
        """`input_size` (single pass only) = DA-V2 working resolution; None = model default."""
        _tile = rc.tiled_depth_facecrop if face_crop else rc.tiled_depth
        if model == "depth-anything":                  # DA-V2-L: crop-friendly, input_size scalable
            if tiling:
                return _tile(image, self._m.estimate_depth, grids=grids, input_size=768,
                             on_tile=on_tile)
            if on_tile:
                on_tile()
            if input_size:
                return self._m.estimate_depth(image, input_size=int(input_size))
            return self._m.estimate_depth(image)
        if model == "depth-anything-3":                # DA3 (capped ~504; tiling helps modestly)
            try:
                D = lambda pil, **_: self._m.estimate_depth_da3(pil, variant=da3_variant)
                if tiling:
                    return _tile(image, D, grids=grids, on_tile=on_tile)
                if on_tile:
                    on_tile()
                return self._m.estimate_depth_da3(image, variant=da3_variant,
                                                  process_res=input_size)
            except Exception:
                return self._m.estimate_depth(image)   # fallback: Depth-Anything-V2
        # sapiens: NEVER tile — the whole-person prior breaks on context-free crops
        if on_tile:
            on_tile()
        try:
            return self._m.estimate_depth_sapiens(image)
        except Exception:
            return self._m.estimate_depth(image)       # fallback: Depth-Anything-V2

    def has_relief_net(self):
        import model_manager
        return model_manager.relief_net_present()

    def relief_height(self, grey, sil, hint=-1.0):
        """Heights of a grey relief picture by our own network, at the size it worked at."""
        import relief_net
        return relief_net.predict(grey, sil, hint)

    def photo_relief(self, rgb):
        """Heights of an ordinary photo by Depthue Relief 2, any scale."""
        return self._m.photo_relief(rgb)

    def estimate_parts(self, image):
        try:
            return self._m.parse_regions(image)
        except Exception:
            return None                             # any parse failure -> feature off
