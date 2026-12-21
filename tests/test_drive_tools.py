import asyncio
import os
import re
import tempfile

from chrome import start_chrome
from fixture_site import serve, USER, PASSWORD
from tharness import check, done
from austringer import driver
from austringer.registry import Registry, PoolSource


def ref_of(snap, role, name):
    m = re.search(rf'{role} "{name}"[^\n]*\[ref=((?:f\d+)?e\d+)\]', snap)
    return m.group(1) if m else None


async def main():
    srv, base = serve()
    chrome = start_chrome(9403)
    upload_dir = tempfile.mkdtemp(prefix="austringer-up-")
    os.environ["UPLOAD_DIR"] = upload_dir
    open(os.path.join(upload_dir, "cv.txt"), "w").write("hello")
    reg = Registry(source=PoolSource("http://127.0.0.1:9403"))
    s = await reg.open("agent-a", "main")

    await driver.navigate(s, base + "/login")
    snap = await driver.snapshot(s)
    await driver.fill_form(s, [{"ref": ref_of(snap, "textbox", "Username"), "value": USER},
                               {"ref": ref_of(snap, "textbox", "Password"), "value": PASSWORD}])
    await driver.click(s, ref_of(snap, "button", "Sign in"))
    check("D1 login by refs reaches the portal", s.page.url.endswith("/portal"), s.page.url)
    snap = await driver.snapshot(s)
    check("D2 password is not in the snapshot", PASSWORD not in snap, snap)
    found = await driver.find(s, text="Chair")
    check("D3 find returns the ref of a link", "Chair, Finance Committee" in found and "[ref=" in found, found)

    await driver.click(s, ref_of(snap, "button", "Save search"))
    check("D4 an open dialog is reported", (await driver.dialogs(s)) == ["Save search?"], await driver.dialogs(s))
    try:
        await driver.snapshot(s)
        blocked = False
    except driver.DialogPending:
        blocked = True
    check("D4b other tools refuse while a dialog is open", blocked)
    await driver.handle_dialog(s, accept=True)
    check("D5 dialog answered", (await driver.dialogs(s)) == [], await driver.dialogs(s))
    check("D5b accepting ran the page's handler", await s.page.title() == "saved", await s.page.title())

    snap = await driver.snapshot(s)
    await driver.click(s, ref_of(snap, "link", "Open jobs in new tab"))
    await asyncio.sleep(0.5)
    t = await driver.tabs(s)
    check("D6 new tab listed", len(t) == 2 and any("/jobs" in x["url"] for x in t), t)
    await driver.tabs(s, action="select", index=1)
    check("D6b selecting a tab changes the page the session holds", s.page.url.endswith("/jobs"), s.page.url)
    await driver.tabs(s, action="close", index=1)
    await driver.tabs(s, action="select", index=0)

    try:
        await driver.click(s, "css=#d")
        sel = False
    except driver.RefOnly:
        sel = True
    check("D7 selectors are refused, refs only", sel)
    try:
        await driver.click(s, "e99999")
        stale = False
    except driver.StaleRef:
        stale = True
    check("D8 an unknown ref says to take a new snapshot", stale)

    await driver.navigate(s, base + "/upload")
    snap = await driver.snapshot(s)
    fref = ref_of(snap, "button", "Choose File")
    await driver.file_upload(s, fref, [os.path.join(upload_dir, "cv.txt")])
    check("D9 upload from the allowed directory works", "chosen:cv.txt" in await s.page.inner_text("#out"))
    try:
        await driver.file_upload(s, fref, ["/etc/hostname"])
        refused = False
    except driver.UploadRefused:
        refused = True
    check("D10 upload from outside the directory is refused", refused)

    await driver.navigate(s, base + "/login")
    snap = await driver.snapshot(s)
    await driver.type_text(s, ref_of(snap, "textbox", "Password"), "hunter2")
    png = await driver.screenshot(s)
    check("D11 screenshot returns a PNG", png[:4] == b"\x89PNG")
    check("D11b the page's password field is restored after the shot",
          await s.page.locator("input[name=p]").evaluate("e => getComputedStyle(e).visibility") == "visible")
    await driver.navigate(s, base + "/echo?v=one")
    await driver.wait_for(s, text="one")
    await driver.press_key(s, "Escape")
    await driver.navigate(s, base + "/jobs")
    await driver.back(s)
    check("D12 back returns to the previous page", s.page.url.endswith("/echo?v=one"), s.page.url)
    await reg.close_all()
    chrome.terminate()
    srv.shutdown()
    done()


asyncio.run(main())
