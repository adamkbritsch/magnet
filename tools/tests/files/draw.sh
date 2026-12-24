#!/bin/bash
# Draws Files into pictures, light and dark, against the stand-in the tests use:
#   tools/tests/files/draw.sh <folder> [part of a picture's name]
# Nothing comes on screen, and the app and its settings aren't touched.
set -euo pipefail
cd "$(dirname "$0")/../../.."
out="${1:?a folder for the pictures}"; only="${2:-}"
SRC=macapp; bin="$(mktemp -d)"; trap 'rm -rf "$bin"' EXIT
mkdir -p "$out"
swiftc -o "$bin/draw" tools/tests/files/draw/*.swift tools/tests/files/{FakeRelay,Stage,Stock}.swift \
  "$SRC"/{Domains,Settings,Secrets,Magnet,Theme,PaneSplit,QBittorrentPane,QBEvents,Routes,Tailnet,Mirrors,Categories,Bookmarks,SearchPlugins,Automatic,CategoryNames}.swift \
  "$SRC"/library/*.swift "$SRC"/shuttle/*.swift 2>"$bin/log" || { grep error: "$bin/log" | sort -u; exit 1; }
"$bin/draw" "$out" "$only"
