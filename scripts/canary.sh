#!/bin/sh
# The canary: the whole test suite in a real Chromium, in a scratch environment.
#   CANARY_UPGRADE   extra pip requirements applied after the project install, for example
#                    "playwright==1.67.0 crawl4ai==0.9.7" (the watcher's newer releases)
#   CANARY_VENV      reuse this virtualenv instead of creating a scratch one
#   CHROME           use this Chromium and skip `playwright install`
# Prints the result of every test file; exits non-zero when any fails.
set -eu
root="$(cd "$(dirname "$0")/.." && pwd)"
venv="${CANARY_VENV:-$(mktemp -d)/venv}"
[ -x "$venv/bin/python" ] || python3 -m venv "$venv"
"$venv/bin/pip" install --quiet -e "$root"
if [ -n "${CANARY_UPGRADE:-}" ]; then
  # shellcheck disable=SC2086
  "$venv/bin/pip" install --quiet $CANARY_UPGRADE
fi
if [ -z "${CHROME:-}" ]; then
  "$venv/bin/python" -m playwright install --with-deps chromium >/dev/null
  sudo apt-get install -y -q --no-install-recommends novnc openbox tigervnc-standalone-server >/dev/null   # test_window.py
  CHROME="$("$venv/bin/python" - <<'PY'
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    print(p.chromium.executable_path)
PY
)"
  export CHROME
fi
if [ -f "$root/package.json" ] && command -v npm >/dev/null 2>&1; then
  (cd "$root" && npm ci --silent --ignore-scripts)
fi
echo "canary: python $("$venv/bin/python" --version 2>&1), playwright $("$venv/bin/pip" show playwright | sed -n 's/^Version: //p'), crawl4ai $("$venv/bin/pip" show crawl4ai | sed -n 's/^Version: //p')"
PY="$venv/bin/python" exec sh "$root/scripts/run_tests.sh"
