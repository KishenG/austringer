#!/usr/bin/env python3
"""Weekly digest of activity on the repository, with no model involved.

  weekly_digest.py ISSUES.json COMMENTS.json REPO.json --owner OWNER [--since ISO] [--repo NAME]

ISSUES.json is `gh api repos/OWNER/REPO/issues?since=...&state=all` (pull requests included),
COMMENTS.json is `gh api repos/OWNER/REPO/issues/comments?since=...`, REPO.json is
`gh api repos/OWNER/REPO`. Each file may hold several concatenated JSON arrays, as `gh api --paginate` writes them.

It prints `{}` when nobody but the owner and bots did anything, and otherwise
`{"title": ..., "body": ...}`. .github/workflows/digest.yml opens that as one issue assigned to the owner,
so a quiet week sends nothing.
"""
import argparse
import json
import sys


def load_all(text: str) -> list:
    """Every item of every JSON array in `text` (pages from `gh api --paginate`)."""
    dec, i, items = json.JSONDecoder(), 0, []
    text = text.strip()
    while i < len(text):
        obj, j = dec.raw_decode(text, i)
        items.extend(obj if isinstance(obj, list) else [obj])
        i = j
        while i < len(text) and text[i].isspace():
            i += 1
    return items


def _outsider(user: dict, owner: str) -> bool:
    login = (user or {}).get("login", "")
    return bool(login) and login.lower() != owner.lower() and (user or {}).get("type") != "Bot" and not login.endswith("[bot]")


def plan(issues: list, comments: list, repo: dict, owner: str, since: str, name: str = "") -> dict:
    """{} for a quiet week, else {title, body}."""
    new_items, talk = [], []
    for it in issues:
        if any(lb.get("name") == "digest" for lb in it.get("labels", [])):
            continue
        if it.get("created_at", "") >= since and _outsider(it.get("user"), owner):
            kind = "pull request" if "pull_request" in it else "issue"
            new_items.append((kind, it))
    for c in comments:
        if c.get("created_at", "") >= since and _outsider(c.get("user"), owner):
            talk.append(c)
    if not new_items and not talk:
        return {}
    lines = [f"Activity on {name or repo.get('full_name', 'the repository')} since {since[:10]}, from people other than the owner and bots.", ""]
    if new_items:
        lines.append("**New**")
        for kind, it in new_items:
            lines.append(f"- {kind} #{it['number']}: [{it['title']}]({it['html_url']}) by @{it['user']['login']}")
        lines.append("")
    if talk:
        lines.append("**New comments**")
        for c in talk:
            lines.append(f"- [comment on #{c['issue_url'].rsplit('/', 1)[-1]}]({c['html_url']}) by @{c['user']['login']}")
        lines.append("")
    lines.append(f"For information: {repo.get('stargazers_count', 0)} stars, {repo.get('forks_count', 0)} forks, {repo.get('open_issues_count', 0)} open issues and pull requests.")
    return {"title": f"Weekly digest {since[:10]} to now", "body": "\n".join(lines) + "\n"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("issues")
    ap.add_argument("comments")
    ap.add_argument("repo")
    ap.add_argument("--owner", required=True)
    ap.add_argument("--since", required=True)
    ap.add_argument("--name", default="")
    a = ap.parse_args(argv)
    issues = load_all(open(a.issues).read())
    comments = load_all(open(a.comments).read())
    repo = (load_all(open(a.repo).read()) or [{}])[0]
    json.dump(plan(issues, comments, repo, a.owner, a.since, a.name), sys.stdout, indent=1)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
