"""The issue plan: a newer release opens an `upstream` issue with the canary result, an advisory a `security` one."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
from watch_issues import plan
from tharness import check, done

none = {"pins": {}, "newer": [], "advisories": []}
check("I1 an empty report opens no issue", plan(none) == [])
newer = {"newer": [{"package": "playwright", "ecosystem": "PyPI", "pinned": "1.40.0", "latest": "1.66.0", "changelog": "https://x/y"}], "advisories": []}
p = plan(newer, "14 passed, 0 failed")
check("I2 a newer release opens one upstream issue with the changelog and canary result",
      len(p) == 1 and p[0]["labels"] == ["upstream"] and "https://x/y" in p[0]["body"] and "14 passed" in p[0]["body"], p)
adv = {"newer": [], "advisories": [{"package": "requests", "ecosystem": "PyPI", "version": "2.19.0", "ids": ["GHSA-aaaa", "PYSEC-1"]}]}
p = plan(adv)
check("I3 an advisory opens one security issue naming every id", len(p) == 1 and p[0]["labels"] == ["security"] and "GHSA-aaaa" in p[0]["title"] and "PYSEC-1" in p[0]["body"], p)
check("I4 both together open two issues", len(plan({"newer": newer["newer"], "advisories": adv["advisories"]})) == 2)
check("I5 without a canary result the issue says so", "Canary: not run" in plan(newer)[0]["body"])
done()
