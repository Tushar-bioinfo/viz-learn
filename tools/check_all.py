#!/usr/bin/env python3
"""The full regression run behind tools/check-all.sh: the same checks as before, with the independent ones side by side.

First every example is built and checked in the browser, then the tests that read those built examples run. At most JOBS
browsers are open at once ($VIZOS_JOBS, default 4), plus one for the second half of the learner test. Lines are printed in a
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
    r = subprocess.run([sys.executable, *map(str, cmd)], cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=err, text=True, encoding="utf-8", errors="replace")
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
    built, b = sh(script, src)
    b = last(b)
    code, log = sh(DECK / "scripts/check.py", html, "--out", ROOT / "out/check" / tag)
    (ROOT / f"out/check-{tag}.log").write_text(log, encoding="utf-8")
    c = next((ln.split(" · ")[0] for ln in log.splitlines() if ln.startswith("check:")), "check did not run")
    return built == 0 and CLEAN in b and code == 0, [f"{label} | {b.rsplit('/', 1)[-1]} | {c} (exit {code})"]


def test(tool, drop=lambda ln: ln.endswith(" | ok"), jobs=None, err=None):
    """A test script: print its failures and its count."""
    code, out = sh(ROOT / "tools" / tool, env={**os.environ, "VIZOS_JOBS": str(jobs)} if jobs else None, err=err)
    lines = [ln for ln in out.splitlines() if not drop(ln)]
    return code == 0, lines or [f"{tool} | {'printed no result' if code == 0 else 'failed'} (exit {code})"]


def board_ui():
    """The learner test in two halves, each with its own browser; the second also runs the class cases. The lessons of one
    series stay together, because their colours are compared with each other. It mostly waits on the page, so the second browser costs little."""
    groups, halves = {}, ([], [])
    for f in sorted(CLASS.glob("examples/*/lesson.yaml")):
        m = re.search(r"^series:\s*(\S+)", f.read_text(encoding="utf-8"), re.M)
        groups.setdefault(m[1] if m else f, []).append(f.parent.name)
    for g in sorted(groups.values(), key=len, reverse=True):   # a series stays whole; the shorter half takes the next one
        min(halves, key=len).extend(g)
    parts = [[*halves[0], "--no-cases"], halves[1]] if halves[1] and JOBS > 1 else [[]]
    with ThreadPoolExecutor(len(parts)) as pool:
        got = list(pool.map(lambda names: sh(ROOT / "tools/check_board_ui.py", *names, err=None), parts))
    lines, ok, n, whole = [], 0, 0, True
    for code, out in got:
        m = re.search(r"^board ui tests: (\d+)/(\d+) ok$", out, re.M)
        lines += [ln for ln in out.splitlines() if not ln.endswith(" | ok") and not (m and ln == m[0]) and ln not in lines]
        if m:
            ok, n = ok + int(m[1]), n + int(m[2])
        else:   # crashed, or no browser: its count is missing, so the total is no result
            whole = False
            lines.append(f"board ui tests: one half gave no count (exit {code})")
    if n:
        lines.append(f"board ui tests: {ok}/{n} ok" + ("" if whole else " (incomplete)"))
    return whole and all(code == 0 for code, _ in got), lines


def network():
    """The slow-host test fetches real files. Without the internet it says so and does not fail the run."""
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen
    page = (DECK / "examples/mageck-rra/deck.html").read_text(encoding="utf-8")
    hosts = [m[0] for m in (re.search(r"https://cdnjs[^\"']+katex[^\"']*\.js", page), re.search(r"https://fonts\.googleapis\.com/css2[^\"']+", page)) if m]
    try:
        for url in hosts:
            urlopen(Request(url.replace("&amp;", "&"), headers={"User-Agent": "Mozilla/5.0"}), timeout=10).close()
    except HTTPError:   # a host that answers with an error is there: let the test show what that does to a page
        pass
    except OSError as e:   # URLError and time-outs too
        return True, [f"network tests: not checked, no answer from the internet ({str(e)[:80]})"]
    # Playwright prints a page of tracebacks for each host that this test leaves hanging on purpose; run it alone to see them
    return test("check_network.py", err=subprocess.DEVNULL)


def verify(f):
    code, r = sh(f.name, cwd=f.parent)
    return code == 0 and "ALL OK" in last(r), [f"{f.parent.name} verify | {last(r)}" + (f" (exit {code})" if code else "")]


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
    small = [("check_board_ui.py", board_ui), ("check_rgb.py", test, "check_rgb.py"), ("check_palette.py", test, "check_palette.py", inks),
             ("check_big_chart.py", test, "check_big_chart.py"), ("check_network.py", network)]
    cases = [(t, test, t, lambda ln: ln.endswith(" | ok"), max(1, JOBS - 1)) for t in ("check_class.py", "check_sketch.py")]
    light = [(t, test, t) for t in ("check_memory.py", "check_tidy.py", "check_docs.py")]
    light += [(f"verify {s.name}/{f.parent.name}", verify, f) for s in (DECK, CLASS, SKETCH) for f in sorted(s.glob("examples/*/verify_data.py"))]
    light += [("check_manifests.py", test, "check_manifests.py", lambda ln: False)]
    order = [j[0] for j in built] + ["check_board_ui.py", "check_rgb.py", "check_class.py", "check_memory.py", "check_tidy.py",
                                     "check_docs.py", "check_sketch.py", "check_palette.py", "check_big_chart.py", "check_network.py"] + [j[0] for j in light[3:]]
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

    # the light lane opens no browser, so it does not count against JOBS
    for lanes, wide in (([[j] for j in built], JOBS), ([small, cases, light] if JOBS > 1 else [small + cases + light], 3)):
        with ThreadPoolExecutor(wide) as pool:
            for f in [pool.submit(lane, x) for x in lanes]:
                f.result()
                show()
    show()
    slow = sorted(took.items(), key=lambda x: -x[1])[:6]
    print("slowest: " + " · ".join(f"{n} {s:.0f} s" for n, s in slow))
    return 0 if all(ok for ok, _ in done.values()) and len(done) == len(order) else 1


if __name__ == "__main__":
    sys.exit(main())
