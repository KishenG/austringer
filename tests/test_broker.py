import asyncio
import json
import logging
import os
import re
import stat
import sys
import tempfile

os.environ["AUSTRINGER_TEST"] = "1"

from chrome import start_chrome
from fixture_site import serve, USER, PASSWORD, CODE
from tharness import check, done
from austringer import driver, policy, reader
from austringer.broker import Broker, EnvProvider, ExecProvider, OriginMismatch, ProviderError
from austringer.policy import Policy
from austringer.registry import Registry, PoolSource
from austringer.scrub import scrubber

LOGFILE = tempfile.mktemp(prefix="austringer-log-")
logging.basicConfig(filename=LOGFILE, level=logging.DEBUG)


def grant_for(base, login2=False):
    login = {"username": "textbox:Username", "password": "textbox:Password", "submit": "button:Sign in"}
    if login2:
        login["code"] = "textbox:Code"
    return {"site": "portal-a", "credential": {"ref": "vault:portal-a", "bound_origin": base}, "login": login,
            "logged_in": {"text": "Sign out"}}


async def main():
    srv, base = serve()
    chrome = start_chrome(9407)
    reg = Registry(source=PoolSource("http://127.0.0.1:9407"))
    s = await reg.open("agent-a", "main")
    await policy.install(s, Policy(origins=[base], allow_loopback_for_tests=True))
    grant = grant_for(base)
    broker = Broker(EnvProvider({"vault:portal-a": {"username": USER, "password": PASSWORD}}))
    await driver.navigate(s, base + "/login")
    res = await broker.login(s, grant)
    check("B1 login succeeds", res["status"] == "logged_in", res)
    logging.getLogger("t").warning("something went wrong with password %s", PASSWORD)
    logging.shutdown()
    streams = [repr(res), await driver.snapshot(s), (await reader.read(s)).markdown, open(LOGFILE).read(),
               repr(await driver.find(s, text="Sign"))]
    check("B2 the password is in no output stream", not any(PASSWORD in x for x in streams),
          [i for i, x in enumerate(streams) if PASSWORD in x])
    check("B2b the log scrubber replaced a deliberate leak", "[redacted]" in open(LOGFILE).read())
    grant_bad = dict(grant, credential={"ref": "vault:portal-a", "bound_origin": "https://other.example"})
    await driver.navigate(s, base + "/login")
    try:
        await broker.login(s, grant_bad)
        err = ""
    except OriginMismatch as e:
        err = str(e)
    check("B3 a page on the wrong origin gets no credential", err != "" and PASSWORD not in err, err)
    scrubber.add("p@ss w/rd&1")
    forms = ["p@ss w/rd&1", "p%40ss%20w%2Frd%261", "p%40ss+w%2Frd%261"]
    check("B4 scrub removes the value and its url-encoded forms",
          all("p@ss" not in broker.scrub(f"x {f} y") and "p%40ss" not in broker.scrub(f"x {f} y") for f in forms))
    # needs a human: a code field the grant does not list
    await driver.navigate(s, base + "/login2")
    res = await broker.login(s, grant)
    check("B5 an unlisted code field returns needs_human", res == {"status": "needs_human", "reason": "code"}, res)
    check("B5b nothing was typed into the form", await s.page.locator("input[name=u]").input_value() == "")
    # a footer form beside the login form is not a second factor
    await driver.navigate(s, base + "/logout")
    await driver.navigate(s, base + "/login3")
    res = await broker.login(s, grant)
    check("B5c a newsletter form outside the login form does not stop the login", res["status"] == "logged_in", res)
    # a two-step sign-in: email, a button, then the password appears
    await driver.navigate(s, base + "/logout")
    await driver.navigate(s, base + "/login4")
    two = dict(grant, login={"username": "textbox:Email", "next": "button:Log in with password",
                             "password": "textbox:Password", "submit": "button:Sign in"})
    res = await broker.login(s, two)
    check("B5d a two-step sign-in with login.next logs in", res["status"] == "logged_in", res)
    await driver.navigate(s, base + "/logout")
    await driver.navigate(s, base + "/login4")
    res = await broker.login(s, dict(two, login={k: v for k, v in two["login"].items() if k != "next"}))
    check("B5e without login.next the same page fails closed", res["status"] == "failed", res)
    # a logged-in marker that appears late
    await driver.navigate(s, base + "/logout")
    await driver.navigate(s, base + "/login5")
    res = await broker.login(s, dict(grant, logged_in={"text": "Sign out", "wait_s": 1}))
    check("B5f a marker later than wait_s reports failure", res["status"] == "failed", res)
    await driver.navigate(s, base + "/logout")
    await driver.navigate(s, base + "/login5")
    res = await broker.login(s, dict(grant, logged_in={"text": "Sign out", "wait_s": 8}))
    check("B5g logged_in.wait_s gives a slow marker time to appear", res["status"] == "logged_in", res)
    # a wrong password fails closed and says so without the value
    bad = Broker(EnvProvider({"vault:portal-a": {"username": USER, "password": "wrong-pass-123"}}))  # gitleaks:allow (deliberately wrong fake password)
    await driver.navigate(s, base + "/logout")
    await driver.navigate(s, base + "/login")
    res = await bad.login(s, grant)
    check("B6 a wrong password reports failure without the value",
          res["status"] == "failed" and "wrong-pass-123" not in repr(res), res)
    # exec provider: a list command, JSON on stdout
    script = tempfile.mktemp(suffix=".py")
    open(script, "w").write("import json,sys\nprint(json.dumps({'username':'%s','password':'%s','ref':sys.argv[1]}))\n" % (USER, PASSWORD))
    ex = Broker(ExecProvider([sys.executable, script]))
    await driver.navigate(s, base + "/login")
    res = await ex.login(s, grant)
    check("B7 an exec provider fills the login", res["status"] == "logged_in", res)
    try:
        ExecProvider("echo hi")
        shell = False
    except ValueError:
        shell = True
    check("B7b a shell string command is refused", shell)
    failing = ExecProvider([sys.executable, "-c", "import sys; print('SECRETVALUE'); sys.exit(3)"])
    try:
        await failing.get("x")
        leaked = ""
    except ProviderError as e:
        leaked = str(e)
    check("B7c a failing command's output is not in the error", "SECRETVALUE" not in leaked and leaked != "", leaked)
    # a time-based code from the provider fills the listed code field
    await driver.navigate(s, base + "/logout")
    await driver.navigate(s, base + "/login2")
    tb = Broker(EnvProvider({"vault:portal-a": {"username": USER, "password": PASSWORD, "totp": CODE}}))
    res = await tb.login(s, grant_for(base, login2=True))
    check("B8 a code from the provider fills the listed code field", res["status"] == "logged_in", res)
    check("B8b the code is in no output either", CODE not in repr(res) and CODE not in await driver.snapshot(s))
    # the page moves to another granted address while the vault is being read
    srv2, base2 = serve()
    await policy.install(s, Policy(origins=[base, base2], allow_loopback_for_tests=True))

    class Moves(EnvProvider):
        async def get(self, ref):
            await s.page.goto(base2 + "/login")
            return await super().get(ref)
    await driver.navigate(s, base + "/logout")
    try:
        await Broker(Moves({"vault:portal-a": {"username": USER, "password": PASSWORD}})).login(s, grant)
        moved = ""
    except OriginMismatch as e:
        moved = str(e)
    typed = [await b.input_value() for b in await s.page.locator("input:not([type=hidden])").all()]
    check("B9 a page that moves during the vault read gets nothing typed", moved and typed and not any(typed), (moved, typed))

    # a login that stops for a code leaves no password behind, and a revealed box stays out of pictures while it is there
    await driver.navigate(s, base + "/logout")
    await driver.navigate(s, base + "/login2")
    seen = {}

    class Looks:
        async def get_code(self, g):
            await s.page.evaluate("document.querySelector('input[name=p]').type = 'text'")
            seen["typed"] = await s.page.locator("input[name=p]").input_value()
            seen["hidden"] = await driver.screenshot(s)
            await s.page.evaluate("document.querySelector('input[name=p]').value = ''")
            seen["empty"] = await driver.screenshot(s)
            await s.page.evaluate("p => { document.querySelector('input[name=p]').value = p }", PASSWORD)
            return None
    res = await Broker(EnvProvider({"vault:portal-a": {"username": USER, "password": PASSWORD}}),
                       code_provider=Looks()).login(s, grant_for(base, login2=True))
    check("B10 the box the broker filled is not in a screenshot, even shown as plain text",
          seen["typed"] == PASSWORD and seen["hidden"] == seen["empty"])
    check("B11 a login that stops for a code clears the password", res.get("reason") == "code"
          and await s.page.locator("input[name=p]").input_value() == "", res)
    srv2.shutdown()
    await reg.close_all()
    chrome.terminate()
    srv.shutdown()
    done()


asyncio.run(main())
