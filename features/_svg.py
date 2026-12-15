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
4. background drop the backdrop: every shape at the back of the drawing (document order)
              that covers >= 90 % of the image, until the first one that doesn't.
5. size       width/height in mm (keeps the cropped viewBox, so CAM imports to scale).
"""
import math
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


_BAD_AMP = re.compile(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)")


def _parse_lenient(body, max_fixes=200):
    """Parse model output; on a syntax error, drop the offending tag and try again. A long
    generated drawing can hold one malformed element (a duplicate attribute, a stray '<',
    an HTML entity); losing that element beats losing the whole design. If that does not
    converge, keep everything before the first bad tag (closed properly)."""
    body = _BAD_AMP.sub("&amp;", body)          # bare & and &nbsp;-style entities
    try:
        return ET.fromstring(body)
    except ET.ParseError:
        pass
    body = _rebalance(body)                     # stray / misnested close tags
    data, first_bad = body.encode("utf-8"), None
    for _ in range(max_fixes):
        try:
            return ET.fromstring(data)
        except ET.ParseError as e:
            line, col = e.position              # expat: 1-based line, byte column
            lines = data.split(b"\n")
            off = sum(len(ln) + 1 for ln in lines[:line - 1]) + col
            # error on a '<' → it is inside (or right after) the tag that started earlier
            start = data.rfind(b"<", 0, off if data[off:off + 1] == b"<" else off + 1)
            end = data.find(b">", off)
            if start <= 0 or end < 0:
                break
            first_bad = start if first_bad is None else min(first_bad, start)
            data = data[:start] + data[end + 1:]
    if first_bad:
        closed = close_partial_svg(body.encode("utf-8")[:first_bad].decode("utf-8", "replace"))
        if closed:
            return ET.fromstring(closed)
    raise ValueError("the model's SVG is malformed beyond repair")


def _rebalance(text):
    """Fix nesting: drop close tags that close nothing, and when a close tag matches an
    element further up, close the ones opened inside it first. Unclosed ones close at the end."""
    out, stack, pos = [], [], 0
    for m in _TAG.finditer(text):
        out.append(text[pos:m.start()])
        pos = m.end()
        closing, name, selfclose = m.group(1), m.group(2), m.group(3)
        if name is None:                         # comment / processing instruction
            out.append(m.group(0))
        elif closing:
            if name in stack:
                while stack:
                    top = stack.pop()
                    out.append(f"</{top}>")
                    if top == name:
                        break
        else:
            out.append(m.group(0))
            if not selfclose:
                stack.append(name)
    out.append(text[pos:])
    out.extend(f"</{n}>" for n in reversed(stack))
    return "".join(out)


def parse_svg(text):
    """Extract the first <svg>…</svg> and parse it. Rejects DTD/entities outright."""
    m = re.search(r"<svg\b.*?</svg>", text or "", re.S)
    if not m:
        raise ValueError("model output contains no complete <svg> element")
    body = m.group(0)
    if re.search(r"<!DOCTYPE|<!ENTITY", body, re.I):
        raise ValueError("SVG with a DTD/entities is not accepted")
    root = _parse_lenient(body)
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


_PATH_TOKEN = re.compile(r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_PATH_ARGS = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}
_NUM = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_TRANSFORM = re.compile(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)")
_NO_RENDER = {"defs", "clipPath", "mask", "pattern", "symbol", "marker"}


def _path_points(d):
    """Every end and control point of a path, in absolute coordinates (all commands,
    absolute and relative). A Bezier lies inside its control points' hull, so the box of
    these points contains the shape; an arc adds its radius around both ends."""
    toks = _PATH_TOKEN.findall(d or "")
    pts, cx, cy, sx, sy, cmd, i = [], 0.0, 0.0, 0.0, 0.0, None, 0
    while i < len(toks):
        if toks[i].isalpha():
            cmd = toks[i]; i += 1
            if cmd in "Zz":
                cx, cy = sx, sy
                continue
        if cmd is None or cmd in "Zz":
            return None                              # numbers with no command
        up, rel = cmd.upper(), cmd.islower()
        n = _PATH_ARGS[up]
        args = toks[i:i + n]
        if len(args) < n or any(a.isalpha() for a in args):
            return None
        v = [float(a) for a in args]; i += n
        ox, oy = (cx, cy) if rel else (0.0, 0.0)
        if up == "H":
            cx = v[0] + ox; pts.append((cx, cy))
        elif up == "V":
            cy = v[0] + oy; pts.append((cx, cy))
        elif up == "A":
            rx, ry, x, y = abs(v[0]), abs(v[1]), v[5] + ox, v[6] + oy
            for px, py in ((cx, cy), (x, y)):
                pts += [(px - rx, py - ry), (px + rx, py + ry)]
            cx, cy = x, y
        else:
            pts += [(v[k] + ox, v[k + 1] + oy) for k in range(0, n, 2)]
            cx, cy = pts[-1]
            if up == "M":
                sx, sy = cx, cy
                cmd = "l" if rel else "L"            # extra pairs after M are line-tos
    return pts or None


def _matrix(text):
    """SVG transform attribute → (a, b, c, d, e, f)."""
    m = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    for name, args in _TRANSFORM.findall(text or ""):
        v = [float(x) for x in _NUM.findall(args)]
        if name == "matrix" and len(v) == 6:
            t = tuple(v)
        elif name == "translate" and v:
            t = (1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0)
        elif name == "scale" and v:
            t = (v[0], 0, 0, v[1] if len(v) > 1 else v[0], 0, 0)
        elif name == "rotate" and v:
            a = math.radians(v[0]); c, s_ = math.cos(a), math.sin(a)
            px, py = (v[1], v[2]) if len(v) == 3 else (0.0, 0.0)
            t = (c, s_, -s_, c, px - c * px + s_ * py, py - s_ * px - c * py)
        elif name in ("skewX", "skewY") and v:
            k = math.tan(math.radians(v[0]))
            t = (1, 0, k, 1, 0, 0) if name == "skewX" else (1, k, 0, 1, 0, 0)
        else:
            continue
        m = _mul(m, t)
    return m


def _mul(m, n):
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return (a * A + c * B, b * A + d * B, a * C + c * D, b * C + d * D,
            a * E + c * F + e, b * E + d * F + f)


def _shape_points(el, vb):
    """Points whose box contains the shape, in its own user space; None if unknown (text)."""
    name = _local(el.tag)
    vw, vh = vb[2], vb[3]

    def n(attr, ref, default=0.0):
        v = (el.get(attr) or "").strip()
        if v.endswith("%"):
            return _num(v, 0.0) * ref
        return _num(v, default)

    if name == "rect":
        x, y = n("x", vw), n("y", vh)
        return [(x, y), (x + n("width", vw), y + n("height", vh))]
    if name in ("circle", "ellipse"):
        cx, cy = n("cx", vw), n("cy", vh)
        rx = n("r", vw) if name == "circle" else n("rx", vw)
        ry = n("r", vh) if name == "circle" else n("ry", vh)
        return [(cx - rx, cy - ry), (cx + rx, cy + ry)]
    if name == "line":
        return [(n("x1", vw), n("y1", vh)), (n("x2", vw), n("y2", vh))]
    if name in ("polygon", "polyline"):
        v = [float(x) for x in _NUM.findall(el.get("points") or "")]
        return list(zip(v[0::2], v[1::2])) or None
    if name == "path":
        return _path_points(el.get("d"))
    return None


def _shape_box(el, vb, parents):
    """Bounding box of a shape in the root's user space (all ancestor transforms applied)."""
    pts = _shape_points(el, vb)
    if not pts:
        return None
    m, node = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), el
    while node is not None and _local(node.tag) != "svg":
        m = _mul(_matrix(node.get("transform")), m)
        node = parents.get(node)
    a, b, c, d, e, f = m
    xs = [a * x + c * y + e for x, y in pts]
    ys = [b * x + d * y + f for x, y in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _painted_shapes(root, parents):
    """Shapes that are drawn (not inside defs / clip paths / masks), in paint order."""
    out = []
    for el in root.iter():
        if _local(el.tag) not in _SHAPES:
            continue
        node, hidden = parents.get(el), False
        while node is not None:
            hidden |= _local(node.tag) in _NO_RENDER
            node = parents.get(node)
        if not hidden:
            out.append(el)
    return out


def _overlap(bb, box):
    x0, y0, x1, y1 = bb
    bx, by, bw, bh = box
    return (max(0.0, min(x1, bx + bw) - max(x0, bx)) *
            max(0.0, min(y1, by + bh) - max(y0, by)))


def _drop_outside(root, box, vb):
    """Remove shapes entirely outside the image area: the model also paints the grey
    padding bars of a non-square input. They are cropped from view, but CAM software
    imports every vector in the file, visible or not."""
    parents = {c: p for p in root.iter() for c in p}
    bx, by, bw, bh = box
    ex, ey = 0.002 * bw, 0.002 * bh                   # bars only touch the image edge
    for el in _painted_shapes(root, parents):
        bb = _shape_box(el, vb, parents)
        if bb is None:
            continue
        x0, y0, x1, y1 = bb
        if x1 <= bx + ex or x0 >= bx + bw - ex or y1 <= by + ey or y0 >= by + bh - ey:
            parents[el].remove(el)


def _drop_background(root, box, vb=None, cover=0.90):
    """Remove the backdrop: shapes at the back (document order = paint order) that each cover
    >= `cover` of the image, stopping at the first that doesn't. The model paints its
    backdrop first, sometimes as several layered boxes; one with curves or relative path
    commands counts too. Returns the number removed."""
    vb = vb or _view_box(root)
    parents = {c: p for p in root.iter() for c in p}
    removed = 0
    for el in _painted_shapes(root, parents):
        bb = _shape_box(el, vb, parents)
        if bb is None or _overlap(bb, box) < cover * box[2] * box[3]:
            break
        parents[el].remove(el)
        removed += 1
    return removed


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
    _drop_outside(root, box, _view_box(root))
    if drop_background:
        _drop_background(root, box, _view_box(root))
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
