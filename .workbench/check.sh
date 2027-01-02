#!/usr/bin/env bash
# Deterministic test runner for uk-supply-watch (Python 3 + unittest).
set -uo pipefail
cd "${1:-/workspace}"

export GIT_AUTHOR_NAME="${GIT_AUTHOR_NAME:-ci}"
export GIT_AUTHOR_EMAIL="${GIT_AUTHOR_EMAIL:-ci@localhost}"
export GIT_COMMITTER_NAME="${GIT_COMMITTER_NAME:-ci}"
export GIT_COMMITTER_EMAIL="${GIT_COMMITTER_EMAIL:-ci@localhost}"

rc=0
echo "=== [check] Python syntax compile ==="
python3 -B -m compileall -q . || rc=1

echo "=== [check] Unit test suite ==="
python3 -B -m unittest discover -s tests -p 'test_*.py' -v || rc=1

if [ -d tests/acceptance-factory ] && find tests/acceptance-factory -name "test_*.py" | grep -q .; then
  echo "=== [check] Acceptance tests ==="
  python3 -B -m unittest discover -s tests/acceptance-factory -p 'test_*.py' -v || rc=1
fi

exit "$rc"
