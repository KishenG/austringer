"""The weekly digest: silent unless someone other than the owner or a bot did something."""
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
from weekly_digest import load_all, plan
from tharness import check, done

SINCE = "2026-12-14T08:00:00Z"
OWNER = "Owner"
REPO = {"full_name": "Owner/proj", "stargazers_count": 7, "forks_count": 2, "open_issues_count": 3}


def issue(n, login, created="2026-12-16T10:00:00Z", pr=False, labels=(), typ="User"):
    d = {"number": n, "title": f"item {n}", "html_url": f"https://github.com/Owner/proj/issues/{n}", "created_at": created,
         "user": {"login": login, "type": typ}, "labels": [{"name": x} for x in labels]}
    if pr:
        d["pull_request"] = {}
    return d


def comment(login, n=1, created="2026-12-16T11:00:00Z", typ="User"):
    return {"html_url": f"https://github.com/Owner/proj/issues/{n}#issuecomment-9", "issue_url": f"https://api.github.com/repos/Owner/proj/issues/{n}",
            "created_at": created, "user": {"login": login, "type": typ}}


check("D1 no activity gives an empty plan", plan([], [], REPO, OWNER, SINCE) == {})
check("D2 the owner's own issue and comment give an empty plan", plan([issue(1, "owner")], [comment("OWNER")], REPO, OWNER, SINCE) == {})
check("D3 bots give an empty plan", plan([issue(2, "dependabot[bot]", typ="Bot", pr=True), issue(3, "github-actions[bot]")], [comment("x[bot]", typ="Bot")], REPO, OWNER, SINCE) == {})
p = plan([issue(4, "stranger")], [], REPO, OWNER, SINCE)
check("D4 a stranger's issue gives a digest that links it", p.get("title", "").startswith("Weekly digest") and "#4" in p["body"] and "@stranger" in p["body"], p)
p = plan([issue(5, "stranger", pr=True)], [], REPO, OWNER, SINCE)
check("D5 a pull request is named as one", "pull request #5" in p.get("body", ""), p)
p = plan([issue(6, "owner", created="2026-11-01T00:00:00Z")], [comment("stranger", n=6)], REPO, OWNER, SINCE)
check("D6 a stranger's comment on an old issue gives a digest", "comment on #6" in p.get("body", ""), p)
check("D7 an item older than the window is ignored", plan([issue(7, "stranger", created="2026-12-01T00:00:00Z")], [], REPO, OWNER, SINCE) == {})
check("D8 an earlier digest issue is ignored", plan([issue(8, "stranger", labels=["digest"])], [], REPO, OWNER, SINCE) == {})
p = plan([issue(9, "stranger")], [], REPO, OWNER, SINCE)
check("D9 the digest states stars, forks and open items", "7 stars" in p["body"] and "2 forks" in p["body"] and "3 open" in p["body"], p)
check("D10 concatenated pages from gh api --paginate load", len(load_all(json.dumps([{"a": 1}]) + "\n" + json.dumps([{"a": 2}, {"a": 3}]))) == 3)

with tempfile.TemporaryDirectory() as d:
    for name, data in (("i.json", [issue(10, "stranger")]), ("c.json", []), ("r.json", REPO)):
        with open(os.path.join(d, name), "w") as f:
            json.dump(data, f)
    out = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "weekly_digest.py"),
                          os.path.join(d, "i.json"), os.path.join(d, "c.json"), os.path.join(d, "r.json"), "--owner", OWNER, "--since", SINCE],
                         capture_output=True, text=True)
    check("D11 the command prints the plan as JSON", out.returncode == 0 and "#10" in json.loads(out.stdout).get("body", ""), out.stderr)
done()
