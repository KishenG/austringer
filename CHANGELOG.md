# Changelog

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow [Semantic Versioning](https://semver.org/); before 1.0 the interface may change between minor versions.

## [Unreleased]

### Added
- `open_web: true` site grants: read any public page with the existing tools, read only, no login and nothing stored; the address denylist and redirect checks are unchanged (`tests/test_open_web.py`).
- README: use-case section and two diagrams (architecture, a typical run). The README no longer says four agents run at once; the default cap is 3 sessions in total and 2 per agent.
- Documentation: `docs/configuration.md`, `docs/sites.md`, `SECURITY.md`, `CONTRIBUTING.md`, `AGENTS.md`, example grant and `agents.yaml` under `examples/`.
- Issue and pull request templates, Dependabot for GitHub Actions, secret-scan allowlist for test fixtures.
- Weekly digest workflow (`.github/workflows/digest.yml`, `scripts/weekly_digest.py`): one issue for the owner when someone else was active that week, nothing on a quiet week (`tests/test_weekly_digest.py`).

## [0.1.0] - not yet released

First pre-release. Drive tools matching Playwright MCP, page-to-markdown reading in the same session, per-site grants with a `TERMS.md` gate, address denylist, credential broker, hand login with live view, cookie paste, add-a-site-from-a-link, per-agent tool allow-list, saved routines, new-since-last-run reads, mail codes, audit log, nightly upstream watcher and canary.
