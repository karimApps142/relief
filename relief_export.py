"""
relief_export.py — heightmap files for the programs carvers use, with the real size inside.

  PNG  16-bit grey   LightBurn and most other tools; our master file
  TIFF 16-bit grey   Aspire, ArtCAM, Carveco (they keep 16 bits only from TIFF)
  BMP   8-bit grey   JDPaint, Mach3, EZCAD (they read 256 levels)

Only the PNG is stored with a job; TIFF and BMP are made from it when they are downloaded.
JDPaint takes the size from DPI x pixels, so DPI is written into every file. White = high,
black = the plate. In the 8-bit copy no part of the relief may round down to 0: carvers cut
the outline by selecting everything above the zero plane.
"""
import io
import os
import shutil
import struct
import time
import zlib

import cv2
import numpy as np
from PIL import Image

SIDES = ("raised", "sunk", "mould")


def dpi_for(px_mm):
    """Dots per inch for a pixel size in mm."""
    return 25.4 / max(float(px_mm), 1e-6)


def to_8bit(height16):
    """256-level copy: rounded, and any point above the plate stays above it."""
    h = np.asarray(height16, np.uint16)
    b = np.round(h.astype(np.float32) / 257.0).astype(np.uint8)
    b[(h > 0) & (b == 0)] = 1
    return b


def save_png16(height16, path, px_mm):
    """16-bit PNG by the fast OpenCV encoder, with the pixel size added (its pHYs chunk)."""
    ok, buf = cv2.imencode(".png", np.asarray(height16, np.uint16))
    if not ok:
        raise RuntimeError("could not encode the heightmap PNG")
    png, ppm = buf.tobytes(), int(round(1000.0 / max(float(px_mm), 1e-6)))   # pixels per metre
    body = b"pHYs" + struct.pack(">IIB", ppm, ppm, 1)
    chunk = struct.pack(">I", 9) + body + struct.pack(">I", zlib.crc32(body))
    with open(path, "wb") as f:                                 # 33 = signature + IHDR chunk
        f.write(png[:33] + chunk + png[33:])
    return str(path)


def swap_in(part, path):
    """Put a finished file in place in one step: a download gets the old or the new file, never an empty one."""
    for _ in range(50):
        try:
            return os.replace(part, path)
        except PermissionError:                                 # Windows: a download still has the old file open
            time.sleep(0.1)
    shutil.copyfile(part, path)
    os.unlink(part)


CONVERTED = {".tif": "image/tiff", ".bmp": "image/bmp"}


def convert(png_path, ext):
    """A stored 16-bit PNG as the bytes of a 16-bit TIFF (uncompressed: safest for older CAM
    programs) or an 8-bit grey BMP. None when the picture is not a 16-bit grey one."""
    im = Image.open(str(png_path))
    if not im.mode.startswith("I"):
        return None
    dpi, h, out = im.info.get("dpi"), np.asarray(im).astype(np.uint16), io.BytesIO()
    im = Image.fromarray(h) if ext == ".tif" else Image.fromarray(to_8bit(h))
    im.save(out, "TIFF" if ext == ".tif" else "BMP", **({"dpi": dpi} if dpi else {}))
    return out.getvalue()


def side(height, which="raised"):
    """raised = as is; sunk = the relief goes down into the plate; mould = sunk and mirrored
    left-right, so what you cast or press in it comes out the right way round."""
    h = np.asarray(height, np.float32)
    if which == "raised":
        return h
    h = 1.0 - h
    return np.ascontiguousarray(h[:, ::-1]) if which == "mould" else h
