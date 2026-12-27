"""Command line entry point: `austringer`."""
import argparse
import asyncio
import logging
import os
import sys

from austringer import ATTRIBUTION, __version__


CLOSE_S = 8            # inside the ten seconds Docker waits before it kills
APPROVE_BIND = "127.0.0.1:9500"
APPROVE_URL = "http://" + APPROVE_BIND


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="austringer",
        description=(
            "Austringer: drive a logged-in browser and read the page as markdown, in one session.\n\n"
            "First time: austringer init [FOLDER] [--docker]. Later: austringer add-agent, password, install-browser.\n\n"
            + ATTRIBUTION
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--version", action="version", version=f"austringer {__version__}")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--stdio", action="store_true", help="serve MCP on stdin and stdout")
    mode.add_argument("--http", metavar="HOST:PORT", help="serve MCP over streamable HTTP at /mcp (needs --agents)")
    p.add_argument("--home", metavar="DIR", help="a folder made by `austringer init`: the default for every path below")
    p.add_argument("--sites", metavar="DIR", default=os.environ.get("AUSTRINGER_SITES", "sites"),
                   help="directory of site grants (sites/<site>/site.yaml and TERMS.md)")
    p.add_argument("--agents", metavar="FILE", default=os.environ.get("AUSTRINGER_AGENTS"),
                   help="agents.yaml: bearer token hashes and the namespace each selects (HTTP)")
    p.add_argument("--audit", metavar="FILE", default=os.environ.get("AUSTRINGER_AUDIT"),
                   help="append one JSON line per tool call to this file")
    p.add_argument("--pool", metavar="CDP_URL", default=os.environ.get("AUSTRINGER_POOL"),
                   help="attach to a shared Chromium over CDP (each session gets its own context)")
    p.add_argument("--window", metavar="URL", default=os.environ.get("AUSTRINGER_WINDOW"),
                   help="the window service (window/), for sites whose grant says `browser: window`")
    return p


def cred_timeout():
    """Seconds the credential command may take (AUSTRINGER_CRED_TIMEOUT, default 30). A vault read on a
    loaded host can take most of a minute; a bad value stops the server at start rather than at a login."""
    raw = os.environ.get("AUSTRINGER_CRED_TIMEOUT")
    if raw is None:
        return 30.0
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"AUSTRINGER_CRED_TIMEOUT must be a number of seconds, not {raw!r}") from None
    if value <= 0:
        raise ValueError("AUSTRINGER_CRED_TIMEOUT must be above 0")
    return value


def make_runtime(args):
    from austringer.audit import Audit
    from austringer.broker import Broker, ExecProvider, FileProvider
    from austringer.registry import LaunchSource, PoolSource, Registry
    from austringer.server import Runtime

    source = PoolSource(args.pool) if args.pool else LaunchSource()
    provider = None
    cmd = os.environ.get("AUSTRINGER_CRED_COMMAND")
    if cmd:
        import shlex
        provider = ExecProvider(shlex.split(cmd), timeout=cred_timeout())
    elif os.environ.get("AUSTRINGER_CREDENTIALS"):
        provider = FileProvider(os.environ["AUSTRINGER_CREDENTIALS"])
    audit = Audit(args.audit)
    code_provider = None
    mail_cmd = os.environ.get("AUSTRINGER_MAIL_COMMAND")
    if mail_cmd:
        import shlex
        from austringer.mailcode import ExecMailSource, MailCodeProvider
        code_provider = MailCodeProvider(ExecMailSource(shlex.split(mail_cmd)), audit=audit)
    approvals = None
    approver_login = os.environ.get("AUSTRINGER_APPROVER_LOGIN") or None
    password_file = os.environ.get("AUSTRINGER_APPROVER_PASSWORD_FILE")
    if provider or approver_login or password_file:
        # Logins ask the approver first. The approve page answers only to someone signed in with the approver password,
        # or to AUSTRINGER_APPROVER_LOGIN, the approver's Tailscale identity. With neither set the page refuses
        # everyone, so a missing setting fails closed.
        from austringer.approval import Approvals, approver_devices, trusted_proxies
        from austringer.gate import PasswordGate
        base_url = os.environ.get("AUSTRINGER_APPROVE_URL", APPROVE_URL)
        gate = PasswordGate.from_file(password_file, secure=base_url.startswith("https:")) if password_file else None
        def setting(name, read):
            try:
                return read(os.environ.get(name, ""))
            except ValueError as e:
                raise SystemExit(f"austringer: {name}: {e}") from None
        approvals = Approvals(base_url=base_url, approver_login=approver_login, require_identity=True, gate=gate,
                              proxies=setting("AUSTRINGER_APPROVER_PROXY", trusted_proxies),
                              devices=setting("AUSTRINGER_APPROVER_DEVICES", approver_devices))
    broker = Broker(provider, approvals=approvals, audit=audit, code_provider=code_provider) if provider else None
    handoff = None
    if approvals is not None:
        # Hand login rides the approver's identity: with no approver configured the live view refuses everyone.
        from austringer.handoff import Handoff
        handoff = Handoff(base_url=approvals.base_url, audit=audit)
    window = None
    if args.window:
        from austringer.window import WindowSource
        window = WindowSource(args.window)
    registry = Registry(source=source, window=window)
    cookies = None
    if approvals is not None:
        from austringer.cookies import CookieDrop
        cookies = CookieDrop(base_url=approvals.base_url, audit=audit)
    site_drafts = None
    if approvals is not None and args.sites:
        from austringer.addsite import SiteDrafts
        site_drafts = SiteDrafts(base_url=approvals.base_url, sites_dir=args.sites, audit=audit, window=window is not None)
    if handoff is not None:
        registry.on_close.append(handoff.drop_session)      # a closed session's live-view links die with it
    return Runtime(registry=registry, broker=broker, approvals=approvals, handoff=handoff, cookies=cookies,
                   site_drafts=site_drafts, audit=audit, sites_dir=args.sites)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    from austringer import setup
    if argv and argv[0] in setup.COMMANDS:
        return setup.main(argv)
    home = build_parser().parse_args(argv).home
    if home:
        try:
            setup.home_defaults(home)
        except setup.SetupError as e:
            print(e, file=sys.stderr)
            return 2
    parser = build_parser()             # again, because its defaults come from the settings a home folder fills in
    args = parser.parse_args(argv)
    if not (args.stdio or args.http):
        parser.print_help(sys.stderr)
        return 2
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    from austringer.server import BearerNamespaceMiddleware, build_server, load_agents, load_tool_allow

    rt = make_runtime(args)
    mcp = build_server(rt)
    if args.agents:
        known = {t.name for t in mcp._tool_manager.list_tools()} if hasattr(mcp, "_tool_manager") else None
        rt.tool_allow = load_tool_allow(args.agents, known)
    if args.stdio:
        os.environ.setdefault("AUSTRINGER_NAMESPACE_STDIO", "local")
        asyncio.run(_serve(mcp.run_stdio_async, rt, own_port=True))
        return 0
    host, _, port = args.http.rpartition(":")
    if not args.agents:
        print("--http needs --agents: a listening server with no bearer tokens would be open", file=sys.stderr)
        return 2
    import uvicorn
    app = BearerNamespaceMiddleware(
        mcp.streamable_http_app(stateless_http=True, json_response=True, host=host or "127.0.0.1"),
        load_agents(args.agents))
    config = uvicorn.Config(app, host=host or "127.0.0.1", port=int(port), log_level="warning")
    asyncio.run(_serve(uvicorn.Server(config).serve, rt))
    return 0


async def _start_viewer(rt, own_port):
    """The approve page and the live view, on their own port. With `own_port` (stdio: one process per client, so the
    usual port may be another's) a taken default port is swapped for a free one, and the links name it."""
    from austringer.viewer import Viewer
    bind = os.environ.get("AUSTRINGER_APPROVE_BIND", APPROVE_BIND)
    host, _, port = bind.rpartition(":")

    def viewer(at):
        return Viewer(rt.handoff, approvals=rt.approvals, cookies=rt.cookies, site_drafts=rt.site_drafts,
                      host=host or "127.0.0.1", port=at)
    first = viewer(int(port))
    try:
        await first.start()
        return first
    except OSError as e:
        await first.stop()
        if not own_port or "AUSTRINGER_APPROVE_BIND" in os.environ or "AUSTRINGER_APPROVE_URL" in os.environ:
            raise SystemExit(f"austringer: the approval pages cannot use {bind}: {e.strerror}. Is another Austringer "
                             "running? AUSTRINGER_APPROVE_BIND names another port.") from None
    second = viewer(0)
    await second.start()
    for part in (rt.approvals, rt.handoff, rt.cookies, rt.site_drafts):
        if part is not None:
            part.base_url = f"http://127.0.0.1:{second.port}"
    return second


async def _serve(serve, rt, own_port=False):
    """The MCP server, and beside it the approve page and the live view when there is an approver (their own port, never the agents')."""
    viewer = await _start_viewer(rt, own_port) if rt.approvals is not None else None
    try:
        await serve()
    finally:
        try:            # signed-in state is saved as a session closes, so a restart does not lose it
            await asyncio.wait_for(rt.registry.close_all(), CLOSE_S)
        except Exception as e:      # stopping anyway; the reason goes to the log
            logging.getLogger("austringer").warning("sessions were not all closed: %s", type(e).__name__)
        if viewer is not None:
            await viewer.stop()
