"""First-time setup: `austringer init` writes a home folder the server can run from, once, and stores only hashes."""
import contextlib
import hashlib
import io
import os
import stat
import sys
import tempfile

os.environ["AUSTRINGER_TEST"] = "1"

import yaml

from tharness import check, done
from austringer import __version__, cli, setup
from austringer.server import load_agents
from austringer.sites import load_grant, require_terms


def run(*argv, stdin=None):
    out, err, was = io.StringIO(), io.StringIO(), sys.stdin
    sys.stdin = io.StringIO(stdin or "")
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
    finally:
        sys.stdin = was
    return code, out.getvalue(), err.getvalue()


def after(text, label):
    return text.split(label, 1)[1].split()[0]


def tree(root):
    return {os.path.join(d, f): open(os.path.join(d, f)).read() for d, _, fs in os.walk(root) for f in fs}


top = tempfile.mkdtemp(prefix="austringer-setup-")
home = os.path.join(top, "home")
code, out, _ = run("init", home, "--docker")
check("U1 init succeeds", code == 0, out)
token, password = after(out, "Agent token:"), after(out, "Approver password:")
files = tree(home)
check("U2 neither the token nor the password is stored", not any(token in t or password in t for t in files.values()))
agents = load_agents(os.path.join(home, "config", "agents.yaml"))
check("U3 the stored hash is the token's", hashlib.sha256(token.encode()).hexdigest() in str(agents), agents)
modes = {n: stat.S_IMODE(os.stat(os.path.join(home, n)).st_mode)
         for n in ("config", "profiles", "config/agents.yaml", "config/credentials.yaml", "config/approver")}
check("U4 private files are private", all(m & 0o077 == 0 for m in modes.values()), {k: oct(v) for k, v in modes.items()})
grant = load_grant(os.path.join(home, "sites"), "example")
require_terms(os.path.join(home, "sites"), "example")
check("U5 the example grant opens and its terms record is complete", grant.origins == ["https://example.com"], grant)

compose = yaml.safe_load(files[os.path.join(home, "compose.yaml")])
env = dict(l.split("=", 1) for l in files[os.path.join(home, ".env")].splitlines() if l and l[0] != "#")
check("U6 compose runs this version, as this user", env["AUSTRINGER_VERSION"] == __version__ and
      env["AUSTRINGER_UID"] == str(os.getuid()), env)
ports = [p for s in compose["services"].values() for p in s.get("ports", [])]
check("U7 every published port is on this machine only", ports and all(p.startswith("127.0.0.1:") for p in ports), ports)
check("U8 the browser and the window publish nothing", not any(compose["services"][s].get("ports") for s in ("browser", "window")))
check("U9 the config folder is read-only in the container", "./config:/config:ro" in compose["services"]["austringer"]["volumes"])

code, out, err = run("init", home)
check("U10 a second init refuses and changes nothing", code == 1 and "Nothing was changed" in err and tree(home) == files, err)

code, out, _ = run("add-agent", "second", "--home", home)
new = load_agents(os.path.join(home, "config", "agents.yaml"))
second = after(out, "shown once:")
check("U11 a second agent is added beside the first", code == 0 and len(new) == 2 and
      hashlib.sha256(second.encode()).hexdigest() in str(new), new)
check("U12 a name in use is refused", run("add-agent", "second", "--home", home)[0] == 1)
check("U13 a name that is not plain is refused", run("add-agent", "a: b", "--home", home)[0] == 1
      and run("add-agent", "a" * 65, "--home", home)[0] == 1)
run("add-agent", "no", "--home", home)
check("U13b a name YAML reads as something else stays a name, once", "no" in load_agents(os.path.join(home, "config", "agents.yaml")).values()
      and run("add-agent", "no", "--home", home)[0] == 1)
path = os.path.join(home, "config", "agents.yaml")
flow = f'agents: [{{token_sha256: "{"0" * 64}", namespace: one}}]\n'
with open(path, "w") as f:
    f.write(flow)
check("U14 a file laid out another way is left alone", run("add-agent", "two", "--home", home)[0] == 1 and open(path).read() == flow)

before = open(os.path.join(home, "config", "approver")).read()
check("U15 a short password is refused", run("password", "--home", home, stdin="short\n")[0] == 1
      and open(os.path.join(home, "config", "approver")).read() == before)
check("U16 a new password is stored as a new hash", run("password", "--home", home, stdin="a long password\n")[0] == 0
      and open(os.path.join(home, "config", "approver")).read() != before)

env = {"AUSTRINGER_SITES": "/elsewhere"}
os.remove(os.path.join(home, "config", "credentials.yaml"))
setup.home_defaults(home, env)
check("U17 a home folder fills what is not set, and only that", env["AUSTRINGER_SITES"] == "/elsewhere"
      and env["AUSTRINGER_PROFILES"] == os.path.join(home, "profiles") and "AUSTRINGER_CREDENTIALS" not in env, env)
check("U18 a folder that is not a home is refused", run("--stdio", "--home", top)[0] == 2)
done()
