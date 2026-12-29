"""
relief_clay.py: small helpers around a height map: the brightness of a clay picture, the fine-tune sliders
on finished heights, and the lit picture of a relief.
"""
import numpy as np


def brightness(rgb):
    """Mean of R, G, B in [0,1] (not perceptual luma: a grey clay render is neutral)."""
    return (np.asarray(rgb, np.float32).mean(axis=2) / 255.0).astype(np.float32)


def _smoothstep(x):
    return x * x * (3.0 - 2.0 * x)


def soft_top(v, knee=0.85):
    """Fit values into [0, 1] without a clipped plateau: unchanged if the peak is <= 1,
    else everything above `knee` is compressed by a smooth rational curve (slope 1 at the
    knee) chosen so the peak lands exactly on 1. Order and slopes above the knee are kept."""
    v = np.maximum(v, 0.0).astype(np.float32)
    peak = float(v.max()) if v.size else 0.0
    if peak <= 1.0:
        return v
    factor = (peak - 1.0) / ((1.0 - knee) * (peak - knee))
    over = v > knee
    e = v[over] - knee
    v[over] = np.minimum(knee + e / (1.0 + factor * e), 1.0)
    return v


FINE_TUNE_KEYS = ("brightness", "contrast", "intensity", "highlights", "shadows", "midtones")


def _smooth_range(a, b, x):
    return _smoothstep(np.clip((x - a) / (b - a), 0.0, 1.0))


def fine_tune(h, sil, brightness=0, contrast=0, intensity=0, highlights=0, shadows=0,
              midtones=0):
    """Tonal 'geometry fine tune' on the finished height, each control -100..100:
    contrast around mid-height, brightness = overall lift, intensity = overall scale,
    shadows / midtones / highlights = lift of the low / middle / high heights only.
    Values pushed past the top roll off softly (no flat clipped plateaus); the
    background stays 0."""
    if not any((brightness, contrast, intensity, highlights, shadows, midtones)):
        return h
    v = (h - 0.5) * (1.0 + contrast / 100.0) + 0.5
    v = (v + brightness / 255.0) * (1.0 + intensity / 100.0)
    v += (shadows / 255.0) * (1.0 - _smooth_range(0.10, 0.45, h))
    v += (highlights / 255.0) * _smooth_range(0.55, 0.90, h)
    v += (midtones / 255.0) * np.maximum(0.0, 1.0 - np.abs(h - 0.5) * 2.0)
    return np.where(sil, soft_top(v), 0.0).astype(np.float32)


def shade(height, depth_ratio=0.06, tint=(0.86, 0.62, 0.36)):
    """Lit render of a heightmap for on-screen judging (RGB uint8, warm clay tone).
    `depth_ratio` = relief height as a fraction of the plate width."""
    h = np.asarray(height, np.float32)
    z = h * depth_ratio * max(h.shape)
    gy, gx = np.gradient(z)
    n = np.dstack([-gx, -gy, np.ones_like(z)])
    n /= np.linalg.norm(n, axis=2, keepdims=True)
    L = np.array([-0.45, -0.55, 0.70], np.float32)
    L /= np.linalg.norm(L)
    half = L + np.array([0, 0, 1.0], np.float32)
    half /= np.linalg.norm(half)
    diffuse = np.clip((n * L).sum(2), 0, 1)
    spec = np.clip((n * half).sum(2), 0, 1) ** 40
    c = 0.18 + 0.72 * diffuse
    img = np.dstack([c * tint[0], c * tint[1], c * tint[2]]) + spec[..., None] * 0.35
    return (np.clip(img, 0, 1) * 255).astype(np.uint8)
