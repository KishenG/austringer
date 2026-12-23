"""Fail when a commit message or the pull request text carries a private AI session link.

    python3 scripts/session_links.py <base>..<head>

PR_TITLE and PR_BODY, when set, are checked too. Exit 0 clean, 1 found, 2 could not check.
The link itself is never printed, because CI logs here are public.
"""
import os
import re
import subprocess
import sys

LINK = re.compile(r"(?im)^\s*claude-session\s*:|claude\.ai/code/session_")


def found(texts):
    return [name for name, text in texts if LINK.search(text)]


def main(argv):
    if len(argv) != 1:
        print(__doc__.strip())
        return 2
    log = subprocess.run(["git", "log", "--format=%h%x00%B%x01", argv[0]], capture_output=True, text=True)
    if log.returncode != 0:
        print("could not read the commit range:", log.stderr.strip())
        return 2
    texts = []
    for entry in log.stdout.split("\x01"):
        if "\x00" in entry:
            sha, message = entry.strip().split("\x00", 1)
            texts.append((f"commit {sha}", message))
    texts += [("pull request title", os.environ.get("PR_TITLE", "")),
              ("pull request body", os.environ.get("PR_BODY", ""))]
    hits = found(texts)
    for name in hits:
        print(f"session link in {name}: remove it")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
