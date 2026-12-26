"""Run the build scripts and check.py many times without starting Python and Chromium for each case.

A test runner with hundreds of cases used to start a Python process per build, and another with a new browser per check.
`Pool` keeps a few worker processes instead: each loads lesson.py and check.py once and keeps one browser open. Every check still gets its own browser context
(own storage and cache), so no case sees another. Used by check_class.py; it is not a command.

    with Pool("plugins/viz-os/skills/class/scripts/lesson.py") as pool:
        results = pool.map(fn, items)      # fn(item) runs in a worker and may call build() and check() below

$VIZOS_JOBS sets the number of workers. The default 3 needs as much memory as the old four throw-away browsers did; 4 is
faster and takes about 0.8 GB more at its peak.
"""
import atexit, contextlib, importlib.util, io, os, sys, traceback
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

CHECK = Path(__file__).resolve().parent.parent / "plugins/viz-os/skills/deck/scripts/check.py"
W = {}   # this worker's loaded scripts, Playwright and browser


def jobs():
    return max(1, int(os.environ.get("VIZOS_JOBS") or min(3, os.cpu_count() or 3)))


def load(path, first=True):
    """The script as a module. Its folder joins the import path as with `python3 path`: in front, or behind when `first` is False."""
    path = Path(path)
    sys.path.insert(0 if first else len(sys.path), str(path.parent))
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
            code = e.code or 0
            if not isinstance(code, int):
                print(code, file=sys.stderr)
                code = 1
        except Exception:
            traceback.print_exc()
            code = 1
    return code, out.getvalue() + err.getvalue()


def build(path, out):
    return as_command(lambda: W["build"].build(str(path), str(out)))[1]


def drop_browser():
    br = W.pop("br", None)
    with contextlib.suppress(Exception):
        br.close()


def stop():
    drop_browser()
    with contextlib.suppress(Exception):
        W.pop("pw").stop()


class Kept:
    """The worker's browser as check.py sees it: closing it closes only the contexts this check opened."""
    def __init__(self, br):
        self.br = br

    def __getattr__(self, name):
        return getattr(self.br, name)

    def close(self):
        try:
            for c in list(self.br.contexts):
                c.close()
        except Exception:   # a browser that crashed or hangs: the next check starts a new one
            drop_browser()


@contextlib.contextmanager
def kept_playwright():
    yield W["pw"]


def kept_launch(p):
    if "br" not in W or not W["br"].is_connected():
        W["br"] = W["launch"](p)
    return Kept(W["br"])


def load_check():
    """check.py, set to use this worker's Playwright and browser. Without Playwright it is left as it is, and says so itself."""
    try:
        import playwright.sync_api as api
        W["pw"] = api.sync_playwright().start()
        atexit.register(stop)
        api.sync_playwright = kept_playwright   # before check.py loads, wherever it imports it
    except ImportError:
        return load(CHECK, first=False)
    mod = load(CHECK, first=False)
    W["launch"], mod.launch = mod.launch, kept_launch
    return mod


def check(html, out):
    """check.py's exit code and its text."""
    if "check" not in W:
        W["check"] = load_check()
    argv, sys.argv = sys.argv, [str(CHECK), str(html), "--out", str(out)]
    try:
        return as_command(W["check"].main)
    finally:
        sys.argv = argv
        if "br" in W:
            Kept(W["br"]).close()   # a check that stopped early may have left its context open


def start(script):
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
