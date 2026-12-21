#!/bin/sh
# Run every test script once; plain scripts, never pytest. Needs CHROME and a venv python in PY.
set -u
cd "$(dirname "$0")/../tests" || exit 2
PY="${PY:-python3}"
export AUSTRINGER_TEST=1
fail=0
for t in test_*.py; do
  out=$("$PY" "$t" 2>&1); rc=$?
  line=$(printf '%s\n' "$out" | grep -E '^[0-9]+ passed' | tail -1)
  printf '%-28s rc=%s %s\n' "$t" "$rc" "$line"
  if [ "$rc" -ne 0 ]; then
    fail=1
    printf '%s\n' "$out" | tail -n 30 | sed 's/^/    | /'     # the failing checks or the traceback, for CI logs
  fi
done
exit $fail
