#!/usr/bin/env python3
"""Upstream watcher: newer releases and security advisories for every pin.

Reads the pins from pyproject.toml, package.json, asks PyPI and npm for the latest
release, asks OSV (https://api.osv.dev/v1/query) about each pinned version, and prints a JSON report:

  {"pins": {...}, "newer": [{package, ecosystem, pinned, latest, changelog}],
   "advisories": [{package, ecosystem, version, ids}]}

It writes no issue itself; .github/workflows/watch.yml turns each finding into one issue.
`--pin name=version` overrides a pin, to prove the watcher fires (an older pin; a version with an advisory).
"""
import argparse
import json
import os
import re
import sys
import urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
UA = {"User-Agent": "austringer-upstream-watch"}
CHANGELOG = {
    "crawl4ai": "https://github.com/unclecode/crawl4ai/releases",
    "playwright": "https://playwright.dev/python/docs/release-notes",
    "mcp": "https://github.com/modelcontextprotocol/python-sdk/releases",
    "@playwright/mcp": "https://github.com/microsoft/playwright-mcp/releases",
    "playwright-core": "https://github.com/microsoft/playwright/releases",
}


def read_pins(root=ROOT) -> dict:
    """{name: (ecosystem, version)}"""
    pins = {}
    text = open(os.path.join(root, "pyproject.toml")).read()
    for name in ("crawl4ai", "playwright", "mcp"):
        m = re.search(rf'"{re.escape(name)}==([^"]+)"', text)
        if m:
            pins[name] = ("PyPI", m.group(1))
    pkg = json.load(open(os.path.join(root, "package.json")))
    pins["@playwright/mcp"] = ("npm", pkg["devDependencies"]["@playwright/mcp"])
    if "playwright" in pins:
        # The Python package bundles the driver of the same release, so its npm twin carries the same pin.
        # (@playwright/mcp's own playwright-core is an alpha build and is not compared.)
        pins["playwright-core"] = ("npm", pins["playwright"][1])
    return pins


def get_json(url, data=None):
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None,
                                 headers={**UA, **({"Content-Type": "application/json"} if data is not None else {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def latest_version(name, ecosystem, fetch=get_json):
    if ecosystem == "PyPI":
        return fetch(f"https://pypi.org/pypi/{name}/json")["info"]["version"]
    return fetch("https://registry.npmjs.org/" + name.replace("/", "%2F") + "/latest")["version"]


def advisories(name, ecosystem, version, fetch=get_json):
    r = fetch("https://api.osv.dev/v1/query", {"package": {"name": name, "ecosystem": ecosystem}, "version": version})
    return sorted(v["id"] for v in r.get("vulns", []))


def is_newer(latest, pinned):
    from packaging.version import Version
    return Version(latest) > Version(pinned)


def watch(pins, fetch=get_json) -> dict:
    report = {"pins": {k: v[1] for k, v in pins.items()}, "newer": [], "advisories": []}
    for name, (eco, ver) in sorted(pins.items()):
        latest = latest_version(name, eco, fetch)
        if is_newer(latest, ver):
            report["newer"].append({"package": name, "ecosystem": eco, "pinned": ver, "latest": latest,
                                    "changelog": CHANGELOG.get(name, "")})
        ids = advisories(name, eco, ver, fetch)
        if ids:
            report["advisories"].append({"package": name, "ecosystem": eco, "version": ver, "ids": ids})
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pin", action="append", default=[], metavar="NAME=VERSION", help="override a pin (proof runs)")
    ap.add_argument("--extra", action="append", default=[], metavar="ECOSYSTEM:NAME=VERSION", help="add a package to check")
    a = ap.parse_args(argv)
    pins = read_pins()
    for p in a.pin:
        name, ver = p.split("=", 1)
        if name not in pins:
            sys.exit(f"{name} is not a pin")
        pins[name] = (pins[name][0], ver)
    for p in a.extra:
        eco_name, ver = p.split("=", 1)
        eco, name = eco_name.split(":", 1)
        pins[name] = (eco, ver)
    json.dump(watch(pins), sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()
