#!/usr/bin/env bash
# Runs the Foundation-only logic tests (tests/logic_tests.swift against Logic.swift). With
# ATLR_SITE_CHECK_URL=http://127.0.0.1:<port>/ it also runs tests/site_check.swift (Site.swift's
# quick-add save) against that throwaway server; with ATLR_SIMULATOR=OUT it only builds
# tests/simulate.swift to OUT, which prints what the app would say over time. Builds in a temporary
# folder; nothing is installed and no window or notification is shown.
set -euo pipefail

HERE="$(CDPATH= cd -P -- "$(dirname -- "$0")" && pwd -P)"
command -v swiftc >/dev/null || { echo "swiftc not found: run xcode-select --install" >&2; exit 1; }
WORK="$(mktemp -d "${TMPDIR:-/tmp}/atlr-logic.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

# Same duplicate-SwiftBridging workaround as build.sh (see there).
SWIFT_INC="$(dirname "$(dirname "$(xcrun -f swiftc)")")/include/swift"
OVERLAY=()
if grep -qs "module SwiftBridging" "$SWIFT_INC/module.modulemap" &&
   grep -qs "module SwiftBridging" "$SWIFT_INC/bridging.modulemap"; then
  : > "$WORK/empty.modulemap"
  printf '{"version":0,"case-sensitive":"false","roots":[{"type":"file","name":"%s","external-contents":"%s"}]}\n' \
    "$SWIFT_INC/module.modulemap" "$WORK/empty.modulemap" > "$WORK/vfs-overlay.yaml"
  OVERLAY=(-vfsoverlay "$WORK/vfs-overlay.yaml" -Xcc -ivfsoverlay -Xcc "$WORK/vfs-overlay.yaml")
fi

if [[ -n "${ATLR_SIMULATOR:-}" ]]; then
  swiftc -swift-version 6 -parse-as-library ${OVERLAY[@]+"${OVERLAY[@]}"} \
    "$HERE/Logic.swift" "$HERE/tests/simulate.swift" -o "$ATLR_SIMULATOR"
  exit
fi

swiftc -swift-version 6 -parse-as-library ${OVERLAY[@]+"${OVERLAY[@]}"} \
  "$HERE/Logic.swift" "$HERE/tests/logic_tests.swift" -o "$WORK/logic_tests"
"$WORK/logic_tests"

if [[ -n "${ATLR_SITE_CHECK_URL:-}" ]]; then
  swiftc -swift-version 6 -parse-as-library ${OVERLAY[@]+"${OVERLAY[@]}"} \
    "$HERE/Logic.swift" "$HERE/Site.swift" "$HERE/tests/site_check.swift" -o "$WORK/site_check"
  "$WORK/site_check" "$ATLR_SITE_CHECK_URL"
fi
