#!/usr/bin/env bash
# Builds Atelier.app (a Dock app showing http://127.0.0.1:8765/) with swiftc from the Command
# Line Tools, signs it ad hoc, and installs it to ~/Applications/Atelier.app.
#   app/macos/build.sh               build and install
#   app/macos/build.sh --no-install  build only (app/macos/build/Atelier.app)
set -euo pipefail

HERE="$(CDPATH= cd -P -- "$(dirname -- "$0")" && pwd -P)"
BUILD="$HERE/build"
APP="$BUILD/Atelier.app"
BUNDLE_ID="local.atelier.app"
DEST_DIR="$HOME/Applications"
INSTALL=1
[[ "${1:-}" == "--no-install" ]] && INSTALL=0

command -v swiftc >/dev/null || { echo "swiftc not found: run xcode-select --install" >&2; exit 1; }

MIN_OS="$(/usr/libexec/PlistBuddy -c 'Print :LSMinimumSystemVersion' "$HERE/Info.plist")"
TARGET="$(uname -m)-apple-macos$MIN_OS"

# Only ever replaces its own build folder.
rm -rf "$BUILD"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

# Command Line Tools 16.x ship SwiftBridging in both module.modulemap and bridging.modulemap
# under usr/include/swift, so every AppKit import fails with "redefinition of module
# 'SwiftBridging'" (then "this SDK is not supported by the compiler"). Hide the duplicate
# through a VFS overlay for this build only; nothing on disk outside build/ changes.
SWIFT_INC="$(dirname "$(dirname "$(xcrun -f swiftc)")")/include/swift"
OVERLAY=()
if grep -qs "module SwiftBridging" "$SWIFT_INC/module.modulemap" &&
   grep -qs "module SwiftBridging" "$SWIFT_INC/bridging.modulemap"; then
  : > "$BUILD/empty.modulemap"
  printf '{"version":0,"case-sensitive":"false","roots":[{"type":"file","name":"%s","external-contents":"%s"}]}\n' \
    "$SWIFT_INC/module.modulemap" "$BUILD/empty.modulemap" > "$BUILD/vfs-overlay.yaml"
  OVERLAY=(-vfsoverlay "$BUILD/vfs-overlay.yaml" -Xcc -ivfsoverlay -Xcc "$BUILD/vfs-overlay.yaml")
fi

echo "compiling Atelier ($TARGET)"
swiftc -O -swift-version 6 -target "$TARGET" ${OVERLAY[@]+"${OVERLAY[@]}"} -framework AppKit -framework WebKit \
  "$HERE/main.swift" -o "$APP/Contents/MacOS/Atelier"

echo "drawing the icon"
swiftc -O -target "$TARGET" ${OVERLAY[@]+"${OVERLAY[@]}"} -framework AppKit "$HERE/icon.swift" -o "$BUILD/makeicon"
"$BUILD/makeicon" "$BUILD/Atelier.iconset"
iconutil -c icns "$BUILD/Atelier.iconset" -o "$APP/Contents/Resources/Atelier.icns"

cp "$HERE/Info.plist" "$APP/Contents/Info.plist"
plutil -lint "$APP/Contents/Info.plist" >/dev/null
printf 'APPL????' > "$APP/Contents/PkgInfo"

echo "signing ad hoc"
codesign --force --sign - --timestamp=none "$APP"
codesign --verify --strict "$APP"

if [[ "$INSTALL" == 0 ]]; then
  echo "built $APP"
  exit 0
fi

mkdir -p "$DEST_DIR"
TARGET_APP="$DEST_DIR/Atelier.app"
if [[ -e "$TARGET_APP" ]]; then
  # Replace only a previous copy of this app, never anything else with the same name.
  OLD_ID="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$TARGET_APP/Contents/Info.plist" 2>/dev/null || true)"
  if [[ "$OLD_ID" != "$BUNDLE_ID" ]]; then
    echo "refusing to replace $TARGET_APP (bundle id '$OLD_ID', not $BUNDLE_ID)" >&2
    exit 1
  fi
  if pgrep -qf "$TARGET_APP/Contents/MacOS/Atelier"; then
    osascript -e 'quit app id "local.atelier.app"' >/dev/null 2>&1 || true
    sleep 1
  fi
  rm -rf "$TARGET_APP"
fi
ditto "$APP" "$TARGET_APP"
codesign --verify --strict "$TARGET_APP"
# Tell Launch Services about the new copy so the Dock and Spotlight pick up the icon.
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$TARGET_APP" || true
echo "installed $TARGET_APP"
