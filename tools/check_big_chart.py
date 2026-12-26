#!/usr/bin/env python3
"""Build a small deck with 20,000 made-up points in each chart and test that a slider moves only what depends on it.

Usage: tools/check_big_chart.py      Outputs: out/big-chart/. Run it after a change to chart.js.

A series of more than HUGE dots (chart.js) is one picture: it must be the same element after a slider that moves only a mark, and
a new one after a slider that moves the dots. A chart of HUGE dots or fewer keeps one circle a dot. A line of 20,000 points and a
list of 150,000 must draw. Every chart draws with no page error. No time is tested: it depends on the machine.
Prints one line per test, then "big chart tests: X/Y ok"; exits 1 if any fails, 2 if no browser could start ("not checked").
"""
import importlib.util, json, random, subprocess, sys
import yaml
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "plugins/viz-os/skills/deck/scripts"
OUT = ROOT / "out" / "big-chart"
spec = importlib.util.spec_from_file_location("vizos_check", SCRIPTS / "check.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def slide(title, series, marks=()):
    return {"type": "idea", "title": title, "lead": "Each dot is one gene.", "points": ["Look at the edges."],
            "controls": [{"name": "cut", "label": "cutoff", "min": 0, "max": 3, "step": .1, "value": 1}],
            "visual": {"chart": {"x": {"label": "change"}, "y": {"label": "evidence"}, "series": [series], "marks": [*marks, {"kind": "vline", "x": "cut", "label": "cutoff"}]}, "caption": "Made-up genes."}}


def deck():
    rnd = random.Random(7)
    x = [round(rnd.gauss(0, 1.2), 3) for _ in range(150_000)]
    y = [round(abs(v) * rnd.random() * 3 + rnd.random(), 3) for v in x]
    names = [{"kind": "point", "at": [x[i], y[i]], "label": f"GENE{i}"} for i in range(6)]
    data = {"x": x[:20_000], "y": y[:20_000], "few_x": x[:2000], "few_y": y[:2000], "all_x": x, "all_y": y, "t": [i / 20_000 for i in range(20_000)]}
    dots = lambda a, b: {"name": "genes", "kind": "dots", "x": a, "y": b}
    slides = [slide("Few", dots("few_x", "few_y"), names), slide("Many", dots("x", "y"), names), slide("Many by a formula", dots("x", "y * 1"), names),
              slide("Many that move", dots("x", "y * cut")), slide("All", dots("all_x", "all_y")), slide("Long line", {"name": "genes", "kind": "line", "x": "t", "y": "y"}, [{"kind": "hline", "y": 2, "label": "two"}])]
    return {"title": "Big charts", "data_file": "data.json", "slides": [{"type": "title", "title": "Big charts"}, *slides]}, data


# opens slide i, moves its slider twice, and says what the chart is made of and whether its picture stayed
LOOK = """async i => { const still = async () => { do { await new Promise(r => requestAnimationFrame(() => setTimeout(r, 0))); } while (VizOS.busy); };
  VizOS.go(i, -1); await still(); await still(); const n = VizOS.slides[i].r.node, pic = () => n.querySelector('.chart image.cloud'), a = pic();
  const href0 = a && a.getAttribute('href'); VizOS.setControl('cut', 2); await still(); VizOS.setControl('cut', 2.5); await still(); const b = pic();
  return { circles: n.querySelectorAll('.chart svg circle').length, picture: !!a && !!b, kept: !!a && a === b && a.isConnected, redrawn: !!a && !!b && href0 !== b.getAttribute('href'), line: Math.max(0, ...[...n.querySelectorAll('.chart svg path')].map(p => p.getAttribute('d').split('L').length)) }; }"""
# the shortcuts against the plain way, on random lines, clouds and boxes: does a segment touch the box, how many dots lie in it (up to 32)
PLAIN = """() => { const { cells, someSeg, segBox } = L.chartParts, R = Math.random; let same = 0;
  for (let t = 0; t < 2000; t++) { const n = 300 + Math.floor(R() * 900), pts = Array.from({ length: n }, (_, i) => [t % 2 ? R() * 1300 : i * 1300 / n, R() * (t % 3 ? 600 : 60)]);
    const x = R() * 1300, y = R() * 600, b = [x, y, x + R() * 200, y + R() * 60], touch = (p, q) => segBox(p, q, b);
    if (someSeg(pts, b, touch) === pts.some((p, i) => i > 0 && touch(pts[i - 1], p))) same++;
    if (cells(pts)(b, 0) === Math.min(32, pts.filter(p => p[0] > b[0] && p[0] < b[2] && p[1] > b[1] && p[1] < b[3]).length)) same++; }
  return same; }""".replace("L.chartParts", "VizOS.chartParts")
WANT = {"Few": lambda s: not s["picture"] and s["circles"] >= 1900, "Many": lambda s: s["picture"] and s["kept"] and s["circles"] < 50, "Many by a formula": lambda s: s["picture"] and s["kept"],
        "Many that move": lambda s: s["picture"] and not s["kept"] and s["redrawn"], "All": lambda s: s["picture"] and s["kept"], "Long line": lambda s: s["line"] >= 20_000}


def main():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("big chart tests: playwright is not installed: not checked")
        return 2
    OUT.mkdir(parents=True, exist_ok=True)
    Y, data = deck()
    (OUT / "data.json").write_text(json.dumps(data))
    (OUT / "deck.yaml").write_text(yaml.safe_dump(Y, sort_keys=False))
    html = OUT / "deck.html"
    html.unlink(missing_ok=True)
    log = subprocess.run([sys.executable, SCRIPTS / "build.py", OUT / "deck.yaml", "-o", html], capture_output=True, text=True)
    if not html.exists():
        print("big chart tests: the deck did not build:", (log.stdout + log.stderr)[-300:])
        return 1
    res = []
    with sync_playwright() as p:
        try:
            br = check.launch(p)
        except RuntimeError as e:
            print(f"big chart tests: {e}: not checked")
            return 2
        page = br.new_page(viewport={"width": 1440, "height": 900})
        thrown = []
        page.on("pageerror", lambda e: thrown.append(str(e)))
        page.goto(html.as_uri())
        page.wait_for_function("window.VizOS && VizOS.ready === true", timeout=20000)
        start = page.evaluate("VizOS.errors") + thrown
        res.append(not start)
        print(f"big chart: the deck starts with no error | {'ok' if not start else f'FAIL: {start[:2]}'}")
        same, checks = page.evaluate(PLAIN), 4000
        res.append(same == checks)
        print(f"big chart: skipping gives the plain answer | {'ok' if same == checks else f'FAIL: {checks - same} of {checks} differ'}")
        for i, (name, want) in enumerate(WANT.items(), 1):
            page.evaluate("VizOS.errors.length = 0")   # the kit lists an error once, so a second slide's copy would not show
            got = page.evaluate(LOOK, i)
            errors = page.evaluate("VizOS.errors") + thrown
            ok = want(got) and not errors
            res.append(ok)
            print(f"big chart: {name} | {'ok' if ok else f'FAIL: {got} {errors[:2]}'}")
        br.close()
    print(f"big chart tests: {sum(res)}/{len(res)} ok")
    return 0 if all(res) else 1


if __name__ == "__main__":
    sys.exit(main())
