"""Measure the resident memory of one shared Chromium with 0..3 Austringer sessions open.

Usage: CHROME=<binary> python3 scripts/measure_memory.py   (prints a table; changes nothing)
"""
import asyncio
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tests"))
from chrome import start_chrome  # noqa: E402
from fixture_site import serve  # noqa: E402
from austringer.registry import PoolSource, Registry  # noqa: E402


def tree_rss_kb(pid):
    out = subprocess.run(["ps", "-eo", "pid=,ppid=,rss="], capture_output=True, text=True).stdout
    rows = [tuple(map(int, l.split())) for l in out.splitlines() if l.strip()]
    kids = {pid}
    grew = True
    while grew:
        grew = False
        for p, pp, _ in rows:
            if pp in kids and p not in kids:
                kids.add(p)
                grew = True
    return sum(r for p, _, r in rows if p in kids)


async def main():
    srv, base = serve()
    chrome = start_chrome(9402)
    reg = Registry(source=PoolSource("http://127.0.0.1:9402"), max_total=6, max_per_agent=6)
    print("sessions | chrome tree RSS (MiB)")
    print(f"0 | {tree_rss_kb(chrome.pid) / 1024:.0f}")
    for i in range(1, 4):
        s = await reg.open(f"agent-{i}", "main")
        await s.page.goto(base + "/jobs")
        await asyncio.sleep(1.0)
        print(f"{i} | {tree_rss_kb(chrome.pid) / 1024:.0f}")
    await reg.close_all()
    chrome.terminate()
    srv.shutdown()


asyncio.run(main())
