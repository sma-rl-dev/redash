#!/usr/bin/env bash
# Unit test for Redash's scenario-aware seed profile selection.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../tester-env
source "${SCRIPT_DIR}/../tester-env"

fail=0
expect() {
  local scenario="$1" override="$2" wanted="$3" got
  got="$(TESTER_ENV_SCENARIO="${scenario}" REDASH_SEED_PROFILE="${override}" seed_profile)" || {
    echo "FAIL: seed_profile errored for scenario='${scenario}' override='${override}'" >&2
    fail=1
    return
  }
  if [[ "${got}" != "${wanted}" ]]; then
    echo "FAIL: scenario='${scenario}' override='${override}' expected '${wanted}', got '${got}'" >&2
    fail=1
  fi
}

for scenario in \
  redash-table-null-allow-html-001 \
  redash-tags-sort-by-name-001; do
  expect "${scenario}" "" "with-probe"
done

for scenario in \
  redash-chart-bar-data-labels-001 \
  redash-chart-scatter-same-x-001 \
  redash-chart-stacked-bar-001 \
  redash-dashboard-parameters-persist-001 \
  redash-list-column-sort-cycle-001 \
  redash-query-list-search-ordering-001 \
  redash-query-save-empty-validation-001 \
  redash-query-save-refresh-latest-result-001; do
  expect "${scenario}" "" "base"
done

expect "" "" "base"
expect "" "with-probe" "with-probe"
expect "redash-table-null-allow-html-001" "base" "base"
expect "redash-query-list-search-ordering-001" "with-probe" "with-probe"

invalid="$(TESTER_ENV_SCENARIO="" REDASH_SEED_PROFILE="bogus" seed_profile 2>&1 >/dev/null || true)"
if [[ "${invalid}" != *"must be 'base' or 'with-probe'"* ]]; then
  echo "FAIL: invalid profile was not rejected: ${invalid}" >&2
  fail=1
fi

if [[ "${fail}" != "0" ]]; then
  exit 1
fi
echo "profile selftest PASS: 2 with-probe, 8 base, manual, overrides, invalid rejection"
