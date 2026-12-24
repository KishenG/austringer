"""Start a throwaway headless Chromium with a debugging port, for tests that attach over CDP."""
import atexit
import ctypes
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request

_libc = ctypes.CDLL(None) if sys.platform == "linux" else None


def chrome_path():
    p = os.environ.get("CHROME") or os.environ.get("AUSTRINGER_CHROME")
    if not p:
        raise RuntimeError("set CHROME to a Chromium binary")
    return p


def _die_with_parent():
    """Linux: the kernel kills the browser when the test process dies, however it dies."""
    _libc.prctl(1, signal.SIGKILL)  # 1 is PR_SET_PDEATHSIG


def _close(p):
    if p.poll() is None:
        p.terminate()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


def _answers(port):
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1)
        return True
    except Exception:
        return False


def start_chrome(port):
    """Start a browser that is closed when the test ends, passing or failing."""
    if _answers(port):
        raise RuntimeError(f"port {port} is already in use, probably by an earlier run's browser")
    prof = f"/tmp/austringer-test-profile-{port}"
    shutil.rmtree(prof, ignore_errors=True)
    p = subprocess.Popen([chrome_path(), "--headless=new", "--no-sandbox", f"--remote-debugging-port={port}",
                          f"--user-data-dir={prof}", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         preexec_fn=_die_with_parent if _libc else None)
    atexit.register(_close, p)
    for _ in range(100):
        if _answers(port):
            return p
        time.sleep(0.2)
    _close(p)
    raise RuntimeError("chrome did not start")
