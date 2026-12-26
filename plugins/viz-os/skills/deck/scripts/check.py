#!/usr/bin/env python3
"""Check a built viz-os deck in a real browser, on a desktop screen (1440 × 900).

Usage: check.py deck.html [--out DIR] [--slides 3,5-7] [--vendor DIR] [--all-steps] [--workers N]

For every slide and every build step it reports text that overlaps, leaves the slide, hides under the
navigation, renders too small, or overflows its box; content shrunk below 80%; formula and expression errors;
charts that did not draw; worked lines that read ≈ (their rounded numbers do not give the result shown).
It moves every slider to both ends, opens every predict answer and audits the slide again ("after the answer"),
and measures text contrast on the real pixels (labels over chart marks are where legibility fails). On a lesson it opens
each pop-up card (up to 80 a slide) and checks its text against the lightest pixel behind it (4.5 : 1). The check
runs with animations off; it then re-fits every slide with them on and reports any slide a viewer would see
shrunk differently.
Contact sheet: <out>/desktop.png. Every visible line that holds a digit, per slide (all steps
shown, answers open): <out>/numbers.txt, to check the deck's numbers against an independent recompute.
Exit 0 = clean, 1 = warnings, 2 = could not run (say "not checked").
The slides are shared out over a few browsers at once (--workers, or $VIZOS_CHECK_WORKERS; by default up to 4 for a page of
6 slides or more, fewer on a small machine or while other checks run); 1 checks them one after another. The findings are the same either way.
--vendor DIR serves cdnjs and Google Fonts files from DIR (offline machines): DIR/katex/katex.min.js etc.
"""
import argparse, base64, io, json, os, re, subprocess, sys, tempfile
from pathlib import Path

VIEW = (1440, 900)   # a laptop screen; the kit's portrait (phone) layout is not checked
HIDE_TEXT = ("/*hide-text*/ :root body .slide.on, :root body .slide.on * { color: transparent !important; -webkit-text-fill-color: transparent !important; caret-color: transparent !important; text-decoration-color: transparent !important; }"
             " .slide.on svg text { fill: transparent !important; } .slide.on mark.hi { background: none !important; }")
# the visible lines with a digit on slide i (KaTeX keeps a hidden MathML copy of each formula: leave it out)
NUMBERS = """(i) => { const n = VizOS.slides[i].r.node, st = document.createElement('style'), seen = new Set();
  st.textContent = '.katex-mathml{display:none!important}'; document.head.appendChild(st);
  const ticks = [...n.querySelectorAll('svg text')].map(e => e.textContent).filter(x => /\\d/.test(x)).join(' · ');
  const t = n.innerText + (ticks ? '\\nchart: ' + ticks : ''); st.remove();
  return t.split('\\n').map(x => x.replace(/\\s+/g, ' ').trim()).filter(x => /\\d/.test(x) && x.length > 1 && !seen.has(x) && seen.add(x)); }"""


def launch(p):
    sandbox_args = ["--no-sandbox", "--disable-dev-shm-usage"]
    attempts = [
        {},
        {"args": sandbox_args},
        {"channel": "chrome"},
        {"channel": "chrome", "args": sandbox_args},
    ]
    seen = set()
    for raw in (
        os.environ.get("VIZOS_CHROMIUM"),
        os.environ.get("CHROME_PATH"),
        os.environ.get("INKPRESS_CHROME"),
        "/opt/pw-browsers/chromium",
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "/snap/bin/chromium",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    ):
        if raw and raw not in seen and Path(raw).exists():
            seen.add(raw)
            attempts.append({"executable_path": raw})
            attempts.append({"executable_path": raw, "args": sandbox_args})
    errs = []
    for kw in attempts:
        try:
            return p.chromium.launch(**kw)
        except Exception as e:  # try the next way to find a browser
            errs.append(str(e).splitlines()[0])
    raise RuntimeError("no Chromium found: run `playwright install chromium` (" + " | ".join(errs) + ")")


def vendor_route(vdir):
    vdir = Path(vdir)
    def handler(route):
        url = route.request.url
        m = re.search(r"/KaTeX/[\d.]+/(.+)$", url)
        f = vdir / "katex" / m.group(1) if m else None
        if f and f.exists():
            ct = {"js": "application/javascript", "css": "text/css", "woff2": "font/woff2", "woff": "font/woff", "ttf": "font/ttf"}.get(f.suffix[1:], "application/octet-stream")
            return route.fulfill(path=str(f), content_type=ct)
        return route.abort()
    return handler


# The page draws in animation frames, 1/60 s apart; the measured page has its animations off, so nothing in it needs that pause.
# There a frame callback runs as soon as the page is free, in the same order. RUN of them in a row at most, so a page that asks for
# frames without end falls back to the real pace. __still() starts a new count; __frame() is a real frame, for what waits on the browser's own drawing.
RUN = 24
QUICK_FRAMES = """(() => { const raf = window.requestAnimationFrame.bind(window), ch = new MessageChannel();
  let q = [], id = 0, left = %d;
  const run = () => { const now = performance.now(), fs = q; q = []; fs.forEach(x => { if (x.off) return; try { x.f(now); } catch (e) { reportError(e); } }); };
  ch.port1.onmessage = run;
  window.requestAnimationFrame = f => { const x = { id: ++id, f }; q.push(x); if (q.length === 1) { if (left > 0) { left--; ch.port2.postMessage(0); } else raf(run); } return x.id; };
  window.cancelAnimationFrame = n => q.forEach(x => { if (x.id === n) x.off = true; });
  window.__still = () => { left = %d; };
  window.__frame = () => new Promise(r => { const t = setTimeout(r, 250); raf(() => { clearTimeout(t); r(); }); }); })()""" % (RUN, RUN)
# Wait for the page itself, not for a fixed time: FRAMES frames in a row in which no layout is queued, the fonts and the slide's
# pictures are in, no animation runs and the slide has not moved. A frame that never comes (a hidden window) counts after 250 ms.
FRAMES = 3
STILL = """async ([frames, moving]) => {
  const frame = () => new Promise(r => { const t = setTimeout(r, 250); requestAnimationFrame(() => { clearTimeout(t); r(); }); });
  window.__still && window.__still();
  const t0 = performance.now(); let good = 0, was = '';
  while (good < frames) {
    if (performance.now() - t0 > 6000) return false;
    await frame();
    const V = window.VizOS, n = V && V.slides[V.i] && V.slides[V.i].r.node, r = n && n.getBoundingClientRect(), at = r ? [r.x, r.y, r.width, r.height, V.slides[V.i].zoom].join() : '';
    const ok = V && V.busy === 0 && (!document.fonts || document.fonts.status === 'loaded') && (!n || [...n.querySelectorAll('img')].every(m => m.complete))
      && (moving || at === was && !document.getAnimations().some(a => a.playState === 'running' && a.effect && a.effect.getComputedTiming().endTime !== Infinity));
    was = at; good = ok ? good + 1 : 0;
  }
  return true; }"""


def settle(page, frames=FRAMES, moving=False):
    """Wait until the deck has finished laying out the current slide (labels, fit, redraw).
    A font that finishes loading (KaTeX loads its fonts per glyph style) starts a fresh layout, so the wait asks for
    several still frames in a row. moving=True: do not wait for animations to end (the viewer's pass)."""
    page.evaluate(STILL, [frames, moving])


def parse_slides(spec, n):
    if not spec:
        return list(range(n))
    out = set()
    for part in spec.split(","):
        a, _, b = part.partition("-")
        out.update(range(int(a) - 1, int(b or a)))
    return sorted(i for i in out if 0 <= i < n)


CH = [v / 255 / 12.92 if v / 255 <= .04045 else ((v / 255 + .055) / 1.055) ** 2.4 for v in range(256)]   # sRGB level -> linear light


def lum(c):
    r, g, b = c
    return .2126 * CH[r] + .7152 * CH[g] + .0722 * CH[b]


def contrast_issues(png, bgpng, boxes, dpr):
    """Contrast of each text against the pixels around its letters: bgpng is the same frame with all text made transparent.
    The letters are where the two frames differ; the background is read in the pixels touching them, so a cell
    border or a chart line that passes near the text without touching it does not count."""
    try:
        from PIL import Image, ImageChops, ImageFilter
    except ImportError:
        return None
    fgim, im = Image.open(png).convert("RGB"), Image.open(bgpng).convert("RGB")
    W, H = im.size
    out = []
    for b in boxes:
        m = re.match(r"rgba?\((\d+),\s*(\d+),\s*(\d+)", b["color"])
        if not m:
            continue
        fg = tuple(int(x) for x in m.groups())
        lf, ratio = lum(fg), None
        for rx, ry, rw, rh in b.get("rects") or [[b["x"], b["y"], b["w"], b["h"]]]:   # each line of the text on its own
            x0, y0, x1, y1 = [int(round(v * dpr)) for v in (rx, ry, rx + rw, ry + rh)]
            x0, y0, x1, y1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
            if x1 - x0 < 3 or y1 - y0 < 3:
                continue
            back, front = im.crop((x0, y0, x1, y1)), fgim.crop((x0, y0, x1, y1))
            near = ImageChops.difference(front, back).convert("L").point(lambda v: 255 if v > 24 else 0).filter(ImageFilter.MaxFilter(3)).load()
            bpx = back.load()
            pts = [bpx[x, y] for x in range(back.width) for y in range(back.height) if near[x, y]]
            if len(pts) < 6:   # no letters found (text the colour of its background): judge the whole box
                pts = [bpx[x, y] for x in range(0, back.width, 2) for y in range(0, back.height, 2)]
            if len(pts) < 6:
                continue
            pts.sort(key=lambda c: abs(lum(c) - lf))
            bg = pts[int(len(pts) * .08)]        # the 8% of background most like the text colour: the worst patch, not the average
            lb = lum(bg)
            r = (max(lf, lb) + .05) / (min(lf, lb) + .05)
            ratio = r if ratio is None else min(ratio, r)
        if ratio is None:
            continue
        need = 3.0 if b["size"] >= 24 or (b["size"] >= 18.6 and b["weight"] >= 650) else 4.5   # WCAG large text: 18pt, or 14pt bold
        if ratio < need:
            out.append((ratio, need, b["text"]))
    return out


# a board's pop-up cards (class kit, `.vt` terms): every card's text against the lightest pixel behind it. The card hangs off <body>,
# so the slide pass above never sees it. Colours go through a canvas, since a colour-mix computes to oklab(), not rgb()
CARD_MAX = 80   # cards measured per slide, in page order (a cap against a runaway page)
CARD_TERMS = """(i) => { const n = VizOS.slides[i].r.node;
  return [...n.querySelectorAll('.vt')].filter(e => !e.closest('[data-step]:not(.shown)') && e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden').length; }"""
CARD_OPEN = """([i, j]) => { const n = VizOS.slides[i].r.node, e = [...n.querySelectorAll('.vt')].filter(e => !e.closest('[data-step]:not(.shown)') && e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden')[j];
  if (!e) return false; const k0 = document.querySelector('.vpop.on'); if (k0) document.body.click();
  e.scrollIntoView({ block: 'center' }); e.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, view: window })); return true; }"""
CARD_PARTS = """() => { const k = document.querySelector('.vpop.on'); if (!k) return null;
  const cv = document.createElement('canvas'); cv.width = cv.height = 1; const g = cv.getContext('2d', { willReadFrequently: true });
  const rgb = c => { g.fillStyle = '#010203'; g.fillStyle = c; if (g.fillStyle === '#010203') return null; g.clearRect(0, 0, 1, 1); g.fillRect(0, 0, 1, 1); return [...g.getImageData(0, 0, 1, 1).data].slice(0, 3); };
  const r = k.getBoundingClientRect(), rg = document.createRange(), w = document.createTreeWalker(k, NodeFilter.SHOW_TEXT), out = [];
  while (w.nextNode()) { const t = w.currentNode, p = t.parentElement; if (!t.textContent.trim() || p.closest('.katex-mathml, .nt, svg')) continue;
    rg.selectNodeContents(t); const c = getComputedStyle(p).color;
    out.push({ text: t.textContent.trim(), color: c, rgb: rgb(c), rects: [...rg.getClientRects()].filter(q => q.width && q.height).map(q => [q.x, q.y, q.width, q.height]) }); }
  const nm = k.querySelector('.ttl b'); return { name: nm ? nm.textContent.trim() : '', card: [r.x, r.y, r.width, r.height], parts: out }; }"""
CARD_BARE = "/*card-bare*/ .vpop.on, .vpop.on * { color: transparent !important; -webkit-text-fill-color: transparent !important; } .vpop.on svg, .vpop.on .katex { visibility: hidden !important; }"


CARD_HIDE = "css => { const st = document.createElement('style'); st.textContent = css; document.head.appendChild(st); }"
REAL_FRAME = "window.__frame ? window.__frame() : new Promise(r => requestAnimationFrame(r))"


def grab(cdp, clip):
    """A picture of part of the window, as PNG bytes: page.screenshot's pixels without its set-up on every call."""
    v = cdp.send("Page.getLayoutMetrics")["cssVisualViewport"]
    at = {**clip, "x": clip["x"] + v["pageX"], "y": clip["y"] + v["pageY"], "scale": 1}
    return base64.b64decode(cdp.send("Page.captureScreenshot", {"format": "png", "clip": at, "optimizeForSpeed": True})["data"])


def wcag(rgb_a, rgb_b):
    a, b = lum(rgb_a), lum(rgb_b)
    return (max(a, b) + .05) / (min(a, b) + .05)


def card_contrast(page, i, need=4.5, cap=CARD_MAX, shot=None):
    """Open each pop-up card on slide i in turn and hide only its text: every text line must reach `need` against the
    lightest pixel behind it (the busiest background the glass lets through). Returns (cards measured, problems, worst),
    worst = (ratio, card name, text). `shot(j, parts)` is called with each card open, for pictures."""
    try:
        from PIL import Image
    except ImportError:
        return 0, [], None
    n, done, bad, worst = page.evaluate(CARD_TERMS, i), 0, [], None
    cdp = page.context.new_cdp_session(page)
    for j in range(min(n, cap)):
        if not page.evaluate(CARD_OPEN, [i, j]):
            continue
        settle(page)
        page.evaluate(REAL_FRAME)   # a scroll reaches the page with the browser's next frame, and may move the card
        pr = page.evaluate(CARD_PARTS)
        if not pr or not pr["parts"]:
            continue
        if shot:
            shot(j, pr)
        page.evaluate(CARD_HIDE, CARD_BARE)
        x, y, w, h = pr["card"]
        X, Y = max(0, int(x)), max(0, int(y))
        clip = {"x": X, "y": Y, "width": max(1, min(int(x + w + 1), page.viewport_size["width"]) - X), "height": max(1, min(int(y + h + 1), page.viewport_size["height"]) - Y)}
        bg = Image.open(io.BytesIO(grab(cdp, clip))).convert("RGB")
        s = bg.width / clip["width"]   # device pixels per CSS pixel
        page.evaluate("document.querySelectorAll('style').forEach(s => { if (s.textContent.startsWith('/*card-bare*/')) s.remove(); })")
        done += 1
        for part in pr["parts"]:
            if part["rgb"] is None:
                bad.append((0, pr["name"], part["text"], f'colour {part["color"]} could not be read'))
                continue
            for rx, ry, rw, rh in part["rects"]:
                x0, y0 = max(0, int((rx - X) * s)), max(0, int((ry - Y) * s))
                x1, y1 = min(bg.width, int((rx + rw - X) * s + .999)), min(bg.height, int((ry + rh - Y) * s + .999))
                if x1 - x0 < 2 or y1 - y0 < 2:
                    continue
                cols = set(bg.crop((x0, y0, x1, y1)).getdata())
                r = min(wcag(part["rgb"], c) for c in cols)
                if worst is None or r < worst[0]:
                    worst = (r, pr["name"], part["text"])
                if r < need:
                    bad.append((r, pr["name"], part["text"], None))
    cdp.detach()
    if page.evaluate("!!document.querySelector('.vpop.on')"):
        page.evaluate("document.body.click()")
    return done, bad, worst


def sheet(page, shots, path, cols, w, h, tall=False):
    rows = (len(shots) + cols - 1) // cols
    top, high = (";vertical-align:top", "auto") if tall else ("", f"{h}px")   # a sketch page's sheets keep their own height
    imgs = "".join(f'<figure style="margin:6px;display:inline-block;position:relative{top}"><img src="{Path(f).as_uri()}" style="width:{w}px;height:{high};display:block;border-radius:8px">'
                   f'<figcaption style="position:absolute;left:8px;top:6px;font:600 15px system-ui;color:#fff;background:rgba(0,0,0,.55);padding:2px 8px;border-radius:6px">{lab}</figcaption></figure>'
                   for f, lab in shots)
    tmp = Path(path).with_suffix(".tmp.html")
    tmp.write_text(f'<body style="margin:0;background:#0a0f2e;width:{cols * (w + 12)}px">{imgs}</body>')
    page.set_viewport_size({"width": cols * (w + 12), "height": rows * (h + 12)})
    page.goto(tmp.as_uri())
    page.evaluate("Promise.all([...document.images].map(m => m.decode().catch(() => 0)))")
    page.screenshot(path=str(path), full_page=True)
    tmp.unlink()


ZOOM = "(VizOS.slides[VizOS.i].zoom || 1)"
# a board figure's frame (class lessons): the content's box (its legend and drawing) against the frame. The top needs AIR_TOP px
# under the frame's line; the air under the content, counting the empty band under a lone figure beside a taller text column
# (within the pin), may exceed the air above by at most BAND px. Measured on the page, so it judges any kit
AIR_TOP, BAND = 16, 24
FRAME_AIR = """([top, band]) => { const n = VizOS.slides[VizOS.i].r.node, out = [], b0 = n.querySelector('.body.board'), pin = Math.min(820, innerHeight - 49, b0 ? innerHeight - (b0.getBoundingClientRect().top - n.getBoundingClientRect().top) - 12 : 1e9);   // as the kit sizes: the pin, and the room with the scene head in view
  n.querySelectorAll('.board .fg .fr').forEach(f => { if (!f.offsetHeight) return; const F = f.getBoundingClientRect(), kids = [...f.children].filter(e => e.getBoundingClientRect().height > 0 && getComputedStyle(e).position !== 'absolute');   // an svg has no offsetHeight
    if (!kids.length) return; const c0 = Math.min(...kids.map(e => e.getBoundingClientRect().top)), c1 = Math.max(...kids.map(e => e.getBoundingClientRect().bottom));
    const fb = f.closest('.fb.beside'), ff = f.closest('.ffig'), side = fb && fb.querySelector(':scope > .fside'), lone = side && ff && ff.querySelectorAll('.fr').length === 1;
    const under = lone ? Math.max(0, Math.min(side.offsetHeight, pin) - ff.offsetHeight) : 0, up = Math.round(c0 - F.top), down = Math.round(F.bottom - c1 + under);
    const kind = (f.className.match(/\\b(plane|space|chance|beads|fork|recorder|wheel|pileup|chart|units|image|dist|parts|ops)\\b/) || ['figure'])[0];
    if (up < top) out.push(`a ${kind} frame is cramped at the top: its content starts ${up} px under the frame's line (needs ${top})`);
    if (down - up > band) out.push(`a ${kind} frame has an empty band: ${down} px under its content against ${up} px above (at most ${band} px more)`); });
  // parts that stand side by side end on one baseline: a chance figure's groups, figures in a row, the two sides of a compare
  const bot = e => Math.round(e.getBoundingClientRect().bottom), uneven = (es, what) => { const b = es.filter(e => e.getBoundingClientRect().height > 0).map(bot); if (b.length > 1 && Math.max(...b) - Math.min(...b) > 2) out.push(`${what} do not end on one baseline: bottoms ${b.join(', ')} px`); };
  n.querySelectorAll('.bi.chance svg').forEach(s => uneven([...s.querySelectorAll('rect.chit')].filter(r => r.parentNode.querySelectorAll(':scope > :is(rect, path):not(.chit)').length >= 4), "a chance figure's groups"));
  n.querySelectorAll('.fb.many > .ffig').forEach(r => uneven([...r.children].filter(e => e.matches('.fg')), 'figures in one row'));
  n.querySelectorAll('.bcmp').forEach(c => uneven([...c.querySelectorAll(':scope > .side > .vis')], "the two sides' figures"));
  return out; }"""
PAGE_MAX = 1_000_000


def check_slides(br, deck, out, args, mine=None):
    """Check the slides in `mine` (all of them when None) in one browser. Returns what it found as plain data:
    head (the page's own problems), slides {i: {report, nums, shot, cards...}}, live, errors and console."""
    head, found, live_report = [], {}, []
    W, H = VIEW
    ctx = br.new_context(viewport={"width": W, "height": H}, device_scale_factor=1)
    if args.vendor:
        ctx.route(re.compile(r"https://cdnjs\.cloudflare\.com/.*"), vendor_route(args.vendor))
    page = ctx.new_page()
    page.add_init_script(QUICK_FRAMES)   # this page only: the viewer's pass below keeps real frames
    console = []
    page.on("console", lambda m: console.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: console.append(str(e)))
    page.goto(deck.as_uri() + "?check")
    try:
        page.wait_for_function("window.VizOS && VizOS.ready === true", timeout=20000)
    except Exception:
        head.append((0, "deck did not start: " + " | ".join(console[:3])))
        ctx.close()
        return {"started": False, "head": head}
    settle(page)
    booted = len(console)
    if not page.evaluate("!!window.katex") and page.evaluate("document.querySelectorAll('.tex-fallback').length"):
        head.append((0, "KaTeX did not load: formulas show as plain text (offline? use --vendor or --katex-dir)"))
    info = page.evaluate("VizOS.info()")
    boot_errors, zooms = len(page.evaluate("VizOS.errors")), {}
    for i in parse_slides(args.slides, info["n"]):
        if mine is not None and i not in mine:   # another browser's slide. On a page, still leave it as a visit does (every step shown),
            if info.get("page"):                 # so the slides below sit at the same place, to the fraction of a pixel
                page.evaluate(f"VizOS.go({i},-1)")
                settle(page)
            continue
        report = []
        got = found[i] = {"report": report, "cards": 0, "terms": 0, "worst": None}
        s = info["slides"][i]
        lo = 1 if s["steps"] > 0 else 0
        steps = range(lo, s["steps"] + 1) if args.all_steps or True else [s["steps"]]
        for k in steps:
            page.evaluate(f"VizOS.go({i},{k})")
            settle(page)
            for w in page.evaluate("VizOS.audit()"):
                report.append((i + 1, w if k == s["steps"] or s["steps"] <= 1 else f"step {k}: {w}"))
        if info.get("page"):   # every step shown, every answer open: the frames as the figure was sized for them
            for w in page.evaluate(FRAME_AIR, [AIR_TOP, BAND]):
                report.append((i + 1, w))
        for c in s["controls"]:
            if c["min"] is None or c["max"] is None:   # a control with no range is a lint error already
                continue
            for v in (c["min"], c["max"]):
                page.evaluate(f"VizOS.setControl({json.dumps(c['name'])},{v})")
                settle(page)
                for w in page.evaluate("VizOS.audit()"):
                    report.append((i + 1, f"{c['name']}={v}: {w}"))
            page.evaluate(f"VizOS.setControl({json.dumps(c['name'])},{c['value'] if c['value'] is not None else c['min']})")
        if s["predict"]:
            page.evaluate("VizOS.reveal()")
            settle(page)
            for w in page.evaluate("VizOS.audit()"):
                report.append((i + 1, f"after the answer: {w}"))
        page.evaluate(f"VizOS.go({i},-1)")
        if s["predict"]:
            page.evaluate("VizOS.reveal()")
        settle(page)
        zooms[i] = page.evaluate(ZOOM)
        got["nums"] = f"slide {i + 1}: " + " | ".join(page.evaluate(NUMBERS, i))
        f = out / f"desktop-{i + 1:02d}.png"
        if info.get("page"):   # a sheet can be taller than the screen: open the window to fit it, so all its text is seen and measured
            page.set_viewport_size({"width": W, "height": max(H, page.evaluate("VizOS.sheetHeight()"))})
            page.evaluate(f"VizOS.go({i},-1)")
            settle(page)
        page.screenshot(path=str(f))
        boxes = page.evaluate("VizOS.textBoxes()")
        bgf = out / f".bg-{i + 1:02d}.png"
        page.add_style_tag(content=HIDE_TEXT)
        settle(page, 2)
        page.screenshot(path=str(bgf))
        page.evaluate("document.querySelectorAll('style[data-hide]').forEach(s => s.remove()); document.querySelectorAll('style').forEach(s => { if (s.textContent.startsWith('/*hide-text*/')) s.remove(); })")
        bad = contrast_issues(f, bgf, boxes, 1)
        bgf.unlink(missing_ok=True)
        if info.get("page"):
            page.set_viewport_size({"width": W, "height": H})
            settle(page)
        if bad is None and i == 0:
            report.append((0, "contrast not checked (pip install pillow)"))
        for ratio, need, text in sorted(bad or [])[:3]:
            report.append((i + 1, f'low contrast {ratio:.1f}:1 (needs {need:g}) on "{text}"'))
        if page.evaluate(CARD_TERMS, i):   # a board's pop-up cards (decks and sketch pages have none)
            done, cbad, cw = card_contrast(page, i)
            found_now = page.evaluate(CARD_TERMS, i)
            got.update(cards=done, terms=found_now, worst=cw)
            for ratio, name, text, why in sorted(cbad, key=lambda b: b[0])[:3]:
                report.append((i + 1, f'pop-up card "{name}": {why} on "{text}"' if why else f'pop-up card "{name}": low contrast {ratio:.1f}:1 (needs 4.5) on "{text}" over the lightest pixel behind it'))
            if done < min(found_now, CARD_MAX):
                report.append((i + 1, f"pop-up cards: {min(found_now, CARD_MAX) - done} of the slide's terms opened no card to measure"))
    # a viewer has animations on: each slide must fit the same way it did here
    live = ctx.new_page()
    live.goto(deck.as_uri())
    try:
        live.wait_for_function("window.VizOS && VizOS.ready === true", timeout=20000)
        for i, z in zooms.items():
            live.evaluate(f"VizOS.go({i},-1)")
            if info["slides"][i]["predict"]:
                live.evaluate("VizOS.reveal()")
            settle(live, moving=True)
            zl = live.evaluate(ZOOM)
            if abs(zl - z) > .02:
                live_report.append((i + 1, f"with animations on, the slide fits at {zl:.0%}, not {z:.0%}: its fit depends on timing (kit bug)"))
    except Exception as e:
        live_report.append((0, f"could not re-fit with animations on: {str(e).splitlines()[0]}"))
    live.close()
    errs = page.evaluate("VizOS.errors")
    ctx.close()
    return {"started": True, "head": head, "slides": found, "live": live_report, "page": bool(info.get("page")),
            "errors": [errs[:boot_errors], errs[boot_errors:]], "console": [console[:booted], console[booted:]]}


# ---------- sharing the slides out ----------
EXTRA, MIN_SLIDES = 3, 6   # browsers beyond each check's own, for the whole machine; a shorter page is as fast with one


def extra_slots(asked, slides):
    """How many browsers to add to the first, with the open files that hold their places (closing one frees it, and so does a crash).
    An asked number is taken as it is. Otherwise all checks on the machine share EXTRA places, so ten checks at once do not start forty browsers."""
    if asked:
        return min(asked, slides) - 1, []
    if slides < MIN_SLIDES:
        return 0, []
    try:
        import fcntl
        gb = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30
    except (ImportError, AttributeError, ValueError, OSError):   # Windows: no lock to share by
        return 0, []
    held = []
    for k in range(min(EXTRA, (os.cpu_count() or 2) // 2 - 1, int(gb // 3) - 1)):   # 2 cores and 3 GB for each browser
        try:
            f = open(Path(tempfile.gettempdir()) / f"vizos-check-{os.getuid()}-{k}.slot", "w")
        except OSError:
            continue
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            held.append(f)
        except OSError:
            f.close()
    return len(held), held


def shares(deck, args):
    """The slides each browser checks, balanced by how much each slide holds, and the places held for the extra browsers.
    One share, of everything, when the page cannot be read."""
    m = re.search(r'<script[^>]*id="vizos-deck"[^>]*>(.*?)</script>', deck.read_text(encoding="utf-8"), re.S)
    try:
        slides = json.loads(m.group(1))["slides"]
    except (AttributeError, KeyError, TypeError, ValueError):
        return [None], []
    want = parse_slides(args.slides, len(slides))
    extra, held = extra_slots(args.workers, len(want))
    if extra < 1:
        return [None], held
    out = [[0, []] for _ in range(extra + 1)]
    for i in sorted(want, key=lambda i: (-len(json.dumps(slides[i])), i)):
        s = min(out, key=lambda s: s[0])
        s[0] += len(json.dumps(slides[i])) + 400   # every slide costs something, however little it says
        s[1].append(i)
    return [sorted(s[1]) for s in out], held


def check_deck(br, deck, out, args, report):
    (mine, *others), held = shares(deck, args)
    kids = []
    with tempfile.TemporaryDirectory() as tmp:
        try:
            for k, sh in enumerate(others):
                f = Path(tmp) / f"{k}.json"
                cmd = [sys.executable, str(Path(__file__).resolve()), str(deck), "--out", str(out), "--part", ",".join(map(str, sh)), "--part-to", str(f)]
                cmd += (["--slides", args.slides] if args.slides else []) + (["--vendor", args.vendor] if args.vendor else [])
                kids.append((sh, f, subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)))
            parts = [check_slides(br, deck, out, args, mine)]
            if not parts[0]["started"]:
                report += parts[0]["head"]
                return
            for sh, f, kid in kids:
                kid.wait()
                r = json.loads(f.read_text()) if kid.returncode == 0 and f.exists() else {"started": False}
                if r["started"]:
                    r["slides"] = {int(i): v for i, v in r["slides"].items()}
                else:   # that browser died: check its slides here
                    r = check_slides(br, deck, out, args, sh)
                if not r["started"]:
                    report += r["head"]
                    return
                parts.append(r)
        finally:
            for _, _, kid in kids:
                if kid.poll() is None:
                    kid.kill()
            for f in held:
                f.close()
    slides = dict(sorted((i, v) for r in parts for i, v in r["slides"].items()))
    report += parts[0]["head"] + [tuple(x) for v in slides.values() for x in v["report"]]
    report += sorted((tuple(x) for r in parts for x in r["live"]), key=lambda x: x[0])
    # what the page said while it loaded, every browser heard: count it once
    for e in parts[0]["errors"][0] + [e for r in parts for e in r["errors"][1]]:
        report.append((0, "error: " + e))
    for c in (parts[0]["console"][0] + [c for r in parts for c in r["console"][1]])[:5]:
        if "favicon" not in c and "net::ERR" not in c:
            report.append((0, "console: " + c[:160]))
    cards, worst = sum(v["cards"] for v in slides.values()), [v["worst"] for v in slides.values() if v["worst"]]
    if cards:
        w = min(worst, key=lambda w: w[0]) if worst else None
        print(f"cards: {cards} of {sum(v['terms'] for v in slides.values())} pop-up cards measured (at most {CARD_MAX} a slide), every text line against the lightest pixel behind it"
              + (f"; lowest {w[0]:.2f}:1 on \"{w[2]}\" (card \"{w[1]}\")" if w else ""))
    if slides:
        (out / "numbers.txt").write_text("\n".join(v["nums"] for v in slides.values()) + "\n")
        page = br.new_page(viewport={"width": VIEW[0], "height": VIEW[1]}, device_scale_factor=1)
        sheet(page, [(out / f"desktop-{i + 1:02d}.png", f"{i + 1}") for i in slides], out / "desktop.png", 3, 480, 270, tall=parts[0]["page"])
        page.close()
    size = deck.stat().st_size
    if parts[0]["page"] and size > PAGE_MAX and "<img" not in deck.read_text(encoding="utf-8"):
        report.append((0, f"the page is {size / 1e6:.2f} MB (≤ {PAGE_MAX / 1e6:g} MB with no picture)"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("deck")
    ap.add_argument("--out")
    ap.add_argument("--slides", help="e.g. 3,5-7 (1-based)")
    ap.add_argument("--vendor", default=os.environ.get("VIZOS_VENDOR"))
    ap.add_argument("--all-steps", action="store_true", help="also screenshot every step (slower)")
    ap.add_argument("--workers", type=int, default=int(os.environ.get("VIZOS_CHECK_WORKERS") or 0), help="browsers to run at once (default: up to 4)")
    ap.add_argument("--part", help=argparse.SUPPRESS)      # one browser's share of the slides (0-based), and where to write what it found
    ap.add_argument("--part-to", help=argparse.SUPPRESS)
    args = ap.parse_args()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("check: playwright is not installed (pip install playwright && playwright install chromium): not checked")
        return 2
    deck = Path(args.deck).resolve()
    out = Path(args.out or deck.parent / "snaps").resolve()
    out.mkdir(parents=True, exist_ok=True)
    if args.part:
        with sync_playwright() as p:
            br = launch(p)
            Path(args.part_to).write_text(json.dumps(check_slides(br, deck, out, args, {int(i) for i in args.part.split(",")})))
            br.close()
        return 0
    for f in [*out.glob("*.png"), out / "numbers.txt"]:
        f.unlink(missing_ok=True)
    report = []
    with sync_playwright() as p:
        try:
            br = launch(p)
        except RuntimeError as e:
            print(f"check: {e}: not checked")
            return 2
        check_deck(br, deck, out, args, report)
        br.close()
    seen, lines = set(), []
    for i, msg in report:
        key = (i, re.sub(r"^step \d+: ", "", msg))
        if key in seen:
            continue
        seen.add(key)
        lines.append(f"WARN slide {i}: {msg}" if i else f"WARN {msg}")
    for ln in lines[:45]:
        print(ln)
    if len(lines) > 45:
        print(f"WARN ... and {len(lines) - 45} more")
    nf = out / "numbers.txt"
    print(f"check: {len(lines)} warnings · sheet: {out / 'desktop.png'}" + (f" · numbers: {nf}" if nf.exists() else ""))
    return 1 if lines else 0


if __name__ == "__main__":
    sys.exit(main())
