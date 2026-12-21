"""Only the records added since the last run are returned. The fixture list grows between runs."""
import asyncio
import json
import os
import stat
import tempfile

os.environ["AUSTRINGER_TEST"] = "1"

import fixture_site
from chrome import start_chrome
from fixture_site import serve, USER, PASSWORD
from sitefix import write_site
from tharness import check, done
from austringer import driver, policy, records
from austringer.broker import Broker, EnvProvider
from austringer.policy import Policy
from austringer.registry import PoolSource, Registry
from austringer.sites import GrantError

SCHEMA = {"name": "roles", "baseSelector": "li.rec", "fields": [
    {"name": "title", "selector": "a.t", "type": "text"},
    {"name": "organisation", "selector": ".o", "type": "text"},
    {"name": "closing_date", "selector": ".c", "type": "text"},
    {"name": "link", "selector": "a.t", "type": "attribute", "attribute": "href"}]}


async def main():
    srv, base = serve()
    chrome = start_chrome(9461)
    sites = tempfile.mkdtemp(prefix="austringer-sites-")
    profiles_dir = tempfile.mkdtemp(prefix="austringer-prof-")
    write_site(sites, base)
    write_site(sites, base, site="portal-b")
    for site in ("portal-a", "portal-b"):
        json.dump(SCHEMA, open(os.path.join(sites, site, "schema.json"), "w"))
    reg = Registry(source=PoolSource("http://127.0.0.1:9461"), profiles_base=profiles_dir)
    s = await reg.open("agent-a", "main", site="portal-a", identity="default")
    await policy.install(s, Policy(origins=[base], allow_loopback_for_tests=True))
    grant = {"site": "portal-a", "credential": {"ref": "r", "bound_origin": base},
             "login": {"username": "textbox:Username", "password": "textbox:Password", "submit": "button:Sign in"},
             "logged_in": {"text": "Sign out"}}
    await driver.navigate(s, base + "/login")
    await Broker(EnvProvider({"r": {"username": USER, "password": PASSWORD}})).login(s, grant)

    await driver.navigate(s, base + "/records")
    r1 = await records.read_new(s, sites, profiles_dir)
    check("N1 the first run returns every record", r1["total_on_page"] == 2 and len(r1["new"]) == 2 and r1["already_seen"] == 0, r1)
    check("N1b a record carries title, organisation, closing date and an absolute link",
          r1["new"][0]["title"] == "Chair, Finance Committee" and r1["new"][0]["organisation"] == "Northside Trust"
          and r1["new"][0]["closing_date"] == "2027-01-15" and r1["new"][0]["link"] == base + "/job/1", r1["new"][0])

    r2 = await records.read_new(s, sites, profiles_dir)
    check("N2 an unchanged list returns nothing new", r2["new"] == [] and r2["already_seen"] == 2, r2)

    fixture_site.RECORDS.append({"title": "Trustee, Arts Council", "org": "Westside Arts", "closing": "2027-02-01", "href": "/job/3"})
    await driver.navigate(s, base + "/records")
    r3 = await records.read_new(s, sites, profiles_dir)
    check("N3 the second run returns only the added record", [x["title"] for x in r3["new"]] == ["Trustee, Arts Council"] and r3["already_seen"] == 2, r3)

    fixture_site.RECORDS[0]["title"] = "Chair, Finance and Audit Committee"
    await driver.navigate(s, base + "/records")
    r4 = await records.read_new(s, sites, profiles_dir)
    check("N4 a reworded title on the same link is not new", r4["new"] == [], r4)

    seen_path = os.path.join(profiles_dir, "portal-a", "default", "seen.json")
    mode = stat.S_IMODE(os.stat(seen_path).st_mode)
    body = open(seen_path).read()
    check("N5 the seen file is mode 0600 and holds hashes, not links or titles",
          mode == 0o600 and "/job/" not in body and "Chair" not in body and "Northside" not in body, (oct(mode), body[:120]))

    await reg.close(s.namespace, s.name)
    s2 = await reg.open("agent-a", "main", site="portal-b", identity="default")
    await policy.install(s2, Policy(origins=[base], allow_loopback_for_tests=True))
    await driver.navigate(s2, base + "/login")
    await Broker(EnvProvider({"r": {"username": USER, "password": PASSWORD}})).login(s2, {**grant, "site": "portal-b"})
    await driver.navigate(s2, base + "/records")
    r5 = await records.read_new(s2, sites, profiles_dir)
    check("N6 another site keeps its own seen set", len(r5["new"]) == 3, r5)

    await driver.navigate(s2, base + "/jobs")
    r6 = await records.read_new(s2, sites, profiles_dir)
    check("N7 a page the schema does not match says so instead of reporting nothing new",
          r6["new"] == [] and r6.get("warnings"), r6)

    os.remove(os.path.join(sites, "portal-b", "schema.json"))
    try:
        await records.read_new(s2, sites, profiles_dir)
        missing = False
    except GrantError as e:
        missing = "schema.json" in str(e)
    check("N8 a site without a schema is refused", missing)
    check("N9 the record key ignores everything but the link",
          records.key_of({"link": "https://x/1", "title": "a"}) == records.key_of({"link": "https://x/1", "title": "b"})
          and records.key_of({"link": "https://x/1"}) != records.key_of({"link": "https://x/2"}))
    await reg.close_all()
    chrome.terminate()
    srv.shutdown()
    done()


asyncio.run(main())
