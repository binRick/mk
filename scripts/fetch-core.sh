#!/usr/bin/env bash
# Download the Snes9x libretro core for Apple Silicon into cores/ and print its SHA-1.
# The SHA-1 goes into mk.toml ([core] sha1 = "..."); the referee refuses any other core build.
set -euo pipefail
cd "$(dirname "$0")/.."

URL="https://buildbot.libretro.com/nightly/apple/osx/arm64/latest/snes9x_libretro.dylib.zip"
mkdir -p cores/system
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

echo "downloading $URL"
curl -fsSL -o "$tmp/core.zip" "$URL"
unzip -o -q "$tmp/core.zip" -d "$tmp/x"
dylib="$(find "$tmp/x" -name 'snes9x_libretro.dylib' | head -1)"
if [ -z "$dylib" ]; then
  echo "error: no snes9x_libretro.dylib in the download" >&2
  exit 1
fi
mv -f "$dylib" cores/snes9x_libretro.dylib

echo "core: $(pwd)/cores/snes9x_libretro.dylib"
echo "size: $(stat -f %z cores/snes9x_libretro.dylib) bytes"
echo "sha1: $(shasum -a 1 cores/snes9x_libretro.dylib | cut -d' ' -f1)"
