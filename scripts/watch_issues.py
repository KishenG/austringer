#!/usr/bin/env python3
"""Turn the watcher's report into issues: one per newer release, one per advisory.

  watch_issues.py REPORT.json [CANARY.txt]   prints a JSON list of {title, labels, body}

.github/workflows/watch.yml opens each one with `gh issue create`, skipping a title that is already open.
"""
import json
import sys


def plan(report: dict, canary: str = "") -> list:
    canary_block = ("\n\nCanary against the new release (scratch environment):\n\n```\n" + canary.strip()[-3000:] + "\n```\n"
                    if canary.strip() else "\n\nCanary: not run.\n")
    issues = []
    for n in report.get("newer", []):
        issues.append({
            "title": f"upstream: {n['package']} {n['latest']} released (pinned {n['pinned']})",
            "labels": ["upstream"],
            "body": f"{n['package']} ({n['ecosystem']}) has a newer release than Austringer's pin.\n\n"
                    f"- Pinned: {n['pinned']}\n- Latest: {n['latest']}\n- Changelog: {n['changelog'] or 'not recorded'}"
                    + canary_block,
        })
    for a in report.get("advisories", []):
        ids = ", ".join(a["ids"])
        issues.append({
            "title": f"security: {a['package']} {a['version']} has an advisory ({ids})",
            "labels": ["security"],
            "body": f"OSV lists advisories for the pinned {a['package']} {a['version']} ({a['ecosystem']}).\n\n"
                    + "\n".join(f"- https://osv.dev/vulnerability/{i}" for i in a["ids"]),
        })
    return issues


if __name__ == "__main__":
    report = json.load(open(sys.argv[1]))
    canary = open(sys.argv[2]).read() if len(sys.argv) > 2 else ""
    json.dump(plan(report, canary), sys.stdout, indent=1)
    print()
