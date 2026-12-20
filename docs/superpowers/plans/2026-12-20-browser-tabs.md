# Browser tabs, address bar and bookmarks bar: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn Magnet's single-page site pane into a tabbed browser with a toolbar (back, forward, reload, address bar with a star) and a bookmarks bar showing site icons.

**Architecture:** A `TabStore` owns one `WebController` per tab (each keeps today's guard state); `RootView` shows the selected one. Rules worth testing live in `BrowserTabs.swift`, which compiles with Foundation, `Domains.swift` and `Banners.swift` only. The chrome (tab strip, toolbar, bookmarks bar) moves out of RootView.swift into `BrowserChrome.swift`.

**Tech Stack:** Swift 6 toolchain, SwiftUI + AppKit, WKWebView, macOS 14 target. Tests are plain `swiftc` executables run by `tools/tests/run.sh`.

**Spec:** `docs/superpowers/specs/2026-12-20-browser-tabs-design.md`

## Global Constraints

- No emojis anywhere (code, UI, README, commits); SF Symbols are fine. No left accent bars. Build only the UI the spec names.
- Every web view is a `SiteWebView` (takes the first click); the root stays `FirstClickHostingView`.
- Cmd-1 / Cmd-2 stay Browser / Transfer. Tabs: Cmd-T, Cmd-W, Cmd-Shift-T, Ctrl-Tab, Ctrl-Shift-Tab, Cmd-Shift-], Cmd-Shift-[, Cmd-L, Cmd-] (forward).
- New tab URL: `MirrorDirectory.shared.resolve(settings.home)`. Search: `<home origin>/search/<terms>/1/`.
- A new file goes into build.sh's compile list (lines 96-99, which the typecheck command also reads).
- Hygiene: no personal hostnames, usernames, paths or volume names in committed files.
- Install with `macapp/build.sh --install` only (~/Applications). Commit with explicit paths, trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

- A tab-under advert on 1337x (opens the current page in a new window on each real click) must never produce a tab. Test: Task 1 `exact click on another page opens nothing`.
- Closing the selected tab selects the tab to its right, else its left; closing the last opens a fresh home tab. Test: Task 1 TabList cases.
- Only the selected tab loads at launch; a restored background tab loads its own page when first shown, also after a route rebuild. Test: Task 3 step 4 (nav log shows one load at launch).
- A star on a page whose site is on the bar under another mirror domain shows filled. Test: Task 1 `siteOnBar matches a mirror`.
- Typing in the address bar: Return goes, Esc puts the page's address back, a bare word searches, `host.tld/path` gets https. Test: Task 1 AddressInput cases.

---

### Task 1: Rules: address input, tab list, new-tab decision, star membership

**Files:**
- Create: `macapp/BrowserTabs.swift`
- Create: `tools/tests/browser/main.swift`
- Modify: `tools/tests/run.sh` (add `run browser ... "$SRC/Domains.swift" "$SRC/Banners.swift" "$SRC/BrowserTabs.swift"`)
- Modify: `macapp/build.sh:96-99` (add `"$SRC"/BrowserTabs.swift` after Banners.swift)

**Interfaces (Produces):**
- `enum AddressInput { static func destination(_ typed: String, home: URL?) -> URL? }`: nil for empty input.
- `struct TabRecord: Codable, Equatable, Identifiable { let id: UUID; var url: URL?; var title: String }`
- `struct TabList: Codable, Equatable { private(set) var tabs: [TabRecord]; private(set) var selected: Int; private(set) var closed: [TabRecord] }` with
  `init(home: URL?)` (one tab), `mutating func open(_ url: URL?, after index: Int, select: Bool) -> TabRecord`,
  `mutating func close(_ id: UUID, home: URL?)`, `mutating func reopen() -> TabRecord?`,
  `mutating func select(_ id: UUID)`, `mutating func step(_ delta: Int)` (wraps),
  `mutating func update(_ id: UUID, url: URL?, title: String)`, `var current: TabRecord`. `closed` keeps at most 20.
- `enum TabOpening: Equatable { case here, background, foreground, drop }`
  `static func forLink(commandKey: Bool, middleButton: Bool) -> TabOpening` (`.background` if either, else `.here`);
  `static func forPopup(destination: URL, clicks: [(url: URL, at: Date)], now: Date, window: TimeInterval = 2) -> TabOpening` (`.foreground` only for an exact page match via `EatenClick.samePage` within the window, else `.drop`).
- `enum BarMembership { static func siteOnBar(_ page: URL, bar: [URL], alsoKnownAs: (URL) -> [String]) -> URL? }`: the bar URL whose registrable domain, or any of its mirror domains, equals the page's.

- [ ] **Step 1: Write the failing tests** in `tools/tests/browser/main.swift` (same `check(name, cond)` harness as banners):
  - AddressInput: `"1337x.to/search/x/1/"` gives `https://1337x.to/search/x/1/`; `"https://nyaa.si"` unchanged; `"doomsday 2026"` with home `https://1337x.to/home` gives `https://1337x.to/search/doomsday%202026/1/`; `"localhost:8080"` gives `http://localhost:8080`; `"   "` gives nil; a single word with no dot (`"dune"`) searches.
  - TabList: `init` has 1 tab selected; `open(after: 0, select: false)` keeps selection, inserts at 1; closing selected tab 1 of 3 selects the new index 1 (old right neighbour); closing the rightmost selected selects the left; closing the only tab leaves one tab whose url is home; `reopen()` restores the last closed at its old position and selects it; `step(1)` from the last wraps to 0; `closed` caps at 20; JSON round trip is equal.
  - TabOpening: Cmd gives `.background`; middle gives `.background`; neither gives `.here`; `exact click on the page opens a foreground tab`; `exact click on another page opens nothing` (click `/torrent/1`, popup `/search/x/1`, same host gives `.drop`); a click 3 s old gives `.drop`; fragment ignored.
  - BarMembership: same host matches; `www.` prefix matches; `siteOnBar matches a mirror` (bar `https://1337x.to/`, page `https://x1337x.cc/torrent/9`, alsoKnownAs returns `["1337x.to","x1337x.cc"]`); unrelated site gives nil.
- [ ] **Step 2: Run** `bash tools/tests/run.sh 2>&1 | sed -n '/browser/,/^$/p'`. Expected: build failure (no BrowserTabs.swift).
- [ ] **Step 3: Implement** `macapp/BrowserTabs.swift`. Address rule: trimmed input with a space, or with no `.` and not `localhost[:port]`, is a search; otherwise a scheme-less input gets `https://` (`http://` for localhost). Search terms are percent-encoded with `.urlPathAllowed` minus `/`.
- [ ] **Step 4: Run** the browser suite. Expected: `ALL PASS`. Then the typecheck command (`cd macapp && bash -c 'FILES=$(sed -n "96,99p" build.sh ...)'`). Expected: only the existing Translator/SitePasswords warnings.
- [ ] **Step 5: Commit** `macapp/BrowserTabs.swift tools/tests/browser/main.swift tools/tests/run.sh macapp/build.sh`.

### Task 2: WebController: forward, title, open-tab hooks, exact clicks, lazy page, rebuild keeps page

**Files:**
- Modify: `macapp/WebView.swift` (WebController)

**Interfaces:**
- Consumes: `TabOpening.forLink`, `TabOpening.forPopup`, `EatenClick.samePage`.
- Produces on `WebController`: `@Published private(set) var canGoForward: Bool`, `title: String`, `url: URL?`; `func goForward()`;
  `var onOpenTab: ((URL, TabOpening) -> Void)?`; `var onToast: ((String, Bool) -> Void)?` (when set, `showToast` forwards to it instead of its own `toast`);
  `var onChange: (() -> Void)?` (fired on commit and title change, for persistence);
  `private(set) var pendingURL: URL?`, `func setPending(_ url: URL?)`, `func loadPendingIfNeeded()` (loads `pendingURL` once, when the tab is first shown);
  `func rebuild(proxies:ruleLists:)` keeps working; add `func rebuildKeepingPage(proxies:ruleLists:loadNow: Bool)` (rebuilds, then reloads the address it showed now if `loadNow`, else stores it as pending);
  `func captureIcon()` hook point used by Task 4 (called from `didFinish`).

- [ ] **Step 1: Observe** `canGoForward`, `title` and `url` with KVO beside the existing `canGoBack` observation.
- [ ] **Step 2: Exact clicks.** In the `TrustedClicks` message handler also append `(url, now)` to `private var exactClicks: [(url: URL, at: Date)]`, pruned at 4 s like `trustedClicks`.
- [ ] **Step 3: Cmd-click / middle-click.** In `decidePolicyFor`, after the guard verdict is `.allow` for a `.userLink` in the main frame, compute `TabOpening.forLink(commandKey: navigationAction.modifierFlags.contains(.command), middleButton: navigationAction.buttonNumber == 2)`; for `.background`, `decisionHandler(.cancel)` and call `onOpenTab?(url, .background)`.
- [ ] **Step 4: target=_blank.** In `createWebViewWith`, before the existing file-download rule: if `TabOpening.forPopup(destination:clicks: exactClicks, now: Date())` is `.foreground`, call `onOpenTab?(url, .foreground)` and return nil. Leave the magnet and file branches as they are.
- [ ] **Step 5: Toast sink, pending page, rebuild keeping page** as in Interfaces. `load(_:)` clears `pendingURL`.
- [ ] **Step 6: Verify:** typecheck clean; `bash tools/tests/run.sh` suites banners, browser and pagesafety pass.
- [ ] **Step 7: Commit** `macapp/WebView.swift`.

### Task 3: TabStore and RootView wiring

**Files:**
- Create: `macapp/TabStore.swift` (add to build.sh after WebView.swift)
- Modify: `macapp/RootView.swift` (replace `@StateObject web` with `@StateObject tabs = TabStore()`)
- Modify: `macapp/Theme.swift:262` area (notification names), `macapp/main.swift` (View menu items)

**Interfaces:**
- Consumes: `TabList`, `TabRecord`, Task 2's WebController API.
- Produces: `@MainActor final class TabStore: ObservableObject` with
  `@Published private(set) var list: TabList`, `var selected: WebController`, `func controller(for id: UUID) -> WebController`,
  `func restore(home: URL?)`, `func newTab(_ url: URL?, opening: TabOpening)`, `func close(_ id: UUID)`, `func reopen()`, `func select(_ id: UUID)`, `func step(_ delta: Int)`,
  `func rebuildAll(proxies:ruleLists:)` (selected reloads now, others go pending; repeated calls within 1 s are coalesced),
  `@Published private(set) var toast: String?`, `toastIsError: Bool`, `func showToast(_:isError:)`.
  Persistence: `UserDefaults` key `browser.tabs`, the JSON of `TabList`, saved on every change (debounced 1 s).
  Notification names: `.browserNewTab`, `.browserCloseTab`, `.browserReopenTab`, `.browserForward`, `.browserOpenLocation`, `.browserNextTab`, `.browserPrevTab`.

- [ ] **Step 1: Write TabStore.** Each controller is built on demand with `onOpenTab` = `newTab(url, opening:)`, `onToast` = `showToast`, `onChange` = update the record's url/title and save. `restore` reads `browser.tabs` (or `TabList(home:)`), creates the selected controller and loads its url; others get `setPending`.
- [ ] **Step 2: RootView.** Every `web.` use (about 35) goes to `tabs.selected` except: toast (`tabs.toast`), `DownloadManager.onMessage` and `MirrorDirectory.onSwitch` (`tabs.showToast`), `applyRoute()` (`tabs.rebuildAll`, no home load), `openHome()` on first launch (`tabs.restore(home:)`), a home change in Settings (no tab change), `.qbHome` (selected tab loads home). `WebPane(controller: tabs.selected, generation:)`, with the `generation` bumped on selection change. On select, call `loadPendingIfNeeded()`.
- [ ] **Step 3: Menus.** View menu: New Tab (Cmd-T), Close Tab (Cmd-W), Reopen Closed Tab (Cmd-Shift-T), Forward (Cmd-]), Open Location (Cmd-L), Show Next Tab (Cmd-Shift-] and Ctrl-Tab), Show Previous Tab (Cmd-Shift-[ and Ctrl-Shift-Tab). RootView handles them only while Browser shows (`!settings.shuttleShown`) and no sheet is attached.
- [ ] **Step 4: Verify** (TopBar still today's, pointing at `tabs.selected`): typecheck; build and install; screenshot the window with `screencapture -l <id>`; `~/Library/Logs/Magnet/navigation.log` shows exactly one `the app asked for it` load after launch.
- [ ] **Step 5: Commit** `macapp/TabStore.swift macapp/RootView.swift macapp/Theme.swift macapp/main.swift macapp/build.sh`.

### Task 4: Site icons

**Files:**
- Create: `macapp/SiteIcons.swift` (build.sh, after TabStore.swift)
- Modify: `macapp/WebView.swift` (`didFinish` calls `SiteIcons.shared.capture(from: webView)`)

**Interfaces:**
- Produces: `@MainActor final class SiteIcons: ObservableObject { static let shared; func image(for url: URL) -> NSImage?; func capture(from webView: WKWebView) }` and `struct SiteIconView: View { let url: URL; var size: CGFloat = 14 }` (icon, else a rounded letter tile with the site's first letter on `Theme.pillFill`).
- Capture: JS in the page reads `link[rel~=icon]` (largest `sizes`, else `/favicon.ico`), `fetch`es it with the page's own connection, returns a data URL; Swift decodes, scales to 32 px, writes `~/Library/Application Support/Magnet/SiteIcons/<registrable domain>.png`, publishes. Skipped when a file under 7 days old exists. Mirrors share one icon via `MirrorDirectory.shared.set(owning:)?.id` when there is one.

- [ ] **Step 1:** Implement as above; failures are silent (the letter tile stays).
- [ ] **Step 2: Verify:** typecheck; after install and one page load, the PNG for 1337x exists and is non-empty.
- [ ] **Step 3: Commit** `macapp/SiteIcons.swift macapp/WebView.swift macapp/build.sh`.

### Task 5: Browser chrome: tab strip, toolbar, address bar, star, bookmarks bar

**Files:**
- Create: `macapp/BrowserChrome.swift` (build.sh, before RootView.swift): `BrowserBar` (rows 1 and 2), `TabStrip`, `AddressField`, `StarButton`, and `BookmarkBar` + `InstanceMenuItems` moved from RootView.swift
- Modify: `macapp/RootView.swift` (delete old TopBar, BookmarkBar, InstanceMenuItems; `browserColumn` uses `BrowserBar` then `BookmarkBar`)

**Interfaces:**
- Consumes: `TabStore`, `AddressInput.destination`, `BarMembership.siteOnBar`, `SiteIconView`, `BookmarkStore.addExtra/removeExtra`, `Bookmark.withHome`, `RootView.mirrorDomains`.

- [ ] **Step 1: Row 1 (titlebar, `Theme.titlebarBandHeight`):** gutter, qB toggle, `ModeSwitch(files: false)`, `TabStrip` (each tab: `SiteIconView`, title, close X on hover and on the selected tab; min width 34 shows icon only; max 180; overflow scrolls horizontally), a + button (`newTab(home, .foreground)`), spacer, `TorrentHistoryButton()`. Tab context menu: Close Tab, Close Other Tabs, Reopen Closed Tab.
- [ ] **Step 2: Row 2 (height 36):** back, forward, reload/stop (`ChromeButton`), `AddressField` (shows host in primary and the rest in secondary when not editing; edit on click or `.browserOpenLocation`; Return loads `AddressInput.destination`, Esc restores), `StarButton` inside its trailing edge, then `ShieldPill`, `RoutePill`, open-in-your-browser, Settings. The progress line moves to this row's bottom.
- [ ] **Step 3: Star.** Filled when `BarMembership.siteOnBar(page, bar: bookmarks.visible.map(\.url), alsoKnownAs: RootView.mirrorDomains)` is non-nil. Empty: `bookmarks.addExtra(title: tab title, url: site root)`. Filled on a hand-added site: an `NSAlert` "Remove <site> from your sites? Automatic stops searching it and it leaves the bookmarks bar." with Remove / Cancel. Filled on a Firefox site: a toast "<site> comes from your Firefox bookmarks; change it there."
- [ ] **Step 4: Bookmarks bar.** Today's sections over `Bookmark.withHome(bookmarks.visible, home: settings.home)` (the home site first); chips show `SiteIconView` in place of the dot; click loads in the selected tab, Cmd-click opens `.background`. Context menu unchanged.
- [ ] **Step 5: Verify:** typecheck; all suites (`bash tools/tests/run.sh`, `EXIT 0`); install; screenshot the window and check against the spec's three rows; open 3 tabs via Cmd-T, close the middle, reopen it; restart Magnet and confirm the tabs come back and the log shows one load.
- [ ] **Step 6: README** browser section: tabs, address bar, star (adds the site as a source), shortcuts table rows. Commit `macapp/BrowserChrome.swift macapp/RootView.swift macapp/build.sh README.md`.
