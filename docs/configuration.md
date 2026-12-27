# Configuration reference

How to run Austringer: flags, environment variables, `agents.yaml`, the credential and mail commands, the approval page, the Docker image, the audit log, limits and stored state. Site grants are in [sites.md](sites.md).

## Command-line flags

Setup commands (`austringer init`, `add-agent`, `password`, `install-browser`) are in [install.md](install.md); each has `--help`. The rest of this page is about the server.

With neither `--stdio` nor `--http` the command prints help and exits 2.

| Flag | Default | Meaning |
|---|---|---|
| `--version` | | Print the version and exit. |
| `--stdio` | | Serve MCP on stdin and stdout. Mutually exclusive with `--http`. |
| `--http HOST:PORT` | | Serve streamable HTTP at `/mcp`. Needs `--agents`; without it the server prints an error and exits 2. A missing host means `127.0.0.1`. |
| `--home DIR` | | A folder made by `austringer init`. Fills in every path below that is not set by a flag or variable. |
| `--sites DIR` | `$AUSTRINGER_SITES`, else `sites` | Directory of `<site>/site.yaml` and `<site>/TERMS.md`. |
| `--agents FILE` | `$AUSTRINGER_AGENTS` | `agents.yaml` (below). |
| `--audit FILE` | `$AUSTRINGER_AUDIT` | Append one JSON line per tool call to this file. |
| `--pool CDP_URL` | `$AUSTRINGER_POOL` | Attach to a shared Chromium over CDP. Without it Austringer launches its own Chromium per session. |
| `--window URL` | `$AUSTRINGER_WINDOW` | Address of the window service, for grants with `browser: window` (below). |

Sources: `austringer/cli.py` (`build_parser`, `main`).

## Environment variables

| Name | Default | Effect | Read in |
|---|---|---|---|
| `AUSTRINGER_SITES` | `sites` | Default for `--sites`. The Docker image sets `/sites`. | `cli.py`, `Dockerfile` |
| `AUSTRINGER_AGENTS` | none | Default for `--agents`. | `cli.py` |
| `AUSTRINGER_AUDIT` | none | Default for `--audit`. The image sets `/audit/audit.jsonl`. | `cli.py`, `Dockerfile` |
| `AUSTRINGER_POOL` | none | Default for `--pool`. | `cli.py` |
| `AUSTRINGER_WINDOW` | none | Default for `--window`. | `cli.py` |
| `AUSTRINGER_PROFILES` | `./profiles` (current directory) | Where logged-in state is stored. The image sets `/profiles`. | `profiles.py`, `Dockerfile` |
| `AUSTRINGER_CRED_COMMAND` | none | Credential command, split with `shlex.split`. Setting it turns on the broker and the approval pages. | `cli.py` |
| `AUSTRINGER_CREDENTIALS` | none | The built-in credentials file (below), used when there is no credential command. Turns on the broker and the approval pages. | `cli.py` |
| `AUSTRINGER_CRED_TIMEOUT` | `30` | Seconds the credential command may run. Must be a number above 0, otherwise the server refuses to start. | `cli.py` |
| `AUSTRINGER_MAIL_COMMAND` | none | Mail-code command, split with `shlex.split`. | `cli.py` |
| `AUSTRINGER_APPROVER_PASSWORD_FILE` | none | File with the hash of the approver password, written by `austringer init` or `austringer password`. Turns on the approval pages. A damaged file stops the server at start. | `cli.py` |
| `AUSTRINGER_APPROVER_LOGIN` | none | The one `Tailscale-User-Login` value the approval pages answer to. Turns them on. With neither this nor a password they refuse everyone. | `cli.py` |
| `AUSTRINGER_APPROVER_PROXY` | `127.0.0.0/8,::1` | Where that header may come from: addresses or ranges, separated by commas. From anywhere else it is ignored. In a container, set `gateway`: the container's default gateway, where a published port's traffic from the host comes from. A value that cannot be read stops the server at start. | `cli.py` |
| `AUSTRINGER_APPROVER_DEVICES` | none: every device signed in as the approver | The addresses of the approver's own devices, separated by commas, as the proxy reports them in `X-Forwarded-For` (Tailscale Serve does). With it set, the header is believed for these devices only. | `cli.py` |
| `AUSTRINGER_APPROVE_URL` | `http://127.0.0.1:9500` | Base URL put into the links handed to the human. Set it to the address the human can reach. | `cli.py` |
| `AUSTRINGER_APPROVE_BIND` | `127.0.0.1:9500` | `HOST:PORT` the approval and live-view server listens on. | `cli.py` |
| `AUSTRINGER_NAMESPACE_STDIO` | `local` (set with `setdefault` under `--stdio`) | Set by the CLI under `--stdio`; nothing in `austringer/` reads it back (the stdio namespace is `local` by a default in `server.py`). Informational. | `cli.py` |
| `AUSTRINGER_TEST` | none | Must be `1` to build a `Policy` with `allow_loopback_for_tests`. Tests only. | `policy.py`, `scripts/run_tests.sh` |

## agents.yaml

Required for `--http`. Each entry selects an agent namespace by bearer token.

```yaml
agents:
  - token_sha256: <64 hex characters>
    namespace: reader
    tools: [browser_session_open, browser_navigate, browser_snapshot, browser_find, browser_read, browser_session_close]
```

| Key | Required | Meaning |
|---|---|---|
| `token_sha256` | yes | SHA-256 hex digest of the bearer token. Compared case-insensitively (lower-cased on load). |
| `namespace` | yes | Name the token selects. Sessions, caps and approvals are per namespace. |
| `tools` | no | The only tools this namespace may call. Absent: every tool. An unknown tool name stops the server at start. Two entries for one namespace with different `tools` also stop it. |

Make the hash without printing the token:

```sh
printf '%s' "$TOKEN" | sha256sum | cut -d' ' -f1
```

A request needs `Authorization: Bearer <token>`; no match returns 401. Over `--stdio` the namespace is `local`.

Sources: `austringer/server.py` (`load_agents`, `load_tool_allow`, `BearerNamespaceMiddleware`).

## Credential command (AUSTRINGER_CRED_COMMAND)

It runs the command as an argument list (never a shell), appends arguments, and reads one JSON object from stdout; stderr is discarded. A non-zero exit, timeout, start failure, non-JSON output or missing key is an error whose text never holds a value.

| Call | Meaning | Stdout must be a JSON object with |
|---|---|---|
| `<cmd> <ref>` | Fetch the credential named by the grant's `credential.ref`. | key `password`; also `username` (needed to fill the form) and optionally `totp` |
| `<cmd> --status <ref>` | Ask the host's allow-list about the item. | key `listed` (true or false); `fresh` (true when a listed login was used recently, so no new approval is asked); `name` (shown to the approver when not listed) |
| `<cmd> --allow <ref>` | Add the item to the host's allow-list. Called only after the approver says yes to a first-use request. | key `listed` |

What "fresh" means is the command's business. `username` is read when the form is filled, so a reply without it fails the login. Returned values are registered with a scrubber that removes them from results, errors and log lines.

The login is filled only when the page origin equals `credential.bound_origin` (scheme, host and port), and, with the command set, only after the approver has approved it.

Sources: `austringer/broker.py` (`ExecProvider`, `Broker.login`), `austringer/cli.py` (`cred_timeout`, `make_runtime`).

## Credentials file (AUSTRINGER_CREDENTIALS)

For people with no password manager to connect. YAML, one entry per login, named by a grant's `credential.ref`:

```yaml
my-site:
  username: "me@example.com"
  password: "..."
  totp_secret: "..."      # optional, base32: the setup key of a two-factor app
```

It is read at each login, so an edit needs no restart. Values must be quoted text. The passwords are plain text: keep the file private (`austringer init` makes it readable by you alone on Linux and macOS; on Windows it gets the folder's own permissions). It has no allow-list, so every login is approved, once or for the site for 12 hours. Codes follow RFC 6238 with six digits, SHA-1 and 30 seconds.

An agent that can read this file, because it has a shell under your account, can read the passwords.

Sources: `austringer/broker.py` (`FileProvider`, `totp`), `tests/test_gate.py`.

## Mail-code command (AUSTRINGER_MAIL_COMMAND)

Used when the grant has `code_from`, the login has a `code` field and the credential reply has no `totp`. Same rules as above (argument list, JSON on stdout, 30 s timeout):

| Call | Stdout |
|---|---|
| `<cmd> search <sender> <since-epoch>` | JSON list of `{"id", "from", "received"}`. `received` is epoch seconds or an ISO 8601 time. |
| `<cmd> read <id>` | JSON `{"body": "..."}` |

It re-checks the sender (`code_from.mail_sender`, case-insensitive) and the window (`within_seconds`, default 300; up to 60 s ahead of now tolerated). It polls every 2 s for up to 30 s, takes the newest match, applies `pattern` (default `\b(\d{6})\b`; group 1 if the pattern has a group, else the whole match) and never reuses a message. No code means the login returns `needs_human`. The audit records `mail_code` with `found`, `none_in_window` or `bad_pattern`, never the code.

Sources: `austringer/mailcode.py`, `austringer/broker.py`.

## Approval page and live view

When there is an approver, a credential command or a credentials file, a second server (aiohttp) starts on `AUSTRINGER_APPROVE_BIND`, separate from the MCP port. Under `--stdio` each client starts its own Austringer, so if the default port is taken a free one is used and the links name it; setting `AUSTRINGER_APPROVE_BIND` or `AUSTRINGER_APPROVE_URL` turns that off, and a taken port is then an error. It serves:

| Path | Purpose | Link lifetime |
|---|---|---|
| `/a/<token>` | Approve a login: this login once, this site for 12 hours, or refuse. | 600 s; a "once" grant lasts 600 s, a site grant 12 h |
| `/v/<token>` | Live view of the agent's page so a human can finish a login (captcha, code). | 600 s |
| `/c/<token>` | Paste a session cookie from your own browser. | 600 s |
| `/s/<token>` | Review and allow a new site (writes `site.yaml` and `TERMS.md`). | 1800 s |

`POST /login` takes the approver password. Tokens are random; expired or unknown links return 404.

**Who may open them.** The approver, known in either of two ways. With neither set, every page returns 403 (a missing setting fails closed).

- **A password** (`AUSTRINGER_APPROVER_PASSWORD_FILE`). An unknown browser gets a sign-in page. The right password sets a random cookie for 12 hours: not readable by script, and sent over https only when `AUSTRINGER_APPROVE_URL` is https. A restart signs everyone out. A password is only looked at for a one-time link that is waiting. After ten wrong ones in a minute, everyone waits, the approver too.
- **An identity header** (`AUSTRINGER_APPROVER_LOGIN`). Every request's `Tailscale-User-Login` header is compared, by exact string equality, with this value. Tailscale Serve sets that header for a person and strips copies sent by a client. The header counts only on a connection from the proxy itself (`AUSTRINGER_APPROVER_PROXY`), so a browser or container that reaches the port directly cannot use it. A server signed in to Tailscale with your own account gets your name too, so an agent with a shell there could approve its own logins: tag such machines, or name your phone and computer in `AUSTRINGER_APPROVER_DEVICES`.

Either way, a decision or a live view must come from these pages at the address in `AUSTRINGER_APPROVE_URL`: a request that a browser sends from any other address is refused, and no other page may frame them.

**Do not set `AUSTRINGER_APPROVER_LOGIN` without such a proxy.** Any client can send a header, so whoever can connect from an address in `AUSTRINGER_APPROVER_PROXY` and knows the name could approve logins. Use the password instead.

**Warning for any proxy.** It must set `Tailscale-User-Login` only after it has authenticated the person, and it must strip any `Tailscale-User-Login` header the client sent. A proxy that forwards a client header unchanged turns the check into a string anyone can type.

Sources: `austringer/approval.py` (`_authorised`), `gate.py`, `viewer.py`, `handoff.py`, `cookies.py`, `addsite.py`, `cli.py` (`_serve`).

**How the live view keeps up.** The page runs on the server and the phone gets pictures of it. The phone confirms each picture; while it is behind, a newer picture replaces the one waiting, so a slow link shows fewer pictures and not old ones. Scrolling is combined the same way. What is left is the link's own delay and how busy the browser's host is.

## Docker image

The `Dockerfile` builds `python:3.12-slim`, adds `libatomic1` (Playwright's node driver needs it) and runs as user `austringer` (uid 1000). It installs no browser: set `AUSTRINGER_POOL`.

| Item | Value |
|---|---|
| Entrypoint, command | `austringer`, `--http 0.0.0.0:8080` |
| Port | 8080 (`EXPOSE`) |
| Environment | `AUSTRINGER_PROFILES=/profiles`, `AUSTRINGER_SITES=/sites`, `AUSTRINGER_AUDIT=/audit/audit.jsonl` |
| Directories | `/profiles`, `/sites`, `/audit`, owned by uid 1000 |

`CMD` has no `--agents`, so run the container with `--agents` (or `AUSTRINGER_AGENTS`) pointing at a mounted file, or `--http` exits 2. In a container, set `AUSTRINGER_APPROVE_BIND=0.0.0.0:9500` and publish the port to the host's loopback address only, as the file from `austringer init --docker` does.

Sources: `Dockerfile`, `austringer/cli.py`.

`austringer init --docker` writes a Compose file that runs this image beside a Chromium ([install.md](install.md)). Releases publish it for amd64 and arm64 as `ghcr.io/kisheng/austringer`, and the window service as `ghcr.io/kisheng/austringer-window`.

## Shared Chromium pool (`--pool`)

`--pool` takes a CDP URL. Austringer starts one crawler per session, connects with Crawl4AI's `browser_mode="custom"` and `create_isolated_context=True`, so each session has its own browser context, and sets `cdp_cleanup_on_close=True` so the connection is released when a session ends. A grant with `browser: headful` appends `headful=true` to the URL as a query option.

The tests attach to a throwaway local Chromium started with `--remote-debugging-port` and address it as `http://127.0.0.1:<port>`; `PATCHES.md` measured memory against one shared Chromium over CDP (Chromium 1243). A code comment names `sockpuppetbrowser` as the pool that implements `?headful=true` and starts one Chrome per connection. Any other pool tested: not established.

If you run `sockpuppetbrowser` yourself, set `CHROME_DISABLE_WEB_SECURITY=false`: version 0.0.5 turns Chrome's cross-origin protection off unless told otherwise.

Either way, Crawl4AI's defaults report `navigator.webdriver` as false and send a fixed Chrome user agent, which may differ from the Chromium that is running. A grant that lists `https://challenges.cloudflare.com` keeps the browser's own user agent and version. That needs one Chrome per connection, as `sockpuppetbrowser` gives, or no `--pool`: on one Chrome shared by several connections, headers set for one session reach another's pages.

Without `--pool`, `LaunchSource` launches a dedicated Chromium per session.

Sources: `austringer/registry.py` (`PoolSource`, `LaunchSource`), `tests/chrome.py`, `tests/test_headful.py`, `PATCHES.md`.

## Window service (`--window`)

`window/` is a second, small service for sites with a bot check. It starts Chrome on a screen of its own and keeps it open when Austringer disconnects, which a pool does not. While a person has the window, nothing is attached to the browser: they see the screen itself, drawn by noVNC behind the same one-time link, and their taps are ordinary mouse input. On a phone the window takes the phone's shape.

```sh
docker build -t austringer-window window
docker run -d --name austringer-window --network <austringer's network> --cap-add SYS_ADMIN --shm-size 512m -m 1536m austringer-window
# then start Austringer with --window http://austringer-window:3000
```

It has no password. Publish no port: only Austringer may reach it. `SYS_ADMIN` is for Chrome's own sandbox; without that capability set `WINDOW_CHROME_ARGS=--no-sandbox`, and the container is the only boundary.

| Name | Default | Effect |
|---|---|---|
| `WINDOW_MAX` | `2` | Windows open at once. One more is refused. |
| `WINDOW_IDLE_SECONDS` | `900` | A window with nothing connected ends after this. |
| `WINDOW_CHROME_ARGS` | none | Extra Chrome switches, split on spaces. |
| `WINDOW_BIND`, `WINDOW_PORT` | `0.0.0.0`, `3000` | Where it listens. |

**What holds while a person has the window.** Austringer's request rules need a connection to the browser, so they are off until the person is done. Chrome can then resolve only the hosts in the grant (`--host-resolver-rules`), and the names under `challenges.cloudflare.com` when the check is listed. The person can post forms on those sites, as in any hand login. The address denylist is not applied, so a granted name that points into your network would load. Service workers registered meanwhile are removed before the agent continues.

Sources: `window/windowd.py`, `austringer/window.py`, `austringer/registry.py` (`Session.attach`, `Session.detach`), `austringer/viewer.py` (`WINDOW_PAGE`), `tests/test_window.py`.

## Audit log

With `--audit FILE` each tool call and auth event appends one line of JSON with sorted keys. Only these keys are kept; anything else passed in is dropped, so page text cannot reach the log:

`ts` (UTC, `YYYY-MM-DDTHH:MM:SSZ`, always present), `session`, `namespace`, `site`, `identity`, `tool`, `class`, `outcome`, `ms`, `event`, `scope`, `reason`, `status`, `age_seconds`. Keys with no value are omitted.

Every tool call writes `session`, `namespace`, `site`, `tool`, `class`, `outcome` and `ms`. Auth steps add lines with an `event`, for example `approval_requested`, `approval_decided`, `credential_used`, `handoff_requested`, `mail_code`, `session_cookie_saved`, `site_added`. Page text and secret values are not recorded.

Sources: `austringer/audit.py`, `austringer/server.py`, and the modules that call `Audit.record`.

## Caps and expiry

`Registry` defaults, as `cli.py` constructs it (no flag or variable changes them):

| Setting | Default |
|---|---|
| Sessions in total | 4 |
| Sessions per namespace | 2 |
| Idle expiry | 600 s |
| Hard expiry (from creation) | 1800 s |
| Memory refusal | new session refused when container memory use exceeds 80 percent of the cgroup limit (not applied when no limit is readable) |
| Profile lock | one session per (site, identity); a second returns "held by another session" |

Sources: `austringer/registry.py`, `austringer/approval.py`, `PATCHES.md`.

## Stored state and permissions

Logged-in state (cookies and local storage) is stored at `<AUSTRINGER_PROFILES>/<site>/<identity>/state.json`. Site and identity may contain only letters, digits, `.`, `-` and `_`. Directories are mode 0700, the file 0600, written to a `.tmp` file and renamed into place. Cookies equal credentials: keep the directory out of git and off-host backups. The add-a-site page creates `sites/<site>/` as 0755.

Sources: `austringer/profiles.py`, `austringer/cookies.py`, `austringer/addsite.py`.
