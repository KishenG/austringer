# Changelog

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow [Semantic Versioning](https://semver.org/); before 1.0 the interface may change between minor versions.

## [Unreleased]

### Changed
- The macOS install check runs weekly and before each release, no longer on every change (`.github/workflows/package.yml`).

## [0.1.0] - 2026-12-27

First release. Drive tools matching Playwright MCP, page-to-markdown reading in the same session, per-site grants with a `TERMS.md` gate, address denylist, credential broker, hand login with live view, cookie paste, add-a-site-from-a-link, per-agent tool allow-list, saved routines, new-since-last-run reads, mail codes, audit log, nightly upstream watcher and canary.

### Added
- A Python package on PyPI, and images for amd64 and arm64: `ghcr.io/kisheng/austringer` and `ghcr.io/kisheng/austringer-window`. Every change is installed on clean Linux, macOS and Windows machines (`.github/workflows/package.yml`).
- `austringer init`: one command writes a home folder with a token, an approver password, an example grant and, with `--docker`, a Compose file with its own Chromium. Also `add-agent`, `password`, `install-browser` and `--home` (`tests/test_setup.py`).
- An approver password, so approvals and hand login need no Tailscale, and a built-in credentials file with two-factor codes (`tests/test_gate.py`).
- Approvals and hand login also work under `--stdio`.
- `browser_evaluate`, `browser_console_messages`, `browser_network_requests`, `browser_network_request`, `browser_resize`, `browser_emulate_media`, `browser_drag` and `browser_drop`. Script, console and request detail need the site grant's permission (`tests/test_devtools.py`).
- `open_web: true` site grants: read any public page with the existing tools, read only, no login and nothing stored; the address denylist and redirect checks are unchanged (`tests/test_open_web.py`).
- README: use-case section, two diagrams (architecture, a typical run) and two animated illustrations.
- Documentation: `docs/configuration.md`, `docs/sites.md`, `SECURITY.md`, `CONTRIBUTING.md`, `AGENTS.md`, and an [install guide](docs/install.md).
- Issue and pull request templates, Dependabot for GitHub Actions, secret-scan allowlist for test fixtures.
- Weekly digest workflow (`.github/workflows/digest.yml`, `scripts/weekly_digest.py`): one issue for the owner when someone else was active that week, nothing on a quiet week (`tests/test_weekly_digest.py`).
- Four sessions at once by default (2 per agent), and a test's browser closes with the test.

- `browser: window` and the window service (`window/`): on a site with a bot check, Austringer disconnects from the browser while a person passes the check, then connects again (`tests/test_window.py`).

### Changed
- The live view sends raw pictures and only the newest one, and combines scrolling, so it no longer falls behind on a slow link (`tests/test_viewer_flow.py`).
- Crawl4AI 0.9.7, Playwright 1.66.1, `mcp` 2.4.1; tool parity checked against Playwright MCP 0.0.88.
- Python 3.11 is the minimum: `mcp` 2.4 needs it, and Python 3.10 reached end of life in October 2026.

### Security
- A session name in use on one site is refused to another site; before, the call answered with the first site's page under the second site's rules (`tests/test_isolation.py`).
- A login checks the page's address again as it types each value, clears the password when the login does not finish, and hides the filled box from screenshots even after a page's "show password" button (`tests/test_broker.py`).
- A page's WebSocket to a name that resolves to an internal address is refused, and `browser_evaluate` no longer runs in an empty tab, where a script could reach internal addresses (`tests/test_open_web.py`).
- The approver's `Tailscale-User-Login` header was believed on any connection, so a browser or container that could reach the approval port directly could answer as the approver. It now counts only from the proxy, named in `AUSTRINGER_APPROVER_PROXY`: this machine by default, `gateway` in a container. `AUSTRINGER_APPROVER_DEVICES` narrows it further to the approver's own devices (`tests/test_first_use.py`).
- The add-a-site page wrote the agent's address into the grant file as a comment, so an address with a line break could add keys of its own to the grant, such as script or posting rights. Such an address is refused, and the address is now stored as data (`tests/test_add_site.py`).
- The approval, live-view, cookie and add-a-site pages refuse any post or websocket that another site makes the approver's browser send, and cannot be framed (`tests/test_gate.py`, `tests/test_gate_browser.py`).

### Fixed
- A bot check in the live view: it is loaded again when a person takes over, a pass is recognised and stored, and the add-a-site page saves its address where its frame may load (`tests/test_bot_check.py`).
- On a site with a bot check the browser sends its own requests, so the check sees one client; redirects are still checked at every hop. The browser also keeps its own user agent and version there (`tests/test_browser_fetch.py`).
- The README said the browser is not disguised. Crawl4AI's defaults hide that it is automated and send a fixed user agent; the documents now say so.
