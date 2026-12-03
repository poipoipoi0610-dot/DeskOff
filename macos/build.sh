#!/bin/sh
set -eu
src=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
dest=${1:-"$src/../dist"}
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
app="$stage/下班关屏.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
cp -X "$src/Info.plist" "$app/Contents/Info.plist"
cp -X "$src/Display.icns" "$app/Contents/Resources/Display.icns"
xcrun swiftc -O -import-objc-header "$src/VirtualDisplay.h" "$src/main.swift" \
  -framework CoreGraphics -framework AppKit -framework IOKit -framework Carbon \
  -o "$app/Contents/MacOS/DisplaySleep"
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
mkdir -p "$dest"
# Keep the signature inside a ZIP when the repository lives on a network drive.
ditto -c -k --keepParent --norsrc --noextattr "$app" "$stage/DeskOff-macOS.zip"
cp "$stage/DeskOff-macOS.zip" "$dest/DeskOff-macOS.zip"
printf '%s\n' "$dest/DeskOff-macOS.zip"
