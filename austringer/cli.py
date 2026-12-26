"""Command line entry point: `austringer`."""
import argparse
import asyncio
import logging
import os
import sys

from austringer import ATTRIBUTION, __version__


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="austringer",
        description=(
            "Austringer: drive a logged-in browser and read the page as markdown, in one session.\n\n"
            + ATTRIBUTION
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--version", action="version", version=f"austringer {__version__}")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--stdio", action="store_true", help="serve MCP on stdin and stdout")
    mode.add_argument("--http", metavar="HOST:PORT", help="serve MCP over streamable HTTP at /mcp (needs --agents)")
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
    from austringer.broker import Broker, EnvProvider, ExecProvider
    from austringer.registry import LaunchSource, PoolSource, Registry
    from austringer.server import Runtime

    source = PoolSource(args.pool) if args.pool else LaunchSource()
    provider = None
    cmd = os.environ.get("AUSTRINGER_CRED_COMMAND")
    if cmd:
        import shlex
        provider = ExecProvider(shlex.split(cmd), timeout=cred_timeout())
    audit = Audit(args.audit)
    code_provider = None
    mail_cmd = os.environ.get("AUSTRINGER_MAIL_COMMAND")
    if mail_cmd:
        import shlex
        from austringer.mailcode import ExecMailSource, MailCodeProvider
        code_provider = MailCodeProvider(ExecMailSource(shlex.split(mail_cmd)), audit=audit)
    approvals = None
    if provider:
        # Logins ask the approver first. The approve page answers only to AUSTRINGER_APPROVER_LOGIN, the approver's
        # Tailscale identity; with it unset the page refuses everyone, so a missing setting fails closed.
        from austringer.approval import Approvals
        approvals = Approvals(base_url=os.environ.get("AUSTRINGER_APPROVE_URL", "http://127.0.0.1:9500"),
                              approver_login=os.environ.get("AUSTRINGER_APPROVER_LOGIN") or None, require_identity=True)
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
    parser = build_parser()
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
        asyncio.run(mcp.run_stdio_async())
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
    asyncio.run(_serve(uvicorn.Server(config), rt))
    return 0


async def _serve(server, rt):
    """The MCP server, and beside it the approve page and the live view when logins ask first (their own port, never the agents')."""
    viewer = None
    if rt.approvals is not None:
        from austringer.viewer import Viewer
        bind = os.environ.get("AUSTRINGER_APPROVE_BIND", "127.0.0.1:9500")
        bhost, _, bport = bind.rpartition(":")
        viewer = Viewer(rt.handoff, approvals=rt.approvals, cookies=rt.cookies, site_drafts=rt.site_drafts, host=bhost or "127.0.0.1",
                        port=int(bport))
        await viewer.start()
    try:
        await server.serve()
    finally:
        if viewer is not None:
            await viewer.stop()
