"""
relief_net.py: our own relief network. The picture of a relief (clay render, shaded or plain height
picture, grey on black) goes in, its clean height map comes out.

Two parts work together. Depth-Anything-V2-Small (Apache-2.0, unchanged) sees which parts lie in
front; ReliefNet, a 32 M parameter U-Net trained by us on made-up and hand-made reliefs, draws the
heights. Large pictures are read as a whole and in close-up windows (relief_windows). The weights live
in data/models/relief_net (not in git): relief_net.pt and da2s/. See docs/RELIEF_ENGINE.md.

GPU box only: import this module inside functions, never at the top of a file. The Mac has no torch.
"""
import contextlib
import functools
import threading

import cv2
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

import relief_progress
import relief_windows
from model_manager import RELIEF_NET as WEIGHTS

DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
SMALLEST, LARGEST = 1024, 2048      # long side of the height map; other pictures are resized to this range
STEPS_DOWN = (768, 640, 512)        # smaller sizes for when graphics memory is short
GB_PER_MPX = 1.15                   # graphics memory per million pixels (measured 0.95 at 1.2-1.6 Mpx, plus reserve)
SCENE = 518                         # long side of the copy the transformer looks at


# ---------------------------------------------------------------- network
class LN(nn.Module):
    """Per-pixel channel normalisation: does not depend on the picture size."""
    def __init__(self, c):
        super().__init__()
        self.w = nn.Parameter(torch.ones(1, c, 1, 1))
        self.b = nn.Parameter(torch.zeros(1, c, 1, 1))

    def forward(self, x):
        d = x.float()
        d = d - d.mean(1, keepdim=True)
        d = d * (d.pow(2).mean(1, keepdim=True) + 1e-6).rsqrt()
        return d.to(x.dtype) * self.w + self.b


class Block(nn.Module):
    """Residual block: 3x3 conv, gate, 3x3 conv."""
    def __init__(self, c):
        super().__init__()
        self.n = LN(c)
        self.a = nn.Conv2d(c, 2 * c, 3, padding=1)
        self.b = nn.Conv2d(c, c, 3, padding=1)
        self.g = nn.Parameter(torch.full((1, c, 1, 1), 1e-2))

    def forward(self, x):
        u, v = self.a(self.n(x)).chunk(2, 1)
        return x + self.g * self.b(u * torch.sigmoid(v))


class Attn(nn.Module):
    """Attention over the whole picture at the coarsest level: levels of far-apart fields must agree."""
    def __init__(self, c, heads=8):
        super().__init__()
        self.h = heads
        self.n = LN(c)
        self.pos = nn.Conv2d(c, c, 7, padding=3, groups=c)
        self.qkv = nn.Conv2d(c, 3 * c, 1)
        self.o = nn.Conv2d(c, c, 1)
        self.g = nn.Parameter(torch.full((1, c, 1, 1), 1e-2))
        self.m = nn.Sequential(LN(c), nn.Conv2d(c, 3 * c, 1), nn.GELU(), nn.Conv2d(3 * c, c, 1))
        self.gm = nn.Parameter(torch.full((1, c, 1, 1), 1e-2))

    def forward(self, x):
        x = x + self.pos(x)
        B, C, H, W = x.shape
        q, k, v = self.qkv(self.n(x)).reshape(B, 3, self.h, C // self.h, H * W).transpose(3, 4).unbind(1)
        y = F.scaled_dot_product_attention(q, k, v).transpose(2, 3).reshape(B, C, H, W)
        x = x + self.g * self.o(y)
        return x + self.gm * self.m(x)


class ReliefNet(nn.Module):
    """Grey and coverage (Bx2xHxW), transformer features, the transformer's depth guess (0..1, near =
    high) and a hint how much of the grey is height (0..1, -1 = unknown) -> height Bx1xHxW."""
    def __init__(self, width, enc, dec, attn, feat_dim, depth_in, hint, up="nearest"):
        super().__init__()
        self.cfg = dict(feat_dim=feat_dim, depth_in=depth_in, hint=hint, up=up)
        w, L = width, len(width)
        self.inp = nn.Conv2d(3 + 2 * int(depth_in) + 2 * int(hint), w[0], 3, padding=1)
        self.enc = nn.ModuleList([nn.Sequential(*[Block(w[i]) for _ in range(enc[i])]) for i in range(L)])
        self.down = nn.ModuleList([nn.Conv2d(w[i], w[i + 1], 4, 2, 1) for i in range(L - 1)])
        self.mid = nn.Sequential(*[Attn(w[-1]) for _ in range(attn)])
        self.up = nn.ModuleList([nn.Conv2d(w[i + 1], w[i], 1) for i in range(L - 1)])
        self.dec = nn.ModuleList([nn.Sequential(nn.Conv2d(2 * w[i], w[i], 1), *[Block(w[i]) for _ in range(dec[i])])
                                  for i in range(L - 1)])
        self.feat = nn.ModuleList([nn.Conv2d(feat_dim, w[i], 1) for i in (L - 2, L - 1)]) if feat_dim else None
        self.out = nn.Conv2d(w[0], 1, 3, padding=1)

    def forward(self, x, feat=None, depth=None, hint=None):
        H, W = x.shape[-2:]
        ph, pw = (-H) % 32, (-W) % 32
        z, add = torch.zeros_like(x[:, :1]), []
        if self.cfg["depth_in"]:                                  # value, "is there a guess"
            add += [z, z] if depth is None else [
                depth.to(x.dtype), (depth.flatten(1).amax(1) > 0).to(x.dtype).view(-1, 1, 1, 1) + z]
        if self.cfg["hint"]:
            q = z - 1 if hint is None else hint.to(x.dtype).view(-1, 1, 1, 1) + z
            add += [q.clamp(min=0), (q >= 0).to(x.dtype)]
        x = torch.cat([x, *add], 1)
        if ph or pw:
            x = F.pad(x, (0, pw, 0, ph), mode="replicate")
        g = x[:, :1]
        blur = F.avg_pool2d(F.pad(g, (4, 4, 4, 4), mode="replicate"), 9, 1)      # local contrast helps with uneven light
        h, skips, L = self.inp(torch.cat([x, g - blur], 1)), [], len(self.enc)
        for i in range(L):
            if self.feat is not None and feat is not None and i >= L - 2:
                h = h + self.feat[i - (L - 2)](F.interpolate(feat.to(h.dtype), size=h.shape[-2:],
                                                             mode="bilinear", align_corners=False))
            h = self.enc[i](h)
            if i < L - 1:
                skips.append(h)
                h = self.down[i](h)
        h = self.mid(h)
        up = dict(mode="nearest") if self.cfg["up"] == "nearest" else dict(mode="bilinear", align_corners=False)
        for i in reversed(range(L - 1)):
            h = self.dec[i](torch.cat([F.interpolate(self.up[i](h), scale_factor=2, **up), skips[i]], 1))
        # the sum in full precision: 16-bit rounding would show as steps in flat fields
        with torch.autocast(x.device.type, enabled=False) if x.device.type == "cuda" else contextlib.nullcontext():
            y = g.float() + self.out(h.float())
        return y[..., :H, :W]


class Scene:
    """Depth-Anything-V2-Small, frozen: features of the scene and a depth guess, from a small copy of the picture."""
    def __init__(self, path):
        from transformers import AutoModelForDepthEstimation
        self.half = torch.float16 if DEVICE == "cuda" else torch.float32
        self.m = AutoModelForDepthEstimation.from_pretrained(str(path), local_files_only=True).to(DEVICE).eval()
        self.m.requires_grad_(False)
        self.m.backbone.to(self.half)
        self.mean = torch.tensor([0.485, 0.456, 0.406], device=DEVICE).view(1, 3, 1, 1)
        self.std = torch.tensor([0.229, 0.224, 0.225], device=DEVICE).view(1, 3, 1, 1)

    def __call__(self, g, size=SCENE):
        H, W = g.shape[-2:]
        k = size / max(H, W)
        h, w = max(14, round(H * k / 14) * 14), max(14, round(W * k / 14) * 14)
        x = F.interpolate(g.float(), (h, w), mode="bilinear", antialias=True).expand(-1, 3, -1, -1)
        maps = self.m.backbone.forward_with_filtered_kwargs(((x - self.mean) / self.std).to(self.half)).feature_maps
        f = maps[-1][:, 1:].transpose(1, 2).reshape(len(g), -1, h // 14, w // 14).float()
        d = self.m.head(self.m.neck([q.float() for q in maps], h // 14, w // 14), h // 14, w // 14).float()
        q = d.flatten(1)[:, ::7]
        lo, hi = torch.quantile(q, 0.01, 1), torch.quantile(q, 0.995, 1)
        d = ((d - lo.view(-1, 1, 1)) / (hi - lo).clamp_min(1e-6).view(-1, 1, 1)).clamp(1e-3, 1)
        return f, F.interpolate(d[:, None], (H, W), mode="bilinear", align_corners=False)


# ---------------------------------------------------------------- loading and use
@functools.lru_cache(maxsize=1)
def _read_weights():
    d = torch.load(str(WEIGHTS / "relief_net.pt"), map_location="cpu", weights_only=True)
    net = ReliefNet(**d["cfg"])
    net.load_state_dict({k: v.float() for k, v in d["ema"].items()})
    net = net.to(DEVICE).eval().requires_grad_(False)
    return net.to(memory_format=torch.channels_last), Scene(WEIGHTS / "da2s"), int(d.get("step", 0))


_loading = threading.Lock()


def _load():
    """(network, scene reader, training step). Loaded once, also when two requests come at the same time."""
    with _loading:
        return _read_weights()


def _fit(a, size):
    if (a.shape[1], a.shape[0]) == size:
        return a.astype(np.float32)
    up = size[0] > a.shape[1]
    return np.clip(cv2.resize(a.astype(np.float32), size,
                              interpolation=cv2.INTER_CUBIC if up else cv2.INTER_AREA), 0, 1)


@torch.no_grad()
def _run(grey, sil, side, hint, mirror):
    net, scene, _ = _load()
    H, W = grey.shape
    k = side / max(H, W)
    size = tuple(max(32, round(n * k / 32) * 32) for n in (W, H))       # as in training; relief_windows puts it back
    x = np.stack([_fit(grey, size), _fit(sil, size)])[None]
    x = torch.from_numpy(x).to(DEVICE)
    q = torch.tensor([float(hint)], device=DEVICE)
    out = 0
    for flip in ((False, True) if mirror else (False,)):
        a = torch.flip(x, (3,)) if flip else x
        f, d = scene(a[:, :1])
        with torch.autocast("cuda", dtype=torch.bfloat16) if DEVICE == "cuda" else contextlib.nullcontext():
            y = net(a.contiguous(memory_format=torch.channels_last), f, d, q).float()
        out = out + (torch.flip(y, (3,)) if flip else y)
    out = out / (2 if mirror else 1) * x[:, 1:]
    return out[0, 0].cpu().numpy()


def _free_gb():
    """Graphics memory this program can still use, in GB: free on the card + kept by torch for reuse."""
    free, _ = torch.cuda.mem_get_info()
    return (free + torch.cuda.memory_reserved() - torch.cuda.memory_allocated()) / 2 ** 30


def _sizes(want, shape):
    """Working sizes (long side) to try, largest first; only those that fit into the free graphics memory.
    Checked beforehand because Windows does not report "out of memory": it moves the rest into slow shared
    memory, and seconds become minutes."""
    sizes = [want] + [s for s in STEPS_DOWN if s < want]
    if DEVICE != "cuda":
        return sizes
    free, slim = _free_gb(), min(shape) / max(shape)
    fit = [s for s in sizes if GB_PER_MPX * s * s * slim / 1e6 + 0.5 < free]
    if fit != sizes:
        print(f"[relief] {free:.1f} GB of graphics memory free: the relief network works at {(fit or sizes[-1:])[0]} px")
    return fit or sizes[-1:]


def _run_that_fits(grey, sil, side, hint, mirror):
    """_run at `side`, or at a smaller size when graphics memory is short."""
    sizes = _sizes(side, grey.shape)
    for i, size in enumerate(sizes):
        try:
            return _run(grey, sil, size, hint, mirror)
        except torch.cuda.OutOfMemoryError:
            torch.cuda.empty_cache()
            if i == len(sizes) - 1:
                raise
            print(f"[relief] the relief network ran out of memory at {size} px, retrying at {sizes[i + 1]} px")


def predict(grey, sil, hint=-1.0, mirror=True):
    """grey: HxW 0..1, black outside the subject; sil: its coverage 0..1. hint: how much of the grey is
    height (1 = a height map, 0 = clay lit from the front, -1 = let the network judge). mirror: average
    with the mirrored picture, for calmer surfaces. Returns the raw height, 0 outside, long side
    SMALLEST..LARGEST."""
    _load()
    H, W = grey.shape
    k = np.clip(max(H, W), SMALLEST, LARGEST) / max(H, W)
    size = (max(1, round(W * k)), max(1, round(H * k)))
    grey, sil = _fit(grey, size), _fit(sil, size)
    close_ups = relief_windows.windows(sil)
    relief_progress.set_tiles(1 + len(close_ups))

    def run(g, s, side):
        h = _run_that_fits(g, s, side, hint, mirror)
        relief_progress.tick_tile()
        return h
    return relief_windows.read(grey, sil, run, close_ups)


def version():
    """Training step of the loaded weights, for the log and the result card."""
    return _load()[2]


def unload():
    _read_weights.cache_clear()
