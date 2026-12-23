"""No commit message or pull request text carries a private session link."""
import os
import subprocess
import sys
import tempfile

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "session_links.py")
sys.path.insert(0, os.path.dirname(SCRIPT))
from tharness import check, done

LINK = "https://claude.ai/code/" + "session_01AbCdEfGh"
TRAILER = "Claude-" + "Session: " + LINK


def run(cwd, rev_range, **text):
    env = {k: v for k, v in os.environ.items() if not k.startswith("PR_")}
    env.update(text)
    return subprocess.run([sys.executable, SCRIPT, rev_range], cwd=cwd, env=env, capture_output=True, text=True)


with tempfile.TemporaryDirectory() as d:
    def git(*a):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.test", *a], cwd=d, check=True,
                       capture_output=True)

    def commit(msg):
        git("commit", "--allow-empty", "-q", "-m", msg)

    git("init", "-q", "-b", "main")
    commit("chore: start\n\n" + TRAILER)
    git("branch", "base")
    commit("docs: clean\n\nCo-authored-by: Claude <noreply@anthropic.com>")
    r = run(d, "base..HEAD")
    check("S1 a clean commit passes, and history before the range is not read", r.returncode == 0, r.stdout + r.stderr)
    r = run(d, "base..HEAD", PR_TITLE="docs: x", PR_BODY="What changed.\n\n" + LINK)
    check("S2 a link in the pull request text fails", r.returncode == 1 and "pull request body" in r.stdout, r.stdout)
    check("S3 the link itself is not printed", "session_01" not in r.stdout + r.stderr, r.stdout)
    commit("fix: y\n\n" + TRAILER)
    r = run(d, "base..HEAD")
    check("S4 a session trailer in a commit message fails", r.returncode == 1 and "commit " in r.stdout, r.stdout)
    r = run(d, "nonsense..HEAD")
    check("S5 an unreadable range is not a pass", r.returncode == 2, str(r.returncode))

done()
