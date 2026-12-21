import asyncio
import re

from chrome import start_chrome
from fixture_site import serve, USER, PASSWORD
from tharness import check, done
from austringer import driver, reader
from austringer.registry import Registry, PoolSource
from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig


def ref_of(snap, role, name):
    m = re.search(rf'{role} "{name}"[^\n]*\[ref=((?:f\d+)?e\d+)\]', snap)
    return m.group(1) if m else None


async def login(s, base):
    await driver.navigate(s, base + "/login")
    snap = await driver.snapshot(s)
    await driver.fill_form(s, [{"ref": ref_of(snap, "textbox", "Username"), "value": USER},
                               {"ref": ref_of(snap, "textbox", "Password"), "value": PASSWORD}])
    await driver.click(s, ref_of(snap, "button", "Sign in"))


async def main():
    srv, base = serve()
    chrome = start_chrome(9404)
    chrome2 = start_chrome(9405)
    reg = Registry(source=PoolSource("http://127.0.0.1:9404"))
    s = await reg.open("agent-a", "main")
    await login(s, base)
    r = await reader.read(s)
    check("W1 markdown holds logged-in content",
          "Senior roles" in r.markdown and "Chair, Finance Committee" in r.markdown, r.markdown)
    check("W2 provenance header names the origin", r.markdown.startswith("<!-- austringer: " + base), r.markdown[:120])
    check("W3 relative links resolve", base + "/job/1" in r.markdown, r.markdown)
    html = await s.page.content()
    async with AsyncWebCrawler(config=BrowserConfig(headless=True, verbose=False, browser_mode="custom",
                                                    cdp_url="http://127.0.0.1:9405")) as c:
        gold = str((await c.arun("raw:" + html, config=CrawlerRunConfig(base_url=s.page.url, verbose=False))).markdown)
    body = r.markdown.split("-->\n", 1)[1].strip()
    check("W4 body equals Crawl4AI's own output", body == gold.strip(), (body[:200], gold[:200]))
    await driver.navigate(s, base + "/tiny")
    tiny = await reader.read(s)
    check("W5 a small page is returned with a warning, not refused",
          "Two vacancies" in tiny.markdown and tiny.warnings == ["near-empty page"], (tiny.markdown, tiny.warnings))
    await driver.navigate(s, base + "/portal")
    again = await reader.read(s)
    check("W5b the session survives a near-empty read", "Senior roles" in again.markdown)
    viaraw = await reader.read_via_raw(s, PoolSource("http://127.0.0.1:9405"))
    check("W6 route A reads the same visible text", "Senior roles" in viaraw.markdown
          and "Chair, Finance Committee" in viaraw.markdown, viaraw.markdown)
    fit = await reader.read(s, fit=True)
    check("W7 fit markdown option is passed through", fit.markdown.startswith("<!-- austringer:"))
    sel = await reader.read(s, css_selector="h2")
    check("W8 css_selector is passed through", "Senior roles" in sel.markdown and "Welcome back" not in sel.markdown,
          sel.markdown)
    pdf = await reader.read_pdf(s)
    check("W9 pdf comes from the same page", pdf[:4] == b"%PDF", pdf[:20])
    # Embedded boards: a board served in a frame
    await driver.navigate(s, base + "/board")
    framed = await reader.read(s)
    check("W10 a read includes the text of a visible embedded frame",
          "Chair, Audit Committee" in framed.markdown and "Roles are listed" in framed.markdown, framed.markdown)
    check("W11 frame text is passed through as text, never run as script",
          "${'not'+'run'}" in framed.markdown and "notrun" not in framed.markdown, framed.markdown)
    check("W12 an invisible frame (a tracking pixel) is left out", "tracking pixel text" not in framed.markdown,
          framed.markdown)
    still = await s.page.locator("iframe").count()
    check("W13 the read leaves the live page as it was: its frames are still there", still == 2, still)
    plain = await reader.read(s, process_iframes=False)
    check("W14 process_iframes=False reads the top page only", "Chair, Audit Committee" not in plain.markdown,
          plain.markdown)
    # Boards drawn in a shadow root (a web component)
    await driver.navigate(s, base + "/shadowboard")
    sh = await reader.read(s)
    check("W15 a read includes text inside an open shadow root by default",
          "Treasurer, Riverside Charity" in sh.markdown, sh.markdown)
    off = await reader.read(s, flatten_shadow_dom=False)
    check("W16 flatten_shadow_dom=False leaves it out", "Treasurer, Riverside Charity" not in off.markdown, off.markdown)
    sel = await reader.read(s, css_selector="h1")
    check("W17 a css_selector still narrows the read", "Job board" in sel.markdown
          and "Treasurer" not in sel.markdown, sel.markdown)
    hosts = await s.page.evaluate("document.getElementById('host').shadowRoot.querySelectorAll('article').length")
    check("W18 the read leaves the shadow root in place", hosts == 1, hosts)
    await reg.close_all()
    chrome.terminate()
    chrome2.terminate()
    srv.shutdown()
    done()


asyncio.run(main())
