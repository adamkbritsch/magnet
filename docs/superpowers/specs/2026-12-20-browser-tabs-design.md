# Magnet's browser: tabs, an address bar and a real bookmarks bar

Date: 2026-12-20. Status: approved in conversation and after review; awaiting sign-off of this document.

## Intent

The Browser side of Magnet (the site pane, right of the window) works but does not look or
behave like a browser: there is no address bar, no forward button, no tabs, and bookmarks are
dotted pills. The owner wants it to read at a glance as a regular browser built into Magnet,
the way Safari or Chrome does, and to keep several torrent pages open at once.

## Goals

- Tabs: several pages open at once, each a full copy of today's browser.
- A toolbar row like a browser's: back, forward, reload/stop, an address bar with a star.
- A bookmarks bar that looks like one: each site's icon and name.
- Everything the browser protects today still holds in every tab: ad and redirect blocking,
  real-click evidence, the eaten-click replay, magnet and .torrent handling, downloads to the
  seedbox, translation, saved sign-ins, the Via NAS / Direct route.

## Non-goals

A history page, a downloads list (downloads keep going to the seedbox), extensions, private
windows, more than one browser window, syncing tabs anywhere.

## Anti-goals (a failure even if it works)

- Tabs weaken the ad defence: a page-opened window becomes a tab without a real click, or one
  tab's click evidence lets something through in another.
- The window gets slow: every restored tab loading at launch through the NAS proxy.
- The bar becomes a cluttered strip: controls the owner did not ask for.

## Constraints

- macOS app in Swift/SwiftUI with WKWebView, in `macapp/`. Build and install with
  `macapp/build.sh --install` (installs to ~/Applications and restarts Magnet).
- Repo rules: no emojis anywhere (SF Symbols are fine), no left accent bars, panels get a
  visible close X, build only the UI named here, no personal hostnames, usernames or paths
  in committed files (the hygiene check in `tools/tests/run.sh` enforces this).
- Every web view must keep taking the first click (`SiteWebView`, `acceptsFirstMouse`), and
  the root hosting view already does (`FirstClickHostingView`).
- Cmd-1 and Cmd-2 already switch between Browser and Transfer; tabs must not take them.
- Tests: `tools/tests/run.sh` compiles each suite from an explicit file list. WebView.swift
  is in no suite, so logic worth testing goes in a file that compiles on its own.

## How it works today

- `RootView` owns one `WebController` (`@StateObject web`, WebView.swift). The controller owns
  one WKWebView and all per-page state: the redirect guard's chain, real-click evidence
  (`trustedClicks`), `clickInFlight` (EatenClick), download and challenge flags, a
  `PageTranslator`, `SitePasswords`, and the toast.
- `RootView.applyRoute()` rebuilds the web view when the route changes
  (`web.rebuild(proxies:ruleLists:)`, which proxies need) and then loads the home page;
  `generation` forces `WebPane` to swap in the new view.
- `TopBar` (RootView.swift) is one row: qBittorrent toggle, the Browser/Transfer switch
  (`ModeSwitch`, shared with Transfer's bar in the same spot), Back, a "1337x" home button
  (its context menu has Instance, Copy Address, Reload, Settings), a spacer, then the
  Blocking pill, the route pill (Via NAS), open-in-your-browser, reload/stop, Settings and
  the history bell (`TorrentHistoryButton`, the window's top-right corner on both bars).
- `BookmarkBar` (RootView.swift) is a second row: category sections (icon header that folds
  the section, chips you can drag between sections), chips are dotted pills with a context
  menu (Instance, Pin to Left, Hide from Bar, Move to Section, Reset Category).
- Bookmarks come from `BookmarkStore` (Bookmarks.swift): a Firefox bookmark folder
  (read-only here) plus hand-added sites (`extras`, `addExtra(title:url:)`,
  `removeExtra(_:)`), the same list Settings edits.
- Menu commands (main.swift, View menu: Browser Cmd-1, Transfer Cmd-2, Home Cmd-Shift-H,
  Back Cmd-[, Reload Cmd-R) post notifications that `RootView` handles.
- `createWebViewWith` drops every popup except a plain file download (loaded in place) and
  a magnet backed by a real click.

## Approaches considered

1. **One browser per tab (chosen).** A tab store holds one `WebController` per tab; the tab
   strip picks which one `WebPane` shows. All of today's guard logic is reused unchanged,
   and each tab's evidence is isolated by construction.
2. One controller juggling several web views. Rejected: the guard's state (chain, clicks,
   eaten click, in-flight flags) would have to be keyed by web view everywhere, and a slip
   lets one tab's click vouch for another tab's advert.
3. Light tabs: one web view, tabs are saved addresses reloaded on switch. Rejected: every
   switch reloads the page, re-runs Cloudflare's check and loses scroll and search results.

## Decided with the owner

**Layout, three rows (Chrome-style):**

1. Titlebar row: qBittorrent toggle, the Browser/Transfer switch (same spots as on
   Transfer's bar), then the tabs (site icon, page title, close X), a + button, then the
   history bell at the far right.
2. Toolbar row: back, forward, reload/stop, the address bar (host in full, the rest of the
   address dimmer; the star at its right end), then the Blocking pill, the route pill,
   open-in-your-browser and Settings. The page-load progress line moves to the bottom of
   this row.
3. Bookmarks bar: today's category sections, folding and drag between sections kept, with
   each chip showing the site's icon and name instead of a dot.

The "1337x" home button goes away. The pane is about 36 points shorter for the page.

**Tabs.** Cmd-T or + opens a new tab on the home site. Cmd-W closes the current tab;
Cmd-Shift-T reopens the last closed one. Ctrl-Tab / Ctrl-Shift-Tab and Cmd-Shift-] /
Cmd-Shift-[ move between tabs (Cmd-1 to 9 are not used: Cmd-1 and Cmd-2 are the switch).
Tabs shrink as more open; when the pane is narrow they shrink to just their icon. Tabs come
back after a restart.

**Links.** Cmd-click or middle-click on a link opens it in a new tab behind the current one.
A target=_blank link opens in a new tab in front, but only when a real click on that exact
address is on record (fragment ignored). `RedirectGuard.clickMatches` compares only the
registrable domain, which is not enough here: the tab-under advert that `EatenClick`
describes opens the current page, on the same site, in a new window on every real click, and
a domain match would turn each click into a duplicate tab. So the in-page click listener's
reports are also kept with their full address, and the new-tab door checks that. Anything a
page opens on its own stays dropped. A new tab opened this way still goes through the guard
like any click.

**Address bar.** Shows where the tab is. Click it or Cmd-L to type: an address goes there
(https assumed when no scheme is typed); anything else searches the home site.

**Star.** Adds the page's site to Magnet's sites, exactly as adding it in Settings does
(`addExtra`, the site's root address): it goes on the bookmarks bar and becomes a source like
every bar site (Automatic searches it, qBittorrent gets its search plugin, downloads from it
are trusted, the redirect guard treats it as known). The owner chose this over a plain
bookmark, knowing one click widens what Magnet trusts. The star is filled when the site
(registrable domain, any mirror) is already on the bar. Clicking a filled star on a
hand-added site asks before removing it, since that also stops it being a source; for a site
from the Firefox folder it says that one is managed in Firefox.

**Bookmarks.** Clicking loads in the current tab; Cmd-click opens a new tab behind.

**Rebuilds keep pages.** There is no Direct route any more (Routes.swift: the NAS proxy is
the only route), but the web views are still rebuilt: at launch, on Check Again, on the
offline screen's Try Again and the warning bar's check, when the proxy host or port changes,
and when the status goes back to live. In every case each tab keeps its own page instead of
jumping to the home page. The selected tab reloads at once; other tabs reload when next shown.
A re-check that rebuilds twice in a row (the check itself, then the status change) does the
work once.

## Calls made by Claude (correct any)

- New tabs open on the home site (Settings' home, resolved through `MirrorDirectory`). A
  change of home site in Settings leaves open tabs alone; new tabs and Home use the new one.
- Restored tabs come back with their address and title but load only when first shown
  (Safari's behaviour); only the selected tab loads at launch. Back/forward history is not
  restored, only each tab's address.
- Closing the last tab opens a fresh home tab; the pane is never empty.
- The home site gets a bookmark at the front of the bar (it was the home button's job), with
  the Instance menu the home button had.
- Words typed in the address bar search the home site with its `/search/<terms>/1/` address
  (1337x's shape, which Magnet's home site uses).
- Site icons: read from the page in that tab once it loads (its `link rel=icon`, else
  `/favicon.ico`), fetched by the page itself so the NAS route applies, cached on disk per
  site; a letter tile until a site has been visited.
- The toast becomes window-wide: any tab (and downloads) can report, and it shows over the
  pane as now.
- Shared across tabs: the website data store (cookies, so a Cloudflare clearance covers every
  tab), the content-blocker rule lists, `DownloadManager`. Per tab: everything else the
  controller owns today.
- Menu: View gains New Tab, Close Tab, Reopen Closed Tab, Forward (Cmd-]), Open Location
  (Cmd-L), Next Tab, Previous Tab. They act only while Browser is showing.

## Left to the builder

- The tab store's shape and where it lives, and how `RootView`'s uses of `web` (about 35)
  move to "the selected tab" (some, like the toast and route rebuild, become store-wide).
- How favicon bytes are carried from the page to Swift and stored.
- Tab sizing details, drag-to-reorder (nice to have, not required), and animations.
- What the offline, probing and setup screens look like with the tab rows (they stay
  reachable; the rows may show above them or hide).
- Tests: at least the address-bar input rules, the tab list (open, close, reopen, select
  after close, persistence round trip) and the new-tab decision for target=_blank / Cmd-click
  / middle-click, in a file that compiles without WebKit UI.
