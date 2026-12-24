#!/usr/bin/env bash
# Builds atlr.app (a Dock app showing http://127.0.0.1:8765/) with swiftc from the Command
# Line Tools, signs it ad hoc, and installs it to ~/Applications/atlr.app. A copy under the
# old name (~/Applications/Atelier.app) is removed only if its bundle id is this app's.
#   app/macos/build.sh               build and install
#   app/macos/build.sh --no-install  build only (app/macos/build/atlr.built)
# macOS opens an app by its id and may take any copy it knows, so there is never a second one: the
# build is a folder that is no app yet and is moved into place, and other copies are named.
set -euo pipefail

HERE="$(CDPATH= cd -P -- "$(dirname -- "$0")" && pwd -P)"
BUILD="$HERE/build"
APP="$BUILD/atlr.built"
BUNDLE_ID="local.atelier.app"
LSREGISTER="${ATLR_LSREGISTER:-/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister}"
DEST_DIR="$HOME/Applications"
INSTALL=1
[[ "${1:-}" == "--no-install" ]] && INSTALL=0

command -v swiftc >/dev/null || { echo "swiftc not found: run xcode-select --install" >&2; exit 1; }

MIN_OS="$(/usr/libexec/PlistBuddy -c 'Print :LSMinimumSystemVersion' "$HERE/Info.plist")"
TARGET="$(uname -m)-apple-macos$MIN_OS"

# Only ever replaces its own build folder. macOS may know the app that earlier versions left there.
"$LSREGISTER" -u "$BUILD/atlr.app" >/dev/null 2>&1 || true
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

echo "compiling atlr ($TARGET)"
swiftc -O -swift-version 6 -target "$TARGET" ${OVERLAY[@]+"${OVERLAY[@]}"} -framework AppKit -framework WebKit \
  -framework UserNotifications -framework Carbon \
  "$HERE/main.swift" "$HERE/Logic.swift" "$HERE/Site.swift" "$HERE/Notifier.swift" "$HERE/QuickAdd.swift" -o "$APP/Contents/MacOS/atlr"

echo "drawing the icon"
swiftc -O -target "$TARGET" ${OVERLAY[@]+"${OVERLAY[@]}"} -framework AppKit "$HERE/icon.swift" -o "$BUILD/makeicon"
"$BUILD/makeicon" "$BUILD/atlr.iconset"
iconutil -c icns "$BUILD/atlr.iconset" -o "$APP/Contents/Resources/atlr.icns"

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
TARGET_APP="$DEST_DIR/atlr.app"
OLD_APP="$DEST_DIR/Atelier.app"
if [[ -e "$TARGET_APP" ]]; then
  # Replace only a previous copy of this app, never anything else with the same name.
  OLD_ID="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$TARGET_APP/Contents/Info.plist" 2>/dev/null || true)"
  if [[ "$OLD_ID" != "$BUNDLE_ID" ]]; then
    echo "refusing to replace $TARGET_APP (bundle id '$OLD_ID', not $BUNDLE_ID)" >&2
    exit 1
  fi
  if pgrep -qf "$TARGET_APP/Contents/MacOS/atlr"; then
    osascript -e 'quit app id "local.atelier.app"' >/dev/null 2>&1 || true
    sleep 1
  fi
  rm -rf "$TARGET_APP"
fi
if [[ -e "$OLD_APP" ]]; then
  # The app's old name: removed only when it is this same app (same bundle id); else left alone.
  OLD_NAME_ID="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$OLD_APP/Contents/Info.plist" 2>/dev/null || true)"
  if [[ "$OLD_NAME_ID" == "$BUNDLE_ID" ]]; then
    if pgrep -qf "$OLD_APP/Contents/MacOS/Atelier"; then
      osascript -e 'quit app id "local.atelier.app"' >/dev/null 2>&1 || true
      sleep 1
    fi
    rm -rf "$OLD_APP"
    echo "removed the old $OLD_APP"
  else
    echo "left $OLD_APP alone (bundle id '$OLD_NAME_ID', not $BUNDLE_ID)" >&2
  fi
fi
mv "$APP" "$TARGET_APP"
codesign --verify --strict "$TARGET_APP"
rm -rf "$BUILD"
# Tell Launch Services about the new copy so the Dock and Spotlight pick up the icon.
"$LSREGISTER" -f "$TARGET_APP" || true
echo "installed $TARGET_APP"
"$LSREGISTER" -dump 2>/dev/null | sed -n 's|^path: *\(/.*/atlr\.app\) (0x.*|\1|p' | sort -u | while read -r other; do
  if [[ "$other" != "$TARGET_APP" && -d "$other" ]]; then
    echo "another copy that macOS could open instead: $other" >&2
  fi
done
