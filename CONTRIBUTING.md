# Contributing

Issues and pull requests are welcome. For anything larger than a fix, open an issue first so we agree on the direction.

## Run the tests

Every file in `tests/` is a plain script, not a pytest module; it prints `N passed, M failed` and exits non-zero on failure.

```sh
sh scripts/canary.sh                 # scratch virtualenv, installs Chromium, a screen server and noVNC, runs every test file
python3 tests/test_policy.py         # one file; set CHROME to a Chromium binary for browser tests
```

CI (`.github/workflows/test.yml`) runs the same on every pull request, on the pinned dependency set (blocks merge) and on the latest upstream releases (reports only).

## Ground rules

- A change that touches policy, the credential broker, scrubbing or the approval pages needs a test that fails without it. A check that has never been seen to fail is not evidence.
- Any new use of a private or undocumented upstream attribute goes in `PATCHES.md`; `tests/test_patch_ledger.py` fails otherwise.
- A new tool must match Playwright MCP's name and behaviour, or be listed with a reason in `tools-parity.yaml`.
- No real site names, accounts, hostnames, addresses or credentials in code, tests, docs or examples. Use `example.com`, `example.test` and `127.0.0.1`.
- Do not add stealth, fingerprint or captcha-solving features. They are out of scope on purpose.
- Plain English in docs and comments. Keep dependencies pinned in `pyproject.toml`.

## AI-assisted contributions

Allowed. Say in the pull request which tool you used and what you checked by hand. You are responsible for every line you submit. See [AGENTS.md](AGENTS.md) for the repository conventions an agent should follow.

## Licence

By contributing you agree your work is licensed under Apache-2.0, as in `LICENSE`.
