#!/usr/bin/env python3
"""Open one built lesson, deck and sketch page with the font and KaTeX hosts silent, refusing or late, and test that the page still reads.

Usage: tools/check_network.py      Run it after the examples are built, when a change touches how a page starts or loads KaTeX or fonts.

In each case the page must be ready within LIMIT ms and show its scenes with no page error. While KaTeX is out, no waiting formula may show raw TeX.
When KaTeX comes late, every formula must turn real, and the reader's scene, steps and sliders must stay as they were.
Prints one line per test, then "network tests: X/Y ok"; exits 1 if any fails, 2 if no browser could start ("not checked").
"""
import importlib.util, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ROOT / "plugins/viz-os/skills"
PAGES = {"lesson": "class/examples/pca-2-how/lesson.html", "deck": "deck/examples/mageck-rra/deck.html", "sketch page": "sketch/examples/pca-what/page.html"}
LIMIT = 3000   # the kit waits 600 ms; the rest is room for a busy machine. A page that waits for a silent host never gets here
spec = importlib.util.spec_from_file_location("vizos_check", SKILLS / "deck/scripts/check.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

WEB, KATEX = re.compile("^https?://"), re.compile("^https?://.*KaTeX")
READY = "window.VizOS && VizOS.ready === true"
WAITING = "[...document.querySelectorAll('.tex-fallback')].map(e => e.textContent)"
RAW = re.compile(r"\\|htmlClass|mkern|begin\{|dfrac")
# formulas as the kit and authors write them, and the plain text they must give while KaTeX is out
PLAIN = [(r"{\dfrac{a}{b}}^{2}", "(a/b)²"), (r"{e^{n}}^{2}", "(eⁿ)²"), (r"\frac{1}{n(n-1)}", "1/(n(n-1))"), (r"{n(n-1)}^{2}", "(n(n-1))²"), (r"\frac{1}{n}\sum_{i} x_{i}", "1/n Σᵢ xᵢ"),
         (r"\max_i\frac{a}{b}", "maxᵢ a/b"), (r"\text{mean}\frac{a}{b}", "mean a/b"), (r"\log_{10}\frac{a}{b}", "log₁₀(a/b)"), (r"\dfrac{a}{b}\,\dfrac{c}{d}", "a/b · c/d"), (r"2\frac{1}{3}", "2 · 1/3"),
         (r"\dfrac{x_{1}-\mu}{\dfrac{s}{\sqrt{n}}}", "(x₁-μ)/(s/√(n))"), (r"\left[\begin{array}{rr}\frac{1}{2} & 3 \\ -4 & 5 \end{array}\right]", "[1/2  3; -4  5]"),
         (r"2^{\text{intercept}}\mu^{\text{slope}}", "2^intercept μ^slope"), (r"e^{x^2}", "e^(x²)"), (r"\sqrt[3", "³√()")]
MOVE = """() => { const V = VizOS; const i = V.slides.findIndex(s => (s.s.controls || []).length); V.go(Math.max(i, 1), -1);
  V.slides.forEach(sl => (sl.s.controls || []).forEach(c => { if (sl.ctx.ctl[c.name]) sl.ctx.ctl[c.name](c.max); })); }"""
STATE = "JSON.stringify([VizOS.i, VizOS.slides.map(s => [s.k, (s.s.controls || []).map(c => s.ctx.scope[c.name]), (s.r.stages || []).map(S => S.i)])])"


def start(ctx, page, route):
    pg = ctx.new_page()
    pg.route(*route)
    pg.goto((SKILLS / PAGES[page]).as_uri(), wait_until="commit")
    try:
        pg.wait_for_function(READY, timeout=LIMIT)
    except Exception:
        return pg, f"not ready in {LIMIT} ms"
    pg.wait_for_timeout(200)
    raw = [t for t in pg.evaluate(WAITING) if RAW.search(t)]
    errors = pg.evaluate("VizOS.errors")
    return pg, f"raw TeX: {raw[:2]}" if raw else f"page errors: {errors[:2]}" if errors else ""


def silent(ctx, page):
    pg, why = start(ctx, page, (WEB, lambda r: None))
    return pg, why


def refused(ctx, page):
    pg, why = start(ctx, page, (WEB, lambda r: r.abort()))
    return pg, why


def late(ctx, page):
    held, open_ = [], [False]
    pg, why = start(ctx, page, (KATEX, lambda r: r.continue_() if open_[0] else held.append(r)))
    if why:
        return pg, why
    pg.evaluate(MOVE)
    pg.wait_for_timeout(300)
    before, waiting = pg.evaluate(STATE), len(pg.evaluate(WAITING))
    open_[0] = True
    for r in held:
        r.continue_()
    try:
        pg.wait_for_function("window.katex && document.querySelector('.katex') && !document.querySelector('.tex-fallback')", timeout=15000)
    except Exception:
        return pg, f"{len(pg.evaluate(WAITING))} formulas never turned real"
    pg.wait_for_timeout(300)
    return pg, "no formula was waiting" if not waiting else "the reader's scene, steps or sliders moved" if pg.evaluate(STATE) != before else ""


def main():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("network tests: playwright is not installed: not checked")
        return 2
    res = []
    with sync_playwright() as p:
        try:
            br = check.launch(p)
        except RuntimeError as e:
            print(f"network tests: {e}: not checked")
            return 2
        for page in PAGES:
            for name, fn in (("hosts silent", silent), ("hosts refuse", refused), ("KaTeX late", late)):
                ctx = br.new_context(viewport={"width": 1440, "height": 900})
                try:
                    pg, why = fn(ctx, page)
                    pg.unroute_all(behavior="ignoreErrors")
                except Exception as e:
                    why = str(e).splitlines()[0][:160]
                res.append(not why)
                print(f"network {page}: {name} | {'ok' if not why else 'FAIL: ' + why}", flush=True)
                ctx.close()
        pg = br.new_page()
        pg.goto((SKILLS / PAGES["deck"]).as_uri(), wait_until="commit")
        pg.wait_for_function(READY, timeout=20000)
        got = pg.evaluate("list => list.map(t => { try { return VizOS.texRead(t); } catch (e) { return 'threw ' + e.message; } })", [t for t, _ in PLAIN])
        for (tex, want), g in zip(PLAIN, got):
            res.append(g == want)
            print(f"network formula {tex} | {'ok' if g == want else f'FAIL: {g} (want {want})'}")
        br.close()
    print(f"network tests: {sum(res)}/{len(res)} ok")
    return 0 if all(res) else 1


if __name__ == "__main__":
    sys.exit(main())
