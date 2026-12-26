#!/usr/bin/env python3
"""The full regression run behind tools/check-all.sh: the same checks as before, with the independent ones side by side.

First every example is built and checked in the browser, then the tests that read those built examples run. At most JOBS
browsers are open at once ($VIZOS_JOBS, default 4), which is what the class cases alone always used. Lines are printed in a
fixed order, whatever finished first; the last lines give each stage's seconds, slowest first.
"""
import os, re, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ROOT / "plugins/viz-os/skills"
DECK, CLASS, SKETCH = SKILLS / "deck", SKILLS / "class", SKILLS / "sketch"
JOBS = max(1, int(os.environ.get("VIZOS_JOBS") or min(4, os.cpu_count() or 4)))
CLEAN = " 0 errors  0 warnings"
took = {}


def sh(*cmd, cwd=None, env=None, err=subprocess.STDOUT):
    r = subprocess.run([sys.executable, *map(str, cmd)], cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=err, text=True)
    return r.returncode, r.stdout


def timed(name, fn, *a):
    t = time.time()
    try:
        return fn(*a)
    finally:
        took[name] = time.time() - t


def last(text):
    return (text.rstrip("\n").splitlines() or [""])[-1]


def example(label, script, src, html, tag):
    """Build one example in place and check it in the browser."""
    b = last(sh(script, src)[1])
    code, log = sh(DECK / "scripts/check.py", html, "--out", ROOT / "out/check" / tag)
    (ROOT / f"out/check-{tag}.log").write_text(log)
    c = next((ln.split(" · ")[0] for ln in log.splitlines() if ln.startswith("check:")), "check did not run")
    return CLEAN in b and code == 0, [f"{label} | {b.rsplit('/', 1)[-1]} | {c} (exit {code})"]


def test(tool, drop=lambda ln: ln.endswith(" | ok"), jobs=None):
    """A test script: print its failures and its count."""
    code, out = sh(ROOT / "tools" / tool, env={**os.environ, "VIZOS_JOBS": str(jobs)} if jobs else None, err=None)
    return code == 0, [ln for ln in out.splitlines() if not drop(ln)]


def verify(f):
    r = last(sh(f.name, cwd=f.parent)[1])
    return "ALL OK" in r, [f"{f.parent.name} verify | {r}"]


def main():
    (ROOT / "out").mkdir(exist_ok=True)
    built, tests = [], []   # (name, function, arguments...) in the order they are printed
    for d in ("gallery", "negative-binomial", "mageck-rra"):
        y = DECK / f"examples/{d}/deck.yaml"
        built.append((d, example, d, DECK / "scripts/build.py", y, y.with_suffix(".html"), d))
    for y in sorted(CLASS.glob("examples/*/lesson.yaml")):
        d = y.parent.name
        built.append((f"class {d}", example, f"class {d}", CLASS / "scripts/lesson.py", y, y.with_suffix(".html"), f"class-{d}"))
    for y in sorted(SKETCH.glob("examples/*/page.yaml")):
        d = y.parent.name
        built.append((f"sketch {d}", example, f"sketch {d}", SKETCH / "scripts/sketch.py", y, y.with_suffix(".html"), f"sketch-{d}"))
    # one lane of small browser tests beside the lane of case runners, which fills the other JOBS - 1 browsers
    inks = lambda ln: not re.search(r"  FAIL|^palette:", ln)
    small = [("check_board_ui.py", test, "check_board_ui.py"), ("check_rgb.py", test, "check_rgb.py"), ("check_palette.py", test, "check_palette.py", inks)]
    cases = [(t, test, t, lambda ln: ln.endswith(" | ok"), max(1, JOBS - 1)) for t in ("check_class.py", "check_sketch.py")]
    light = [(t, test, t) for t in ("check_memory.py", "check_tidy.py", "check_docs.py")]
    light += [(f"verify {f.parent.name}", verify, f) for s in (DECK, CLASS, SKETCH) for f in sorted(s.glob("examples/*/verify_data.py"))]
    light += [("check_manifests.py", test, "check_manifests.py", lambda ln: False)]
    order = [j[0] for j in built] + ["check_board_ui.py", "check_rgb.py", "check_class.py", "check_memory.py", "check_tidy.py",
                                     "check_docs.py", "check_sketch.py", "check_palette.py"] + [j[0] for j in light[3:]]
    done, shown = {}, [0]

    def lane(jobs):
        for j in jobs:
            try:
                done[j[0]] = timed(*j)
            except Exception as e:   # a stage that cannot run is a failure, never a pass
                done[j[0]] = (False, [f"{j[0]} | did not run: {type(e).__name__}: {e}"])

    def show():
        while shown[0] < len(order) and order[shown[0]] in done:
            print("\n".join(done[order[shown[0]]][1]), flush=True)
            shown[0] += 1

    for lanes in ([[j] for j in built], [small, cases, light] if JOBS > 1 else [small + cases + light]):
        with ThreadPoolExecutor(JOBS) as pool:
            for f in [pool.submit(lane, x) for x in lanes]:
                f.result()
                show()
    show()
    slow = sorted(took.items(), key=lambda x: -x[1])[:6]
    print("slowest: " + " · ".join(f"{n} {s:.0f} s" for n, s in slow))
    return 0 if all(ok for ok, _ in done.values()) and len(done) == len(order) else 1


if __name__ == "__main__":
    sys.exit(main())
