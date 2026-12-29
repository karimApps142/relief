"""
backends.py: where the heights and masks come from.
  lite : CPU, no models. Rough stand-ins made from brightness, so the whole program runs on the MacBook
         for tests and work on the user interface. Not for carving.
  full : the real models on the GPU PC (our relief network, Depthue Relief 2, BiRefNet).
Select with env var RELIEF_BACKEND=lite|full, or pass backend= explicitly.
"""
import os

import cv2
import numpy as np
from PIL import Image


def get_backend(name=None):
    name = name or os.environ.get("RELIEF_BACKEND", "lite")
    if name == "auto":                          # full if weights present, else lite
        import model_manager                    # light dep (huggingface_hub), no torch
        name = "full" if model_manager.models_present() else "lite"
    return FullBackend() if name == "full" else LiteBackend()


class LiteBackend:
    name = "lite"

    def remove_background(self, image: Image.Image) -> np.ndarray:
        # no real segmentation in lite mode: whole image is foreground
        return np.ones((image.height, image.width), np.float32)

    def has_relief_net(self):
        return True                                 # stand-in below, so the whole Clay flow runs on the Mac

    def relief_height(self, grey, sil, hint=-1.0):
        # crude: the brightness itself, its broad part taken inside the subject only
        broad = cv2.GaussianBlur(grey * sil, (0, 0), 8) / np.maximum(cv2.GaussianBlur(sil, (0, 0), 8), 1e-3)
        return ((0.6 * broad + 0.4 * grey) * sil).astype(np.float32)

    def photo_relief(self, rgb):
        return cv2.GaussianBlur(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255, (0, 0), 4)


class FullBackend:
    name = "full"

    def __init__(self):
        import models                               # <-- lazy: only imported here
        self._m = models

    def remove_background(self, image):
        return self._m.remove_background(image)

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
