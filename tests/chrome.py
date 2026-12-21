"""Start a throwaway headless Chromium with a debugging port, for tests that attach over CDP."""
import os
import shutil
import subprocess
import time
import urllib.request


def chrome_path():
    p = os.environ.get("CHROME") or os.environ.get("AUSTRINGER_CHROME")
    if not p:
        raise RuntimeError("set CHROME to a Chromium binary")
    return p


def start_chrome(port):
    prof = f"/tmp/austringer-test-profile-{port}"
    shutil.rmtree(prof, ignore_errors=True)
    p = subprocess.Popen([chrome_path(), "--headless=new", "--no-sandbox", f"--remote-debugging-port={port}",
                          f"--user-data-dir={prof}", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version")
            return p
        except Exception:
            time.sleep(0.2)
    p.terminate()
    raise RuntimeError("chrome did not start")
