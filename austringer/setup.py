"""First-time setup: `austringer init` writes a working home folder; `add-agent` and `password` change it later.

A home folder holds everything one installation needs:

    config/agents.yaml        hashes of the agents' tokens
    config/credentials.yaml   site logins, if you use the built-in file
    config/approver           hash of the approver password
    sites/ profiles/ audit/   grants, stored logins, the log

With `--docker` it also gets compose.yaml and .env, for the published images. A token or password is printed once and
never stored.
"""
import argparse
import getpass
import hashlib
import os
import re
import secrets
import subprocess
import sys
from importlib import resources

from austringer import __version__
from austringer.gate import hash_password

COMMANDS = ("init", "add-agent", "password", "install-browser")
NAMESPACE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
MCP_URL = "http://127.0.0.1:8931/mcp"


class SetupError(Exception):
    pass


def home_defaults(home: str, env=os.environ):
    """Point the settings that are not already set at a home folder. A file that is not there stays unset."""
    home = os.path.abspath(os.path.expanduser(home))
    if not os.path.isdir(os.path.join(home, "sites")):
        raise SetupError(f"{home} is not an Austringer home folder; make one with `austringer init {home}`")
    env.setdefault("AUSTRINGER_SITES", os.path.join(home, "sites"))
    env.setdefault("AUSTRINGER_PROFILES", os.path.join(home, "profiles"))
    env.setdefault("AUSTRINGER_AUDIT", os.path.join(home, "audit", "audit.jsonl"))
    for name, file in (("AUSTRINGER_AGENTS", "agents.yaml"), ("AUSTRINGER_CREDENTIALS", "credentials.yaml"),
                       ("AUSTRINGER_APPROVER_PASSWORD_FILE", "approver")):
        path = os.path.join(home, "config", file)
        if os.path.isfile(path):
            env.setdefault(name, path)


def _write(path: str, text: str, mode: int = 0o644):
    """A new file, never over an old one, with its mode set before anything is in it."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode), "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _template(name: str) -> str:
    return (resources.files("austringer") / "templates" / name).read_text(encoding="utf-8")


def _agent_entry(namespace: str, token: str) -> str:
    digest = hashlib.sha256(token.encode()).hexdigest()
    return f'  - token_sha256: "{digest}"\n    namespace: "{namespace}"\n'


def init(folder: str, docker: bool) -> str:
    folder = os.path.abspath(os.path.expanduser(folder))
    made = ("config", "sites", "profiles", "audit") + (("compose.yaml", ".env") if docker else ())
    there = [n for n in made if os.path.lexists(os.path.join(folder, n))]
    if there:
        raise SetupError(f"{folder} already holds {', '.join(there)}. Nothing was changed; choose another folder.")
    token, password = secrets.token_urlsafe(32), secrets.token_urlsafe(15)
    os.makedirs(folder, exist_ok=True)
    os.makedirs(os.path.join(folder, "config"), mode=0o700)
    os.makedirs(os.path.join(folder, "profiles"), mode=0o700)
    os.makedirs(os.path.join(folder, "audit"))
    _write(os.path.join(folder, "config", "agents.yaml"), _template("agents.yaml") + _agent_entry("me", token), 0o600)
    _write(os.path.join(folder, "config", "credentials.yaml"), _template("credentials.yaml"), 0o600)
    _write(os.path.join(folder, "config", "approver"), hash_password(password) + "\n", 0o600)
    for name in ("site.yaml", "TERMS.md"):
        _write(os.path.join(folder, "sites", "example", name), _template(f"example/{name}"))
    if docker:
        _write(os.path.join(folder, "compose.yaml"), _template("compose.yaml"))
        uid, gid = (os.getuid(), os.getgid()) if hasattr(os, "getuid") else (1000, 1000)
        _write(os.path.join(folder, ".env"), _template("env").format(version=__version__, uid=uid, gid=gid))
        start = ("Start it, from the new folder:\n\n    docker compose up -d --wait\n\nThen connect your agent. For Claude Code:\n\n"
                 f"    claude mcp add --transport http austringer {MCP_URL} --header \"Authorization: Bearer {token}\"\n")
        shown = f"Agent token:        {token}\n"
    else:
        start = ("Install the browser, once:\n\n    austringer install-browser\n\nThen connect your agent. For Claude Code:\n\n"
                 f"    claude mcp add austringer -- austringer --stdio --home \"{folder}\"\n")
        shown = f"Agent token:        {token}   (only for --http)\n"
    return (f"Austringer {__version__} is set up. Keep these two; they are shown once and only their hashes are stored.\n\n"
            f"{shown}Approver password:  {password}\n\n{start}\n"
            "Ask the agent to open a session on `example`, go to https://example.com/ and read it.\n")


def _config(home: str, name: str) -> str:
    path = os.path.join(os.path.abspath(os.path.expanduser(home)), "config", name)
    if not os.path.isfile(path):
        raise SetupError(f"{path} does not exist; make the folder with `austringer init`")
    return path


def add_agent(home: str, namespace: str) -> str:
    import yaml
    if not NAMESPACE.fullmatch(namespace):
        raise SetupError("an agent's name holds letters, digits, dot, dash and underscore, 64 at most")
    path = _config(home, "agents.yaml")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    agents = (yaml.safe_load(text) or {}).get("agents")
    if any(str(a.get("namespace")) == namespace for a in agents or []):
        raise SetupError(f"{path} already has an agent called {namespace}")
    token = secrets.token_urlsafe(32)
    new = text + ("" if text.endswith("\n") else "\n") + _agent_entry(namespace, token)
    # The entry is added as text to keep comments; read it back in case the file is laid out another way.
    try:
        ok = (yaml.safe_load(new) or {}).get("agents") == (agents or []) + yaml.safe_load(_agent_entry(namespace, token))
    except yaml.YAMLError:
        ok = False
    if not ok:
        raise SetupError(f"{path} is laid out in a way this command cannot add to; add the entry by hand")
    with open(path, "a", encoding="utf-8") as f:
        f.write(new[len(text):])
    return f"Agent {namespace} added. Its token, shown once: {token}\nRestart Austringer to use it.\n"


def set_password(home: str) -> str:
    path = _config(home, "approver")
    if sys.stdin.isatty():
        password = getpass.getpass("New approver password: ")
        if getpass.getpass("Again: ") != password:
            raise SetupError("the two did not match; nothing was changed")
    else:
        password = sys.stdin.readline().rstrip("\n")
    try:
        text = hash_password(password) + "\n"
    except ValueError as e:
        raise SetupError(f"{e}; nothing was changed") from None
    new = path + ".new"
    if os.path.lexists(new):
        os.remove(new)                  # left by a run that was cut short
    _write(new, text, 0o600)
    os.replace(new, path)               # whole or not at all: a damaged file would stop the server
    return "Password changed. Restart Austringer to use it.\n"


def main(argv) -> int:
    p = argparse.ArgumentParser(prog="austringer")
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("init", help="make a home folder with a token, an approver password and an example grant")
    s.add_argument("folder", nargs="?", default="austringer")
    s.add_argument("--docker", action="store_true", help="also write compose.yaml for the published images")
    s = sub.add_parser("add-agent", help="add an agent with its own token to a home folder")
    s.add_argument("name")
    s.add_argument("--home", required=True)
    s = sub.add_parser("password", help="set a new approver password (asked for, or one line on standard input)")
    s.add_argument("--home", required=True)
    s = sub.add_parser("install-browser", help="download the Chromium this version was tested with")
    s.add_argument("--with-deps", action="store_true", help="also install the system libraries it needs (Linux, asks for sudo)")
    args = p.parse_args(argv)
    try:
        if args.command == "init":
            print(init(args.folder, args.docker), end="")
        elif args.command == "add-agent":
            print(add_agent(args.home, args.name), end="")
        elif args.command == "password":
            print(set_password(args.home), end="")
        else:
            extra = ["--with-deps"] if args.with_deps else []
            return subprocess.call([sys.executable, "-m", "playwright", "install", *extra, "chromium"])
    except (SetupError, OSError) as e:
        print(f"austringer {args.command}: {e}", file=sys.stderr)
        return 1
    return 0
