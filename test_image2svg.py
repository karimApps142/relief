"""
test_image2svg.py — Vectorize feature: schema/coerce, SVG clean-up, sanitizer, setup error.
CPU only, runs on the Mac (the model itself is verified on the GPU box).
Run from repo root: python test_image2svg.py
"""
import os
os.environ.setdefault("RELIEF_BACKEND", "lite")
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image
from features import REGISTRY
from features import _svg
from features import image_to_svg

# --- real model outputs from svg/spike2 on the RTX 3060 (2026-12-09) ---
LOGO = """<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024" viewBox="0 0 1024 1024">
  <g id="background"><path fill="#ffffff" d="M0 0H1024V1024H0Z"/></g>
  <g id="circular-emblem"><path fill="#153b85" d="M512 97C733 97 913 283 913 512 913 741 733 927 512 927 291 927 112 741 112 512 112 283 291 97 512 97Z"/></g>
  <g id="upward-arrow"><path fill="#fbc11b" d="M512 229 781 720H605V640H420V720H244Z"/></g>
</svg>"""
PORTRAIT = """<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024" viewBox="0 0 1024 1024">
  <defs>
    <linearGradient id="base" x1="0" y1="0" x2="0.12" y2="1">
      <stop offset="0" stop-color="#11121b"/><stop offset="1" stop-color="#08090e"/></linearGradient>
    <radialGradient id="lowerShade" cx="0.35" cy="1" r="0.65">
      <stop offset="0" stop-color="#020306" stop-opacity="0.65"/><stop offset="1" stop-color="#04050a" stop-opacity="0"/></radialGradient>
    <filter id="soft"><feGaussianBlur stdDeviation="5"/></filter>
  </defs>
  <g id="background"><path fill="url(#base)" d="M224 0H800V1024H224Z"/></g>
  <g id="shade"><path fill="url(#lowerShade)" d="M224 0H800V1024H224Z"/></g>
  <ellipse cx="512" cy="400" rx="100" ry="140" fill="#c0a080" filter="url(#soft)"/>
</svg>"""
EVIL = """junk before <svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 100 100" onload="alert(1)">
  <script>alert(1)</script>
  <foreignObject><div>x</div></foreignObject>
  <image href="http://evil/x.png"/>
  <a href="javascript:alert(1)"><path d="M0 0L10 10"/></a>
  <path d="M1 1L5 5" fill="url(http://evil/p)" onclick="alert(1)" style="fill:url(javascript:alert(1))"/>
  <use xlink:href="http://evil/s.svg#x"/>
  <use href="#ok"/>
  <rect id="ok" x="10" y="10" width="5" height="5" fill="#123456"/>
</svg> junk after"""


def shapes(svg):
    root = ET.fromstring(svg)
    return [el for el in root.iter() if el.tag.rsplit("}", 1)[-1] in _svg._SHAPES]


# 1. schema + coerce
feat = REGISTRY["image2svg"]
sch = feat.schema()
assert sch["id"] == "image2svg" and sch["needs_image"] and sch["engine"] == "local"
p = feat.coerce({"width_mm": 99999, "style": "bogus", "length_limit": "12", "background": "bogus"})
assert p["width_mm"] == 3000 and p["style"] == "flat" and p["length_limit"] == "full"
assert feat.coerce({})["drop_faint"] is True
assert p["background"] == "plain"
styles = {c["value"]: c for c in next(q for q in sch["params"] if q["name"] == "style")["choices"]}
assert all(styles[k].get("desc") for k in ("flat", "outline", "original"))
assert "CNC" in styles["flat"]["desc"] and "laser cutting" in styles["outline"]["desc"]
print("schema/coerce OK")

# 2. sanitizer
clean = _svg.clean_svg(EVIL, style="original", drop_background=False)
low = clean.lower()
for bad in ("script", "foreignobject", "onload", "onclick", "javascript", "evil", "<ns0:a", "<a "):
    assert bad not in low, bad
assert 'href="#ok"' in clean and "#123456" in clean
for doc in ('<svg xmlns="http://www.w3.org/2000/svg"><!DOCTYPE x [<!ENTITY a "b">]></svg>', "no svg here"):
    try:
        _svg.clean_svg(doc); raise AssertionError("should reject: " + doc[:30])
    except (ValueError, ET.ParseError):
        pass
print("sanitizer OK")

# 3. logo, flat: background removed, colours kept, mm size, square crop
flat = _svg.clean_svg(LOGO, src_w=1024, src_h=1024, style="flat", width_mm=150)
root = ET.fromstring(flat)
assert root.get("width") == "150mm" and root.get("height") == "150mm"
assert root.get("viewBox") == "0 0 1024 1024"
fills = [el.get("fill") for el in shapes(flat)]
assert fills == ["#153b85", "#fbc11b"], fills
keep = _svg.clean_svg(LOGO, src_w=1024, src_h=1024, style="flat", drop_background=False)
assert len(shapes(keep)) == 3
print("logo flat OK")

# 4. outline: no fills, black strokes in viewBox units for 0.5 mm at 100 mm wide
out = _svg.clean_svg(LOGO, src_w=1024, src_h=1024, style="outline", width_mm=100, stroke_mm=0.5)
for el in shapes(out):
    assert el.get("fill") == "none" and el.get("stroke") == "#000000"
    assert abs(float(el.get("stroke-width")) - 0.5 * 1024 / 100) < 0.01
print("outline OK")

# 5. portrait aspect (576 x 1024 content inside the padded square): crop + flatten
port = _svg.clean_svg(PORTRAIT, src_w=900, src_h=1600, style="flat", width_mm=90)
root = ET.fromstring(port)
assert root.get("viewBox") == "224 0 576 1024", root.get("viewBox")
assert root.get("width") == "90mm" and root.get("height") == "160mm"
assert "url(" not in port and "Gradient" not in port and "filter" not in port
remaining = shapes(port)          # background box dropped, faint shade dropped, ellipse kept
assert len(remaining) == 1 and remaining[0].get("fill") == "#c0a080", [e.attrib for e in remaining]
print("portrait crop/flatten OK")

# 6. feature run without the isolated env → clear setup error (the Mac has none)
if not image_to_svg._python().exists():
    outd = Path("out/image2svg"); outd.mkdir(parents=True, exist_ok=True)
    src = outd / "src.png"; Image.new("RGB", (64, 64), "white").save(src)
    try:
        feat.run({"image": str(src)}, feat.coerce({}), outd)
        raise AssertionError("expected setup error")
    except RuntimeError as e:
        assert "setup_env.bat" in str(e), e
    print("missing-env error OK")

# 7. live preview: every truncation point gives None or a valid, sanitized SVG; shapes grow
for doc in (LOGO, PORTRAIT, EVIL):
    prev = 0
    for cut in range(len(doc) + 1):
        svg, n = _svg.preview_svg(doc[:cut], 1024, 1024)
        if svg is None:
            continue
        ET.fromstring(svg)
        assert "script" not in svg.lower() and "onload" not in svg.lower()
        if doc is not EVIL:
            assert n >= prev, (cut, n, prev)
            prev = n
assert _svg.preview_svg(LOGO, 1024, 1024)[1] == 3
assert _svg.preview_svg("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 9 9'><g><path d='M0 0L1 1'/><pa", 9, 9)[1] == 1
print("live preview repair OK")

# 8. end to end with a fake worker (same stdout protocol, no GPU): live previews published,
#    final artifacts written, live files cleaned up
import sys, json, textwrap, relief_progress
fake = Path("out/image2svg/fake_worker.py")
fake.write_text(textwrap.dedent(f"""
    import argparse, time
    from pathlib import Path
    ap = argparse.ArgumentParser()
    for k in ("--image", "--out", "--max-tokens", "--partial"): ap.add_argument(k)
    a = ap.parse_args()
    doc = {json.dumps(LOGO)}
    for i, cut in enumerate((120, 260, 420, len(doc)), 1):
        Path(a.partial).write_text(doc[:cut], encoding="utf-8")
        print(f"TOK {{i*40}}", flush=True); print(f"PARTIAL {{i*40}}", flush=True)
        time.sleep(0.15)
    Path(a.out).write_text("junk " + doc, encoding="utf-8")
    print("DONE 160", flush=True)
"""))
calls = []
orig_set = relief_progress.set_preview
relief_progress.set_preview = lambda url, label=None: calls.append((url, label))
os.environ["SVG_PYTHON"], os.environ["SVG_WORKER"] = sys.executable, str(fake)
image_to_svg._LivePreview.INTERVAL = 0.0
try:
    outd = Path("out/image2svg/e2e"); outd.mkdir(parents=True, exist_ok=True)
    src = outd / "src.png"; Image.new("RGB", (1024, 1024), "white").save(src)
    arts = feat.run({"image": str(src)}, feat.coerce({}), outd)
finally:
    relief_progress.set_preview = orig_set
    del os.environ["SVG_PYTHON"], os.environ["SVG_WORKER"]
live = [c for c in calls if c[0]]
assert len(live) >= 2, calls
assert all("?v=" in u and "/api/jobs/e2e/image2svg_live_" in u for u, _ in live)
assert live[-1][1].startswith("Drawing live · 3 shapes"), live[-1]
assert calls[-1] == (None, None)                                  # cleared at the end
assert set(arts) == {"svg", "svg_original"} and all(Path(v).exists() for v in arts.values())
assert not list(outd.glob("image2svg_live_*")) and not (outd / "image2svg_partial.txt").exists()
print("end-to-end with fake worker OK:", [l for _, l in live])

# 9. duplicates removed (CAM would cut them twice); faint removal is optional
dup = LOGO.replace('<g id="upward-arrow">', '<g id="upward-arrow"><path fill="#fbc11b" d="M512 229 781 720H605V640H420V720H244Z"/>')
assert len(shapes(_svg.clean_svg(dup, 1024, 1024, style="original", drop_background=False))) == 3
keep_faint = _svg.clean_svg(PORTRAIT, 900, 1600, style="flat", drop_background=False, drop_faint=False)
assert len(shapes(keep_faint)) == 3, len(shapes(keep_faint))
print("dedupe / drop_faint OK")

# 10. run that hits the length budget, and run that loops: salvaged + notice, never an error
def fake_run(body, label):
    f = Path(f"out/image2svg/fake_{label}.py")
    f.write_text(textwrap.dedent(f"""
        import argparse
        from pathlib import Path
        ap = argparse.ArgumentParser()
        for k in ("--image", "--out", "--max-tokens", "--partial"): ap.add_argument(k)
        a = ap.parse_args()
        print("LIMIT 4000", flush=True)
        {body}
        print("DONE 4000", flush=True)
    """))
    os.environ["SVG_PYTHON"], os.environ["SVG_WORKER"] = sys.executable, str(f)
    try:
        d = Path(f"out/image2svg/{label}"); d.mkdir(parents=True, exist_ok=True)
        src = d / "src.png"; Image.new("RGB", (1024, 1024), "white").save(src)
        pr = feat.coerce({"length_limit": "4000", "style": "original", "background": "keep"})
        arts = feat.run({"image": str(src)}, pr, d)
        return arts, pr.get("_notice")
    finally:
        del os.environ["SVG_PYTHON"], os.environ["SVG_WORKER"]

cut_doc = LOGO[:LOGO.index('<g id="upward-arrow">') + 30]          # stops mid-element
arts, note = fake_run(f"Path(a.out).write_text({json.dumps(cut_doc)}, encoding='utf-8')", "truncated")
assert note and "whole length budget (4,000 tokens)" in note and "Full" in note, note
assert len(shapes(Path(arts["svg"]).read_text())) == 2              # background + circle kept
loop_doc = LOGO.replace("</svg>", "") + "\n".join(['<path fill="#000" d="M1 1L9 9Z"/>'] * 30)
arts, note = fake_run(f"print('LOOP 3000', flush=True); Path(a.out).write_text({json.dumps(loop_doc)}, encoding='utf-8')", "loop")
assert note and "repeating" in note, note
assert len(shapes(Path(arts["svg"]).read_text())) == 4              # 3 real + 1 copy of the repeat
print("truncated / loop salvage OK")

# 11. background removal: relative/curved/percent/transformed backdrops, layered backdrops,
#     grey padding bars of a non-square input (outside the image) always removed
def n_shapes(svg):
    return len(shapes(svg))
W = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 2048 2048">{}</svg>'
for body, want in [
    ('<path d="m0 0h2048v2048h-2048z" fill="#fff"/><circle cx="1024" cy="1024" r="300"/>', 1),
    ('<rect width="100%" height="100%" fill="#eee"/><rect x="900" y="900" width="200" height="200"/>', 1),
    ('<g transform="translate(1024 1024)"><rect x="-1024" y="-1024" width="2048" height="2048"/></g>'
     '<path d="M0 0C700 -10 1400 10 2048 0L2048 2048L0 2048Z"/><path d="M800 800L1200 800L1200 1200Z"/>', 1),
    ('<circle cx="1024" cy="1024" r="600"/><rect x="900" y="900" width="200" height="200" fill="#fff"/>', 2),
]:
    assert n_shapes(_svg.clean_svg(W.format(body), 2048, 2048, style="original")) == want, body
bars = ('<rect width="2048" height="512" fill="#7f7f7f"/><rect y="512" width="2048" height="1024" fill="#3a5"/>'
        '<rect y="1536" width="2048" height="512" fill="#7f7f7f"/><circle cx="1024" cy="1024" r="300"/>')
assert n_shapes(_svg.clean_svg(W.format(bars), 2000, 1000, style="original")) == 1
assert n_shapes(_svg.clean_svg(W.format(bars), 2000, 1000, style="original", drop_background=False)) == 2
print("background removal OK")

# 12. Cut out subject: input is masked onto white before the worker sees it (lite backend's
#     mask is all-ones, so the image passes through unchanged)
d = Path("out/image2svg/cutout"); d.mkdir(parents=True, exist_ok=True)
seen = d / "seen.txt"
fk = d / "fake.py"
fk.write_text(textwrap.dedent(f"""
    import argparse
    from pathlib import Path
    ap = argparse.ArgumentParser()
    for k in ("--image", "--out", "--max-tokens", "--partial"): ap.add_argument(k)
    a = ap.parse_args()
    Path({json.dumps(str(seen))}).write_text(a.image)
    Path(a.out).write_text({json.dumps(LOGO)}, encoding="utf-8")
    print("DONE 10", flush=True)
"""))
os.environ["SVG_PYTHON"], os.environ["SVG_WORKER"] = sys.executable, str(fk)
try:
    src = d / "src.png"; Image.new("RGBA", (300, 200), (255, 0, 0, 255)).save(src)
    feat.run({"image": str(src)}, feat.coerce({"background": "cutout"}), d)
finally:
    del os.environ["SVG_PYTHON"], os.environ["SVG_WORKER"]
assert seen.read_text().endswith("image2svg_input.png")
assert Image.open(d / "image2svg_input.png").size == (300, 200)
print("cut out subject OK")

# 13. Cancel kills a running worker (here one that would sleep 60 s) and the run says so
import threading
fk = Path("out/image2svg/fake_slow.py")
fk.write_text("import time\nprint('LOADED', flush=True)\ntime.sleep(60)\n")
os.environ["SVG_PYTHON"], os.environ["SVG_WORKER"] = sys.executable, str(fk)
err = []
def go():
    try:
        d = Path("out/image2svg/cancel"); d.mkdir(parents=True, exist_ok=True)
        src = d / "src.png"; Image.new("RGB", (64, 64), "white").save(src)
        feat.run({"image": str(src)}, feat.coerce({}), d)
    except RuntimeError as e:
        err.append(str(e))
t = threading.Thread(target=go); t0 = time.time(); t.start()
time.sleep(1.5)
assert relief_progress.cancel() is True
t.join(20)
del os.environ["SVG_PYTHON"], os.environ["SVG_WORKER"]
assert not t.is_alive() and err == ["Cancelled."], err
assert time.time() - t0 < 15 and image_to_svg._WORKER is None
assert not relief_progress.get()["active"]
print("cancel OK")

# 14. malformed model output: drop only the bad element, keep the rest of the design
head = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><g>'
ra, cb = '<rect x="1" y="1" width="5" height="5"/>', '<circle cx="50" cy="50" r="9"/>'
for body, want in [
    ('<rect x="2" x="3" y="1" width="5" height="5"/>', 2),          # duplicate attribute
    ('<path d="M0 0 L5 5 <bad"/>', 2),                              # stray '<' in an attribute
    ('<text x="1" y="9">A&nbsp;B & C</text>', 3),                   # HTML entity, bare '&'
    ('<g><rect x="7" y="7" width="2" height="2"/></path>', 3),      # mismatched close tag
    ('<<<>>>', 2),                                                  # garbage
]:
    out = _svg.clean_svg(head + ra + body + cb + "</g></svg>", style="original", drop_background=False)
    assert len(shapes(out)) >= want, (body, out)
print("malformed output repair OK")

# 15. the worker crashes mid-design (e.g. CUDA out of memory): what it drew is kept + notice
d = Path("out/image2svg/crash"); d.mkdir(parents=True, exist_ok=True)
fk = d / "fake.py"
half = LOGO[:LOGO.index('<g id="upward-arrow">')]
fk.write_text(textwrap.dedent(f"""
    import argparse, sys
    from pathlib import Path
    ap = argparse.ArgumentParser()
    for k in ("--image", "--out", "--max-tokens", "--partial"): ap.add_argument(k)
    a = ap.parse_args()
    print("LIMIT 31000", flush=True)
    Path(a.partial).write_text({json.dumps(half)}, encoding="utf-8")
    print("TOK 6976", flush=True)
    print("ERROR OutOfMemoryError: CUDA out of memory. Tried to allocate 20.00 MiB", flush=True)
    sys.exit(1)
"""))
os.environ["SVG_PYTHON"], os.environ["SVG_WORKER"] = sys.executable, str(fk)
try:
    src = d / "src.png"; Image.new("RGB", (1024, 1024), "white").save(src)
    pr = feat.coerce({"style": "original", "background": "keep"})
    arts = feat.run({"image": str(src)}, pr, d)
finally:
    del os.environ["SVG_PYTHON"], os.environ["SVG_WORKER"]
note = pr.get("_notice") or ""
assert "stopped unexpectedly after 6,976 tokens" in note and "out of memory" in note, note
assert len(shapes(Path(arts["svg"]).read_text())) == 2                 # background + circle
print("crash salvage OK")

print("OK: image2svg")
