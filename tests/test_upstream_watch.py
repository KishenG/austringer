"""The watcher fires on a newer release and on an advisory.

Unit cases use a fake feed. Live cases ask PyPI, npm and OSV with a planted older pin and a version with a
known advisory; they are reported as SKIP, never as a pass, when the network cannot be reached.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import upstream_watch as w
from tharness import check, done


def feed(latest, vulns=None):
    def fetch(url, data=None):
        if "osv.dev" in url:
            return {"vulns": [{"id": i} for i in (vulns or {}).get((data["package"]["name"], data["version"]), [])]}
        for name, ver in latest.items():
            if url.endswith(f"/{name}/json") or url.endswith(f"/{name.replace('/', '%2F')}/latest"):
                return {"info": {"version": ver}, "version": ver}
        raise KeyError(url)
    return fetch


pins = {"playwright": ("PyPI", "1.66.0"), "@playwright/mcp": ("npm", "0.0.87")}
r = w.watch(pins, feed({"playwright": "1.66.0", "@playwright/mcp": "0.0.87"}))
check("W1 nothing newer and no advisory gives an empty report", not r["newer"] and not r["advisories"], r)
r = w.watch(pins, feed({"playwright": "1.67.0", "@playwright/mcp": "0.0.87"}))
check("W2 a newer release is reported with its changelog", [n["package"] for n in r["newer"]] == ["playwright"] and r["newer"][0]["changelog"], r)
r = w.watch(pins, feed({"playwright": "1.66.0", "@playwright/mcp": "0.0.87"}, {("playwright", "1.66.0"): ["GHSA-test"]}))
check("W3 an advisory is reported with its id", r["advisories"] and r["advisories"][0]["ids"] == ["GHSA-test"], r)
r = w.watch(pins, feed({"playwright": "1.9.0", "@playwright/mcp": "0.0.87"}))
check("W4 an older latest than the pin is not reported as newer", not r["newer"], r)
real = w.read_pins()
check("W5 the pins are read from the project files", {"crawl4ai", "playwright", "mcp", "@playwright/mcp", "playwright-core"} <= set(real), real)

try:
    live = w.watch({"playwright": ("PyPI", "1.40.0"), "requests": ("PyPI", "2.19.0")})
    check("W6 live: an older pinned playwright is reported newer", any(n["package"] == "playwright" for n in live["newer"]), live)
    check("W7 live: a version with a known advisory is reported", any(a["package"] == "requests" and a["ids"] for a in live["advisories"]), live)
    cur = w.watch(real)
    check("W8 live: the current pins are answered (report shape holds)", set(cur) == {"pins", "newer", "advisories"}, cur)
    print("NOTE current pins: newer =", [(n["package"], n["latest"]) for n in cur["newer"]], "advisories =", [(a["package"], a["ids"]) for a in cur["advisories"]])
except OSError as e:
    print("SKIP live cases: the network could not be reached:", e)
done()
