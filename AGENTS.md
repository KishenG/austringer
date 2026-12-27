# Notes for AI coding agents

This repository was built with AI agents and expects them. Read [CONTRIBUTING.md](CONTRIBUTING.md) first; this file adds what an agent needs.

- Layout: `austringer/` is the package (about 3,700 lines), `tests/` plain-script tests plus `tests/gate/` feasibility gates, `scripts/` CI helpers, `docs/` reference, `austringer/templates/` what `austringer init` writes, `sites/` deliberately empty.
- Run `sh scripts/canary.sh` before claiming a change works. A passing import is not a passing test.
- Never print, log or commit a credential, cookie or token. Fixtures use the fixed fake values in `tests/fixture_site.py`.
- Never add a real portal, employer or person to examples, docs or tests. Nothing personal, and nothing about any one deployment (its hosts, addresses or accounts), belongs in this repository.
- Security-relevant files: `policy.py`, `broker.py`, `scrub.py`, `approval.py`, `gate.py`, `viewer.py`, `cookies.py`, `server.py` (tool allow-list). Change them only with a test that fails first.
- Commits: `type(area): summary`. Pull requests describe what was run and what was not.
- Never put a link to a private AI session in a commit message, pull request title or description, even where your tool adds one by default. The `session-links` check fails on it. End commits with `Co-authored-by: Claude <noreply@anthropic.com>` only.
- Disclose AI use in the pull request, as CONTRIBUTING.md asks.
