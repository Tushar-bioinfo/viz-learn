"""Run the build scripts and check.py many times without starting Python and Chromium for each case.

A test runner with hundreds of cases used to start two Python processes and one browser per case. `Pool` keeps a few worker
processes instead: each loads the scripts once and keeps one browser open. Every check still gets its own browser context
(own storage and cache), so no case sees another. Used by check_class.py and check_sketch.py; it is not a command.

    with Pool("plugins/viz-os/skills/class/scripts/lesson.py") as pool:
        results = pool.map(fn, items)      # fn(item) runs in a worker and may call build() and check() below

$VIZOS_JOBS sets the number of workers (default 4, fewer on a machine with fewer cores).
"""
import contextlib, importlib.util, io, os, sys, traceback
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

CHECK = Path(__file__).resolve().parent.parent / "plugins/viz-os/skills/deck/scripts/check.py"
W = {}   # this worker's loaded scripts, Playwright and browser


def jobs():
    return max(1, int(os.environ.get("VIZOS_JOBS") or min(4, os.cpu_count() or 4)))


def load(path):
    path = Path(path)
    sys.path.insert(0, str(path.parent))   # as `python3 path` does
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[path.stem] = mod
    spec.loader.exec_module(mod)
    return mod


def as_command(fn):
    """fn()'s printed text as a command would show it (standard output, then standard error), and its exit code."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = fn() or 0
        except SystemExit as e:
            code = e.code
            if isinstance(code, str):
                print(code, file=sys.stderr)
                code = 1
        except Exception:
            traceback.print_exc()
            code = 1
    return code, out.getvalue() + err.getvalue()


def build(path, out):
    return as_command(lambda: W["build"].build(str(path), str(out)))[1]


class Kept:
    """The worker's browser as check.py sees it: closing it closes only the contexts this check opened."""
    def __init__(self, br):
        self.br = br

    def __getattr__(self, name):
        return getattr(self.br, name)

    def close(self):
        for c in list(self.br.contexts):
            c.close()


@contextlib.contextmanager
def kept_playwright():
    yield W["pw"]


def kept_launch(p):
    if "br" not in W or not W["br"].is_connected():
        W["br"] = W["launch"](p)
    return Kept(W["br"])


def check(html, out):
    import playwright.sync_api as api
    if "check" not in W:
        W["check"] = load(CHECK)
        W["launch"], W["check"].launch = W["check"].launch, kept_launch
        W["pw"] = api.sync_playwright().start()
        api.sync_playwright = kept_playwright
    sys.argv = [str(CHECK), str(html), "--out", str(out)]
    try:
        return as_command(W["check"].main)[1]
    finally:
        if "br" in W and W["br"].is_connected():
            Kept(W["br"]).close()   # a check that stopped early may have left its context open


def start(script):
    os.environ["VIZOS_CHECK_WORKERS"] = "1"   # the cases already run side by side
    W["build"] = load(script)


class Pool:
    def __init__(self, script):
        self.pool = ProcessPoolExecutor(jobs(), mp_context=get_context("spawn"), initializer=start, initargs=(str(script),))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.pool.shutdown(cancel_futures=True)

    def map(self, fn, items):
        return list(self.pool.map(fn, items))
