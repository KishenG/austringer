# Austringer

Drive a logged-in browser and read the page as markdown, in one session, for AI agents.

**Why "Austringer"?** An austringer is a person who keeps and flies goshawks, the birds once sent out to bring back food for the kitchen. Here, each browser is a goshawk. Your agent tells the austringer what it needs, and the austringer sends a hawk out to fetch it.

Austringer gives an agent the verbs of Playwright MCP (navigate, snapshot, click, fill, tabs, dialogs) and the page-to-markdown output of Crawl4AI inside one browser session, with a per-site policy, a credential broker the agent never sees, and a hand-login step for two-factor pages.

[![test](https://github.com/KishenG/austringer/actions/workflows/test.yml/badge.svg)](https://github.com/KishenG/austringer/actions/workflows/test.yml)
[![canary](https://github.com/KishenG/austringer/actions/workflows/canary.yml/badge.svg)](https://github.com/KishenG/austringer/actions/workflows/canary.yml)
[![licence](https://img.shields.io/badge/licence-Apache--2.0-blue)](LICENSE)
![python](https://img.shields.io/badge/python-3.11%2B-blue)

Status: 0.1, the first release. Run it with [Docker Compose](examples/compose/README.md), Chromium included, or install it from a checkout; it is not on PyPI. The maintainer uses it against real sites. The interface may still change before 1.0, and [CHANGELOG.md](CHANGELOG.md) records every change.

![An illustration of the flow: the agent opens a session, the broker signs in, a two-factor page is handed to a person on their phone, then the agent clicks through and reads the results as markdown](docs/img/austringer-flow.gif)

*An illustration of the flow on a made-up site, not a recording of a real session.*

When a site checks for a person, Austringer lets go of the browser and you pass the check yourself. This needs the optional window service, and a site may still refuse: see [sites with a bot check](docs/sites.md#sites-with-a-bot-check).

![An illustration of a site that checks for a person: Austringer disconnects from the browser, a person ticks the box from their phone and presses Done, then Austringer connects again and the agent reads the page as markdown](docs/img/austringer-window.gif)

*Also an illustration on a made-up site.*

## Why it exists

Agents are good at reading and bad at getting to the page worth reading. The pages that matter to a person's work often sit behind a login, a search form or a filter, and the tools that exist do half the job each: a browser driver returns an accessibility snapshot meant for clicking, and a page-to-markdown crawler cannot sign in and click through. Austringer does both in one session, for the jobs below.

| Use case | What the agent does | Why one session matters |
|---|---|---|
| Job and engagement boards | Signs in once, runs saved searches with filters, reads each results page, and next time reads only what is new since the last run | The search lives behind the login and the filter state, so the read has to happen on the page the agent drove to |
| Portal research | Walks a members' portal or directory, opens detail pages, reads them | Content is only reachable by clicking through, and the account must never reach the agent's context |
| Recurring checks | Replays a saved routine against the same site (your scheduler decides when) | Steps are saved without their typed secrets, so a routine is safe to keep |
| Cheaper context | Gets the page as markdown instead of a full snapshot or raw HTML | Less boilerplate for the model to read. The saving has not been measured here, and it depends on the site |
| Anything that needs a person | Hands the page to a human for two-factor or a captcha, then carries on | The agent does not try to get past a check meant for people |

## What it does

An agent opens a session for a site, logs in, clicks through to a search, and reads the results page as markdown, all on the same page. Several agents can do this at once, each in its own isolated browser context (by default 4 sessions in total and 2 per agent; see [docs/configuration.md](docs/configuration.md)).

## How it works

```mermaid
flowchart LR
    A["Agent<br/>(any MCP client)"] -->|MCP tools| S["<b>Austringer</b><br/><br/>site policy: grant, TERMS.md, address denylist<br/>driver: click, type, tabs<br/>reader: page to markdown<br/>credential broker<br/>audit log, no page text"]
    S -->|"one browser context per session"| C[Chromium]
    C --> W[Granted sites only]
    S -.->|"item name only"| V["Your vault<br/>(credential command)"]
    S -.->|"one-time link"| H["You<br/>approve, or sign in by hand<br/>on a live view"]
```

A typical run, from the agent's side:

```mermaid
sequenceDiagram
    participant A as Agent
    participant S as Austringer
    participant H as You
    participant W as Granted site
    A->>S: browser_session_open(site)
    S->>S: check grant and TERMS.md
    A->>S: browser_login(vault item name)
    S->>H: first use of that item? one-time approval link
    H-->>S: approve
    S->>W: fill and submit the form
    alt two-factor or captcha
        S-->>A: needs_human
        S->>H: one-time live-view link
        H->>W: sign in by hand
    end
    S-->>A: logged_in (never the password)
    A->>S: browser_click / browser_fill_form
    S->>W: drive the page
    A->>S: browser_read
    S-->>A: the same page as markdown
    A->>S: browser_session_close
```

Everything in the figures is an Austringer feature; none of it needs a particular vault, host or network, except that the approval page identifies you through a trusted header (see below).

| Group | Tools |
|---|---|
| Session | `browser_session_open`, `browser_session_status`, `browser_session_close` |
| Drive | `browser_navigate`, `browser_navigate_back`, `browser_snapshot`, `browser_find`, `browser_click`, `browser_hover`, `browser_type`, `browser_fill_form`, `browser_select_option`, `browser_press_key`, `browser_wait_for`, `browser_handle_dialog`, `browser_file_upload`, `browser_tabs`, `browser_take_screenshot` |
| Page tools | `browser_resize`, `browser_emulate_media`, `browser_drag`, `browser_drop`, `browser_network_requests` (secret-looking values in addresses are removed) |
| Page tools a grant must allow | `browser_evaluate`, `browser_console_messages`, `browser_network_request` ([docs/sites.md](docs/sites.md#script-console-and-request-detail)) |
| Read | `browser_read`, `browser_read_pdf` |
| Log in | `browser_login` (credentials by reference, approved by a person), `browser_request_human` (hand login for two-factor and captcha pages), `browser_request_session` (paste a session cookie from your own browser, for sites that refuse a driven sign-in) |
| Sites | `browser_site_request` (add a site from a link; the owner allows it on a one-time page) |
| Routines | `browser_routine_save`, `browser_routine_run` |

## What it will not do

- Solve captchas or get past a bot check by itself. It hands the page to a person instead; for a Cloudflare check, [in a plain browser window](docs/sites.md#sites-with-a-bot-check) that it lets go of while they have it.
- Open any site that has no grant. The shipped `sites/` directory is empty, and a site is enabled only by a `site.yaml` and a `TERMS.md` that records the portal's terms and the owner's decision. An owner who wants agents to read public pages in general adds one `open_web: true` grant: read only, no login, nothing stored, and still never an internal address ([docs/sites.md](docs/sites.md#reading-the-open-web)).
- Write to a site in read mode: only GET requests pass, plus the search endpoints a grant names.
- Run page JavaScript on a site with a stored credential, or on any site whose grant does not allow it.
- Return a password to the agent.

It does not announce that it is automated. Crawl4AI's defaults tell a site that the browser is not automated (`navigator.webdriver` is false) and send a fixed Chrome user agent, which may name a different version from the Chromium that is running. Austringer keeps those defaults and adds no stealth plugin of its own. One exception: on a site whose grant lists a bot check, the browser keeps its own user agent and version. If a site's terms ask automated visitors to identify themselves, this does not do it.

## Quickstart

With Docker, use the [Compose example](examples/compose/README.md): it starts Austringer and a Chromium together. Without Docker:

```sh
git clone https://github.com/KishenG/austringer && cd austringer
pip install -e .                       # Python 3.11 or later
python -m playwright install chromium  # or point it at a pool with --pool
mkdir -p sites && cp -r examples/sites/example sites/   # a grant for example.com (see docs/sites.md)
```

Add it to an MCP client, for example in a `.mcp.json` or the client's server list:

```json
{ "mcpServers": { "austringer": { "command": "austringer", "args": ["--stdio", "--sites", "/path/to/austringer/sites"] } } }
```

Ask the agent to open a session for `example`, navigate to `https://example.com/` and read it. The result is the page as markdown. A site with no grant is refused.

## Install and run

```sh
pip install -e .                      # from a checkout; Python 3.11 or later
austringer --stdio                       # MCP on stdin and stdout
austringer --http 127.0.0.1:8931 --agents agents.yaml   # streamable HTTP at /mcp, bearer tokens required
austringer --pool ws://browser-pool:3000 --stdio        # attach to a shared Chromium over CDP
```

With Docker: `docker build -t austringer .`, then run it with `-e AUSTRINGER_AGENTS=/config/agents.yaml`, your `agents.yaml` mounted at `/config`, a volume on `/profiles` and your grants on `/sites`. The image's default command listens on port 8080 and exits with an error if no agents file is given. It contains no browser: the [Compose example](examples/compose/README.md) adds one, or point `--pool` (or `AUSTRINGER_POOL`) at a Chromium that accepts CDP connections.

`agents.yaml` lists `token_sha256` and `namespace` for each agent. A listening server with no tokens is refused.

An entry may also list `tools`, the only tools its agent may call. The server refuses any other tool, so this is a real limit, not a display choice. An entry without `tools` may call every tool.

```yaml
agents:
  - token_sha256: 9f86d0...   # sha256 of the bearer token
    namespace: reader
    tools: [browser_session_open, browser_navigate, browser_snapshot, browser_find, browser_read, browser_session_close]
```

## Documentation

| Page | What it covers |
|---|---|
| [docs/configuration.md](docs/configuration.md) | Flags, every environment variable, `agents.yaml`, the credential and mail commands, the approval page, Docker, the audit log, limits |
| [docs/sites.md](docs/sites.md) | The `site.yaml` grant format, the `TERMS.md` gate, a worked example |
| [PATCHES.md](PATCHES.md) | The one private Crawl4AI access, and the measured memory defaults |
| [SECURITY.md](SECURITY.md) | How to report a vulnerability, and what the tool does and does not protect against |
| [CONTRIBUTING.md](CONTRIBUTING.md) | How to run the tests and send a change |

## Example on the test fixture

The tests serve a small portal (login form, cookie, dialog, new tab) and drive it end to end:

```sh
sh scripts/canary.sh                  # installs a scratch environment and Chromium, runs every test
python3 tests/test_read.py            # one file, with CHROME set to a Chromium binary
```

## Security model

| Control | What it does |
|---|---|
| Default-deny sites | No site opens without its own grant and a `TERMS.md` decision of `allowed` |
| Address denylist | Private, loopback, link-local and tailnet (`100.64.0.0/10`) addresses are refused, including every redirect hop. Not while a person holds a [window](docs/configuration.md#window-service---window): only the grant's host names resolve then |
| Isolation | One crawler and one browser context per agent session; session caps and idle expiry per agent |
| Credential broker | The agent names a vault item; the broker fills the form and returns only `logged_in` or `needs_human`; a vault login needs a person's approval first |
| Output scrubbing | Known secrets and typed passwords are removed from output and from saved routines |
| Hand login | One-time viewer link per session; keystrokes are never logged; never in the same session as page script |
| Page script | Needs `allow_evaluate` in the grant or an `open_web` grant, and a grant with a credential cannot have it. Its requests pass the same policy |
| Add a site | One-time link per request, approver only. The learning load starts with the link's own origin, adds only same-site origins (same registrable domain) for a few rounds, and never loads a third party; third-party origins are listed unticked. Only origins from the draft can be allowed. Writes `site.yaml` (read mode) and `TERMS.md`; an existing site is never replaced |
| Session paste | One-time link per request; the grant's `session_cookies` name each cookie and its domain, which must cover a grant origin; the value goes to the site's state file (0600) and never to the agent, log or audit |
| Audit | One log line per tool call, with no page text |

The tool is a second line of defence. Run it on a host where the browser has no route to private networks.

## Upstream alignment

Austringer pins `crawl4ai`, `playwright` and `mcp`, and does not fork them. A nightly job (`.github/workflows/watch.yml`) compares the pins with PyPI, npm and OSV and opens one issue per newer release or advisory, with the test result for that release. `PATCHES.md` lists the one private Crawl4AI access Austringer relies on and the test that guards it. A weekly job (`.github/workflows/digest.yml`) opens one issue for the owner only when someone else has opened an issue or pull request or commented that week; a quiet week opens nothing.

## Tests

Every file in `tests/` is a plain script. `.github/workflows/test.yml` runs them on every pull request and nightly, on the pinned set, and runs them again against the latest upstream releases in a second job that reports but does not block merges.

## Hand login needs a trusted identity header

The approval page, the live view and the cookie-paste page answer only to the person named in `AUSTRINGER_APPROVER_LOGIN`, identified by the `Tailscale-User-Login` header that Tailscale Serve sets. Without that setting they refuse everyone. If you do not use Tailscale, put an authenticating reverse proxy in front that sets the same header and strips any copy the client sends; [docs/configuration.md](docs/configuration.md) explains the trust model. Everything else (headless reads, `--stdio`, grants without a login) works without it.

## How it was built

The concept and the high-level design are the maintainer's. Claude (Anthropic), working in Claude Code sessions, did the detailed design and the execution from the maintainer's written specification and decisions. Most of the code is Claude's. The maintainer sets the requirements, decides which sites it may open and what the credential rules are, and runs it against real sites; the nightly canary, the tool-parity check against Playwright MCP and the plain-script test suite are the safety net, not a promise that every line has had a human read. Read the code before you trust it with a credential, and see [SECURITY.md](SECURITY.md).

## Attribution

This product includes software developed by UncleCode (https://x.com/unclecode) as part of the Crawl4AI project (https://github.com/unclecode/crawl4ai).

Austringer also depends on Playwright (Microsoft, Apache-2.0) and Chromium (Google, BSD-3-Clause).

## Licence

Apache-2.0. See `LICENSE` and `NOTICE`.
