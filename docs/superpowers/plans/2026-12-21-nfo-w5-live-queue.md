# W5: the live search queue tab, implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a tab of its own in Magnet's browser works through the NAS service's live-search items for 1337x.
- It loads search and detail pages and reads results and magnet links in a private content world.
- It posts candidates back.
- It pauses on every bot check or unrecognised page until the owner clears it and presses Resume.

**Architecture:**
- The rules are pure Swift files that compile into standalone test binaries, as `BrowserTabs.swift` does:
  - `LiveQueueRules.swift`: the page classifier, the 1337x specifics, the pacer and the I3 types;
  - `LiveQueueMachine.swift`: an event-in, commands-out state machine.
- `LiveQueue.swift` is thin glue. It runs the machine's commands against a WebController, the NAS client, the
  notifier and the Dock.
- The queue tab is an ordinary detached background tab with a `role`, kept out of the saved tab list.

**Tech Stack:** Swift 5 / SwiftUI / WebKit (macOS 14 target), standalone `swiftc` test binaries run by
`tools/tests/run.sh`.

**Spec:** the hub's private design doc (section 12) and master plan (interfaces I1-I5, workstream W5). The
master plan is the contract: this plan uses its names verbatim. The prep notes with file:line are in the same
private folder (`prep-browser.md`). Below, `$NFO_PRIVATE` is that folder: real pages and anything with real titles
live there, never in this repo.

## Global Constraints

- Public repo:
  - no usernames, no personal names, no tailnet IPs, no `*.ts.net` hosts, no NAS volume names, no real library
    titles;
  - test fixtures use made-up titles, groups and hashes;
  - `tools/tests/run.sh` (hygiene included) passes before every push.
- Git:
  - stage your own files by explicit path (never `git add -A`);
  - `git pull --rebase --autostash` before push;
  - commit trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- No emojis anywhere (code, UI, commits). Icons are SF Symbols.
- Bot checks are never solved, clicked or scripted, even one that would pass on its own. No request goes through
  FlareSolverr.
- Live search pacing:
  - 15-20 s per page, batches of about 100;
  - at most 25 items per `/live/next` fetch, so a batch (up to 3 pages an item) fits W4's 30-minute lease; the
    5-minute rest still comes after every 100 pages (hub ruling (a), 2026-12-21);
  - the gap doubles after a check; stop after 2 checks in an hour; stop on 403/429;
  - pause on EVERY check; no focus steal.
  - No human-mimicking tricks: the gap is fixed, with no jitter.
- UI is only what was named:
  - the queue tab (progress, current item, Pause/Resume, X top-right);
  - its badge;
  - a Dock badge;
  - one notification per pause.
  - No left accent bars; tint plus type colour only. Hide inert UI rather than disable it.
- Nothing goes to qBittorrent: the queue reads magnet hrefs and never navigates to one.
- New `.swift` files go on the EXISTING lines 96-99 of `macapp/build.sh` (no new line), so the typecheck
  command (`sed -n "96,99p" build.sh`) keeps covering every file.
- Typecheck (from `macapp/`):
  `bash -c 'FILES=$(sed -n "96,99p" build.sh | sed "s/\\\\$//; s/\"\$SRC\"/./g"); "$(xcrun -f swiftc)" -typecheck -target arm64-apple-macosx14.0 -sdk "$(xcrun --show-sdk-path)" $FILES'`.
  Only the two existing Translator/SitePasswords `world(name:)` warnings are allowed; add none.
- Installs only via the hub's install tool (one batched install, announced to the hub). Never `/Applications`.
- Files owned by other areas: `AutomaticNotify.swift` and `Automatic.swift` (Automatic), `RootView.swift`
  (App).
  - Tell the owning chat (through the hub) before committing a change there.
  - Keep each change to the lines named in the task.

## Review Focus

1. **A challenge or unknown page read as results (failing open).** A page carrying the site's results shell AND
   challenge markers must classify as a challenge; a 200 with no table and no "no results" text must pause.
   Tests: Task 3 `test_classifier_unknown_page_pauses` and `test_challenge_shell_beats_rows`; Task 8
   `test_machine_unknown_pauses_and_posts_nothing`.
2. **A result posted twice, or lost, when the NAS is down or Magnet quits mid-item.** Each item is posted at
   most once per outcome and survives a relaunch until acknowledged. Tests: Task 6
   `test_outbox_survives_reload` and `test_outbox_one_entry_per_item`; Task 8 `test_machine_posts_once_per_item`.
3. **A route or filter change mid-item.** The web view is replaced, so the in-flight read belongs to a dead
   view, and the queue must re-run its current step rather than hang. Test: Task 8
   `test_machine_rebuild_reruns_current_step`.
4. **Notification spam.** One notification per pause (never per page), a new pause replaces the old one, and
   Resume removes it. Tests: Task 8 `test_machine_notifies_once_per_pause`; Task 9 checks the fixed identifier.
5. **A row whose link leaves the site** (an advert row, or a mirror link to another domain) being loaded as a
   detail page, or a magnet with a malformed info hash being posted. Tests: Task 4
   `test_detail_url_rejects_offsite_href`; Task 2 `test_classifier_detail_bad_btih_unknown`.

---

## File Structure

| File | Responsibility |
|---|---|
| Create `macapp/LiveQueueRules.swift` | Pure: `PageSnapshot` (+ its JS), `ListRow`, `MainResponse`, `PageState`, `PageClassifier`, `LeetxQuery`, `LeetxURL`, `RowPicker`, `SizeText`, `MagnetText`, `Pacer`, `LiveQueueConstants`, the I3 types `LiveItem` / `LiveNext` / `LiveResult`, `LiveOutbox` |
| Create `macapp/LiveQueueMachine.swift` | Pure: `LiveQueueMachine` (events in, `LiveCommand`s out), `PauseReason` and its notice text |
| Create `macapp/LiveQueue.swift` | Glue: `LiveQueue` ObservableObject. Runs commands, holds the App Nap activity, Dock badge, notification, pause captures; `AutoClient` live endpoints |
| Create `macapp/LiveQueueView.swift` | The queue tab's bar: progress, current item, Pause/Resume, X |
| Create `tools/tests/livequeue/main.swift` | Pure tests (classifier on hand-built snapshots, 1337x rules, pacer, I3 types, outbox, machine) |
| Create `tools/tests/livequeuepages/main.swift` | WebKit tests: the snapshot JS over the HTML fixtures, end to end through the classifier |
| Create `tools/fixtures/livequeue/*.html` | Synthetic pages (made-up titles) mirroring the real structure captured in Task 1 |
| Modify `macapp/BrowserTabs.swift:45-52` | `TabRecord.role`, `TabRole`, `TabList.openBehind`, `TabList.withoutRoleTabs()` |
| Modify `macapp/TabStore.swift:56-80,157-170,245-249` | `openLiveQueue`, the role tab's wiring, save excludes it, close notifies |
| Modify `macapp/WebView.swift` | `isLiveQueue`, `onRebuilt`, `onPageEvent`, `lastMainResponse`, `snapshot()`, `pageSource()`; translator skipped for the queue |
| Modify `macapp/BrowserChrome.swift:175-` | `TabItem` badge |
| Modify `macapp/RootView.swift:88-98,362-375` | The queue bar above the page, no challenge cover on the queue tab, start the queue, the notification click route |
| Modify `macapp/AutomaticNotify.swift:96,111-119` | `post` made internal; the queue's notification gets its own click route |
| Modify `macapp/Automatic.swift:623,658` | `AutoClient.request` / `decode` made internal (for the live endpoints extension) |
| Modify `macapp/build.sh:96-99`, `tools/tests/run.sh` | New sources and suites |

---

### Task 1: Real pages as private fixtures, synthetic copies in the repo (owner present)

> Hub, 2026-12-21: Tasks 2-10 do not wait for this task. They are built test-first on made-up pages
> (`tools/fixtures/livequeue/`, written from the public parser markup); this task's real pages plug in when the
> owner saves them, as Task 3's private run and any selector fixes it shows.

**Files:**
- Create (private, never committed): `$NFO_PRIVATE/fixtures/1337x/search.html`, `detail.html`, `no-results.html` (and `challenge.html` only if one appears).
- Create: `tools/fixtures/livequeue/results.html`, `no-results.html`, `detail.html`, `detail-no-magnet.html`, `challenge.html`, `challenge-shell.html`, `block.html`, `bad-search.html`, `blank.html`, `unknown-layout.html`.

**Interfaces:**
- Produces:
  - the fixture names above;
  - the confirmed selectors, recorded in `$NFO_PRIVATE/prep-browser.md` section 4 under "Seen live 20YY-MM-DD".
  - Tasks 2 and 3 use exactly those selectors.

- [ ] **Step 1: With the owner at the Mac, capture three pages in Safari.** This Mac reaches 1337x directly. The owner:
  - opens `https://1337x.to/category-search/<a title they pick>/Movies/1/` and clears any check themselves;
  - saves it with File > Save As..., Format "Page Source", to `$NFO_PRIVATE/fixtures/1337x/search.html`;
  - opens one result and saves it the same way as `detail.html`;
  - searches `zzqx no such title 31` and saves that page as `no-results.html`.
  - If a check page stays up long enough, the owner may save it first as `challenge.html`. Nothing on it is
    clicked for them.
- [ ] **Step 2: Confirm the selectors on the real pages.**
  - Run: `grep -c 'href="/torrent/' "$NFO_PRIVATE/fixtures/1337x/search.html"`. Expected: 1 or more.
  - Run: `grep -o 'class="coll-[0-9a-z -]*"' "$NFO_PRIVATE/fixtures/1337x/search.html" | sort | uniq -c`.
    Expected: `coll-1 name`, `coll-2 seeds`, `coll-3 leeches`, `coll-date`, `coll-4 size ...` and `coll-5 ...`.
  - Run: `grep -c 'href="magnet:?xt=urn:btih:' "$NFO_PRIVATE/fixtures/1337x/detail.html"`. Expected: 1 or more.
  - Run: `grep -o -i 'no results were returned[^<]*' "$NFO_PRIVATE/fixtures/1337x/no-results.html"`.
    Expected: the exact sentence. Record it.
  - Record any difference from the parsers' markup in `prep-browser.md` section 4. If one differs, the
    differing value replaces the one in Tasks 2-3 before they start.
- [ ] **Step 3: Write the ten synthetic fixtures.** Each keeps the real page's tags, classes and nesting for the
  table, rows, cells and links, and drops scripts, adverts and everything else. Every title, slug, uploader,
  hash and size is made up. Content:
  - `results.html`: three rows. Row 1: name `Harbor of Glass 2031 2160p UHD BluRay REMUX DV HDR10 TrueHD 7.1 Atmos-FAKEGRP`,
    href `/torrent/5550001/Harbor-of-Glass-2031-2160p-UHD-BluRay-REMUX/`, sub `/sub/76/0/`, seeds 412,
    leeches 31, size `61.2 GB` followed by a nested `<span>`.
    Row 2: a name cut with `...`, seeds 9. Row 3: seeds 1.
  - `no-results.html`: the recorded sentence.
  - `detail.html`: one `a[href^="magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=Harbor.of.Glass.2031.2160p.UHD.BluRay.REMUX-FAKEGRP"]`.
  - `detail-no-magnet.html`: the same page without the magnet link.
  - `challenge.html`: title `Just a moment...`, a `<script src="/cdn-cgi/challenge-platform/h/b/orchestrate/x.js">`
    and a `<div class="cf-turnstile">`.
  - `challenge-shell.html`: `results.html` plus that script tag.
  - `block.html`: `<div id="cf-error-details">` and the text `Sorry, you have been blocked`.
  - `bad-search.html`: the site shell with the text `Bad search request.`
  - `blank.html`: `<html><body></body></html>`.
  - `unknown-layout.html`: `results.html` with the table class changed to `table-list-v2`.
- [ ] **Step 4: Prove no real name leaked.**
  - Run: `grep -o '/torrent/[0-9]*/[^/"]*' "$NFO_PRIVATE/fixtures/1337x/search.html" | cut -d/ -f4 | grep -F -f - tools/fixtures/livequeue/*.html`.
  - Expected: no output.
- [ ] **Step 5: Commit**
```bash
git add tools/fixtures/livequeue/*.html
git commit -m "Live queue: synthetic 1337x page fixtures"
```

### Task 2: The fail-closed page classifier (pure)

**Files:**
- Create: `macapp/LiveQueueRules.swift`
- Create: `tools/tests/livequeue/main.swift`
- Modify: `tools/tests/run.sh` (after the `tabs` line): `run livequeue "$(dirname "$0")/livequeue/main.swift" "$SRC/LiveQueueRules.swift" "$SRC/LiveQueueMachine.swift"`.
  - `LiveQueueMachine.swift` starts as an empty placeholder file in this task, so the line builds now.

**Interfaces:**
- Produces:
```swift
struct ListRow: Codable, Equatable { let name: String; let href: String; let sub: String?
                                     let seeders: Int?; let leechers: Int?; let size: String }
struct PageSnapshot: Codable, Equatable { let url: String; let title: String; let text: String
                                          let markers: [String]; let rows: [ListRow]
                                          let magnet: String?; let errorDetails: Bool }
struct MainResponse: Equatable { let status: Int; let cfMitigated: String?; let server: String?; let retryAfter: String? }
enum ExpectedPage: Equatable { case search, detail }
enum LivePageEvent: Equatable { case finished, failed(String) }   // WebController reports these (Task 7)
enum PageState: Equatable {
    case results([ListRow]), noResults, magnet(uri: String, name: String?)
    case challenge(String), rateLimited(retryAfter: TimeInterval?), blocked(String)
    case serverError(Int), badQuery, unknown(String)
}
enum PageClassifier { static func classify(_ s: PageSnapshot, response: MainResponse?, expected: ExpectedPage) -> PageState }
```
- Order is the spec's:
  1. Check:
     - `cfMitigated == "challenge"`;
     - a title containing `just a moment` / `attention required` / `checking your browser` /
       `performing security verification`;
     - a url containing `__cf_chl_`;
     - any entry in `markers`.
  2. Then:
     - 429 -> `rateLimited` (Retry-After in seconds);
     - 403 with `errorDetails` or text `you have been blocked` / `error 1020` / `access denied` -> `blocked`;
     - any other 403 without expected content -> `blocked`;
     - 5xx -> `serverError`;
     - text `bad search request` -> `badQuery`.
  3. Then expected content:
     - search: `rows` non-empty -> `results`; the Task 1 sentence -> `noResults`;
     - detail: `magnet` whose btih is 40 hex or 32 base32 -> `magnet` (`name` from `dn=`; Task 4's
       `MagnetText.displayName`, stubbed here as `nil`).
  4. Anything else -> `unknown` (with a short why).
  - Text matching is case-insensitive.

- [ ] **Step 1: Write the failing tests** (helper `snap(title:text:markers:rows:magnet:errorDetails:url:)` with empty defaults; `ok = MainResponse(status: 200, cfMitigated: nil, server: "cloudflare", retryAfter: nil)`):
```swift
check("test_cf_mitigated_header_is_challenge",
      { if case .challenge = PageClassifier.classify(snap(rows: [row]), response: MainResponse(status: 403, cfMitigated: "challenge", server: "cloudflare", retryAfter: nil), expected: .search) { return true }; return false }())
check("test_challenge_title_beats_rows", isChallenge(PageClassifier.classify(snap(title: "Just a moment...", rows: [row]), response: ok, expected: .search)))
check("test_challenge_marker_beats_rows", isChallenge(PageClassifier.classify(snap(markers: ["challenge-platform"], rows: [row]), response: ok, expected: .search)))
check("test_cf_chl_url_is_challenge", isChallenge(PageClassifier.classify(snap(url: "https://1337x.to/x?__cf_chl_rt_tk=1"), response: ok, expected: .search)))
check("test_429_rate_limited", PageClassifier.classify(snap(), response: MainResponse(status: 429, cfMitigated: nil, server: nil, retryAfter: "120"), expected: .search) == .rateLimited(retryAfter: 120))
check("test_403_error_details_blocked", isBlocked(PageClassifier.classify(snap(errorDetails: true), response: MainResponse(status: 403, cfMitigated: nil, server: "cloudflare", retryAfter: nil), expected: .search)))
check("test_503_server_error", PageClassifier.classify(snap(), response: MainResponse(status: 503, cfMitigated: nil, server: nil, retryAfter: nil), expected: .search) == .serverError(503))
check("test_bad_search_request", PageClassifier.classify(snap(text: "Bad search request."), response: ok, expected: .search) == .badQuery)
check("test_rows_are_results", PageClassifier.classify(snap(rows: [row]), response: ok, expected: .search) == .results([row]))
check("test_no_results_text", PageClassifier.classify(snap(text: "No results were returned. Please refine your search."), response: ok, expected: .search) == .noResults)
check("test_200_empty_is_unknown", isUnknown(PageClassifier.classify(snap(), response: ok, expected: .search)))
check("test_rows_on_detail_page_are_unknown", isUnknown(PageClassifier.classify(snap(rows: [row]), response: ok, expected: .detail)))
check("test_detail_magnet_hex", PageClassifier.classify(snap(magnet: hexMagnet), response: ok, expected: .detail) == .magnet(uri: hexMagnet, name: nil))
check("test_detail_magnet_base32", { if case .magnet = PageClassifier.classify(snap(magnet: b32Magnet), response: ok, expected: .detail) { return true }; return false }())
check("test_classifier_detail_bad_btih_unknown", isUnknown(PageClassifier.classify(snap(magnet: "magnet:?xt=urn:btih:xyz"), response: ok, expected: .detail)))
check("test_no_response_still_classifies_by_content", PageClassifier.classify(snap(rows: [row]), response: nil, expected: .search) == .results([row]))
```
- [ ] **Step 2: Run, expect a build failure:** `cd ~/x1337-app && swiftc -o "$TMPDIR/lq" tools/tests/livequeue/main.swift macapp/LiveQueueRules.swift macapp/LiveQueueMachine.swift`. Expected: "cannot find 'PageClassifier' in scope".
- [ ] **Step 3: Implement the types and `PageClassifier.classify` in `macapp/LiveQueueRules.swift`** (pure Foundation, no WebKit import).
- [ ] **Step 4: Run** `swiftc ... && "$TMPDIR/lq"`. Expected: every line `PASS`, last line `ALL PASS`.
- [ ] **Step 5: Commit**
```bash
git add macapp/LiveQueueRules.swift macapp/LiveQueueMachine.swift tools/tests/livequeue/main.swift tools/tests/run.sh
git commit -m "Live queue: fail-closed page classifier"
```

### Task 3: The page snapshot script, tested on the fixtures in WebKit

> Hub, 2026-12-21: built ahead of Task 1 on the synthetic pages. The private run (Step 4) waits for the owner's
> saved pages; until it passes, the script is provisional.

**Files:**
- Modify: `macapp/LiveQueueRules.swift` (add `PageSnapshot.script`, `PageSnapshot.decode`).
- Create: `tools/tests/livequeuepages/main.swift`.
- Modify: `tools/tests/run.sh`: `run livequeuepages "$(dirname "$0")/livequeuepages/main.swift" "$SRC/LiveQueueRules.swift"`.

**Interfaces:**
- Consumes: Task 2's types; Task 1's fixtures.
- Produces:
  - `static let script: String`: a function body for `callAsyncJavaScript`, returning the snapshot
    dictionary;
  - `static func decode(_ value: Any?) -> PageSnapshot?`: JSONSerialization, then JSONDecoder.
- What the script reads (DOM only; a private world cannot see page globals):
  - `markers` gets one name per hit:
    - `script[src*="/cdn-cgi/challenge-platform/"]` -> `challenge-platform`;
    - `iframe[src*="challenges.cloudflare.com"]` -> `turnstile-frame`;
    - `.cf-turnstile` -> `cf-turnstile`;
    - `#challenge-form`, `#challenge-stage`, `#challenge-running` -> their ids;
    - `[data-sitekey]` -> `sitekey`;
    - a `<script>` whose text contains `_cf_chl_opt` -> `cf-chl-opt`;
    - any iframe or script `src` containing an entry of `Banners.swift:347-350` VERIFIERS (copied as a
      literal list) -> `verifier`.
  - `rows`:
    - `table.table-list tbody tr` that have `td.coll-1 a[href^="/torrent/"]`;
    - `name` = that link's trimmed `textContent`;
    - `sub` = the id in `td.coll-1 a[href^="/sub/<id>/"]`;
    - `seeders` / `leechers` = integers from `td.coll-2` / `td.coll-3`;
    - `size` = the first text node of `td.coll-4`, trimmed.
  - `magnet` = the first `a[href^="magnet:?xt=urn:btih:"]` href.
  - `errorDetails` = `#cf-error-details` exists.
  - `text` = `document.body.textContent`, whitespace collapsed, first 20,000 characters (textContent, not
    innerText: no layout needed in a hidden view).

- [ ] **Step 1: Write the failing test.** For each fixture:
  - load it with `loadHTMLString(html, baseURL:)`. The base is `https://1337x.to/category-search/x/Movies/1/`
    for search fixtures and `https://1337x.to/torrent/5550001/x/` for detail ones.
  - On `didFinish`, call `callAsyncJavaScript(PageSnapshot.script, arguments: [:], in: nil, contentWorld: .world(name: "magnet-queue"))`.
  - Decode, then classify with the table's response. A run-loop wait as in `tools/tests/banners/main.swift`,
    20 s deadline.
  - App's conditions for the run.sh line:
    - the suite always ends by itself: a 120 s deadline for the whole run, then a `FAIL` line and `exit(1)`;
    - it prints the usual `  PASS  name` / `  FAIL  name` lines.

```swift
let table: [(String, ExpectedPage, MainResponse, (PageState) -> Bool)] = [
  ("results.html", .search, ok, { if case .results(let r) = $0 { return r.count == 3 && r[0].seeders == 412 && r[0].leechers == 31 && r[0].size == "61.2 GB" && r[0].sub == "76" && r[0].href.hasPrefix("/torrent/5550001/") }; return false }),
  ("no-results.html", .search, ok, { $0 == .noResults }),
  ("detail.html", .detail, ok, { if case .magnet(let uri, _) = $0 { return uri.contains("0123456789abcdef0123456789abcdef01234567") }; return false }),
  ("detail-no-magnet.html", .detail, ok, isUnknown),
  ("challenge.html", .search, MainResponse(status: 403, cfMitigated: "challenge", server: "cloudflare", retryAfter: nil), isChallenge),
  ("challenge-shell.html", .search, ok, isChallenge),        // test_challenge_shell_beats_rows
  ("block.html", .search, MainResponse(status: 403, cfMitigated: nil, server: "cloudflare", retryAfter: nil), isBlocked),
  ("bad-search.html", .search, ok, { $0 == .badQuery }),
  ("blank.html", .search, ok, isUnknown),                    // test_classifier_unknown_page_pauses
  ("unknown-layout.html", .search, ok, isUnknown),           // test_classifier_unknown_page_pauses (layout change)
]
```
  - Check names: `test_fixture_<file>`, plus the two named in the comments.
  - **Private run:** when `LIVEQUEUE_PRIVATE_FIXTURES` names a folder, also check:
    - `search.html` -> `.results` with at least 1 row, every row's `seeders != nil` and `href` starting
      `/torrent/`;
    - `detail.html` -> `.magnet`;
    - `no-results.html` -> `.noResults`.
  - Fixtures are found from `#filePath` (`../../fixtures/livequeue/`).
- [ ] **Step 2: Run, expect failure:** `swiftc -o "$TMPDIR/lqp" tools/tests/livequeuepages/main.swift macapp/LiveQueueRules.swift -framework WebKit && "$TMPDIR/lqp"`. Expected: build failure on `PageSnapshot.script`.
- [ ] **Step 3: Implement `PageSnapshot.script` and `decode`.**
- [ ] **Step 4: Run it**, then the private run: `LIVEQUEUE_PRIVATE_FIXTURES="$NFO_PRIVATE/fixtures/1337x" "$TMPDIR/lqp"`. Expected: `ALL PASS` both times.
- [ ] **Step 5: Commit** `git add macapp/LiveQueueRules.swift tools/tests/livequeuepages/main.swift tools/tests/run.sh` with message `Live queue: page snapshot script, tested on fixtures`.

### Task 4: 1337x query, URLs, row choice, sizes, magnet names (pure)

**Files:** Modify `macapp/LiveQueueRules.swift`, `tools/tests/livequeue/main.swift`.

**Interfaces:**
- Produces:
```swift
enum LeetxQuery { static func clean(_ q: String) -> String }
enum LeetxURL { static func search(mirror: URL, query: String, target: LiveItem.Target) -> URL
                static func detail(mirror: URL, href: String) -> URL? }
enum RowPicker { static func pick(_ rows: [ListRow], minSeeders: Int, limit: Int) -> [ListRow] }
enum SizeText { static func bytes(_ s: String) -> Int?; static func tolerance(_ s: String) -> Int? }
enum MagnetText { static func displayName(_ uri: String) -> String?; static func infohash(_ uri: String) -> String? }
```
- Rules:
  - `clean`: case-insensitive removal of the substring `blood` or `bloody` (as Jackett does); `\bS(20\d{2})\b`
    becomes the bare year; whitespace collapsed; trimmed.
  - `search`: `movie` -> `/category-search/<q>/Movies/1/`; `season` and `episode` -> `/category-search/<q>/TV/1/`.
    `<q>` is percent-encoded as ONE path segment (so `/` and `&` are encoded).
  - `detail`: only an href starting `/torrent/` resolves, against the mirror; anything absolute or off-site ->
    nil.
  - `pick`: rows with `seeders >= minSeeders`, highest seeders first, stable on ties, at most `limit`.
  - `bytes`: `KB`/`MB`/`GB`/`TB` at 1024 steps, rounded down. These are approximate (the list rounds).
  - `tolerance` (I3 `size_tol`, the hub's ruling): half a unit of the last digit shown, in the same 1024 base,
    rounded down. `"61.2 GB"` is 0.05 GB; `"700 MB"` is 0.5 MB. W1's rank treats sizes within it as the same size.
  - `displayName`: the `dn` item, percent-decoded, `+` as space. `infohash`: 40-hex lowercase; base32 is
    converted.
- Constants, in one place:
```swift
enum LiveQueueConstants {
    static let site = "1337x"; static let pageGap: TimeInterval = 18; static let detailPagesPerItem = 2
    static let batchSize = 100; static let batchRest: TimeInterval = 300; static let settleAfterFinish: TimeInterval = 1.5
    static let fetchLimit = 25        // items per /live/next: a batch fits W4's 30-minute lease (hub ruling (a))
    static let checkWindow: TimeInterval = 3600; static let stopCooldown: TimeInterval = 3600; static let idleRecheck: TimeInterval = 1800
}
```

- [ ] **Step 1: Failing tests** (all titles made up):
  - `test_query_drops_blood`: `clean("The Bloody Orchard 2029") == "The Orchard 2029"` and `clean("Bloodline Harbor 2031") == "line Harbor 2031"`.
  - `test_query_daily_season_year`: `clean("Night Desk S2024") == "Night Desk 2024"`.
  - `test_query_encodes_slash_and_ampersand`: `LeetxURL.search(mirror: u("https://1337x.to/"), query: "Rock N/Roll & Kin 2030", target: .movie).absoluteString == "https://1337x.to/category-search/Rock%20N%2FRoll%20%26%20Kin%202030/Movies/1/"`.
  - `test_tv_targets_use_tv`: a `.season` URL path contains `/TV/1/`.
  - `test_detail_url_resolves_site_href`: `detail(mirror: u("https://x1337x.cc/"), href: "/torrent/5550001/x/")?.absoluteString == "https://x1337x.cc/torrent/5550001/x/"`.
  - `test_detail_url_rejects_offsite_href`: `detail(mirror: m, href: "https://ads.example/torrent/1/")` is nil; so are `//ads.example/torrent/1/` and `/sub/76/0/`.
  - `test_pick_top_two_by_seeders`: rows with seeders [5, 412, 1, 9] -> names in the order 412, 9; with
    `minSeeders: 10` -> only 412.
  - `test_pick_skips_unknown_seeders`: a row with `seeders: nil` is never picked.
  - `test_size_text`: `bytes("61.2 GB") == 65712999628`, `bytes("700.5 MB") == 734527488`, `bytes("n/a") == nil`.
  - `test_size_tolerance`: `tolerance("61.2 GB") == 53687091`, `tolerance("700.5 MB") == 52428`,
    `tolerance("700 MB") == 524288`, `tolerance("1.25 GB") == 5368709`, `tolerance("n/a") == nil`.
  - `test_magnet_dn`: `displayName("magnet:?xt=urn:btih:0123...67&dn=Harbor.of.Glass+2031%20REMUX") == "Harbor.of.Glass 2031 REMUX"`.
  - `test_infohash_base32`: the base32 of a known hex hash converts back to that hex.
- [ ] **Step 2: Run, expect FAIL** (same command as Task 2).
- [ ] **Step 3: Implement** the five enums and the constants; `PageClassifier` now fills `.magnet(name:)` from `MagnetText.displayName`.
- [ ] **Step 4: Run, expect** `ALL PASS`.
- [ ] **Step 5: Commit** `Live queue: 1337x queries, URLs and row choice`.

### Task 5: The pacer (pure)

**Files:** Modify `macapp/LiveQueueRules.swift`, `tools/tests/livequeue/main.swift`.

**Interfaces:**
- Produces:
```swift
struct Pacer: Equatable {
    enum Verdict: Equatable { case go(gap: TimeInterval), stop(until: Date, why: String) }
    init(base: TimeInterval = LiveQueueConstants.pageGap)
    func gap(now: Date) -> TimeInterval                  // base, doubled per check in the last checkWindow
    mutating func recordCheck(at: Date) -> Verdict       // 2nd check within checkWindow -> stop(now + stopCooldown)
    mutating func recordRefusal(status: Int, retryAfter: TimeInterval?, at: Date) -> Verdict
                                                         // 403/429 -> stop(at + max(retryAfter ?? 0, stopCooldown))
}
```

- [ ] **Step 1: Failing tests:**
  - `test_pacer_base_gap`: `Pacer().gap(now: t0) == 18`.
  - `test_pacer_doubles_after_check`: after `recordCheck(at: t0)` -> `.go(gap: 36)` and `gap(now: t0+60) == 36`.
  - `test_pacer_second_check_in_hour_stops`: a second check at `t0+1800` -> `.stop(until: t0+1800+3600, ...)`.
  - `test_pacer_back_to_base_after_clean_hour`: a check at `t0` -> `gap(now: t0+3601) == 18`; a later check at
    `t0+4000` is `.go(gap: 36)`, not a stop.
  - `test_pacer_429_uses_longer_of_retry_after_and_cooldown`:
    - `recordRefusal(status: 429, retryAfter: 7200, at: t0)` stops until `t0+7200`;
    - with `retryAfter: 60`, until `t0+3600`.
  - `test_pacer_403_stops`: `recordRefusal(status: 403, retryAfter: nil, at: t0)` stops until `t0+3600`.
- [ ] **Step 2: Run, expect FAIL.** **Step 3: Implement `Pacer`.** **Step 4: Run, expect `ALL PASS`.**
- [ ] **Step 5: Commit** `Live queue: pacer`.

### Task 6: I3 types, the NAS client calls, the outbox

**Files:**
- Modify: `macapp/LiveQueueRules.swift` (types, outbox).
- Modify: `macapp/Automatic.swift:623` and `:658`: `private func request` -> `func request`, and
  `private func decode` -> `func decode`. That's two words in Automatic's file: tell Automatic through the hub
  before committing.
- Create: `macapp/LiveQueue.swift` (only the `AutoClient` extension in this task).
- Test: `tools/tests/livequeue/main.swift`.

**Interfaces:**
- Produces (I3 verbatim; keys exactly as the master plan):
```swift
struct LiveItem: Codable, Equatable {
    enum Target: String, Codable { case movie, season, episode }
    let id: String; let query: String; let target: Target; let minSeeders: Int   // key "min_seeders"
    let page: String?            // optional (hub: accepted): a known 1337x detail page
}
struct LiveNext: Codable, Equatable { let items: [LiveItem]; let remaining: Int? }   // optional (hub: accepted)
// W4 (Torrents, 2026-12-21): `remaining` is the site's free items left AFTER this batch; `limit` is clamped to
// 1..100; an id is the item key plus its lease number and changes every lease; an item leased 3 times with no
// result leaves the queue on W4's side.
struct LiveResult: Codable, Equatable {
    enum Outcome: String, Codable { case results, noResults = "no-results" }
    struct Entry: Codable, Equatable { let name: String; let magnet: String; let seeders: Int; let leechers: Int
                                       let size: Int?; let sizeTol: Int?; let page: String }   // "size_tol"
    let id: String; let outcome: Outcome; let results: [Entry]
}
final class LiveOutbox { init(file: URL); var pending: [LiveResult] { get }; func add(_ r: LiveResult); func remove(id: String) }
extension AutoClient { func liveNext(site: String, limit: Int) async throws -> LiveNext   // GET v1/nfo/live/next?site=&limit=
                       func liveResult(_ r: LiveResult) async throws -> LivePostAnswer } // POST v1/nfo/live/result
enum LivePostAnswer: Equatable { case queued, dropped(String) }
```
- What the service answers (hub ruling, 2026-12-21, and W4's shapes):
  - `{"queued": 1}` -> `.queued`.
  - `{"error": "unknown id"}` (an older lease, or an item already answered) -> `.dropped`: acknowledged, so the
    outbox drops it and the queue logs it. A result for the current lease is still accepted after 30 minutes.
  - `{"error": "bad result"}` (a malformed body) -> `.dropped` too: a retry would get the same answer.
  - Anything else, or no answer, throws: the outbox keeps the result for the next drain.
  - Until W1 Task 11 turns the .nfo service on, both endpoints answer 404 `{"error": "no such endpoint"}`, which
    counts as a failed fetch or post.
- The outbox file is `~/Library/Application Support/<appName>/live-queue/outbox.json`, written atomically. It
  holds at most one entry per item id (a newer one replaces it).

- [ ] **Step 1: Failing tests:**
  - `test_live_next_decodes_i3`:
    `{"items":[{"id":"m1","query":"Harbor of Glass 2031","target":"movie","min_seeders":2}]}` decodes with
    `minSeeders == 2`, `page == nil` and `remaining == nil`.
  - `test_live_result_encodes_i3_keys`: encoding a `.noResults` result gives `"outcome":"no-results"`. Keys
    are exactly `id, outcome, results`; entry keys exactly `name, magnet, seeders, leechers, size, size_tol, page`.
  - `test_outbox_survives_reload`: add two, make a new `LiveOutbox` on the same file -> `pending.map(\.id) == ["m1", "m2"]`.
  - `test_outbox_one_entry_per_item`: adding `m1` twice leaves one `m1`, the newer one.
  - `test_outbox_remove_only_acknowledged`: `remove(id: "m1")` leaves `m2`.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** the types and `LiveOutbox`. The `AutoClient` extension goes in `LiveQueue.swift`; it
  only typechecks here, because the suite doesn't build it (it needs the app's other sources).
- [ ] **Step 4: Run the suite** (`ALL PASS`) and the typecheck (no new warnings).
- [ ] **Step 5: Commit:** `git add macapp/LiveQueueRules.swift macapp/LiveQueue.swift macapp/Automatic.swift macapp/build.sh tools/tests/livequeue/main.swift`.
  - `build.sh`: add `"$SRC"/LiveQueueRules.swift "$SRC"/LiveQueueMachine.swift "$SRC"/LiveQueue.swift` to line
    97, after `BrowserTabs.swift`.
  - Message: `Live queue: I3 types, NAS calls and outbox`.

### Task 7: The queue tab: role, store and web controller hooks

**Files:**
- Modify: `macapp/BrowserTabs.swift:45-52` (+ tests in `tools/tests/tabs/main.swift`).
- Modify: `macapp/TabStore.swift:56-80` (wiring), `:157-170` (open/close), `:245-249` (save).
- Modify: `macapp/WebView.swift`:
  - after `:283` (end of `rebuildKeepingPage`): `onRebuilt?()`;
  - `:727-731` (main-frame response): store `lastMainResponse`;
  - `:835-872` (finish/fail): `onPageEvent`;
  - `:838`, `:828`: skip the translator when `isLiveQueue`.

**Interfaces:**
- Produces:
```swift
enum TabRole: String, Codable { case liveQueue }
// TabRecord gains: var role: TabRole?  (absent in old saved lists -> nil)
extension TabList { mutating func openBehind(_ url: URL?, role: TabRole) -> TabRecord   // appended last; selection unchanged
                    func withoutRoleTabs() -> TabList }                                  // what save() writes
// TabStore
func openLiveQueue(_ url: URL?) -> WebController     // reuses an open queue tab; never selects it
private(set) var liveQueueID: UUID?
var onLiveQueueClosed: (() -> Void)?                 // fired by close(_:) for the queue tab
// WebController
var isLiveQueue: Bool                                // set by TabStore for the role tab; no onOpenTab for it
var onRebuilt: (() -> Void)?
var onPageEvent: ((LivePageEvent) -> Void)?
private(set) var lastMainResponse: MainResponse?     // status + cf-mitigated, server, retry-after headers
func snapshot() async -> PageSnapshot?               // callAsyncJavaScript(PageSnapshot.script, contentWorld: .world(name: "magnet-queue"))
func pageSource() async -> String?                   // document.documentElement.outerHTML, same world
```

- [ ] **Step 1: Failing tests in the tabs suite:**
  - `test_old_saved_list_decodes_without_role`: JSON saved by a835163 (no `role` key) decodes, and every role is
    nil.
  - `test_open_behind_keeps_selection`: `openBehind(u, role: .liveQueue)` leaves `selected` unchanged and puts
    the record last.
  - `test_role_tab_not_saved`: `withoutRoleTabs()` drops it. When the queue tab was the selected one, the
    selection lands on a remaining tab.
- [ ] **Step 2: Run the tabs suite** (the standalone command in the area README). Expected: FAIL.
- [ ] **Step 3: Implement** in `BrowserTabs.swift`, then the TabStore and WebController hooks.
  - The `onPageEvent` calls sit beside the existing `NavigationLog.write` calls.
  - `snapshot()` returns nil when the call throws or the web view was replaced while it ran (compare the
    identity before and after).
- [ ] **Step 4: Run the tabs suite** (`ALL PASS`, every old check plus these 3) and the typecheck (no new warnings).
- [ ] **Step 5: Commit** `Live queue: the queue tab role and page hooks`.

### Task 8: The queue state machine (pure)

**Files:** Modify `macapp/LiveQueueMachine.swift`, `tools/tests/livequeue/main.swift`.

**Interfaces:**
- Consumes: Tasks 2, 4, 5, 6.
- Produces:
```swift
enum PauseReason: Equatable { case check(String), unknown(String), stopped(until: Date, why: String), byOwner
                              var notice: (title: String, body: String)? }   // nil for .byOwner
enum LiveCommand: Equatable {
    case fetch(limit: Int), load(URL, after: TimeInterval), snapshot(after: TimeInterval)
    case post(LiveResult), fetchAfter(TimeInterval), beginActivity, endActivity
    case notifyPause(PauseReason), clearPause, capturePage
}
struct LiveQueueMachine {
    enum Phase: Equatable { case idle, fetching, working, paused(PauseReason), closed }
    init(mirror: URL, pacer: Pacer = Pacer())
    private(set) var phase: Phase
    private(set) var done: Int; private(set) var remaining: Int?; private(set) var current: LiveItem?
    mutating func start(now: Date) -> [LiveCommand]
    mutating func fetched(_ reply: LiveNext, now: Date) -> [LiveCommand]
    mutating func fetchFailed(now: Date) -> [LiveCommand]
    mutating func pageEvent(_ e: LivePageEvent, now: Date) -> [LiveCommand]
    mutating func classified(_ s: PageState, now: Date) -> [LiveCommand]
    mutating func posted(id: String, now: Date) -> [LiveCommand]
    mutating func rebuilt(now: Date) -> [LiveCommand]
    mutating func pauseByOwner() -> [LiveCommand]
    mutating func resume(now: Date) -> [LiveCommand]
    mutating func close() -> [LiveCommand]
}
```
- Flow:
  - **Fetch:** `.fetch(limit: LiveQueueConstants.fetchLimit)` (25). With `remaining` in the reply, the bar's total
    is `done + this batch + remaining` (W4 counts only items left after the batch).
  - **Item:** search page -> `RowPicker.pick(rows, minSeeders: item.minSeeders, limit: 2)` -> each picked row's
    detail page -> one `.post` with `.results` (the entries that gave a magnet).
    - No usable rows, `noResults`, or `badQuery` (after `clean`) -> `.post` with `.noResults`.
    - An item with `page` set skips the search and opens that page.
  - **Checks, unknown pages, refusals:**
    - `challenge` / `unknown` -> `paused(.check|.unknown)`, emitting `[.capturePage, .notifyPause, .endActivity]`.
    - The pacer's second check in an hour, and 403/429, -> `paused(.stopped(until:))`. `resume` before `until`
      returns `[]`.
    - `serverError` or `.failed` -> the same step once more after the gap; a second failure skips the item for
      this session (no post).
  - **Timing:** every `.load` uses `pacer.gap`; a `.snapshot` comes `settleAfterFinish` after `.finished`.
    After a batch -> `.fetchAfter(batchRest)`; an empty reply -> `.fetchAfter(idleRecheck)` + `.endActivity`.
- Notice copy (fixed here):
  - check: "Search queue paused" / "1337x is showing a bot check. Open the Search queue tab, clear it, then
    press Resume."
  - unknown: "Search queue paused" / "1337x showed a page the queue doesn't recognise. Open the Search queue tab
    to look, then press Resume."
  - stopped: "Search queue stopped" / "1337x refused the queue (<why>). Resume is back at <HH:mm>."

- [ ] **Step 1: Failing tests** (fake `LiveNext` with made-up items; `t0` a fixed date):
  - `test_machine_search_then_two_details_then_post`: start -> fetched(1 item) -> `.load(search URL, after: 18)`
    -> finished -> `.snapshot(after: 1.5)` -> `.results` of 4 rows -> two `.load(detail)` in seeder order -> two
    `.magnet` -> exactly one `.post` whose entries carry the list rows' seeders/leechers, `size` and `size_tol` from `SizeText`,
    `name` from `dn`, and `page` = the detail URL.
  - `test_machine_low_seed_rows_skip_detail`: all rows below `min_seeders` -> no detail load; `.post` `.noResults`.
  - `test_machine_no_results_posts_no_results` and `test_machine_bad_query_posts_no_results`.
  - `test_machine_unknown_pauses_and_posts_nothing`: `.unknown` on the search page -> phase
    `paused(.unknown)`, commands contain `.notifyPause` and `.capturePage`, no `.post`.
  - `test_machine_pauses_on_challenge_then_resume_reruns_step`: `.challenge` on a detail page -> paused; `resume`
    -> `[.clearPause, .beginActivity, .load(same detail URL, after: 0)]`.
  - `test_machine_notifies_once_per_pause`: two `.unknown` events while already paused -> one `.notifyPause`
    total.
  - `test_machine_second_check_in_hour_stops`: checks at `t0` and `t0+600` -> `paused(.stopped(until: t0+600+3600, ...))`;
    `resume(now: t0+700) == []`; `resume(now: t0+4300)` reloads.
  - `test_machine_429_stops`.
  - `test_machine_rebuild_reruns_current_step`: `rebuilt` while waiting for a snapshot -> `.load(same URL, after: 18)`.
  - `test_machine_posts_once_per_item`: a duplicate `.finished` / `.classified` after the post emits no second
    `.post`.
  - `test_machine_server_error_retries_once_then_skips`.
  - `test_machine_empty_reply_idles`: `[.endActivity, .fetchAfter(1800)]`.
  - `test_machine_close_ignores_later_events`: after `close()`, every event returns `[]`.
  - `test_machine_page_item_skips_search` (an item with `page`).
  - `test_notice_copy`: `PauseReason.check("x").notice?.title == "Search queue paused"`, `PauseReason.byOwner.notice == nil`.
- [ ] **Step 2: Run, expect FAIL.** **Step 3: Implement `LiveQueueMachine`.** **Step 4: Run, expect `ALL PASS`.**
- [ ] **Step 5: Commit** `Live queue: state machine`.

### Task 9: The runner: commands, App Nap activity, badge, notification, pause captures

**Files:**
- Modify: `macapp/LiveQueue.swift`.
- Modify: `macapp/AutomaticNotify.swift`:
  - `:96`: `private func post` -> `func post`;
  - `:111-119`: if the notification's identifier is `search-queue-paused`, call `onOpenQueue?()` instead of
    `onOpen?(show)`;
  - add `var onOpenQueue: (() -> Void)?` beside `onOpen` (`:15`).
  - About 4 lines in Automatic's file: tell Automatic through the hub first. Today a click opens Files at
    Activity, which is wrong for the queue.

**Interfaces:**
- Consumes: Tasks 6-8.
- Produces:
```swift
@MainActor final class LiveQueue: ObservableObject {
    static let notificationID = "search-queue-paused"
    @Published private(set) var phase: LiveQueueMachine.Phase
    @Published private(set) var done: Int; @Published private(set) var remaining: Int?
    @Published private(set) var currentQuery: String?
    var needsOwner: Bool { get }                      // paused for a check, unknown or stop (not byOwner)
    init(tabs: TabStore, mirror: @escaping () -> URL, client: @escaping () -> AutoClient? = AutoClient.current)
    func startIfWork()                                // route live, not closed this session, no machine running
    func pauseByOwner(); func resume(); func closeTab()
}
```
- What each command does:
  - `beginActivity` / `endActivity`: `ProcessInfo.processInfo.beginActivity(options: .userInitiatedAllowingIdleSystemSleep, reason: "Magnet search queue")` and `endActivity`. At most one is held.
  - `load`: wait (a `Task.sleep`; the app's timers aren't page-throttled), then `tabs.openLiveQueue(nil).load(url)`.
  - `snapshot`: `await web.snapshot()`, classify with `web.lastMainResponse`, feed `classified`. A nil snapshot
    counts as `.unknown("no snapshot")`.
  - `post`: add to the outbox, then `liveResult`. On `.queued` or `.dropped` (unknown id, bad result: hub ruling
    2026-12-21), `remove` and log. On failure the outbox keeps it, and it is drained before every `fetch`.
  - `notifyPause`:
    - `AutoNotifier.shared.post(id: LiveQueue.notificationID, title:, body:, show: nil)` (`show` is `Int?`) with the reason's
      notice;
    - `NSApp.dockTile.badgeLabel = "1"`.
  - `clearPause`: `removeDeliveredNotifications(withIdentifiers: [notificationID])` and `badgeLabel = nil`.
  - `capturePage`: write `pageSource()` and the snapshot JSON to
    `~/Library/Application Support/<appName>/live-queue/pauses/<ISO time>.{html,json}`. Keep the newest 50.
    Local only: these become fixtures later.
  - Every command and classification is written to `NavigationLog.write("queue", ...)`, with page load and read
    times in ms (the 12-hour measurement).
- Never: `NSApp.activate`, `tabs.select`, or making a window key. Only a notification click selects the tab
  (Task 10).
- `LiveQueue` owns its one repeating recheck: a `Timer` every `LiveQueueConstants.idleRecheck` that calls
  `startIfWork()`. Created once in `init`, invalidated in `closeTab()`. This is App's ruling: no timer in RootView, where
  a SwiftUI rebuild could double it.

- [ ] **Step 1: Write the AutomaticNotify lines first** (after Automatic's OK). They reference `LiveQueue.notificationID`.
- [ ] **Step 2: Run the typecheck, expect FAIL:** "cannot find 'LiveQueue' in scope". **Step 3: Implement `LiveQueue`.**
- [ ] **Step 4: Run** the livequeue suite (`ALL PASS`) and the typecheck (no new warnings).
- [ ] **Step 5: Commit:**
  - `git add macapp/LiveQueue.swift macapp/LiveQueueMachine.swift macapp/AutomaticNotify.swift tools/tests/livequeue/main.swift`;
  - message `Live queue: runner, activity, badge and notification`.

### Task 10: The tab's UI and wiring

**Files:**
- Create: `macapp/LiveQueueView.swift` (add it to `build.sh` line 97).
- Modify: `macapp/BrowserChrome.swift:175-` (`TabItem` gets `needsYou: Bool`; its icon becomes
  `exclamationmark.circle.fill` in the theme's warning tint while true).
- Modify: `macapp/RootView.swift`:
  - `:362-375`: the queue bar inside the existing VStack, under `RouteNoteBar` and above the ZStack, when
    `tabs.selected.isLiveQueue`; the challenge cover stays for every tab except the queue tab;
  - `:88-98`: `AutoNotifier.shared.onOpenQueue` = activate, browser mode, `tabs.select(queue id)`. This is the
    owner's click, so the focus change is theirs.
  - Call `LiveQueue.startIfWork()` once at launch and when the route goes live (from `applyRoute`). No timer here:
    the repeat lives in `LiveQueue` (Task 9).
  - App owns RootView, `build.sh` and `run.sh`, and agreed to these changes on 2026-12-21. Tell App right before
    each commit that touches them (Tasks 2, 3, 6, 10), and commit with `git commit -- <paths>`.

**Interfaces:**
- Consumes: `LiveQueue` (Task 9), `TabStore.liveQueueID` (Task 7).
- Produces:
  - `struct LiveQueueBar: View { @ObservedObject var queue: LiveQueue }`, which shows:
    - "Search queue" and `done` of `remaining` as "412 of 1,150", or "412 done" while `remaining` is nil;
    - the current query;
    - Pause or Resume (only the one that applies; Resume is hidden while stopped, with "Resume at HH:mm" in its
      place);
    - the reason text while paused;
    - an X top-right (also Esc) that calls `closeTab()`.
  - The tab's title is "Search queue".
  - **X stops the queue until the next launch.** The queue starts by itself, behind and never selected, whenever
    Magnet is open, the route is live and `/live/next` has items.

- [ ] **Step 1:** The typecheck fails on the missing `LiveQueueBar` (the RootView reference written first).
- [ ] **Step 2: Implement** the bar, the badge and the wiring.
- [ ] **Step 3: Run** the full `bash tools/tests/run.sh` in the background with a log. Expected: `ALL SUITES PASS`, hygiene included. Then the typecheck (no new warnings).
- [ ] **Step 4: Commit and push**
  - `git add macapp/LiveQueueView.swift macapp/BrowserChrome.swift macapp/RootView.swift macapp/build.sh`;
  - `git pull --rebase --autostash && git push`;
  - message `Live queue: the Search queue tab`.
- [ ] **Step 5: Send App one or two plain lines on the Search queue tab** for the README and the 1.4.0 release notes
  (W5 ships in 1.4.0).

### Task 11: First live run, owner present (gate before any unattended run)

**Files:** none in the repo. Notes go to `$NFO_PRIVATE/prep-browser.md` ("Live run 1").

- [ ] **Step 1: Install.** Run the hub's install tool in the background, announced to the hub. The owner answers
  the keychain prompt.
- [ ] **Step 2: Give the queue its first batch.** With W1/W4's service holding 10 live items (their titles stay
  in the private notes, never the repo), wait for the queue tab to open behind the owner's tab.
  - Expected in the navigation log: `queue` lines for 10 items, each page's load and read time, and `post` acks.
  - Expected: the tab never came to the front.
- [ ] **Step 3: Check a pause.** If a check appears:
  - the tab badge, the Dock badge and one notification show;
  - clicking the notification opens the queue tab;
  - the owner clears the check and presses Resume;
  - the same step re-runs and the badge and notification clear.
  - If no check appears, report that and don't fake one.
- [ ] **Step 4: Two-hour soak.** Leave it running with the owner on other tabs and in Files.
  - Expected: page load and read times stay in the measured ranges (load under ~1 s, read under ~0.5 s) for
    the whole two hours.
  - Report the numbers.
- [ ] **Step 5: Screenshot.** Capture Magnet's window only (`screencapture -x -o -l <window id>`) with the bar
  showing.
- [ ] **Step 6: Report to the hub** in 3-5 lines: items done, checks seen, timings. Unattended runs wait for the
  hub's OK.

---

## Settled with the hub (2026-12-21)

Execution: superpowers:executing-plans in this chat, with one fresh reviewer at the end. Task 11 waits for W4's live run.

Order (hub, 2026-12-21, after the owner lifted the usage pacing and asked for the usage to be used): Tasks 2-10, or the
parts of them that don't need the saved pages, go first, test-first on made-up fixtures. Task 1's real pages plug in
when the owner saves them (Task 3's private run). Bot checks are cleared by the owner, never by the queue.

1. **`page` on `/live/next` items: accepted, optional.** W4's `live_next` fills it and W1's endpoint passes it through.
   With it, W5 skips the search (Task 6; Task 8 `test_machine_page_item_skips_search`).
2. **`remaining` on the `/live/next` reply: accepted, optional**, for "412 of 1,150". Without it the bar shows
   "412 done".
3. **The pause notice stays local** (`AutoNotifier.post`). W5 is out of I3's `/v1/attention` row: no such POST
   route exists, and a NAS item would notify a second time through AutoNotifier's poll.
4. **AutomaticNotify: about 4 lines** (`post` internal, plus the queue's click route), **plus 2 words in
   `Automatic.swift`** (`request`/`decode` internal). Automatic owns both files and said yes on 2026-12-21 to exactly
   these lines (no re-check per commit); anything else in its two files, tell it first.
5. **Results carry `size_tol`** (Task 4 `SizeText.tolerance`, Task 6 `LiveResult.Entry.sizeTol`). W1's rank treats
   sizes within it as the same size.
6. **Start and stop:**
   - the queue starts by itself, behind, when Magnet is open, the route is live and items exist;
   - X stops it until the next launch;
   - it never brings Magnet to the front.
7. **The live lease (ruling (a)):** W4's `LIVE_LEASE_S` stays 1800 s. W5 asks for `limit=25` per `/live/next` and keeps
   the 5-minute rest after every 100 pages (Global Constraints, Task 4 `fetchLimit`, Task 8 Flow).
8. **`{"error": "unknown id"}` means acknowledged:** drop the result from the outbox and log it. W4 also accepts a late
   result for the current lease, so "unknown id" is only for an item that is gone or was leased again. W4's
   `{"error": "bad result"}` is dropped the same way (Task 6, Task 9 `post`).
