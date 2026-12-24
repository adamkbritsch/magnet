#!/bin/bash
# Test suites for Magnet. Offline by default; --live adds the network ones.
set -u
SRC="$(cd "$(dirname "$0")/../../macapp" && pwd)"
OUT="$(mktemp -d)"
trap 'rm -rf "$OUT"' EXIT
fail=0

run() {
  local name="$1"; shift
  echo "=============== $name ==============="
  if ! swiftc -o "$OUT/$name" "$@" 2>"$OUT/$name.err"; then
    echo "  BUILD FAILED"; sed -n '1,15p' "$OUT/$name.err"; fail=1; return
  fi
  "$OUT/$name" || fail=1
  echo
}

run bookmarks  "$(dirname "$0")/bookmarks/main.swift"  "$SRC/Settings.swift" "$SRC/Bookmarks.swift"
run settings   "$(dirname "$0")/settings/main.swift"   "$SRC/Domains.swift" "$SRC/Settings.swift" "$SRC/Secrets.swift" "$SRC/Routes.swift" "$SRC/Tailnet.swift" "$SRC/Mirrors.swift" "$SRC/Categories.swift" "$SRC/Bookmarks.swift"
run wikipedia  "$(dirname "$0")/wikipedia/main.swift"  "$SRC/Domains.swift" "$SRC/Settings.swift" "$SRC/Secrets.swift" "$SRC/Routes.swift" "$SRC/Tailnet.swift" "$SRC/Mirrors.swift"
run fmhy       "$(dirname "$0")/fmhy/main.swift"       "$SRC/Domains.swift" "$SRC/Settings.swift" "$SRC/Secrets.swift" "$SRC/Routes.swift" "$SRC/Tailnet.swift" "$SRC/Mirrors.swift"
run categories "$(dirname "$0")/categories/main.swift" "$SRC/Domains.swift" "$SRC/Settings.swift" "$SRC/Secrets.swift" "$SRC/Routes.swift" "$SRC/Tailnet.swift" "$SRC/Mirrors.swift" "$SRC/Categories.swift" "$SRC/Bookmarks.swift"
run banners    "$(dirname "$0")/banners/main.swift"    "$SRC/Domains.swift" "$SRC/Banners.swift"
run tabs       "$(dirname "$0")/tabs/main.swift"       "$SRC/Domains.swift" "$SRC/Banners.swift" "$SRC/BrowserTabs.swift"
run livequeue  "$(dirname "$0")/livequeue/main.swift"  "$SRC/LiveQueueRules.swift" "$SRC/LiveQueueMachine.swift"
run livequeuepages "$(dirname "$0")/livequeuepages/main.swift" "$SRC/LiveQueueRules.swift"
run downloads  "$(dirname "$0")/downloads/main.swift"  "$SRC/Domains.swift" "$SRC/Settings.swift" "$SRC/Secrets.swift" "$SRC/Routes.swift" "$SRC/Tailnet.swift" "$SRC/Mirrors.swift" "$SRC/Categories.swift" "$SRC/Bookmarks.swift" "$SRC/Magnet.swift" "$SRC/Downloads.swift"
run plugins    "$(dirname "$0")/plugins/main.swift"    "$SRC/Domains.swift" "$SRC/Settings.swift" "$SRC/Secrets.swift" "$SRC/Magnet.swift" "$SRC/SearchPlugins.swift"
if [ "${1:-}" = "--live" ]; then
  run live "$(dirname "$0")/live/main.swift" "$SRC/Domains.swift" "$SRC/Settings.swift" "$SRC/Secrets.swift" "$SRC/Routes.swift" "$SRC/Tailnet.swift" "$SRC/Mirrors.swift"
  run plugins-live "$(dirname "$0")/pluginslive/main.swift" "$SRC/Domains.swift" "$SRC/Settings.swift" "$SRC/Secrets.swift" "$SRC/Magnet.swift" "$SRC/SearchPlugins.swift"
fi

# Every probe that touches a SITE must go through the proxy. A bare URLSession here
# measures a network the app never browses on -- it is what made the app reject its
# own home domain at launch and open a mirror instead. Scoped to Mirrors.swift: the
# torrent client and the plugin catalogue are reached deliberately off-proxy.
# WebKit's compiler is all-or-nothing: one malformed rule fails the whole list, and
# the app swallows it. Half the blocking once vanished this way with no symptom.
run choicelog  "$(dirname "$0")/choicelog/main.swift"  "$SRC/Domains.swift" "$SRC/Settings.swift" "$SRC/Secrets.swift" "$SRC/Magnet.swift"
run qbsession  "$(dirname "$0")/qbsession/main.swift"  "$SRC/Domains.swift" "$SRC/Settings.swift" "$SRC/Secrets.swift" "$SRC/Magnet.swift"
run redirects  "$(dirname "$0")/redirects/main.swift"  "$SRC/Domains.swift" "$SRC/Settings.swift" "$SRC/Secrets.swift" "$SRC/Magnet.swift" "$SRC/Mirrors.swift" "$SRC/Routes.swift" "$SRC/Tailnet.swift" "$SRC/Categories.swift" "$SRC/Bookmarks.swift" "$SRC/Downloads.swift"
run pagesafety "$(dirname "$0")/pagesafety/main.swift" "$SRC/Domains.swift" "$SRC/Banners.swift"
run blocklists "$(dirname "$0")/blocklists/main.swift"
run browser    "$(dirname "$0")/browser/main.swift"    "$SRC/Domains.swift" "$SRC/Settings.swift" "$SRC/Secrets.swift" "$SRC/Routes.swift" "$SRC/Tailnet.swift" "$SRC/Mirrors.swift" "$SRC/Categories.swift" "$SRC/Bookmarks.swift" "$SRC/Magnet.swift" "$SRC/SearchPlugins.swift" "$SRC/NavigationLog.swift" "$SRC/Translator.swift" "$SRC/SitePasswords.swift"
run automatic  "$(dirname "$0")/automatic/main.swift"  "$SRC/Domains.swift" "$SRC/Settings.swift" "$SRC/Secrets.swift" "$SRC/Routes.swift" "$SRC/Tailnet.swift" "$SRC/Mirrors.swift" "$SRC/Categories.swift" "$SRC/Bookmarks.swift" "$SRC/Magnet.swift" "$SRC/SearchPlugins.swift" "$SRC/Automatic.swift"
run tailnet    "$(dirname "$0")/tailnet/main.swift"    "$SRC/Tailnet.swift"
run qbpane     "$(dirname "$0")/qbpane/main.swift"     "$SRC/Domains.swift" "$SRC/Settings.swift" "$SRC/Secrets.swift" "$SRC/Magnet.swift" "$SRC/Theme.swift" "$SRC/PaneSplit.swift" "$SRC/QBittorrentPane.swift"
run newtorrents "$(dirname "$0")/newtorrents/main.swift" "$SRC/Domains.swift" "$SRC/Settings.swift" "$SRC/Secrets.swift" "$SRC/Magnet.swift" "$SRC/Theme.swift" "$SRC/NewTorrents.swift" "$SRC/CategoryNames.swift"
run history    "$(dirname "$0")/history/main.swift"    "$SRC/TorrentHistory.swift"
run library    "$(dirname "$0")"/library/*.swift "$SRC/Domains.swift" "$SRC/Settings.swift" "$SRC/Secrets.swift" "$SRC/Routes.swift" "$SRC/Tailnet.swift" "$SRC/Mirrors.swift" "$SRC/Categories.swift" "$SRC/Bookmarks.swift" "$SRC/Magnet.swift" "$SRC/SearchPlugins.swift" "$SRC/Automatic.swift" "$SRC/Theme.swift" "$SRC/CategoryNames.swift" "$SRC"/library/*.swift
run files      "$(dirname "$0")"/files/*.swift "$(dirname "$0")"/library/Fake.swift      "$SRC/Domains.swift" "$SRC/Settings.swift" "$SRC/Secrets.swift" "$SRC/Magnet.swift" "$SRC/Theme.swift" "$SRC/PaneSplit.swift" "$SRC/QBittorrentPane.swift" "$SRC/QBEvents.swift" "$SRC/Routes.swift" "$SRC/Tailnet.swift" "$SRC/Mirrors.swift" "$SRC/Categories.swift" "$SRC/Bookmarks.swift" "$SRC/SearchPlugins.swift" "$SRC/Automatic.swift" "$SRC/CategoryNames.swift" "$SRC/FilesTitles.swift" "$SRC"/library/*.swift "$SRC"/shuttle/*.swift
echo "=============== proxy discipline ==============="
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
BARE="$(grep -nE 'URLSession\.shared|URLSession\(configuration:' "$ROOT/macapp/Mirrors.swift" 2>/dev/null || true)"
if [ -n "$BARE" ]; then
  echo "  FAIL  a site probe bypasses the proxy:"
  echo "$BARE" | sed 's/^/        /'
  fail=1
else
  echo "  PASS  every site probe goes through ProxyRoute"
fi
echo

# The NAS service behind Automatic mode: the gate's file rules, the qBittorrent and
# Sonarr conversations, and the sites-to-sources sync, against in-process fakes.
echo "=============== automatic (NAS service, python) ==============="
if command -v python3 >/dev/null 2>&1; then
  PYOUT="$(cd "$ROOT/nas/automatic" && PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=app:tests \
           python3 -m unittest discover -s tests 2>&1)"
  if [ $? -eq 0 ]; then
    echo "  PASS  $(echo "$PYOUT" | grep -E '^Ran [0-9]+ tests' | head -1)"
  else
    echo "  FAIL"; echo "$PYOUT" | tail -40 | sed 's/^/        /'; fail=1
  fi
else
  echo "  SKIP  python3 not found"
fi
echo

# The .nfo tools, stdlib only: the seedbox worker (seedbox/) and the Mac-side import (tools/nfo/).
echo "=============== nfo tools (python) ==============="
if command -v python3 >/dev/null 2>&1; then
  for dir in seedbox tools/nfo; do
    [ -d "$ROOT/$dir/tests" ] || continue
    PYOUT="$(cd "$ROOT/$dir" && PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 -m unittest discover -s tests 2>&1)"; rc=$?
    RAN="$(echo "$PYOUT" | grep -E '^Ran [0-9]+ tests' | head -1)"
    if [ $rc -eq 0 ] && [ -n "$RAN" ] && [ "$RAN" != "Ran 0 tests" ]; then
      echo "  PASS  $dir: $RAN"
    else
      echo "  FAIL  $dir"; echo "$PYOUT" | tail -40 | sed 's/^/        /'; fail=1
    fi
  done
else
  echo "  SKIP  python3 not found"
fi
echo

# The MCP server (mcp/magnet_mcp.py): starts, lists its tools, explains a missing setup.
echo "=============== mcp (python) ==============="
if python3 -c "import mcp.server.mcpserver" 2>/dev/null; then
  PYTHONDONTWRITEBYTECODE=1 python3 "$(dirname "$0")/mcp/check.py" || fail=1
else
  echo "  SKIP  the mcp package (2.x) is not installed for python3"
fi
echo

# Scripts the install tool and the chats run by path. A commit that drops their executable
# bit breaks every install silently (12-21: 9e40b4b), so the file and git's copy are both checked.
echo "=============== executable scripts ==============="
for f in macapp/build.sh tools/tests/run.sh; do
  mode="$(git -C "$ROOT" ls-files -s -- "$f" 2>/dev/null | awk '{print $1}')"
  if [ ! -x "$ROOT/$f" ]; then
    echo "  FAIL  $f is not executable: chmod +x $f"; fail=1
  elif [ -n "$mode" ] && [ "$mode" != "100755" ]; then
    echo "  FAIL  $f is $mode in git: git update-index --chmod=+x $f"; fail=1
  else
    echo "  PASS  $f is executable"
  fi
done
echo

# The pre-push check: commit messages and added lines, tried on throwaway repos.
echo "=============== hygiene push (python) ==============="
PYTHONDONTWRITEBYTECODE=1 python3 "$(dirname "$0")/hygiene/check.py" || fail=1
echo

# Nothing that identifies one person's setup may reach the repository. Checked here
# rather than left to review, because these creep back in one commit at a time.
#
# The patterns come from tools/hygiene.py, which the pre-push check uses too: the ones that
# are wrong for anyone (a home directory, a tailnet address or name, a NAS volume path) are
# in it, and the ones that name a real setup are in a private list it reads from the shared
# git directory, plus this worktree's tools/hygiene.local if there is one. In a clone marked
# private, a missing list or a missing pre-push hook is a FAIL.
#
# Three things are scanned: what is staged (that is what the next commit holds, even
# if the file has been tidied since), the working copies of tracked files, and new
# files not ignored. Case is ignored; LICENSE is exempt because it names its author.
# It fails closed: a git or grep error, or a pattern that does not compile, is a FAIL,
# never a quiet PASS. No \b anywhere -- git grep on macOS does not support it, and a
# pattern that silently matches nothing is worse than none.
echo "=============== hygiene ==============="
hygiene_scan() {   # hygiene_scan <repo dir> <patterns>; prints leaks; 0 clean, 1 leaks, 2 error
  local dir="$1" pats="$2" out rc st=0
  local ex=(-- . ':!LICENSE')
  out="$(cd "$dir" && git grep --cached -IniE "$pats" "${ex[@]}")"; rc=$?
  [ $rc -gt 1 ] && return 2; [ -n "$out" ] && { echo "$out" | sed 's/^/staged: /'; st=1; }
  out="$(cd "$dir" && git grep -IniE "$pats" "${ex[@]}")"; rc=$?
  [ $rc -gt 1 ] && return 2; [ -n "$out" ] && { echo "$out"; st=1; }
  out="$(cd "$dir" && git ls-files -z -o --exclude-standard "${ex[@]}" | xargs -0 grep -IniE "$pats" --)"; rc=$?
  [ $rc -gt 1 ] && [ $rc -ne 123 ] && return 2; [ -n "$out" ] && { echo "$out"; st=1; }
  return $st
}

SAID="$(mktemp)"
GENERIC="$(python3 "$ROOT/tools/hygiene.py" patterns --generic)"
PATTERNS="$(python3 "$ROOT/tools/hygiene.py" patterns 2>"$SAID")" || fail=1
cat "$SAID"; rm -f "$SAID"
if [ -z "$GENERIC" ] || [ -z "$PATTERNS" ]; then
  # An empty pattern would match every line or none, so stop here rather than trust it.
  echo "  FAIL  tools/hygiene.py gave no patterns, so nothing can be checked"; fail=1
  GENERIC='no patterns'; PATTERNS='no patterns'
fi

# Self-test first: a scan that cannot find a planted leak proves nothing.
CANARY="$(mktemp -d)"
# Assembled at run time, so this file never contains a leak of its own.
( cd "$CANARY" && git init -q && printf 'ip 100.%s\nhost box.tail1%s\nHOME=%s/someone\n' '101.9.9' '.ts.net' '/Users' > leak.txt \
  && git add leak.txt ) >/dev/null 2>&1
CAUGHT="$(hygiene_scan "$CANARY" "$GENERIC" | grep -c 'staged:')"
rm -rf "$CANARY"
if [ "$CAUGHT" -lt 3 ]; then
  echo "  FAIL  the scan found $CAUGHT of 3 planted leaks; it cannot be trusted on this machine"; fail=1
fi

if ! git -C "$ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  echo "  FAIL  not a git work tree, so nothing can be checked"; fail=1
else
  LEAKS="$(hygiene_scan "$ROOT" "$PATTERNS")"; rc=$?
  if [ $rc -eq 2 ]; then
    echo "  FAIL  the scan itself failed (git or grep error), so nothing is known"; fail=1
  elif [ $rc -eq 1 ]; then
    echo "  FAIL  personal values found in what would be committed:"
    echo "$LEAKS" | sort -u | sed 's/^/        /'
    fail=1
  else
    echo "  PASS  no personal hostnames, usernames or paths in what would be committed (self-test: $CAUGHT/3)"
  fi
fi
echo

if [ "$fail" -eq 0 ]; then echo "ALL SUITES PASS"; else echo "SUITE FAILURES"; fi
exit $fail
