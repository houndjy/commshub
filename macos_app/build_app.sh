#!/bin/bash
set -e
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
APP_BUNDLE="$ROOT_DIR/Intercom AI Hub.app"

echo "[1/4] Generating AppIcon.icns..."
"$ROOT_DIR/.venv/bin/python" "$SCRIPT_DIR/generate_icon.py"

echo "[2/4] Creating .app bundle structure..."
rm -rf "$APP_BUNDLE"
mkdir -p "$APP_BUNDLE/Contents/MacOS" "$APP_BUNDLE/Contents/Resources"
cp "$SCRIPT_DIR/Info.plist" "$APP_BUNDLE/Contents/Info.plist"
cp "$SCRIPT_DIR/AppIcon.icns" "$APP_BUNDLE/Contents/Resources/AppIcon.icns"

echo "[3/4] Compiling native Apple Silicon Swift executable..."
mkdir -p /tmp/swift-module-cache
swiftc -O -target arm64-apple-macosx14.0 \
  -module-cache-path /tmp/swift-module-cache \
  "$SCRIPT_DIR/main.swift" \
  -o "$APP_BUNDLE/Contents/MacOS/IntercomAIHub" \
  -framework Cocoa -framework WebKit

echo "[4/4] Ad-hoc signing Intercom AI Hub.app..."
codesign --force --deep --sign - "$APP_BUNDLE"

echo "DONE! Built: $APP_BUNDLE"
