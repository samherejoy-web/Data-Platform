#!/bin/sh
# Runs the browser tests in groups. Each group has its own database, because the search and money
# tests count all records. Usage: sh scripts/e2e.sh [flow | settings | rest]. Without a name: all.
# A new file in tests/e2e gets its own group in "rest".
set -eu
cd "$(dirname "$0")/.."
rest=$(cd tests/e2e && ls ./*.spec.ts | sed 's|^\./||' | grep -v '^flow')
case "${1:-all}" in
  flow | settings) groups=$1 ;;
  rest) groups=$rest ;;
  all) groups="flow settings $rest" ;;
  *) echo "Unknown group: $1" >&2; exit 2 ;;
esac
failed=
[ "${1:-all}" = flow ] || [ "${1:-all}" = settings ] ||
  node scripts/with-test-db.mjs npm run test:design || failed=" design"
for group in $groups; do
  echo "Browser tests: $group"
  node scripts/with-test-db.mjs npx playwright test --output="test-results/$group" "$group" ||
    failed="$failed $group"
done
[ -z "$failed" ] || { echo "Failed groups:$failed" >&2; exit 1; }
