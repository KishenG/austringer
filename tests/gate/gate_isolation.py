import asyncio, sys, subprocess, time, urllib.request, os
from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from chrome import start_chrome
from fixture_site import serve
PASSED = FAILED = 0
def check(name, cond, detail=""):
    global PASSED, FAILED
    if cond: PASSED += 1; print("PASS", name)
    else: FAILED += 1; print("FAIL", name, detail)
async def login(crawler, base, sid):
    await crawler.arun(base + "/login", config=CrawlerRunConfig(session_id=sid, verbose=False))
    ctx, page, _ = crawler.crawler_strategy.browser_manager.sessions[sid]
    await page.locator("input[name=u]").fill("demo"); await page.locator("input[name=p]").fill("s3cret")
    await page.get_by_role("button", name="Sign in").click(); await page.wait_for_url("**/portal")
    return ctx, page
async def main():
    srv, base = serve()
    chrome = start_chrome(9336)
    for _ in range(50):
        try: urllib.request.urlopen("http://127.0.0.1:9336/json/version"); break
        except Exception: time.sleep(0.2)
    cfg = lambda: BrowserConfig(headless=True, verbose=False, browser_mode="custom", cdp_url="http://127.0.0.1:9336", create_isolated_context=True)
    async with AsyncWebCrawler(config=cfg()) as a, AsyncWebCrawler(config=cfg()) as b:
        ctx_a, page_a = await login(a, base, "agent-a")
        await b.arun(base + "/portal", config=CrawlerRunConfig(session_id="agent-b", verbose=False))
        ctx_b, page_b, _ = b.crawler_strategy.browser_manager.sessions["agent-b"]
        check("C1 one crawler per agent gives separate contexts", ctx_a is not ctx_b)
        check("C2 agent B is not logged in by agent A's cookie", page_b.url.endswith("/login"), page_b.url)
    chrome.terminate(); srv.shutdown()
    print(f"\n{PASSED} passed, {FAILED} failed"); sys.exit(1 if FAILED else 0)
asyncio.run(main())
