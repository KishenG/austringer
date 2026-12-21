"""Behaviour suite: the same five scenarios through the pinned Playwright MCP and through Austringer's driver.

The observable outcomes must agree: the final URL, the cookie names the site saw, and a marker text on
the page. A planted fault (a click that hovers) must make them disagree.
"""
import asyncio
import os
import re
import tempfile

from chrome import start_chrome
from fixture_site import serve, USER, PASSWORD
from pwref import PwMcp
from tharness import check, done
from austringer import driver
from austringer.registry import PoolSource, Registry

REF_RE = r'{role} "{name}"[^\n]*\[ref=((?:f\d+)?e\d+)\]'


def ref_of(snap, role, name):
    m = re.search(REF_RE.format(role=role, name=re.escape(name)), snap)
    if not m:
        raise LookupError(f"no {role} {name!r} in the snapshot")
    return m.group(1)


class RefAgent:
    """The pinned Playwright MCP, over stdio."""
    def __init__(self, upload_dir):
        self.pw = PwMcp(["--allow-unrestricted-file-access", "--isolated"])
    async def navigate(self, url): self.pw.call("browser_navigate", {"url": url})
    async def snap(self): return self.pw.call("browser_snapshot")
    async def click(self, ref, name): self.pw.call("browser_click", {"target": ref, "element": name})
    async def type_in(self, ref, text): self.pw.call("browser_type", {"target": ref, "text": text, "element": "field"})
    async def dialog(self, accept): self.pw.call("browser_handle_dialog", {"accept": accept})
    async def upload(self, ref, path):
        self.pw.call("browser_click", {"target": ref, "element": "file chooser"})
        self.pw.call("browser_file_upload", {"paths": [path]})
    async def select_tab(self, i): self.pw.call("browser_tabs", {"action": "select", "index": i})
    async def url(self, snap=None):
        m = re.search(r"Page URL: (\S+)", snap or await self.snap())
        return m.group(1) if m else None
    async def close(self): self.pw.close()


class OurAgent:
    """Austringer's driver over the pool."""
    def __init__(self, fault=False):
        self.fault, self.reg, self.s = fault, None, None
    async def start(self, port):
        self.reg = Registry(source=PoolSource(f"http://127.0.0.1:{port}"))
        self.s = await self.reg.open("behaviour", "main")
        return self
    async def navigate(self, url): await driver.navigate(self.s, url)
    async def snap(self): return await driver.snapshot(self.s)
    async def click(self, ref, name):
        await (driver.hover if self.fault else driver.click)(self.s, ref)
    async def type_in(self, ref, text): await driver.type_text(self.s, ref, text)
    async def dialog(self, accept): await driver.handle_dialog(self.s, accept=accept)
    async def upload(self, ref, path): await driver.file_upload(self.s, ref, [path])
    async def select_tab(self, i): await driver.tabs(self.s, action="select", index=i)
    async def url(self, snap=None): return self.s.page.url
    async def close(self): await self.reg.close_all()


async def scenarios(a, base, upload_path):
    """Returns {scenario: (final path, marker present)} and the cookie names at the end."""
    out = {}
    await a.navigate(base + "/login")
    snap = await a.snap()
    await a.type_in(ref_of(snap, "textbox", "Username"), USER)
    await a.type_in(ref_of(snap, "textbox", "Password"), PASSWORD)
    await a.click(ref_of(snap, "button", "Sign in"), "Sign in")
    await asyncio.sleep(0.5)
    snap = await a.snap()
    out["login"] = (urlpath(await a.url(snap)), "Welcome back" in snap)

    await a.click(ref_of(snap, "link", "Chair, Finance Committee"), "Chair, Finance Committee")
    await asyncio.sleep(0.5)
    snap = await a.snap()
    out["click through"] = (urlpath(await a.url(snap)), "Northside Trust" in snap)

    await a.navigate(base + "/portal")
    snap = await a.snap()
    await a.click(ref_of(snap, "button", "Save search"), "Save search")
    await a.dialog(True)
    await asyncio.sleep(0.3)
    snap = await a.snap()
    out["dialog"] = (urlpath(await a.url(snap)), "state:saved" in snap)

    await a.navigate(base + "/upload")
    snap = await a.snap()
    await a.upload(ref_of(snap, "button", "Choose File"), upload_path)
    await asyncio.sleep(0.3)
    snap = await a.snap()
    out["upload"] = (urlpath(await a.url(snap)), "chosen:cv.txt" in snap)

    await a.navigate(base + "/portal")
    snap = await a.snap()
    await a.click(ref_of(snap, "link", "Open jobs in new tab"), "Open jobs in new tab")
    await asyncio.sleep(0.6)
    await a.select_tab(1)
    snap = await a.snap()
    out["new tab"] = (urlpath(await a.url(snap)), "Two vacancies match" in snap)

    await a.select_tab(0)
    await a.navigate(base + "/cookies")
    snap = await a.snap()
    m = re.search(r"names:([\w,]*)", snap)
    cookies = m.group(1) if m else None
    return out, cookies


def urlpath(u):
    return re.sub(r"^https?://[^/]+", "", u or "")


async def main():
    srv, base = serve()
    chrome = start_chrome(9433)
    up = tempfile.mkdtemp(prefix="austringer-up-")
    os.environ["UPLOAD_DIR"] = up
    path = os.path.join(up, "cv.txt")
    open(path, "w").write("hello")

    ref = RefAgent(up)
    try:
        ref_out, ref_cookies = await scenarios(ref, base, path)
    finally:
        await ref.close()
    check("B0 the reference ran every scenario with its markers", len(ref_out) == 5 and all(m for _, m in ref_out.values()), ref_out)

    mine = await OurAgent().start(9433)
    try:
        our_out, our_cookies = await scenarios(mine, base, path)
    finally:
        await mine.close()
    for name in ref_out:
        check(f"B1 {name}: final URL and marker agree with the reference", ref_out[name] == our_out.get(name), f"{ref_out[name]} vs {our_out.get(name)}")
    check("B2 the cookie names the site saw agree", ref_cookies == our_cookies and "sid" in (our_cookies or ""), f"{ref_cookies} vs {our_cookies}")

    # Planted fault: the click hovers instead. Some scenario must now disagree, or the suite cannot fail.
    bad = await OurAgent(fault=True).start(9433)
    try:
        try:
            bad_out, bad_cookies = await scenarios(bad, base, path)
        except Exception as e:
            bad_out, bad_cookies = {"error": str(e)}, None
    finally:
        await bad.close()
    check("B3 a planted fault (click becomes hover) is caught", bad_out != ref_out or bad_cookies != ref_cookies, bad_out)

    chrome.terminate()
    srv.shutdown()
    done()


asyncio.run(main())
