import asyncio, re, sys, subprocess, time, urllib.request, os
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
    chrome = subprocess.Popen([os.environ["CHROME"], "--headless=new", "--no-sandbox", "--remote-debugging-port=9335",
        "--user-data-dir=/tmp/spike/profile3", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try: urllib.request.urlopen("http://127.0.0.1:9335/json/version"); break
        except Exception: time.sleep(0.2)
    cfg = BrowserConfig(headless=True, verbose=False, browser_mode="custom", cdp_url="http://127.0.0.1:9335", create_isolated_context=True)
    async with AsyncWebCrawler(config=cfg) as crawler:
        await crawler.arun(base + "/login", config=CrawlerRunConfig(session_id="agent-1", verbose=False))
        context, page, _ = crawler.crawler_strategy.browser_manager.sessions["agent-1"]
        snap = await page.aria_snapshot(mode="ai")
        u, pw, go = ref_of(snap, "textbox", "Username"), ref_of(snap, "textbox", "Password"), ref_of(snap, "button", "Sign in")
        check("B1 session page is reachable and carries refs", all([u, pw, go]), snap)
        await page.get_by_ref(u).fill("demo"); await page.get_by_ref(pw).fill("s3cret")
        await page.get_by_ref(go).click(); await page.wait_for_url("**/portal")
        r = await crawler.arun(page.url, config=CrawlerRunConfig(session_id="agent-1", js_only=True, verbose=False))
        md = str(r.markdown)
        check("B2 route B reads the live page with js_only, no second navigation", "Senior roles" in md and "Chair, Finance Committee" in md, md)
        check("B3 the login cookie was used, not re-submitted", r.success and "Welcome back" in md)
        r2 = await crawler.arun(base + "/jobs", config=CrawlerRunConfig(session_id="agent-2", verbose=False))
        check("B4 a second session id loads its own page", r2.success and "All jobs" in str(r2.markdown), (r2.success, r2.error_message))
        ctx2 = crawler.crawler_strategy.browser_manager.sessions["agent-2"][0]
        check("B5 characterisation: session ids on one crawler SHARE a context, so isolation needs one crawler per agent", ctx2 is context)
    chrome.terminate(); srv.shutdown()
    print(f"\n{PASSED} passed, {FAILED} failed"); sys.exit(1 if FAILED else 0)
asyncio.run(main())
