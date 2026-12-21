"""Save the steps that worked, replay them without the model, stop at the first step that matches nothing."""
import asyncio
import os
import re
import tempfile

os.environ["AUSTRINGER_TEST"] = "1"

import yaml

from chrome import start_chrome
from fixture_site import serve, USER, PASSWORD
from sitefix import write_site
from tharness import check, done
from austringer import driver, policy, routines, steplog
from austringer.broker import Broker, EnvProvider
from austringer.policy import Policy
from austringer.registry import PoolSource, Registry
from austringer.scrub import scrubber


def ref_of(snap, role, name):
    m = re.search(rf'{role} "{re.escape(name)}"[^\n]*\[ref=((?:f\d+)?e\d+)\]', snap)
    return m.group(1) if m else None


async def main():
    srv, base = serve()
    chrome = start_chrome(9451)
    sites = tempfile.mkdtemp(prefix="austringer-sites-")
    write_site(sites, base)
    reg = Registry(source=PoolSource("http://127.0.0.1:9451"))
    s = await reg.open("agent-a", "main", site="portal-a")
    await policy.install(s, Policy(origins=[base], allow_loopback_for_tests=True))
    s.grant = {"site": "portal-a", "credential": {"ref": "r", "bound_origin": base},
               "login": {"username": "textbox:Username", "password": "textbox:Password", "submit": "button:Sign in"},
               "logged_in": {"text": "Sign out"}}
    broker = Broker(EnvProvider({"r": {"username": USER, "password": PASSWORD}}))

    # a recorded run: log in through the broker, search the echo page, open a job
    await driver.navigate(s, base + "/login")
    res = await broker.login(s, s.grant)
    steplog.of(s).add({"login": True})
    await driver.navigate(s, base + "/portal")
    snap = await driver.snapshot(s)
    await driver.click(s, ref_of(snap, "link", "Chair, Finance Committee"))
    recorded_url = s.page.url
    check("R1 the recorded run reaches the job page", recorded_url.endswith("/job/1"), recorded_url)

    out = routines.save(s, sites, "open-chair")
    path = os.path.join(sites, "portal-a", "routines", "open-chair.yaml")
    doc = yaml.safe_load(open(path))
    kinds = [list(st)[0] for st in doc["steps"]]
    check("R2 the routine file holds role-and-name steps", kinds == ["navigate", "login", "navigate", "click"]
          and doc["steps"][3]["click"] == ["link", "Chair, Finance Committee"], doc["steps"])
    check("R3 no ref and no password is in the file", not re.search(r"\be\d+\b", open(path).read()) and PASSWORD not in open(path).read()
          and USER not in open(path).read(), open(path).read())

    steplog.of(s).reset()
    await driver.navigate(s, base + "/logout")
    steplog.of(s).reset()
    login = lambda sess: broker.login(sess, sess.grant)
    r = await routines.run(s, sites, "open-chair", login=login)
    check("R4 replay reaches the same page as the recorded run", r["status"] == "done" and r["url"] == recorded_url, r)
    check("R4b replay did not add itself to the step log", steplog.of(s).steps == [])

    # a parameter: type a value, save with it as a parameter, replay with another
    await driver.navigate(s, base + "/upload")
    snap = await driver.snapshot(s)
    await driver.navigate(s, base + "/login")
    snap = await driver.snapshot(s)
    await driver.type_text(s, ref_of(snap, "textbox", "Username"), "alice-query")
    routines.save(s, sites, "type-user", params={"who": "alice-query"})
    doc = yaml.safe_load(open(os.path.join(sites, "portal-a", "routines", "type-user.yaml")))
    check("R5 a recorded value becomes a parameter", {"fill": ["textbox", "Username", "$who"]} in doc["steps"] and doc["params"] == ["who"], doc)
    await driver.navigate(s, base + "/login")
    r = await routines.run(s, sites, "type-user", {"who": "bob"})
    got = await s.page.locator("input[name=u]").input_value()
    check("R5b replay fills the parameter's value", r["status"] == "done" and got == "bob", (r, got))
    try:
        await routines.run(s, sites, "type-user", {})
        missing = False
    except routines.RoutineError as e:
        missing = "$who" in str(e)
    check("R5c a missing parameter is refused before any step runs", missing)

    # the step that matches nothing stops the replay
    steplog.of(s).reset()
    await driver.navigate(s, base + "/portal")
    snap = await driver.snapshot(s)
    await driver.click(s, ref_of(snap, "button", "Save search"))
    await driver.handle_dialog(s, accept=True)
    routines.save(s, sites, "save-search")
    rp = os.path.join(sites, "portal-a", "routines", "save-search.yaml")
    text = open(rp).read().replace("Save search", "Store search")
    open(rp, "w").write(text)       # the site renamed its button
    await driver.navigate(s, base + "/portal")
    r = await routines.run(s, sites, "save-search")
    check("R6 a renamed button stops the replay at that step", r["status"] == "stopped" and r["step"] == 2
          and "Store search" in r["reason"], r)
    check("R6b the stop returns a fresh snapshot to continue from", "[ref=" in r.get("snapshot", "") and "Save search" in r["snapshot"])

    # secrets
    await driver.navigate(s, base + "/login")
    snap = await driver.snapshot(s)
    await driver.type_text(s, ref_of(snap, "textbox", "Password"), "hunter2-typed-by-agent")
    try:
        routines.save(s, sites, "bad")
        refused = False
    except routines.RoutineError as e:
        refused = "password" in str(e) and "browser_login" in str(e)
    check("R7 a password typed by the agent blocks the save", refused)
    check("R7b no file was written for it", not os.path.exists(os.path.join(sites, "portal-a", "routines", "bad.yaml")))
    steplog.of(s).reset()
    scrubber.add("known-secret-value")
    snap = await driver.snapshot(s)
    await driver.type_text(s, ref_of(snap, "textbox", "Username"), "known-secret-value")
    try:
        routines.save(s, sites, "bad2")
        refused = False
    except routines.RoutineError:
        refused = True
    check("R7c a value the broker is hiding cannot be saved", refused)
    steplog.of(s).reset()

    # names and sites
    for bad in ("../x", "A b", "", "x/y"):
        try:
            routines.save(s, sites, bad)
            ok = False
        except routines.RoutineError:
            ok = True
        check(f"R8 routine name {bad!r} is refused", ok)
    try:
        await routines.run(s, sites, "nonexistent")
        none = False
    except routines.RoutineError:
        none = True
    check("R9 an unknown routine is refused", none)

    # the policy still governs replay
    open(os.path.join(sites, "portal-a", "routines", "evil.yaml"), "w").write(
        yaml.safe_dump({"name": "evil", "site": "portal-a", "steps": [{"navigate": "https://evil.example/"}]}))
    r = await routines.run(s, sites, "evil")
    check("R10 replay is bound by the site grant: an outside navigation stops it", r["status"] == "stopped" and "refused" in r["reason"].lower(), r)
    await reg.close_all()
    chrome.terminate()
    srv.shutdown()
    done()


asyncio.run(main())
