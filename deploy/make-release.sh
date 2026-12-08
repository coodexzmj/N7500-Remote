#!/usr/bin/env bash
# Build the 0.3.x release artifacts: gateway APK + server tarball + checksums.
#
#   bash deploy/make-release.sh
#
# Requirements: JDK 17, Android SDK (set ANDROID_HOME or android/local.properties),
# python3 (only for the version bump sanity check).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="$(grep -oE "SERVER_VERSION = '[^']+'" "$ROOT/server/app.py" | cut -d"'" -f2)"
APK_VERSION="$(grep -oE "versionName '[^']+'" "$ROOT/android/app/build.gradle" | cut -d"'" -f2)"
NAME="n7500-remote-gateway-${APK_VERSION}"
DIST="$ROOT/dist"

echo "[1/5] versions: server=$VERSION apk=$APK_VERSION"
if [ "$VERSION" != "$APK_VERSION" ]; then
  echo "      warning: server and APK versions differ" >&2
fi

echo "[2/5] building the gateway APK"
( cd "$ROOT/android" && ./gradlew assembleDebug )
mkdir -p "$DIST"
cp "$ROOT/android/app/build/outputs/apk/debug/app-debug.apk" "$DIST/${NAME}.apk"

echo "[3/5] packing the server tree"
rm -f "$DIST"/n7500-server-*.tar.gz
tar -czf "$DIST/n7500-server-${VERSION}.tar.gz" \
  --exclude='__pycache__' --exclude='*.pyc' --exclude='.venv-test' --exclude='server/work' \
  -C "$ROOT" server deploy docs README.md CHANGELOG.md VALIDATION.md LICENSE

echo "[4/5] checksums"
( cd "$DIST" && sha256sum n7500-*.apk n7500-*.tar.gz > SHA256SUMS.txt )
cat "$DIST/SHA256SUMS.txt"

echo "[5/5] done"
du -h "$DIST"/n7500-*.apk "$DIST"/n7500-*.tar.gz
