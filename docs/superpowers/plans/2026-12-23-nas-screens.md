# The NAS screens in the Mac app: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Each task names its owner chat.

**Goal:** Transfer gets the pages Library, Arrivals & Departures, Storage and Activity, a page for every title, and Settings gets an AI page, all in the look of the approved mockup, for managing what is on the NAS.

**Architecture:** The NAS decides and the Mac shows: every state on screen comes from an answer of the service, and every action is one call to it. A new folder `macapp/library/` holds the models, one store (`NasModel`), the words (pure functions) and the pages. It uses nothing from `RootView.swift`, `AutomaticViews.swift` or `shuttle/`, so its tests and a tool that draws its pages into pictures compile it alone. A page whose answer the NAS doesn't have (404) isn't shown.

**Tech Stack:** Swift 6 toolchain in language mode 5, SwiftUI and AppKit, macOS 14 target; tests are plain `swiftc` executables run by `tools/tests/run.sh`. The service is Python 3.12, stdlib only, `unittest`.

**Spec:** the approved mockup (version 3), section L5 of the master plan, and the hub's message of 2026-12-23, 23:10Z, which says what is left out. All three are in the owner's private project notes, outside this repo; the hub has them. The mockup is private: it is looked at, never copied, and its titles never come here.

## Owners

| Part | Owner chat | Files |
|---|---|---|
| The service (S1-S10) | Magnet: Automatic | `nas/automatic/**` but for Task 1 |
| Tasks 1-9, 11 | Magnet: App & releases | `macapp/library/*`, `macapp/AutomaticViews.swift`, `macapp/RootView.swift`, `macapp/build.sh`, `tools/tests/library/*`, `tools/tests/run.sh`, `README.md`; `macapp/Automatic.swift` after telling Automatic; `nas/automatic/app/automatic/titles.py` in Task 1 |
| Task 10 | Magnet: Files | `macapp/shuttle/*`, `macapp/FilesLibrary.swift` |

Order: 1, 2, 3; then 4-9 at the same time, each in its own worktree from the commit that ends Task 3; 10 after 5, by Files, once its trial is over; 11 last. So that 4-9 never touch the same file, Tasks 2 and 3 leave a stub for each page: its view, its own `NasModel+<Page>.swift` and `NasWords+<Page>.swift` where it needs them, its tests (`tools/tests/library/<Page>Tests.swift`) and its pictures (`tools/tests/library/draw/<Page>.swift`). Asking the Trash is in the store (Task 2), so 7 doesn't wait for 5. The app is built against a stand-in for the service (Task 2), so no task waits for the service; the check on the real NAS in Task 11 does.

## Global Constraints

- **While the NAS is still reading, no half-built list.** The last complete list stays on screen and changes all at once when the next one is complete. On a first load the page shows only "Reading the NAS…".
- Pictures come only through the service. The Plex token never reaches the Mac.
- **Not in the app at all**, not even greyed out or as "not available": a title's links, how sure a comeback is, a look for titles with bad links, Get a Movie, Get a Show, Incoming, new arrivals, returning titles, Bring Back, choosing seasons to bring back, "every show is followed", judging links. When in doubt whether a part serves only finding or fetching titles, the hub is asked.
- A title that leaves goes to the Trash, which deletes it after 30 days. **Nothing on screen says or hints that a title can come back.** Put Back exists only for what is still in the Trash.
- Nothing that stays leaves without the owner's yes to that exact title. Nothing automatic is started by the app.
- Without a working Trash nothing can leave (`NasModel.canLeave`): Move to Trash…, Let It Leave, the solid button and Make Room… aren't shown, and the lists only say what would leave.
- Words: a title on the NAS is Staying or Visiting; what left is Offloaded; the verb is Offload. Sentence texts say what really happens: "They leave Plex now, wait in the Trash for 30 days, and are then deleted for good."
- Look: posters with sharp corners, ruled rows, plain blue text for small actions (orange under the pointer), at most one solid button on a page. No pills, cards or tinted boxes in these pages. No stripe down the side of a row. Orange means it needs the owner.
- Every dialog has an X at the top right, and Escape does the same.
- What can't be used now is hidden, not greyed out. Every list has a button that adds to it, every title in it one that undoes or overrides, and an empty list says what belongs there.
- No emojis. Icons are SF Symbols.
- A Plex item is never read one by one; the app asks only the service, and only the routes named here.
- Public repo: no names that identify the owner, no tailnet addresses, no `*.ts.net` hosts, no real volume names, no real titles. Tests use `Example Movie (2020)`, `Example Show (2019)`, volumes `Media`, `Disk2`, `Disk3`.
- Commit with `git commit -F <file> -- <paths>`; full suites only through the shared lock: `lockf -k /private/tmp/magnet-suite.lock nice -n 10 bash tools/tests/run.sh`.
- No install and no release without the owner's own yes. Never take over the screen: pages are looked at as pictures drawn off screen (Task 3).

## Rulings, all settled by the hub on 2026-12-23

- **R1. Following stays reachable.** The mockup drops it because every show would be followed. That isn't built, so without it nobody could follow or unfollow a show. The strip gets one last entry, Following, with today's three views (Following, Coming Up, Suggestions) inside it, unchanged.
- **R2. One way out per title page.** "Offload…" and "Move to Trash…" would now do the same thing, so a title's page has only Move to Trash….
- **R3. Files keeps today's look here.** This plan gives Files its NAS buttons (Task 10). Its new look is part of the owner's go and isn't dropped: Files plans it after its trial.
- **R4. "Too much is staying" never opens by itself.** It was to open when an arrival got stuck. It opens from Make Room….
- **R5. Follow stays in Files' menus**, for the reason in R1. The new page is Show Movie Page or Show Page; the page of a followed show's episodes opens from there as Episodes….
- **R6. Next lists what the AI does and what the Trash deletes next.** The mockup's other jobs find or fetch titles.
- **R7. `TRASH=true` for good.** After Files' trial it goes back to false, and then nothing on these pages can leave. Yes, with the remover, at Task 11 Step 5, on the hub's word.
- **R8. The key through the app (S7).** Until now it was typed on the NAS and never went over the network. Yes, on conditions: the key leaves the Mac only over Tailscale or https, else the field says so and sends nothing; it goes only to the address it is for; it is never kept on the Mac and never in an answer, a log line or a crash report.
- **R9. The taste lines through the app (S8).** The hub had put them off. Yes, with the note beside them.

## What the service adds (Magnet: Automatic)

Agreed with Automatic on 2026-12-23. The hub has read it and said yes to all, S7 and S8 included. The Mac hides what isn't there.

| | What | Used by |
|---|---|---|
| S1 | The week's yes puts the title into the Trash: something in `OnlyPlans`' place with the same `rows()` and `ask(body)`. It needs `TRASH=true` (R7). It carries the line's exact files and refuses a title in the owner's own folder unless the yes names it. The Trash takes every copy of a title, so the line of one in two folders has the files of both and never leaves without the owner's yes to that line. A line the owner added can be agreed to at every stage, also off: `/v1/decider/week` then answers while choosing is off, so whether it is on is read from `choose.stage` and `choose.limit`. | 6 |
| S2 | `DECIDER_CHOOSE` takes off, paper, ask and auto. The deployed limit stays off until the hub says otherwise. While the file `practice-only` is in the data folder's `decider` folder, `choose.stage` and `choose.limit` read paper and no pick can leave; taking it away needs no restart. `PUT /v1/decider/stage` with paper then stores ask, so that the switch means asking first once the file is gone. | 6, 9 |
| S3 | `GET /v1/departed` → `{"titles":[{"title","year","kind","at","by":"you"\|"week","why","bytes"}]}`, newest first; gone from it after Put Back, still in it after the Trash has deleted it. `at`: seconds since 1970. `bytes`: the size of its folders that were in the Trash when it left, null for one that left before this was kept. | 4 |
| S4 | `POST /v1/decider/keep` with `keep: false` from the owner holds the title for 30 days: a tag `moved` with its last day, which `/v1/titles` shows as `keep`. Only the owner's own yes, or Keep, ends it sooner. For a title in the owner's own folder the move is only queued when the answer comes: the tag is there at once and goes again if the move fails. **Asked again, open:** `keep: true` while that move is still queued has to take the move back; on 65d7ba2 `_keep` answers "" for a title in the owner's own folder and the queued move goes on. | 2, 4, 6 |
| S5 | `next` (ISO time or null) for the rows and the message, as `choose.next` is now a day. | 8 |
| S6 | The Trash's events in words, a title first and no paths: `<title>: in the Trash until <date>`, `put back`, `deleted for good`. | 8 |
| S7 | `PUT /v1/decider/key` `{"address","key"}` → the status. Only for the address it is sent with; never answered, never logged, the file stays 0600. R8. | 9 |
| S8 | `GET` and `PUT /v1/decider/words` `{"text"}`: the owner's own lines about their taste. Each line that isn't empty becomes one dated line for the AI; GET gives them without the dates. R9. | 9 |
| S9 | Is there already. A show is unmonitored in Sonarr before anything moves and gets its old setting again after Put Back. If Sonarr then counts another number of episodes, it stays unmonitored and the job's warning says so. | 5 |
| S10 | `POST /v1/nfo/process` with reason `manual` does a title over each time it is asked. Today a file whose size and time haven't changed is taken once and then ignored (`nfo_enqueue` keeps the first row), so it would answer `{"queued": 0}`. | 5 |

`TITLES=true` is set by Automatic when Task 11 starts, after telling NAS & Plex, who watch Plex's log: not before Files' trial is over and the deploy after it is live, and not between 02:00 and 03:30 the owner's time.

## Review Focus

1. The NAS stops answering while a page is open: the page keeps what it last showed, says so once, and no action is lost silently. Tests: Task 2 `an answer that fails keeps the last list`, `an action that fails says why and changes nothing`.
2. A title with a colon in its name in Activity ("Example Show: The Second Part: kept"): the name isn't cut in half. Test: Task 8 `the longest known title wins`.
3. The files change between the question and the yes: the service asks again, and the app shows the new question instead of sending the old yes twice. Test: Task 5 `a second question replaces the first`.
4. A drag let go outside every word: nothing moves and no word stays blue. Test: Task 4 `a drag that ends nowhere ends`.
5. A move that fails after the NAS said it was queued: the page says it didn't happen, instead of "moved". Test: Task 2 `a queued move that fails is said`.
6. Several titles offloaded at once where one is refused: the others leave, and the one that didn't is named with its reason. Test: Task 6 `one refusal doesn't stop the others and is named`.

7. Undo while the move is still queued: the move is taken back and the title stays (S4; the service's own test, and Task 2 `undo during a queued move asks for the title back`).
8. The NAS reads its library again while a page is open: nothing disappears for a while. Test: Task 2 `a half-read list never replaces a complete one`.

## File structure

| File | What it is for |
|---|---|
| `macapp/library/NasModels.swift` | What the service answers, as Swift values; every field a sparse answer may lack is optional |
| `macapp/library/NasClient.swift` | `NasService` (the calls) and `AutoClient`'s version of it |
| `macapp/library/NasModel.swift` | The store: what is loaded, what is asked, Undo, what was refused |
| `macapp/library/NasWords.swift` | Every line of text that depends on a state; pure |
| `macapp/library/Creep.swift` | When "Move to Visiting" is out; pure |
| `macapp/library/Look.swift` | Plain action, solid button, ruled row, word tabs, switch, stepper, dialog frame, strip tab |
| `macapp/library/Posters.swift` | Pictures, with the token, kept in memory |
| `macapp/library/LibraryView.swift`, `TitleView.swift`, `DeparturesView.swift`, `StorageView.swift`, `ActivityView.swift` | One page each |
| `macapp/library/NasDialogs.swift` | Trash, delete, offload, keep, make room, choose, the AI's message |
| `macapp/library/AISettings.swift` | Settings > AI |
| `tools/tests/library/main.swift`, `<Page>Tests.swift`, `Fake.swift` | The tests, one file for each page, and the stand-in for the service, with made-up titles |
| `tools/tests/library/draw/main.swift`, `draw/<Page>.swift`, `draw.sh` | Draws every page into a PNG, light and dark |

`build.sh` and `run.sh` take the folder as `"$SRC"/library/*.swift`.

---

### Task 1: The list says when a title was last played

**Files:**
- Modify: `nas/automatic/app/automatic/titles.py` (`_row`)
- Test: `nas/automatic/tests/test_title_page.py`

**Interfaces:**
- Produces: each row of `GET /v1/titles` has `"last"`: seconds since 1970, or null (never played, or Plex wasn't asked yet)

- [ ] **Step 1: Write the failing test**

```python
def test_the_list_says_when_it_was_last_played_and_nothing_more(self):
    # beside test_what_was_played_comes_from_plex, with the same film and show
    self.assertEqual([r["last"] for r in self.rows()], [1790000000, 1780000000])
    self.assertNotIn("played", self.rows()[0], "the list stays small")
```

and one with Plex not asked yet: `self.assertIsNone(self.rows()[0]["last"])`.

- [ ] **Step 2: Run it.** `cd nas/automatic && PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=app:tests python3 -m unittest test_title_page -v`. Expected: `KeyError: 'last'`.
- [ ] **Step 3: Implement** in `Titles._row`: `"last"` from `self.posters.played(first["kind"], ids, s.edition)`, None without `posters`.
- [ ] **Step 4: Run** `test_title_page test_titles test_posters`. Expected: OK.
- [ ] **Step 5: Commit** `Automatic: the list of titles says when each was last played`

---

### Task 2: What the service answers, and the store

**Files:**
- Create: `macapp/library/NasModels.swift`, `NasClient.swift`, `NasModel.swift`, `tools/tests/library/main.swift`, `tools/tests/library/Fake.swift`
- Modify: `macapp/Automatic.swift:605` (`AutoClientError` gains `var status: Int?`, set where `request` throws for an answer outside 200-299), `macapp/build.sh`, `tools/tests/run.sh`

**Interfaces:**
- Produces:

```swift
struct NasKeep: Codable, Hashable { let why: String; let until: String? }          // until: a day, or "" or nil for no end
struct NasTitle: Codable, Hashable, Identifiable {
    let id: String, folders: [String], kind: String, title: String, year: Int?, edition: String?
    let home: String, volume: String, size: Int64?, made: Bool, keep: NasKeep?, poster: String?, since: Double?, last: Double?
    var film: Bool { kind == "movie" }
    var stays: Bool { home == "staying" }
}
struct NasTitles: Codable { let titles: [NasTitle], reading: Bool }
struct NasRoom: Codable { let volumes: [NasVolume], reading: Bool }
struct NasSeason: Codable, Hashable { let number: Int, here: Int, of: Int, size: Int64, format: String? }
struct NasWay: Codable, Hashable { let to: String, why: String }                   // why: "" when it can move
struct NasPage: Decodable { let title: NasTitle, format: String?, seasons: [NasSeason], move: NasWay? }     // one flat object on the wire
struct NasVolume: Codable, Hashable, Identifiable {
    let path: String, size: Int64, free: Int64, goal: Int, episodes: Int64?, movies: Int64, shows: Int64, visiting: Int64, other: Int64
    var id: String { path }
}
struct NasFile: Codable, Hashable { let path: String, size: Int64 }
struct NasLine: Codable, Hashable, Identifiable {
    let id: Int, guid: String, folder: String, title: String, by: String, why: String, state: String, said: String
    let due: Double, files: [NasFile], bytes: Int64
}
struct NasWeek: Codable { let stage: String, leaving: [NasLine], asked: [NasLine] }
struct NasTrashed: Codable, Hashable, Identifiable {
    let title: String, from: String, folder: String?, state: String, at: Double, until: Double?, why: String, bytes: Int64
    var id: String { from + "|" + String(at) }
}
struct NasTrash: Codable { let days: Int, off: String, items: [NasTrashed] }
struct NasQuestion: Codable, Hashable { let state: String, title: String, bytes: Int64?, warnings: [String]?, confirm: String? }   // state "ask", or what began
struct NasGone: Codable, Hashable { let title: String, year: Int?, kind: String, at: Double, by: String, why: String }
struct NasMessage: Codable, Hashable, Identifiable { let id: Int, at: Double, title: String, text: String, titles: [String], answers: [String], seen: Double? }

enum NasPart: Hashable { case titles, room, week, trash, departed, decider, message }

protocol NasService: Sendable {
    func titles(since tag: String?) async throws -> (list: NasTitles, tag: String?)?      // nil: nothing changed
    func page(_ id: String) async throws -> NasPage
    func room() async throws -> NasRoom
    func week() async throws -> NasWeek
    func weekDo(_ body: [String: Any]) async throws
    func keep(_ t: NasTitle, _ keep: Bool) async throws -> String                         // what it still waits for, or ""
    func setGoal(_ path: String, _ percent: Int) async throws
    func trash() async throws -> NasTrash
    func trashDo(_ what: String, _ folder: String, confirm: String?) async throws -> NasQuestion
    func departed() async throws -> [NasGone]
    func decider() async throws -> NasDecider
    func setStage(_ stage: String) async throws
    func message() async throws -> NasWriting
    func messageDo(_ body: [String: Any]) async throws
    func describeAgain(_ folders: [String]) async throws                                  // /v1/nfo/process, reason "manual" (S10)
    func picture(_ key: String, width: Int) async throws -> Data
    // Settings, AI (Task 9)
    func connect(_ body: [String: Any]) async throws -> NasDecider
    func disconnect() async throws -> NasDecider
    func testAI() async throws -> NasDecider
    func setKey(_ key: String, for address: String) async throws -> NasDecider
    func words() async throws -> String
    func setWords(_ text: String) async throws -> String
    func runRows() async throws, runChoose() async throws
    var base: URL { get }
}

@MainActor final class NasModel: ObservableObject {
    init(service: @escaping () -> NasService?)
    @Published private(set) var titles: [NasTitle]?, volumes: [NasVolume]?     // the last complete ones; nil: "Reading the NAS…"
    @Published private(set) var has: Set<NasPart>
    @Published private(set) var week: NasWeek?, trash: NasTrash?, gone: [NasGone]
    @Published private(set) var decider: NasDecider?, writing: NasWriting?
    @Published var said: NasSaid?                    // the line with Undo, or a refusal
    @Published private(set) var busy: Set<String>    // title ids
    func refresh(_ parts: Set<NasPart>) async
    var canLeave: Bool { get }                       // has .trash, and its off is ""
    func title(in folder: String) -> NasTitle?       // the title whose folder holds this path
    func move(_ t: NasTitle, stays: Bool) async
    func undo() async
    @Published var open: (id: String, back: String)?, asking: NasAsk?
    func askTrash(_ titles: [NasTitle]) async, sayYes() async                 // Task 5 has their tests and NasAsk
}
struct NasSaid: Equatable { let text: String, undo: String?, stays: Bool, bad: Bool }     // undo: the title's id
```

`NasDecider` and `NasWriting` decode what Tasks 6, 8 and 9 read of `/v1/decider` and `/v1/decider/message`: `rows.on`, `rows.next`, `choose.stage`, `choose.limit`, `choose.next`, `choose.running`, `connection` (style, address, model, home, key, test), `tokens` (used, limit); `write`, `next`, `message`.

- [ ] **Step 1: Write the failing tests.** The suite has the `check` of the other suites; `Fake` is an actor with settable answers, a list of the calls made, and `var fails: Set<String>`.

```swift
check("a sparse title decodes", try decode(NasTitle.self, #"{"id":"/queue/Disk3/Movies/Example Movie (2020)","folders":[],"kind":"movie","title":"Example Movie","home":"staying","volume":"/queue/Disk3","made":false}"#).size == nil)
check("a page is the title and more in one object", page.title.title == "Example Show" && page.seasons.first?.of == 10)

fake.answers404 = ["departed"]
await model.refresh([.titles, .departed])
check("a part the NAS doesn't have isn't in has", model.has == [.titles])

let fresh = NasModel { fake }
fake.reading = true
await fresh.refresh([.titles, .room])
check("a first load waits for the whole list", fresh.titles == nil && fresh.volumes == nil && fresh.has == [.titles, .room])
fake.titles.removeLast()
await model.refresh([.titles])
check("a half-read list never replaces a complete one", model.titles?.count == 2)
fake.reading = false; fake.titles = both

fake.fails = ["titles"]
await model.refresh([.titles])
check("an answer that fails keeps the last list", model.titles?.count == 2)

fake.waits = ""
await model.move(movie, stays: false)
check("a move says so, with Undo", model.said == NasSaid(text: "Example Movie moved to Visiting. It stays for at least a month.", undo: movie.id, stays: true, bad: false))
await model.undo()
check("undo is the opposite move", fake.calls.suffix(2) == ["keep Example Movie false", "keep Example Movie true"])

fake.waits = "its move to the automated folder is queued"
await model.move(movie, stays: false)
check("a queued move isn't called done", model.said?.text == "Example Movie is moving to Visiting. It stays there for at least a month.")
await model.undo()
check("undo during a queued move asks for the title back", fake.calls.last == "keep Example Movie true")
fake.titles = [staying(keep: NasKeep(why: "moved", until: "2027-01-22"))]; await model.refresh([.titles])
fake.titles = [staying(keep: nil)]; await model.refresh([.titles])
check("a queued move that fails is said", model.said == NasSaid(text: "Example Movie didn\u{2019}t move to Visiting. It still stays.", undo: nil, stays: true, bad: true))
fake.waits = "its move to your own folder is queued"
await model.move(visitor, stays: true)
check("kept at once, moved later", model.said?.text == "Example Show stays from now on: its move to your own folder is queued.")

fake.answers404 = ["trash"]; await model.refresh([.trash])
check("without the Trash nothing can leave", !model.canLeave)

fake.refuses["keep"] = "it is being upscaled now"
await model.move(movie, stays: false)
check("an action that fails says why and changes nothing", model.said?.text == "Example Movie can\u{2019}t move: it is being upscaled now" && model.said?.undo == nil && model.titles!.first { $0.id == movie.id }!.stays)
check("a path inside a title's folder finds it", model.title(in: movie.id + "/Example Movie.mkv")?.id == movie.id)
check("a folder that only begins the same doesn't", model.title(in: movie.id + " II") == nil)
```

- [ ] **Step 2: Add the suite and run it.** In `run.sh`, after `history`: `run library` with `library/main.swift`, `library/Fake.swift`, the sources the `automatic` suite takes, `Theme.swift`, `CategoryNames.swift` and `"$SRC"/library/*.swift`. Run `tools/tests/run.sh 2>&1 | sed -n '/= library =/,/= files =/p'`. Expected: BUILD FAILED, `cannot find type 'NasTitle'`.
- [ ] **Step 3: Implement** the three files. `titles(since:)` sends `If-None-Match` and gives nil for 304. A 404 takes the part out of `has`; any other failure changes nothing but `said`, and the same failure is said once until an answer comes. After every action the parts it touches are asked again.
- [ ] **Step 4: Run the suite.** Expected: every line PASS. Then `macapp/build.sh`, exit 0.
- [ ] **Step 5: Commit** `The app reads the NAS's titles, room, week and trash into one store`

---

### Task 3: The words, the look and the strip

**Files:**
- Create: `macapp/library/NasWords.swift`, `Look.swift`, `Posters.swift`, `tools/tests/library/draw/main.swift`, `draw.sh`, and the stubs for Tasks 4-9
- Modify: `macapp/Automatic.swift:1089-1111` (`AutoPane`), `:1152` (`count`), `macapp/AutomaticViews.swift:20-117` (strip and cover), `:171` (banners), `macapp/RootView.swift:339` (`filesChrome`; it owns the `NasModel`)

**Interfaces:**
- Consumes: Task 2
- Produces:

```swift
enum AutoPane: String { case library, departures, storage, activity, following }       // titles "Library", "Arrivals & Departures", "Storage", "Activity", "Following"

struct Mark: Equatable { let text: String, needsOwner: Bool }
enum NasWords {
    static func mark(_ t: NasTitle, line: NasLine?, stage: String, now: Date, calendar: Calendar) -> Mark
    static func day(_ iso: String, now: Date, calendar: Calendar) -> String            // "January 22", with the year when it isn't this one's or the next three months'
    static func bytes(_ n: Int64) -> String                                            // "43 GB", "1.4 TB"
    static func volume(_ path: String) -> String                                       // the last part
    static func leavingHeading(_ lines: [NasLine], stage: String, calendar: Calendar) -> String
    static func goalLine(_ v: NasVolume) -> (text: String, over: Bool)
    static func needed(_ v: NasVolume) -> Int64                                        // bytes that must leave to be at the goal, 0 when under it
}

struct PlainAction: View { init(_ title: String, busy: Bool = false, action: @escaping () -> Void) }
struct SolidButton: View { init(_ title: String, action: @escaping () -> Void) }
struct RuledRow<Content: View>: View
struct WordTabs<Value: Hashable>: View
struct NasDialog<Content: View>: View { init(_ label: String, width: CGFloat = 460, onClose: @escaping () -> Void, @ViewBuilder content: () -> Content) }
struct PosterView: View { init(_ t: NasTitle?, name: String, width: CGFloat?) }        // no picture: its name in the middle of a grey field
```

Values from the mockup, all in points: strip 35 high, entries 23 apart, 12 pt medium, 2 pt blue line under the chosen one; page padding 26 top, 24 sides; section heading 25 bold, with 14 under it and a rule; wall: columns of at least 120, 22 apart, rows 24 apart; poster 2:3, square corners; name 13 semibold, line under it 12; dialog radius 10, padding 22/24/20, heading 18 bold. Colours are `Theme`'s, so light mode follows by itself: chrome, surface, border, accent, blue, orange.

- [ ] **Step 1: Write the failing tests** for `NasWords`, with `now` = 2026-12-23 and a fixed calendar:

| Title, line, stage | `mark` |
|---|---|
| stays, no line | `Stays` |
| line `asked` | `Can it leave?`, needs the owner |
| line `listed`, stage ask | `Ready to leave`, needs the owner |
| line `listed`, stage auto, due 2026-12-27 | `Leaves on Sunday`, needs the owner |
| line `moving`, `agreed` or `going` | `Leaving now` |
| visits, keep `moved` until 2027-01-22 | `Here until January 22` |
| visits, keep `watching` until 2027-04-29 | `Stays until April 29, 2027` |
| visits, keep with no end | `Stays` |
| stays, keep `moved` | `Moving to Visiting` |
| visits, no keep, since 2026-12-21 | `Since December 21` |
| visits, no keep, since unknown | `Visiting` |

```swift
check("over the goal", NasWords.goalLine(volume(size: 1000, free: 60, goal: 90, episodes: 0)) == ("4 points over your goal", true))
check("one point", NasWords.goalLine(volume(size: 1000, free: 90, goal: 90, episodes: 0)) == ("1 point over your goal", true))
check("less than half a point is still over", NasWords.goalLine(volume(size: 1000, free: 98, goal: 90, episodes: 0)) == ("Just over your goal", true))
check("the coming month's episodes count", NasWords.needed(volume(size: 1000, free: 100, goal: 90, episodes: 30)) == 30)
check("episodes not counted yet are none", NasWords.needed(volume(size: 1000, free: 100, goal: 90, episodes: nil)) == 0)
check("room left", NasWords.goalLine(volume(size: 1_000_000_000_000, free: 500_000_000_000, goal: 90, episodes: 0)) == ("400 GB left before your goal", false))
check("one day for all of them", NasWords.leavingHeading([due("2026-12-27"), due("2026-12-27")], stage: "auto", calendar: cal) == "Leaving Sunday")
check("different days, or the owner is asked", [NasWords.leavingHeading([due("2026-12-27"), due("2026-12-28")], stage: "auto", calendar: cal), NasWords.leavingHeading([due("2026-12-27")], stage: "ask", calendar: cal)] == ["Leaving", "Leaving"])
```

- [ ] **Step 2: Run the suite.** Expected: BUILD FAILED, `cannot find 'NasWords'`.
- [ ] **Step 3: Implement** the words, then the look and the strip. The strip shows Files; then Library and Storage when `has` holds `.titles`, Arrivals & Departures when it holds `.week`; Activity; Following; and Pause at the right. The orange count on Arrivals & Departures is the lines that need the owner, the one on Activity what needs a person and an unseen message. The NAS's state moves from the strip to Activity (Task 8). Following shows `WordTabs` over today's three views. The banners keep their words and buttons but lose the tinted boxes: a line in the warning's colour, a plain action, a rule. `Posters` asks for 160, 320 or 640 by the pixels it fills, at most six at once, and keeps pictures in an `NSCache` by key and width.
- [ ] **Step 4: Write `draw.sh`**: it compiles `draw/*.swift` with the library's sources and the `Fake`, puts each page into an `NSHostingView` of 880 x 680 off screen, and writes `<page>-<light|dark>.png` into the folder it is given. No window is ordered in, and no bundle id is used, so no setting of the app is touched. Run `tools/tests/library/draw.sh "$TMPDIR/pages"`. Expected: `strip-light.png` and `strip-dark.png`.
- [ ] **Step 5: Look at both pictures** beside the mockup's strip. Run the suite and `macapp/build.sh`. Expected: PASS, exit 0.
- [ ] **Step 6: Commit** `Transfer's strip has the new pages, and Following keeps its three views`

---

### Task 4: Library

**Files:**
- Create: `macapp/library/LibraryView.swift`, `Creep.swift`
- Test: `tools/tests/library/LibraryTests.swift`, `draw/Library.swift`

**Interfaces:**
- Consumes: `NasModel`, `NasWords.mark`, `WordTabs`, `PosterView`
- Produces:

```swift
enum LibraryTab: String, CaseIterable { case all, staying, visiting, offloaded }
struct Shelf: Equatable { let films: [NasTitle], shows: [NasTitle] }
enum LibraryLists {
    static func shelf(_ all: [NasTitle], tab: LibraryTab, find: String) -> Shelf       // find: any part of the name, case and accents aside
    static func counts(_ all: [NasTitle], gone: Int) -> [LibraryTab: Int]
    static func takes(_ tab: LibraryTab, _ t: NasTitle) -> Bool                        // whether this word can take this title
}
struct Creep {                                                                         // near 34 points, wait 0.5 s
    mutating func mouse(_ p: CGPoint?, over frames: [String: CGRect], at time: TimeInterval) -> String?     // the title whose action is out
}
@MainActor final class TitleDrag: ObservableObject {
    @Published private(set) var held: NasTitle?
    init(pressed: @escaping () -> Bool)               // the app: NSEvent.pressedMouseButtons & 1 == 1
    func begin(_ t: NasTitle); func look()            // look() is called ten times a second while something is held
}
```

- [ ] **Step 1: Write the failing tests**

```swift
check("find ignores case and accents", LibraryLists.shelf(all, tab: .all, find: "CAFE").films.map(\.title) == ["Example Caf\u{E9}"])
check("staying takes what visits", LibraryLists.takes(.staying, visiting) && !LibraryLists.takes(.staying, staying))
check("visiting takes what stays, but not a film made here", LibraryLists.takes(.visiting, staying) && !LibraryLists.takes(.visiting, madeHere))
check("all and offloaded take nothing", !LibraryLists.takes(.all, visiting) && !LibraryLists.takes(.offloaded, visiting))

var c = Creep()
check("over a title it comes out", c.mouse(CGPoint(x: 50, y: 50), over: frames, at: 0) == "a")
check("34 points away it stays out", c.mouse(CGPoint(x: 100 + 34, y: 50), over: frames, at: 1) == "a")
check("farther away it waits half a second", c.mouse(CGPoint(x: 100 + 60, y: 50), over: frames, at: 1.4) == "a" && c.mouse(CGPoint(x: 160, y: 50), over: frames, at: 1.91) == nil)
check("another title takes over at once", c.mouse(CGPoint(x: 250, y: 50), over: frames, at: 2) == "b")

drag.begin(visiting); pressed = false; drag.look()
check("a drag that ends nowhere ends", drag.held == nil)
```

- [ ] **Step 2: Run the suite.** Expected: BUILD FAILED, `cannot find 'LibraryLists'`.
- [ ] **Step 3: Implement.** The page: the four words with their counts, Offloaded at 68% opacity, and "Find a title" at the right; one line under them; Movies, then TV Shows. A poster opens the title's page. Under it `mark`, but in Staying the year. "Move to Staying" or "Move to Visiting" comes out from under the text in 0.42 s and goes in 0.22 s; with Reduce Motion it fades. A dragged title turns the words that can take it blue, and the one under the pointer is filled. A title made here can't be dragged, has no move, and says on hover "You made this one, so it always stays". The line under the words is `model.said` with its Undo when there is one, else:
  - Staying: "They never leave without your yes. Drag one onto Visiting to let it leave."
  - Visiting: "Here for now: they can leave when Magnet needs the room. The ones you move here yourself stay for at least a month."
  - Offloaded: "What left the NAS, the newest first."

  Before the first complete list there is only "Reading the NAS…", without words, counts or search.

  Offloaded is a list: name and year, "Left December 13", why. No size, no picture, no action. Without `.departed` the word isn't there. Empty: "Nothing left yet."; Visiting, empty: "Nothing is visiting. Drag a title here from Staying to let it leave."; a search without a hit: "Nothing here has "xyz" in its name."
- [ ] **Step 4: Run the suite and `draw.sh`;** look at `library-all`, `library-staying`, `library-visiting`, `library-offloaded`, light and dark, beside the mockup. Expected: PASS.
- [ ] **Step 5: Commit** `Library: what stays, what visits and what left, moved by hand with Undo`

---

### Task 5: A title's page, and the Trash's question

**Files:**
- Create: `macapp/library/TitleView.swift`, `NasDialogs.swift`
- Modify: `NasModel.swift`
- Test: `tools/tests/library/TitleTests.swift`, `draw/Title.swift`

**Interfaces:**
- Consumes: Tasks 2-4; `POST /v1/trash` answers `state: "ask"` with `confirm` until the yes carries the same `confirm`
- Produces:

```swift
struct OffloadPlan: Equatable { var titles: [NasTitle], questions: [NasQuestion], lines: [NasLine]; var bytes: Int64 { get } }
// in the store since Task 2:
    @Published var open: (id: String, back: String)?                  // the title's page, and the word on its back link
    @Published var asking: NasAsk?                                    // the one dialog that is open
    func askTrash(_ titles: [NasTitle]) async                         // fetches every question, then opens the dialog
    func sayYes() async                                               // to exactly what the dialog shows

enum NasAsk { case offload(OffloadPlan), trash(OffloadPlan), delete(NasTrashed, NasQuestion), keep(NasTitle), room(NasVolume), choose(film: Bool, leave: Bool), message(NasMessage) }
enum Lever { case keep, stopKeeping, letGo, keepIt, takeOff, stop, again, episodes, trash }
struct Fact: Equatable { init(_ key: String, _ text: String, _ note: String, needsOwner: Bool = false, levers: [Lever] = []) }
extension NasWords {
    static func lead(_ p: NasPage) -> String
    static func facts(_ p: NasPage, line: NasLine?, stage: String, now: Date, calendar: Calendar) -> [Fact]     // Fact(key, text, note, needsOwner, levers)
    static func minds(_ t: NasTitle, _ q: NasQuestion) -> [String]
}
```

- [ ] **Step 1: Write the failing tests.** `facts(_:line:stage:)` is a helper that passes the suite's `now` and calendar.

```swift
check("a film", NasWords.lead(film) == "It\u{2019}s in Plex.")
check("a whole show", NasWords.lead(show(here: 20, of: 20)) == "All 20 episodes are in Plex.")
check("a show with gaps", NasWords.lead(show(here: 18, of: 20)) == "18 of 20 episodes are in Plex.")
check("what stays", facts(staying, line: nil, stage: "ask").first == Fact("Stays", "For good", "Nothing automatic takes it out", levers: [.stopKeeping]))
check("one made here", facts(made, line: nil, stage: "ask").first == Fact("Stays", "For good", "You made this one, so it always stays", levers: []))
check("one the owner moved", facts(moved, line: nil, stage: "ask").first == Fact("Visiting", "Until January 22 or longer", "You moved it here yourself", levers: [.keep]))
check("one that waits for the owner's yes", facts(finished, line: listed, stage: "ask").first == Fact("Leaves", "When you say yes", "You finished it in March", needsOwner: true, levers: [.keep]))
check("no word about coming back", !allWords.contains { $0.range(of: "come back|bring|link", options: [.regularExpression, .caseInsensitive]) != nil })

check("one in two folders", NasWords.minds(inTwoFolders, question).first == "It\u{2019}s in 2 folders, and every copy goes.")

await model.askTrash([movie])
fake.trashAnswers = [.ask(confirm: "two", bytes: 9)]
await model.sayYes()
check("a second question replaces the first", { if case .trash(let p)? = model.asking { return p.questions[0].confirm == "two" }; return false }())
check("the yes carried what the dialog showed", fake.calls.last == "trash in Example Movie one")
```

`allWords` is every text `NasWords` gives for the fixtures of this suite; each later task adds its own to it.

- [ ] **Step 2: Run the suite.** Expected: BUILD FAILED.
- [ ] **Step 3: Implement.** Page: the back link, poster 148 wide, the name at 34 bold, year and "Film" or "TV show", the lead; then ruled rows of label (160), text, levers: Stays, Visiting or Leaves; Space ("43 GB on Disk3"); Files ("Named and described", Do It Again); for a followed show Episodes ("New ones come in as they air", Episodes…, which opens today's page); Trash ("For one you don't want any more", "The Trash deletes it for good after 30 days", Move to Trash…). A move that Visionary or a second folder forbids shows the service's sentence in place of the lever. The question: "Move Example Movie to the Trash?", "It leaves Plex right away. Its files stay in the Trash for 30 days, then they're deleted for good.", "You keep this one." before it for one that stays, "You're still watching it." for `keep.why == "watching"`, "It's in 2 folders, and every copy goes." for one in two, then the service's warnings in orange, the row with its size, Cancel and Move to Trash. When `trash.off` says why nothing can go in, the Trash row shows that sentence and no lever.
- [ ] **Step 4: Run the suite and `draw.sh`;** look at `title-film`, `title-show`, `ask-trash`.
- [ ] **Step 5: Commit** `Every title has a page, and Move to Trash asks once with the exact files`

---

### Task 6: Arrivals & Departures

**Files:**
- Create: `macapp/library/DeparturesView.swift`
- Modify: `NasModel.swift`, `NasWords.swift`, `NasDialogs.swift`
- Test: `tools/tests/library/DeparturesTests.swift`, `draw/Departures.swift`

**Interfaces:**
- Consumes: `NasWeek`, `NasAsk.offload`, `weekDo`: `{"do":"add","folder"}`, `{"do":"yes","id","files"}`, `{"do":"off","id"}`, `{"do":"take_back","id"}`
- Produces: `NasModel.offloadAll() async` (every `listed` line whose title has no copy that stays, after the list was shown), `NasModel.setAsk(_ on: Bool) async` (stage `ask` or `auto`), `NasWords.zone(volumes:lines:) -> (head: String, sub: String, over: Bool)`, `NasWords.levers(_ line: NasLine, stays: Bool = false) -> [Lever]` (stays: the title has a copy in the owner's own folder)

- [ ] **Step 1: Write the failing tests**

```swift
check("listed by the AI: Keep", NasWords.levers(line("listed", by: "ai")) == [.keep])
check("put there by hand: off the list", NasWords.levers(line("listed", by: "you")) == [.takeOff])
check("a question about one that stays", NasWords.levers(line("asked", by: "ai")) == [.letGo, .keepIt])
check("listed, with a copy that stays: the owner's yes to that line", NasWords.levers(line("listed", by: "ai"), stays: true) == [.letGo, .keepIt])
check("agreed, not begun", NasWords.levers(line("agreed", by: "ai")) == [.stop])
check("begun", NasWords.levers(line("going", by: "ai")) == [])

fake.refuses["yes 2"] = "it is playing now"
await model.offloadAll()
check("one refusal doesn't stop the others and is named", fake.calls.filter { $0.hasPrefix("yes") } == ["yes 1", "yes 2", "yes 3"] && model.said?.text == "Example Show didn\u{2019}t leave: it is playing now")
check("a yes is for the files the list showed", fake.files["yes 1"] == lines[0].files)
check("neither a question about one that stays nor one with a copy that stays is in the big button", !fake.calls.contains("yes 9") && !fake.calls.contains("yes 8"))

check("enough", NasWords.zone(volumes: [over(by: 40)], lines: [leaves(50)]) == ("Disk2 is over your goal", "Offload this title and it\u{2019}s under it again", true))
check("not enough", NasWords.zone(volumes: [over(by: 40)], lines: [leaves(10)]).sub == "Offloading this title is still 30 GB short")
check("nothing to do", NasWords.zone(volumes: [under], lines: []) == ("Every volume is under its goal", "This month\u{2019}s new episodes are counted in", false))
```

- [ ] **Step 2: Run the suite.** Expected: BUILD FAILED.
- [ ] **Step 3: Implement.** Two parts, Movies and TV Shows, each with two groups:
  - "Moved to Visiting" (the wide one, posters in two rows of what the owner moved, `keep.why == "moved"`), "Here until January 22", Move to Staying; "Move a Movie…" opens the chooser of what stays. Empty: "Movies you move to Visiting show up here for a month."
  - `leavingHeading`, "Offload a Movie…" opens the chooser of what visits and puts the title on the list. A row: poster 42, name, size, why, what the service said about it in orange, its levers. "Can it leave?" with Let It Leave (which shows the files' size and asks, like every yes) and Keep It. Empty: "Nothing leaves right now. Movies Magnet wants to offload show up here first.", or with choosing off "Magnet won't offload anything by itself. Movies you choose to offload show up here."

  The zone at the bottom: `zone`; the switch "Ask me before offloading" when choosing is on and the limit is `auto`; the solid button "Offload 3 Titles" when lines are listed, else Make Room… when a volume is over (Task 7). The offload dialog lists every title with its size and says "They leave Plex now, wait in the Trash for 30 days, and are then deleted for good. That frees 120 GB once they're deleted." Turning Ask off asks nothing more, but says under the switch "Titles that visit leave by themselves, and the Trash deletes them for good 30 days later, even if you never looked. The ones that stay always need your yes."
- [ ] **Step 4: Run the suite and `draw.sh`;** look at `departures-ask`, `departures-auto`, `departures-empty`, `ask-offload`, `choose`.
- [ ] **Step 5: Commit** `Arrivals & Departures: what leaves, your yes to it, and what you moved`

---

### Task 7: Storage, and making room

**Files:**
- Create: `macapp/library/StorageView.swift`
- Modify: `NasModel.swift`, `NasWords.swift`, `NasDialogs.swift`
- Test: `tools/tests/library/StorageTests.swift`, `draw/Storage.swift`

**Interfaces:**
- Consumes: `NasVolume`, `NasTrash`, `AutoClient.seedboxSpace()`, `NasModel.askTrash` (Task 5), `NasTitle.last` (Task 1)
- Produces:

```swift
enum MakeRoom {
    static func visitors(_ all: [NasTitle], on v: NasVolume, lines: [NasLine]) -> [NasTitle]    // what is ready to leave first, what the owner moved last
    static func stayers(_ all: [NasTitle], on v: NasVolume) -> [NasTitle]       // longest without a play first, never played before all; never one made here or watched now
    static func ticked(_ visitors: [NasTitle], need: Int64, lines: [NasLine], stage: String) -> Set<String>     // never one that stays, nothing with choosing off
    static func raise(_ v: NasVolume, got: Int64) -> Int?                       // the goal that would do, nil above 95
    static func step(_ goal: Int, _ by: Int) -> Int                             // within 50 and 95
    static func lastRoom(keeping t: NasTitle, all: [NasTitle], volumes: [NasVolume]) -> (need: Int64, left: Int64)?     // nil: just keep it
}
```

- [ ] **Step 1: Write the failing tests**

```swift
check("never played, then the oldest play", MakeRoom.stayers(all, on: disk2).map(\.title) == ["Never", "Old", "Recent"])
check("not one made here, not one the owner watches", !MakeRoom.stayers(all, on: disk2).contains { $0.made || $0.keep?.why == "watching" })
check("only visitors are ticked, until it is enough", MakeRoom.ticked([v30, v20, v10], need: 40, lines: [], stage: "ask") == [v30.id, v20.id])
check("what the owner moved isn't ticked", !MakeRoom.ticked([moved], need: 40, lines: [], stage: "ask").contains(moved.id))
check("with choosing off nothing is ticked", MakeRoom.ticked([v30], need: 40, lines: [], stage: "off").isEmpty)
check("the goal that would do", MakeRoom.raise(volume(size: 1000, free: 60, goal: 90, episodes: 0), got: 0) == 94)
check("never above 95", MakeRoom.raise(volume(size: 1000, free: 30, goal: 90, episodes: 0), got: 0) == nil)
check("keeping the last visitor asks", MakeRoom.lastRoom(keeping: v30, all: [v30, stays], volumes: [over(by: 20)])! == (20, 0))
check("keeping one of several doesn't", MakeRoom.lastRoom(keeping: v10, all: [v10, v30], volumes: [over(by: 20)]) == nil)
check("a goal step is within 50 and 95", [MakeRoom.step(95, 1), MakeRoom.step(50, -1), MakeRoom.step(90, 1)] == [95, 50, 91])
```

- [ ] **Step 2: Run the suite.** Expected: BUILD FAILED.
- [ ] **Step 3: Implement.** The legend (Movies, TV shows, Everything else, Visiting, This month's new episodes); per volume its name, "94% full, 1.4 TB free, 48 GB of it for new episodes" (without the last part while `episodes` is nil), the bar in that order with the episodes hatched and the goal as a white line, `goalLine`, Make Room… when it is over, "Goal 90%" with its two steps (sent 0.6 s after the last click, and set back when the NAS refuses); the seedbox with its plan; the Trash when something is in it: name, "Deleted for good on January 22", size, Put Back, Delete Now…; an item that stopped shows its `why` in orange, one on its way "On its way" and no lever. Delete Now asks "Delete Example Movie for good?", "That frees 43 GB now, and it can't be undone."

  Make Room…: "Make room on Disk2" when the visitors can do it, else "Too much is staying"; Visiting, then Staying ("longest without a play first", five and Show All); a running total ("30 GB short", "That's enough"); Raise the Goal to N%; Not Now; and "Offload 3 Titles", which goes through `askTrash`, so the yes is to the exact files. Keep, from any page, opens "Keep Example Movie?" when `lastRoom` isn't nil: Cancel, Keep It and Make Room…, Keep It.
- [ ] **Step 4: Run the suite and `draw.sh`;** look at `storage`, `storage-trash`, `ask-room`, `ask-keep`, `ask-delete`.
- [ ] **Step 5: Commit** `Storage: what fills each volume, the goal, the Trash, and making room`

---

### Task 8: Activity, and the AI's message

**Files:**
- Create: `macapp/library/ActivityView.swift`
- Modify: `macapp/AutomaticViews.swift` (its Activity views go; `AutoChip` stays), `NasModel.swift`, `NasDialogs.swift`
- Test: `tools/tests/library/ActivityTests.swift`, `draw/Activity.swift`

**Interfaces:**
- Consumes: `AutoActivity` (`text`, `date`, `category`), `AutoHealth`, `NasDecider`, `NasWriting`, `messageDo`: `{"do":"seen"|"close","id"}`, `{"do":"answer","id","answer"}`, `{"do":"now"}`
- Produces:

```swift
struct NextJob: Equatable { init(_ when: String, _ what: String, lever: NextLever?) }      // NextLever: runRows, runChoose, runMessage
struct DayStory: Equatable, Identifiable { let id: String, name: String, seriesId: Int?, titleID: String?, lines: [DayLine] }                 // DayLine: time, text
enum ActivityDays {
    static func days(_ events: [AutoActivity], titles: [NasTitle], calendar: Calendar) -> [(day: String, stories: [DayStory])]      // the newest first
    static func name(_ message: String, titles: [NasTitle]) -> (name: String, rest: String)?
    static func next(_ d: NasDecider?, _ w: NasWriting?, _ trash: NasTrash?, paused: Bool, now: Date, calendar: Calendar) -> [NextJob]
}
```

- [ ] **Step 1: Write the failing tests**

```swift
check("the longest known title wins", ActivityDays.name("Example Show: The Second Part: kept", titles: both)! == ("Example Show: The Second Part", "kept"))
check("an unknown name is up to the first colon", ActivityDays.name("Other Movie: put back", titles: both)! == ("Other Movie", "put back"))
check("a day is the owner's day, not UTC's", ActivityDays.days([event("2026-12-23T01:30:00Z")], titles: [], calendar: newYork)[0].day == "Tuesday")
check("what belongs together is one story", ActivityDays.days(threeOfOneEpisode, titles: [], calendar: cal)[0].stories.count == 1)
check("only what is on is in Next", ActivityDays.next(allOff, nil, nil, paused: false, now: now, calendar: cal).isEmpty)
check("the next to be deleted", ActivityDays.next(nil, nil, trash(until: "2027-01-22"), paused: false, now: now, calendar: cal)[0] == NextJob("January 22", "Deletes Example Movie from the Trash for good", lever: nil))
check("a message opens once, and not over another dialog", model.asking == nil)      // with .trash open first, then closed: .message
check("closing it says so to the NAS", fake.calls.last == "message close 4")
```

- [ ] **Step 2: Run the suite.** Expected: BUILD FAILED.
- [ ] **Step 3: Implement.** Next: "Orders your rows in Plex", "Chooses what may leave", "Writes to you when something stands out", each with its time and Run Now, and the Trash's next one. Done: today's filter as `WordTabs`, then the days; a followed show's name opens today's page, a title's name its page. Connections: Sonarr, Seedbox and the NAS in the words of today's strip, and the AI with AI Settings…. The message: "Your AI writes" over its title, its text as plain text only (no link is made clickable), up to three posters, its two answers, X. It opens by itself once, on Transfer, when no other dialog is open, and is then marked seen; until it is answered or closed it is the first line of Done, "Your AI wrote to you", which opens it again.
- [ ] **Step 4: Run the suite and `draw.sh`;** look at `activity`, `ask-message`.
- [ ] **Step 5: Commit** `Activity: what runs next, what happened by day, and the AI's message`

---

### Task 9: Settings > AI

**Files:**
- Create: `macapp/library/AISettings.swift`
- Modify: `macapp/RootView.swift:806` (`SettingsTab.ai`, title "AI", symbol `brain`, after Automatic; only when the NAS answers `/v1/decider`), `NasClient.swift` (connect, disconnect, test, key, words)
- Test: `tools/tests/library/AISettingsTests.swift`, `draw/AISettings.swift`

**Interfaces:**
- Consumes: `Tailnet.isTailnetHost` (`macapp/Tailnet.swift`)
- Produces: `enum AIStage { static func written(on: Bool, ask: Bool, limit: String) -> String; static func shown(limit: String) -> Bool }` (never above `limit`), `enum AIKey { static func may(go base: URL) -> Bool }` and `struct AIForm { enum Service { case own, claude, deepseek, other }; var service, address, model, key, tokens: Int; var body: [String: Any] { get }; var missing: String? { get }; static func tasteNote(home: Bool) -> String? }`

- [ ] **Step 1: Write the failing tests**

```swift
check("Claude has its own way of asking", AIForm(.claude, model: "m", tokens: 2_000_000).body["style"] as? String == "claude")
check("your own computer needs no limit", AIForm(.own, address: "http://ai.local:11434", model: "m").missing == nil)
check("another service does", AIForm(.other, address: "https://ai.example.com/v1", model: "m").missing == "Set a monthly limit first")
check("a company's AI is only connected after the owner's yes", fake.connects.map { $0["agreed"] as? Bool } == [nil, true])
check("the key is in no answer, line or error", !allTexts.contains("sk-made-up"))
check("the owner's lines go to a company, and it says so", AIForm.tasteNote(home: false) == "These lines go to the company that runs your AI." && AIForm.tasteNote(home: true) == nil)
check("where choosing is off on the NAS there is no switch", !AIStage.shown(limit: "off") && AIStage.shown(limit: "paper"))
check("the key goes only over Tailscale or https", AIKey.may(go: URL(string: "https://nas.example.com")!) && AIKey.may(go: URL(string: "http://[fd7a:115c:a1e0::1]:8000")!) && !AIKey.may(go: URL(string: "http://nas.local:8000")!))
await keyForm.save("sk-made-up", to: plainHTTP)
check("else nothing is sent, and it says why", fake.calls.isEmpty && keyForm.said == "The key isn\u{2019}t sent: Magnet reaches your NAS without Tailscale or https.")
check("switched on where the NAS only practises", AIStage.written(on: true, ask: true, limit: "paper") == "paper")
check("switched on", AIStage.written(on: true, ask: true, limit: "auto") == "ask" && AIStage.written(on: true, ask: false, limit: "auto") == "auto")
```

- [ ] **Step 2: Run the suite.** Expected: BUILD FAILED.
- [ ] **Step 3: Implement**, in the form style of the other tabs. Service (Your own computer, Claude, DeepSeek, Another service), Address (not for Claude and DeepSeek), API key (a secure field, emptied as soon as it is sent, whatever the answer; "Saved" after that; the request follows no redirect, and the key is in no error text), Model, Connect; Connection with what the last test said, and Test; Monthly limit in tokens and what is used of it. Where the service answers with its sentence about a company's AI, that sentence is shown with Cancel and Agree and Connect. What it does: "Choose what may leave", under it "Ask me before offloading" ("Titles in Staying always need your yes, even with this off"), "Order the Recommended rows in Plex" as a state only while the service has no switch for it, "Write to me" ("At most once a week, in its own words. A message can't change anything by itself"). At limit `off` neither is shown. At limit `paper` the first one says "It only practises for now: it lists what it would pick, and nothing leaves." and the second isn't shown. Then "Staying is read-only for it. It knows what's in there and can't change a thing.", About your taste (with "These lines go to the company that runs your AI." under it when the connection isn't at home; R9), and under Film and show data the notice "Information courtesy of IMDb (https://www.imdb.com). Used with permission."
- [ ] **Step 4: Run the suite and `draw.sh`;** look at `settings-ai-own`, `settings-ai-company`.
- [ ] **Step 5: Commit** `Settings has a page for the AI`

---

### Task 10: Files' NAS buttons

**Owner:** Magnet: Files

**Files:**
- Modify: `macapp/shuttle/FileTable.swift:477-560`, `macapp/shuttle/ShuttleView.swift:955` (`recategorize`) and the Move… sheet's target, `macapp/shuttle/FileTags.swift`, `macapp/FilesLibrary.swift`; `macapp/RootView.swift` (fills the hook; App & releases)
- Test: `tools/tests/files/main.swift`

**Interfaces:**
- Consumes: `NasModel.title(in:)`, `NasModel.move(_:stays:)`, `NasModel.open`
- Produces, in `FilesHooks`:

```swift
struct NasEntry { let id: String, film: Bool, stays: Bool, made: Bool }
static var nasTitle: ((String) -> NasEntry?)?                       // a path on the NAS -> its title
static var showNasTitle: ((String) -> Void)?
static var keepNasTitle: ((String, Bool) async -> String?)?         // nil: done; else why not
```

  and in `FileTags`: `enum Way: Equatable { case keep(Bool), relay }`, `static func way(for e: Entry, to c: Category, hook: ((String) -> NasEntry?)? = FilesHooks.nasTitle) -> Way`, `static func pageLabel(film: Bool) -> String`

- [ ] **Step 1: Write the failing tests**

```swift
check("a title's folder moves by Keep, not by the relay", FileTags.way(for: titleFolder, to: staying) == .keep(true))
check("into Visiting is Stop Keeping", FileTags.way(for: titleFolder, to: visiting) == .keep(false))
check("a season inside a title's folder is moved as before", FileTags.way(for: seasonFolder, to: staying) == .relay)
check("a film's folder into TV is moved as before", FileTags.way(for: titleFolder, to: tv) == .relay)
check("without the hook everything is as before", FileTags.way(for: titleFolder, to: staying, hook: nil) == .relay)
check("the page's name", FileTags.pageLabel(film: true) == "Show Movie Page" && FileTags.pageLabel(film: false) == "Show Page")
```

- [ ] **Step 2: Run** `tools/tests/run.sh 2>&1 | sed -n '/= files =/,/= proxy discipline =/p'`. Expected: BUILD FAILED, no member `way`.
- [ ] **Step 3: Implement.** `way` says keep only when the entry is exactly a title's folder and the target is the other home of the same kind on the same volume; Category and Move… both ask it. The question before the move says "It stays for good from then on." or "From then on it's visiting, for at least a month." Show Movie Page or Show Page opens the title's page with "Files" on its back link; for a followed show without an entry in the store, Show Page opens today's page as now.
- [ ] **Step 4: Run the Files suite and `macapp/build.sh`.** Expected: PASS, exit 0.
- [ ] **Step 5: Commit** `Files: a title's page, and Staying or Visiting from the Category menu`

---

### Task 11: The whole of it, on the real NAS

**Files:**
- Modify: `README.md` (the table of Transfer's pages, Settings > AI, what the Trash does), `docs/superpowers/plans/2026-12-23-nas-screens.md` (what turned out otherwise)

- [ ] **Step 1: Every word once more.** The test `no word about coming back` runs over the texts of all pages and dialogs. Then `grep -rniE "come back|bring back|magnet link|incoming|not available" macapp/library`. Expected: nothing.
- [ ] **Step 2: Full suite** through the lock. Expected: `ALL SUITES PASS`.
- [ ] **Step 3: Automatic sets `TITLES=true`** after telling NAS & Plex. A program made from the library's sources reads every route once with GET and prints how many titles, volumes, lines and pictures decoded, no names. Expected: no decoding error, and no "need to refresh" from the NAS service in Plex's log for ten minutes; otherwise TITLES goes off again and the hub is told. Automatic looks at the service's memory meanwhile (256 MB for all of it, 91 in use on 2026-12-23).
- [ ] **Step 4: Draw the pages from the real answers** into the scratch folder, never into the repo, and look at them for what made-up titles don't show: long names, titles without a picture, a volume that is away. Actions are only tried on the stand-in: no move, no Trash, no goal and no switch on the real NAS without the owner's yes.
- [ ] **Step 5: `TRASH=true` for good**, set by Automatic when the hub says so (R7). `GET /v1/trash` then has `off: ""`. Until then the pages show nothing that lets a title leave.
- [ ] **Step 6: One fresh reviewer** reads the branch with this plan, the mockup and Review Focus.
- [ ] **Step 7: Commit** `README: the new pages in Transfer`; push after the hub's go. The install and the release wait for the owner's own yes.

## How the spec is covered

| Asked for | Where |
|---|---|
| Library with All, Staying, Visiting, and Offloaded as a plain list | Task 4, S3 |
| Move to Staying, Move to Visiting, Keep, Stop Keeping, Undo | Tasks 2, 4, 5, S4 |
| Storage, the goal for each volume | Task 7 |
| Arrivals & Departures with departures and the owner's own moves | Task 6, S1, S4 |
| What may leave, and the owner's yes to it | Tasks 6, 7, S1 |
| Off, ask, auto, and "Ask me before offloading" | Tasks 6, 9, S2 |
| The AI's two rows and its message | Tasks 8, 9, S5 |
| Activity | Task 8, S5, S6 |
| The Files tab's NAS buttons | Task 10 |
| The Trash, with Put Back and Delete Now | Tasks 5, 7, S9 |
| The owner's rules on buttons, hover, drag, wrapping names, the X on every dialog | Global Constraints, Tasks 3, 4 |
