"""
features/_svg.py — post-processing for model-generated SVG (Vectorize feature).

Pure Python (ElementTree only), so it runs and is tested on the Mac.

    clean_svg(text, src_w, src_h, style, width_mm, stroke_mm, drop_background) -> str

1. sanitize   allowlist of elements; drop on* attributes, non-local hrefs, javascript:
              and url() to anything but a local #id. Model output is untrusted, and the
              file is served same-origin, where a <script> in an opened SVG would run.
2. crop       the worker pads every image to a square (upstream ImageOps.pad); crop the
              viewBox back to the original aspect so mm sizing matches the source.
3. style      "original": as generated · "flat": gradients → one solid colour, filters
              and faint overlays (<35 % opacity) removed · "outline": flat, then every
              shape becomes a black stroke with no fill (laser / V-carve).
4. background drop a first full-canvas solid box (the model always paints one).
5. size       width/height in mm (keeps the cropped viewBox, so CAM imports to scale).
"""
import re
import xml.etree.ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)

STYLES = ("flat", "outline", "original")

_ALLOWED = {
    "svg", "g", "defs", "title", "desc", "symbol", "use",
    "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
    "text", "tspan", "textPath",
    "linearGradient", "radialGradient", "stop", "clipPath", "mask", "pattern",
    "filter", "feGaussianBlur", "feOffset", "feBlend", "feColorMatrix", "feComposite",
    "feFlood", "feMerge", "feMergeNode", "feMorphology", "feDropShadow",
}
_SHAPES = {"path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text"}
_PAINT_PROPS = ("fill", "stroke")
_URL_REF = re.compile(r"url\(\s*['\"]?#([^)'\"\s]+)['\"]?\s*\)")
_ANY_URL = re.compile(r"url\(", re.I)


def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _attr_local(name):
    return name.rsplit("}", 1)[-1]


# ---------------------------------------------------------------- sanitize

def _unsafe_value(v):
    low = v.strip().lower()
    if "javascript:" in low or "data:" in low or "expression(" in low:
        return True
    # url(...) is only allowed to point at a local #id
    for m in re.finditer(r"url\(([^)]*)\)", v, re.I):
        if not m.group(1).strip(" '\"").startswith("#"):
            return True
    return False


def _sanitize(el):
    for child in list(el):
        if _local(child.tag) not in _ALLOWED:
            el.remove(child)
        else:
            _sanitize(child)
    for name in list(el.attrib):
        ln = _attr_local(name).lower()
        val = el.attrib[name]
        if ln.startswith("on"):
            del el.attrib[name]
        elif ln == "href" and not val.strip().startswith("#"):
            del el.attrib[name]
        elif _unsafe_value(val):
            del el.attrib[name]


def parse_svg(text):
    """Extract the first <svg>…</svg> and parse it. Rejects DTD/entities outright."""
    m = re.search(r"<svg\b.*?</svg>", text or "", re.S)
    if not m:
        raise ValueError("model output contains no complete <svg> element")
    body = m.group(0)
    if re.search(r"<!DOCTYPE|<!ENTITY", body, re.I):
        raise ValueError("SVG with a DTD/entities is not accepted")
    root = ET.fromstring(body)
    if _local(root.tag) != "svg":
        raise ValueError("root element is not <svg>")
    _sanitize(root)
    return root


# ---------------------------------------------------------------- helpers

def _style_dict(el):
    s = el.get("style")
    if not s:
        return {}
    out = {}
    for part in s.split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def _get(el, prop):
    return _style_dict(el).get(prop, el.get(prop))


def _set(el, prop, value):
    sd = _style_dict(el)
    if prop in sd:
        if value is None:
            sd.pop(prop)
        else:
            sd[prop] = value
        if sd:
            el.set("style", ";".join(f"{k}:{v}" for k, v in sd.items()))
        else:
            el.attrib.pop("style", None)
    if value is None:
        el.attrib.pop(prop, None)
    else:
        el.set(prop, value)


def _num(v, default=1.0):
    try:
        v = str(v).strip()
        return float(v[:-1]) / 100 if v.endswith("%") else float(v)
    except (TypeError, ValueError):
        return default


def _hex_to_rgb(c):
    c = c.strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if len(c) != 6:
        return None
    try:
        return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return None


_NAMED = {"white": (255, 255, 255), "black": (0, 0, 0), "red": (255, 0, 0),
          "green": (0, 128, 0), "blue": (0, 0, 255), "gray": (128, 128, 128),
          "grey": (128, 128, 128), "yellow": (255, 255, 0), "none": None}


def _color(c):
    if not c:
        return None
    c = c.strip().lower()
    if c.startswith("#"):
        return _hex_to_rgb(c)
    m = re.match(r"rgba?\(([^)]*)\)", c)
    if m:
        parts = [p.strip() for p in m.group(1).split(",")[:3]]
        try:
            return tuple(int(round(_num(p) * 255)) if p.endswith("%") else int(float(p)) for p in parts)
        except ValueError:
            return None
    return _NAMED.get(c)


def _rgb_hex(rgb):
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(v)))) for v in rgb)


def _ids(root):
    return {el.get("id"): el for el in root.iter() if el.get("id")}


def _gradient_stops(grad, ids, depth=0):
    stops = [s for s in grad if _local(s.tag) == "stop"]
    if not stops and depth < 5:                      # href'd gradient template
        href = grad.get("href") or grad.get(f"{{{XLINK_NS}}}href") or ""
        tgt = ids.get(href.lstrip("#"))
        if tgt is not None:
            return _gradient_stops(tgt, ids, depth + 1)
    return stops


def _gradient_solid(grad, ids):
    """(hex colour, mean opacity) for a gradient: the opacity-weighted mean stop colour."""
    acc, wsum, osum, n = [0.0, 0.0, 0.0], 0.0, 0.0, 0
    for s in _gradient_stops(grad, ids):
        rgb = _color(_get(s, "stop-color") or "#000")
        if rgb is None:
            continue
        op = _num(_get(s, "stop-opacity") or 1)
        w = max(op, 1e-3)
        for i in range(3):
            acc[i] += rgb[i] * w
        wsum += w; osum += op; n += 1
    if not n:
        return "#000000", 1.0
    return _rgb_hex([a / wsum for a in acc]), osum / n


# ---------------------------------------------------------------- styles

def _flatten(root, drop_faint=True):
    ids = _ids(root)
    grads = {k: v for k, v in ids.items() if _local(v.tag) in ("linearGradient", "radialGradient")}
    parent = {c: p for p in root.iter() for c in p}
    faint = []
    for el in list(root.iter()):
        if _local(el.tag) in ("stop",) or el is root:
            continue
        _set(el, "filter", None)
        paint_op = 1.0
        for prop in _PAINT_PROPS:
            v = _get(el, prop)
            if not v:
                continue
            m = _URL_REF.search(v)
            if m:
                g = grads.get(m.group(1))
                if g is not None:
                    hexc, op = _gradient_solid(g, ids)
                    _set(el, prop, hexc)
                    if prop == "fill":
                        paint_op = op
                else:
                    _set(el, prop, "none")
        if _local(el.tag) in _SHAPES | {"g"}:
            eff = (_num(_get(el, "opacity") or 1) * _num(_get(el, "fill-opacity") or 1) * paint_op)
            if drop_faint and eff < 0.35 and _local(el.tag) in _SHAPES:
                faint.append(el)
            else:
                for p in ("opacity", "fill-opacity", "stroke-opacity"):
                    _set(el, p, None)
    for el in faint:
        if el in parent:
            parent[el].remove(el)
    # drop gradient/filter definitions (nothing references them any more)
    for p in list(root.iter()):
        for c in list(p):
            if _local(c.tag) in ("linearGradient", "radialGradient", "filter"):
                p.remove(c)


def _dedupe(root):
    """Remove exact duplicate shapes under the same parent (same tag, attributes, text).
    They add nothing visually and make CAM cut the same line twice."""
    for parent in root.iter():
        seen = set()
        for child in list(parent):
            if _local(child.tag) not in _SHAPES:
                continue
            key = (child.tag, tuple(sorted(child.attrib.items())), (child.text or "").strip(),
                   ET.tostring(child, encoding="unicode") if len(child) else "")
            if key in seen:
                parent.remove(child)
            else:
                seen.add(key)


def _outline(root, stroke_units):
    for el in root.iter():
        name = _local(el.tag)
        if name == "g":
            _set(el, "fill", None)
            _set(el, "stroke", None)
            _set(el, "stroke-width", None)
        elif name in _SHAPES:
            _set(el, "fill", "none")
            _set(el, "stroke", "#000000")
            _set(el, "stroke-width", f"{stroke_units:.4g}")


# ---------------------------------------------------------------- geometry

def _view_box(root):
    vb = root.get("viewBox")
    if vb:
        try:
            x, y, w, h = (float(v) for v in re.split(r"[\s,]+", vb.strip()))
            return x, y, w, h
        except ValueError:
            pass
    return 0.0, 0.0, _num(root.get("width"), 1024.0), _num(root.get("height"), 1024.0)


def _content_box(vb, src_w, src_h):
    """The region of the padded square that holds the original image (centered pad)."""
    x, y, w, h = vb
    if not src_w or not src_h:
        return vb
    s = min(w / src_w, h / src_h)
    cw, ch = src_w * s, src_h * s
    return x + (w - cw) / 2, y + (h - ch) / 2, cw, ch


_PATH_TOKEN = re.compile(r"[MLHVZ]|-?\d*\.?\d+(?:[eE][-+]?\d+)?")


def _axis_box(el):
    """Bounding box of a rect, or of a path made only of absolute M/L/H/V/Z; else None."""
    name = _local(el.tag)
    if name == "rect":
        x, y = _num(el.get("x"), 0), _num(el.get("y"), 0)
        return x, y, x + _num(el.get("width"), 0), y + _num(el.get("height"), 0)
    if name != "path":
        return None
    d = el.get("d") or ""
    if set(re.findall(r"[A-DF-Za-df-z]", d)) - set("MLHVZ"):   # curves/relative: not a box
        return None
    toks = _PATH_TOKEN.findall(d)
    if not toks:
        return None
    xs, ys, cx, cy, cmd, i = [], [], 0.0, 0.0, None, 0
    try:
        while i < len(toks):
            t = toks[i]
            if t.isalpha():
                cmd = t; i += 1
                if cmd == "Z":
                    continue
            if cmd in ("M", "L"):
                cx, cy = float(toks[i]), float(toks[i + 1]); i += 2
            elif cmd == "H":
                cx = float(toks[i]); i += 1
            elif cmd == "V":
                cy = float(toks[i]); i += 1
            else:
                return None
            xs.append(cx); ys.append(cy)
    except (IndexError, ValueError):
        return None
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def _drop_background(root, box):
    bx, by, bw, bh = box
    for el in root.iter():
        if _local(el.tag) not in _SHAPES:
            continue
        ab = _axis_box(el)                         # first shape only
        if ab is None:
            return
        x0, y0, x1, y1 = ab
        ix = max(0.0, min(x1, bx + bw) - max(x0, bx))
        iy = max(0.0, min(y1, by + bh) - max(y0, by))
        if ix * iy >= 0.95 * bw * bh:
            for p in root.iter():
                if el in list(p):
                    p.remove(el)
                    return
        return


# ---------------------------------------------------------------- entry point

def clean_svg(text, src_w=0, src_h=0, style="flat", width_mm=200.0, stroke_mm=0.3,
              drop_background=True, drop_faint=True):
    if style not in STYLES:
        raise ValueError(f"style must be one of {STYLES}")
    root = parse_svg(text)
    box = _content_box(_view_box(root), src_w, src_h)
    _dedupe(root)
    if style in ("flat", "outline"):
        _flatten(root, drop_faint=drop_faint)
    if drop_background:
        _drop_background(root, box)
    bx, by, bw, bh = box
    width_mm = max(1.0, float(width_mm))
    if style == "outline":
        _outline(root, stroke_units=float(stroke_mm) * bw / width_mm)
    root.set("viewBox", " ".join(f"{v:.4g}" for v in box))
    root.set("width", f"{width_mm:.4g}mm")
    root.set("height", f"{width_mm * bh / bw:.4g}mm")
    root.attrib.pop("style", None)
    return ET.tostring(root, encoding="unicode")


def element_count(text):
    try:
        return sum(1 for el in parse_svg(text).iter() if _local(el.tag) in _SHAPES)
    except Exception:
        return 0


# ---------------------------------------------------------------- live preview

_TAG = re.compile(r"<!--.*?-->|<\?.*?\?>|<(/?)([A-Za-z][\w:.-]*)\b[^<>]*?(/?)>", re.S)


def close_partial_svg(text):
    """Turn a half-generated SVG into a well-formed one: cut after the last complete tag
    and close every element still open. Returns None until an <svg> tag is complete."""
    i = (text or "").find("<svg")
    if i < 0:
        return None
    s = text[i:]
    stack, cut = [], 0
    for m in _TAG.finditer(s):
        if m.group(2) is None:                     # comment / processing instruction
            cut = m.end()
            continue
        closing, name, selfclose = m.group(1), m.group(2), m.group(3)
        if not stack and (closing or name != "svg"):
            return None                            # must start with <svg …>
        if closing:
            if not stack or stack[-1] != name:
                break                              # malformed: keep what we have
            stack.pop()
        elif not selfclose:
            stack.append(name)
        cut = m.end()
        if not stack:                              # </svg> reached
            break
    if cut == 0:
        return None
    return s[:cut] + "".join(f"</{n}>" for n in reversed(stack))


def preview_svg(partial_text, src_w=0, src_h=0):
    """(sanitized SVG, shape count) for the live preview, or (None, 0) if nothing to show."""
    closed = close_partial_svg(partial_text)
    if not closed:
        return None, 0
    try:
        out = clean_svg(closed, src_w, src_h, style="original", width_mm=200.0,
                        drop_background=False)
    except Exception:
        return None, 0
    return out, element_count(out)
