"""The approver password in a real browser: the origin a browser names is what decides, so a client library cannot prove it."""
import asyncio
import os

os.environ["AUSTRINGER_TEST"] = "1"

from aiohttp import web
from playwright.async_api import async_playwright

from tharness import check, done
from austringer.approval import Approvals
from austringer.gate import PasswordGate, hash_password
from austringer.handoff import Handoff
from austringer.viewer import Viewer

PASSWORD = "correct horse battery"


class FakeSession:
    name, namespace, site, identity = "main", "agent-a", "portal-a", "main"
    grant = policy = window = human_until = context = page = None
    human_in_control = False


async def main():
    approvals = Approvals(base_url="", gate=PasswordGate(hash_password(PASSWORD)), require_identity=True)
    handoff = Handoff(base_url="")
    viewer = Viewer(handoff, approvals=approvals, port=0)
    await viewer.start()
    approvals.base_url = handoff.base_url = f"http://127.0.0.1:{viewer.port}"

    def ask():
        return approvals.request("agent-a", "portal-a", "main", "https://portal-a.example/login")["approve"]

    target = []

    async def attack(request):
        return web.Response(content_type="text/html", text=f"<form method=post action='{target[0]}'>"
                            "<input name=decision value=site-12h><button>x</button></form>")
    other = web.Application()
    other.router.add_get("/", attack)
    runner = web.AppRunner(other)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    neighbour = f"http://127.0.0.1:{runner.addresses[0][1]}"

    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=os.environ.get("CHROME"))
        page = await (await browser.new_context()).new_page()
        link = ask()
        await page.goto(link)
        await page.fill("input[type=password]", "not the password")
        await page.click("button")
        check("B1 a wrong password says so", "not right" in await page.inner_text("body"), await page.content())
        await page.fill("input[type=password]", PASSWORD)
        await page.click("button")
        check("B2 the right one opens the link that was asked for", page.url == link and "Approve a login?" in await page.inner_text("body"), page.url)
        await page.click("text=Approve this login")
        check("B3 the decision is taken", "Recorded: once" in await page.inner_text("body"), await page.content())
        check("B4 and it counts", approvals.consume("agent-a", "portal-a", "main"))
        await page.goto((await handoff.request(FakeSession(), site="portal-a"))["view"])
        await page.wait_for_function("document.getElementById('st').textContent.includes('ended')", timeout=10000)
        check("B5 the live view's own websocket is let in", True)     # the fake session has no page, so it ends at once
        link = ask()
        target.append(link)
        await page.goto(neighbour)
        await page.click("button")
        check("B6 a page on another port cannot decide for a signed-in approver", "another site" in await page.inner_text("body")
              and not approvals.consume("agent-a", "portal-a", "main"), await page.content())
        await browser.close()
    await viewer.stop()
    await runner.cleanup()


asyncio.run(main())
done()
