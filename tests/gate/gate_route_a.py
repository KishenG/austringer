import asyncio, re, sys, subprocess, time, urllib.request, os
from playwright.async_api import async_playwright
from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig
from fixture_site import serve

PASSED = FAILED = 0
def check(name, cond, detail=""):
    global PASSED, FAILED
    if cond: PASSED += 1; print("PASS", name)
    else: FAILED += 1; print("FAIL", name, detail)

def ref_of(snapshot, role, name):
    m = re.search(rf'{role} "{name}"[^\n]*\[ref=(e\d+)\]', snapshot)
    return m.group(1) if m else None

async def main():
    srv, base = serve()
    chrome = subprocess.Popen([os.environ["CHROME"], "--headless=new", "--no-sandbox", "--remote-debugging-port=9333",
        "--user-data-dir=/tmp/spike/profile", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try: urllib.request.urlopen("http://127.0.0.1:9333/json/version"); break
        except Exception: time.sleep(0.2)
    chrome2 = subprocess.Popen([os.environ["CHROME"], "--headless=new", "--no-sandbox", "--remote-debugging-port=9334",
        "--user-data-dir=/tmp/spike/profile2", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(2)
    async with async_playwright() as p:
        browser = await p.chromium.connect_over_cdp("http://127.0.0.1:9333")
        page = await (await browser.new_context()).new_page()
        await page.goto(base + "/login")
        snap = await page.aria_snapshot(mode="ai")
        print(snap)
        u, pw, go = ref_of(snap, "textbox", "Username"), ref_of(snap, "textbox", "Password"), ref_of(snap, "button", "Sign in")
        check("G1 snapshot carries refs for the three login controls", all([u, pw, go]), snap)
        await page.get_by_ref(u).fill("demo"); await page.get_by_ref(pw).fill("s3cret")
        await page.get_by_ref(go).click(); await page.wait_for_url("**/portal")
        check("G2 click by ref logs in", page.url.endswith("/portal"))
        html = await page.content()
        check("G3 password never appears in the snapshot", "s3cret" not in await page.aria_snapshot(mode="ai"))
        # Route A: read the driven page's rendered HTML through Crawl4AI, no second navigation
        async with AsyncWebCrawler(config=BrowserConfig(headless=True, browser_mode="custom", cdp_url="http://127.0.0.1:9334", create_isolated_context=True)) as crawler:
            r = await crawler.arun("raw:" + html, config=CrawlerRunConfig(base_url=page.url))
            md = str(r.markdown)
            check("G4 route A: markdown holds the logged-in content", "Senior roles" in md and "Chair, Finance Committee" in md, md)
            check("G5 route A: relative links resolve against the page URL", base + "/job/1" in md, md)
        # dialogs and tabs through the public API
        seen = []
        async def on_dialog(d):
            seen.append(d.message); await d.accept()
        page.on("dialog", on_dialog)
        await page.get_by_role("button", name="Save search").click(); await page.wait_for_timeout(200)
        check("G6 dialog is observable and answerable", seen == ["Save search?"], seen)
        async with page.context.expect_page() as newp:
            await page.get_by_role("link", name="Open jobs in new tab").click()
        check("G7 new tab is observable", "All jobs" in await (await newp.value).content())
        await browser.close()
    chrome.terminate(); chrome2.terminate(); srv.shutdown()
    print(f"\n{PASSED} passed, {FAILED} failed"); sys.exit(1 if FAILED else 0)

asyncio.run(main())
