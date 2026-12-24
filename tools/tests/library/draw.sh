#!/bin/bash
# Draws the pages about the NAS into pictures, light and dark, against the stand-in the tests use:
#   tools/tests/library/draw.sh <folder> [part of a picture's name]
# Nothing comes on screen, and the app and its settings aren't touched.
set -euo pipefail
cd "$(dirname "$0")/../../.."
out="${1:?a folder for the pictures}"; only="${2:-}"
SRC=macapp; bin="$(mktemp -d)"; trap 'rm -rf "$bin"' EXIT
mkdir -p "$out"
swiftc -o "$bin/draw" tools/tests/library/draw/*.swift tools/tests/library/Fake.swift \
  "$SRC"/{Domains,Settings,Secrets,Routes,Tailnet,Mirrors,Categories,Bookmarks,Magnet,SearchPlugins,Automatic,Theme,CategoryNames}.swift \
  "$SRC"/library/*.swift 2>"$bin/log" || { grep error: "$bin/log" | sort -u; exit 1; }
"$bin/draw" "$out" "$only"
