"""A test's browser must not outlive the test, however the test ends."""
import os
import signal
import subprocess
import sys
import time
import urllib.request

from chrome import start_chrome
from tharness import check, done

# Start a browser the way a test does, say so, then end the way named by argv[2].
CHILD = """
import sys, time
from chrome import start_chrome
start_chrome(int(sys.argv[1]))
print("up", flush=True)
if sys.argv[2] == "raise":
    raise AssertionError("a test that fails half way")
if sys.argv[2] == "hang":
    time.sleep(120)
"""


def listening(port):
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1)
        return True
    except Exception:
        return False


def gone(port):
    for _ in range(50):
        if not listening(port):
            return True
        time.sleep(0.2)
    return False


def leftovers(port):
    """Browsers still running on this port's profile, so a failing case cleans up after itself."""
    out = subprocess.run(["ps", "-eo", "pid=,args="], capture_output=True, text=True).stdout
    return [int(line.split()[0]) for line in out.splitlines()
            if f"austringer-test-profile-{port}" in line and "--type=" not in line]


def run(port, how):
    child = subprocess.Popen([sys.executable, "-c", CHILD, str(port), how], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True, cwd=os.path.dirname(os.path.abspath(__file__)))
    started = child.stdout.readline().strip() == "up"
    if how == "hang":
        child.send_signal(signal.SIGTERM)
    elif how == "kill":
        child.kill()
    child.wait(30)
    check(f"C {how}: the browser started", started)
    check(f"C {how}: the browser is gone", gone(port), f"port {port} still answers")
    for pid in leftovers(port):
        os.kill(pid, signal.SIGKILL)


run(9481, "return")
run(9482, "raise")
if sys.platform == "linux":  # only Linux can tie a child's life to a parent that is killed outright
    run(9483, "hang")        # a runner's timeout: SIGTERM
    run(9484, "kill")        # SIGKILL, the out-of-memory case

# A browser left on the port must not be taken for the new one.
first = start_chrome(9485)
try:
    start_chrome(9485)
    refused = False
except RuntimeError:
    refused = True
check("C a port already in use is refused", refused)
first.terminate()
done()
