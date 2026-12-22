# .nfo W3: Files notes, the rename switch, the MCP tool and release 1.4.0: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Each task names its owner chat; a chat executes only its own tasks.

**Goal:** Magnet's NAS service learns about every NAS change the relay cannot see (Files renames, moves, deletes and Mac uploads), Files carries a movie folder's `movie.nfo` when it gives the folder the Movies category, and the owner gets the "Rename files to match the .nfo" switch, the read-only MCP tool `magnet_nfo_weak` and release 1.4.0.

**Architecture:** The NAS service is the only .nfo writer, and it already watches the relay's finished jobs, so the Mac app sends notes only for what happens outside a job. Notes are built by pure functions in a new `macapp/shuttle/NfoNotes.swift`, at three chokepoints (`RelayBackend` rename/move/delete, the Mac upload's finish, `Store.send`) plus one bypass (`ShuttleView.swift:1532`). A batching queue sends them to `POST /v1/nfo/notes` through a `FilesHooks` closure, so Files never depends on Automatic. The Settings switch and the MCP tool are thin clients of `GET/PUT /v1/nfo/settings` and `GET /v1/nfo/weak`.

**Tech Stack:** Swift 6 toolchain, SwiftUI + AppKit, macOS 14 target; tests are plain `swiftc` executables run by `tools/tests/run.sh`. The MCP server is Python 3 with the `mcp` 2.x package.

**Spec:** the approved design (`design.md`, sections 6 and 13) and the master plan (`2026-12-21-nfo-master-plan.md`: I3, Workstreams W3, Order and gates). Both are in the owner's private project notes, outside this repo; the hub has them. This plan uses I3's names exactly.

## Owners

| Tasks | Owner chat | Files it touches |
|---|---|---|
| 1-5, 10-12 | Magnet: Files | `macapp/shuttle/*`, `macapp/FilesLibrary.swift`, `tools/tests/files/main.swift`; in `macapp/Automatic.swift` only `AutoPlacement` (Task 4, Automatic's OK) |
| 6-9 | Magnet: App & releases | `macapp/Automatic.swift`, `macapp/RootView.swift`, `mcp/magnet_mcp.py`, `tools/tests/automatic/main.swift`, `tools/tests/mcp/check.py`, `macapp/build.sh`, `README.md` |

Confirmed by App & releases on 2026-12-21, with its own tasks' details.

Order: 1, then 2-5 in any order (Files). 6 after 1 (it fills the hook Task 1 declares). App builds 6-8 against a stub of I3 (hub, 2026-12-21), then checks them against W1's endpoints once those are merged; W3 can build before W1 deploys. 10 and 11 (Files) were added after approval and need nothing from 6-9. 1.4.0 also waits for W7 (the owner: "go with the organizer"), whose review sheet is Task 11. One install for all of W3, Files' and App's together, after Tasks 1-8, via the hub's install tool. 9 is last.

## Global Constraints

- Public repo: no usernames or names that identify the owner, no tailnet IPs, no `*.ts.net` hosts, no NAS volume names, no real library titles. Tests use made-up volumes (Media / Disk2 / Disk3) and made-up titles. `tools/tests/run.sh` (hygiene included) passes before every push.
- Git: commit your own files by explicit path, `git commit -m "..." -- <paths>` (the hub README's rule since 2026-12-21: `git add X && git commit` takes the whole shared index); `git add` only a new file, first; never `git add -A`; `git pull --rebase --autostash` before push; commit trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- No emojis anywhere (code, README, UI, commits). Icons are SF Symbols or SVG.
- `.nfo` file names: `movie.nfo` (one per movie folder) and `tvshow.nfo` (one per show folder). Release scene .nfo files are never touched.
- UI is only what the owner named: the Settings switch "Rename files to match the .nfo" (Settings > Automatic; hidden on an older NAS). No left accent bars; tint plus type colour only. Notes themselves have no UI: no toast, badge or log line.
- Installs only via the hub's install tool, never `/Applications`. Never edit `~/qbittorrent-app` or `~/shuttle-app` (the relay). Only the Automatic chat deploys `nas/automatic`.
- `macapp/Automatic.swift` is the Automatic area's Mac file: tell Magnet: Automatic before committing an edit to it.
- A needed change to an interface (an I3 name, a JSON key) goes to the hub first.
- Notes are fire-and-forget: a note never delays, fails or changes the file operation it describes, and goes only for NAS paths (`/queue/...`), never the seedbox or the Mac.
- A new file in `macapp/shuttle/` needs no build.sh or run.sh change: both glob `shuttle/*.swift`.
- Suite commands, used below:
  - Files: `tools/tests/run.sh 2>&1 | sed -n '/= files =/,/= proxy discipline =/p'`
  - Automatic (Swift): `tools/tests/run.sh 2>&1 | sed -n '/= automatic =/,/= tailnet =/p'`
  - MCP: `python3 tools/tests/mcp/check.py`
  - App build: `macapp/build.sh` (exit 0)

## Review Focus

The master plan's Review Focus names no W3 test. These five are W3's:

1. A Mac upload of a folder carrying an old `movie.nfo` overwriting the service's newer one on the NAS: the existing file is kept. Test: Task 3 `an existing movie.nfo is not uploaded over`.
2. A bulk rename of hundreds of items turning into hundreds of service calls: one call per debounce window, at most 500 notes a call. Test: Task 1 `twenty adds inside the debounce make one call`, `1,200 notes go as three calls`.
3. An older NAS (404) answering every note: one call, then nothing for the rest of the launch, and nothing shown. Test: Task 1 `an older NAS turns notes off for the launch`.
4. A rename while the copy is still running (relay answers 202, deferred) sending `moved` for a file that is not there yet: nothing is sent, the service sees the job end under its new name. Test: Task 2 `a deferred rename notes nothing`; Task 8 `test_bypass_note_shapes` (its deferred case).
5. Names with `& < > " '`, unicode and slashes reaching the service intact. Test: Task 1 `names with & < > " ' and unicode round-trip`.

## How each spec fix is covered

| The spec's fix | Where |
|---|---|
| A loose file's move | Task 2: `moved` from `RelayBackend.move`; the service updates both folders' .nfo. Across volumes the mover's own hook covers it (W1). |
| The category tag | Task 4: a folder holding `movie.nfo` moves whole. TV: Automatic's `place` decides; Files never moves a `tvshow.nfo`. |
| Keep Both | NAS-side: Files sends `NASReplacement(mode: "beside")` and the sorter pools the film (W1). No Files change. |
| Drag between panes | A copy, so a relay job, which the service watches. A drop inside one pane is a move: Task 2. |
| Renames (one, bulk, the seedbox rename-copy) | Task 2, including the bypass at `ShuttleView.swift:1532`. |
| Deletes | Task 2: `removed` from `RelayBackend.delete`. |
| Mac uploads | Task 3: `arrived{via:"mac"}`. |
| Which torrent a copy came from | Task 5: `expect` at enqueue. |
| MCP file tools | Task 8. |

---

### Task 1: The note model and the batching queue

**Owner:** Magnet: Files

**Files:**
- Create: `macapp/shuttle/NfoNotes.swift`
- Modify: `macapp/shuttle/ShuttleView.swift:2012-2017` (`FilesHooks` gains `nfoNotes`)
- Test: `tools/tests/files/main.swift` (a new section at the end)

**Interfaces:**
- Produces:
```swift
enum NfoNote: Equatable {
    case moved(from: String, to: String, isDir: Bool, replaced: Bool)
    case arrived(path: String, isDir: Bool)                  // always via "mac"
    case removed(path: String)
    case expect(src: String, destDir: String, destName: String, hash: String)
    var json: [String: Any] { get }                          // the I3 object, below
}

enum NfoNotes {
    static let names: Set<String> = ["movie.nfo", "tvshow.nfo"]
    static func isMagnetNfo(_ name: String) -> Bool          // exact name, any case
    static let olderNAS = "no such endpoint"                 // a service without the route answers this, with 404;
                                                             // W1 Task 11 answers the same for /v1/nfo/* when NFO_WRITE is off or the volumes are not mounted (Automatic, 2026-12-21)
}

// FilesHooks, beside copyWhenDone. Set at launch by Task 6; nil = no Automatic. Returns "queued".
@MainActor static var nfoNotes: (([NfoNote]) async throws -> Int)?

@MainActor final class NfoNoteQueue {
    static let shared = NfoNoteQueue()
    init(debounce: TimeInterval = 1.0, retryAfter: TimeInterval = 5.0, chunk: Int = 500,
         send: @escaping @MainActor ([NfoNote]) async throws -> Int? = { try await FilesHooks.nfoNotes?($0) })
    func add(_ notes: [NfoNote])
    private(set) var off: Bool
}
```
- `json`, one object per note, tagged by `"op"` (W1 reads the same key). Task 6 posts `{"notes": [json...]}`:
  - `{"op":"moved","from":F,"to":T,"is_dir":B}`, plus `"replaced":true` only when it replaced something
  - `{"op":"arrived","path":P,"is_dir":B,"via":"mac"}`
  - `{"op":"removed","path":P}`
  - `{"op":"expect","src":S,"dest_dir":D,"dest_name":N,"hash":H}`
- Queue rules:
  - `add` ignores an empty list, and everything once `off`.
  - The first `add` into an empty queue starts one timer of `debounce`. When it fires, everything pending goes out in order, `chunk` notes per call.
  - `send` returning nil (no hook) drops the notes silently. A number: done.
  - An error whose `localizedDescription` is `NfoNotes.olderNAS`: `off = true` for the launch, pending dropped. Every service deployed before W1 answers an unknown route with 404 `{"error": "no such endpoint"}` (since its first version), and AutoClient surfaces that text as the error's message, so no status code is needed.
  - Any other error: that chunk is sent once more after `retryAfter`; a second failure drops it, and `off` stays false.

- [ ] **Step 1: Write the failing tests.** Compare `json` as `NSDictionary`. The queue tests use a recording `send` closure, `debounce: 0.05`, `retryAfter: 0.05`, and the suite's async pattern (`MainActor.assumeIsolated { Task { @MainActor in ... } }` plus a `RunLoop` spin with a deadline, as at `main.swift:379-429`).

```swift
let p = "/queue/Media/Movies/Film (2020)"
// "a note's JSON is the I3 shape"
NfoNote.moved(from: p, to: p + " x", isDir: true, replaced: false).json as NSDictionary
    == ["op": "moved", "from": p, "to": p + " x", "is_dir": true] as NSDictionary
NfoNote.arrived(path: p, isDir: false).json as NSDictionary
    == ["op": "arrived", "path": p, "is_dir": false, "via": "mac"] as NSDictionary
NfoNote.removed(path: p).json as NSDictionary == ["op": "removed", "path": p] as NSDictionary
NfoNote.expect(src: "/seedbox/downloads/Movies/F", destDir: "/queue/Media/Movies", destName: "F",
               hash: String(repeating: "a", count: 40)).json as NSDictionary
    == ["op": "expect", "src": "/seedbox/downloads/Movies/F", "dest_dir": "/queue/Media/Movies",
        "dest_name": "F", "hash": String(repeating: "a", count: 40)] as NSDictionary
// "moved says replaced only when it replaced something"
NfoNote.moved(from: p, to: p, isDir: false, replaced: true).json["replaced"] as? Bool == true
// "names with & < > \" ' and unicode round-trip": JSONSerialization of ["notes": [json]], decoded again
let odd = "/queue/Disk2/Movies/Cat & Mouse <\"Cut\"> 'A' \u{00C4}\u{65E5} (2020)"
roundTrip(NfoNote.removed(path: odd))["path"] as? String == odd
// "isMagnetNfo is the exact name in any case"
isMagnetNfo("Movie.NFO") && isMagnetNfo("tvshow.nfo")
    && !isMagnetNfo("Film (2020).nfo") && !isMagnetNfo("movie.nfo.bak")
// "twenty adds inside the debounce make one call": 20 x add([.removed(...)]) -> calls == 1, 20 notes in it
// "1,200 notes go as three calls": one add of 1,200 -> note counts per call == [500, 500, 200]
// "an older NAS turns notes off for the launch": send throws a LocalizedError "no such endpoint";
//     add again -> calls == 1, off == true
// "a failure is retried once, then dropped": send throws "The NAS did not answer in time." always
//     -> calls == 2; a later add sends again (calls == 3), off == false
// "no hook drops notes without a call": send returns nil -> no crash, off == false
```

- [ ] **Step 2: Run the Files suite.** Expected: BUILD FAILED, `cannot find 'NfoNote' in scope`.
- [ ] **Step 3: Implement** the types above in `NfoNotes.swift` and the hook in `FilesHooks`. The timer is a `Task` sleeping `debounce`, held so a second `add` does not start another.
- [ ] **Step 4: Run the Files suite.** Expected: every check PASS, including the existing ones.
- [ ] **Step 5: Commit.**
```bash
git add macapp/shuttle/NfoNotes.swift   # new file: tracked first
git commit -m "Files: the .nfo note model and its batching queue" -- macapp/shuttle/NfoNotes.swift macapp/shuttle/ShuttleView.swift tools/tests/files/main.swift
```

---

### Task 2: Notes from NAS renames, moves and deletes

**Owner:** Magnet: Files

**Files:**
- Modify: `macapp/shuttle/Backend.swift:58,60` (protocol), `:150-158` (`RelayBackend` rename, delete, move)
- Modify: `macapp/shuttle/LocalBackend.swift:175,210` (take `isDir`, ignore it)
- Modify: `macapp/shuttle/BulkRename.swift:89-92` (`BulkRenameStep` gains `isDir`), `:154`
- Modify: `macapp/shuttle/Store.swift:169-170` (`rename` gains `isDir`), `:202` (passes `step.isDir`)
- Modify: `macapp/shuttle/ShuttleView.swift:310` (`entry.isDir`), `:1020` (`m.entry.isDir`), `relocate` at `:1430` (gains `isDir`, from `moveEach`'s `item` and `resolveMoveClash`'s `clash.item`), `:1532` (the bypass)
- Modify: `macapp/shuttle/NfoNotes.swift` (the builders)
- Test: `tools/tests/files/main.swift`

**Interfaces:**
- Consumes: `NfoNote`, `NfoNoteQueue.shared.add` (Task 1).
- Produces:
```swift
// FileBackend (and both conformers)
func rename(path: String, newName: String, isDir: Bool) async -> RenameResult
func move(_ path: String, into destDir: String, newName: String?, overwrite: Bool, isDir: Bool) async -> MoveOutcome
// Store
func rename(on backend: FileBackend, path: String, newName: String, isDir: Bool) async -> Bool
// BulkRename.swift
struct BulkRenameStep: Equatable { let path: String; let newName: String; let isDir: Bool }
// NfoNotes
static func forRename(kind: BackendKind, path: String, isDir: Bool, result: RenameResult) -> [NfoNote]
static func forMove(kind: BackendKind, path: String, into destDir: String, newName: String?,
                    overwrite: Bool, isDir: Bool, result: MoveOutcome) -> [NfoNote]
static func forDelete(kind: BackendKind, path: String, result: ActionResult) -> [NfoNote]
```
- Rules:
  - Every builder returns `[]` unless `kind == .nas`.
  - Rename: only `.renamed(n)` gives `moved(from: path, to: <parent of path>/n, isDir, replaced: false)`. `.deferred` gives nothing: the relay rewrites the running job's `dest_name`, and the service sees the job end under it.
  - Move: only `.moved` gives `moved(from: path, to: destDir/(newName ?? last component of path), isDir, replaced: overwrite)`.
  - Delete: only `.ok` gives `removed(path)`.
  - `RelayBackend` calls the api, adds the builder's notes to `NfoNoteQueue.shared`, and returns the api's result unchanged.
  - The bypass at `:1532` keeps `store.api.rename` (that pane may be any backend) and adds `NfoNotes.forRename(kind: dest.kind, path: landed, isDir: entry.isDir, result:)` after it.
  - `store.moveAcross` and `store.copyAcross` send nothing: the NAS mover's hook covers them (W1).

- [ ] **Step 1: Write the failing tests.**
```swift
let dir = "/queue/Media/Movies"
// "a NAS rename notes the move"
forRename(kind: .nas, path: dir + "/Old (2020)", isDir: true, result: .renamed("New (2020)"))
    == [.moved(from: dir + "/Old (2020)", to: dir + "/New (2020)", isDir: true, replaced: false)]
// "a deferred rename notes nothing"
forRename(kind: .nas, path: dir + "/Old (2020)", isDir: true, result: .deferred("Will arrive as New")) == []
// "seedbox and Mac renames note nothing"
forRename(kind: .seedbox, path: "/seedbox/downloads/a", isDir: false, result: .renamed("b")) == []
forRename(kind: .mac, path: "/tmp/a", isDir: false, result: .renamed("b")) == []
// "a refused rename notes nothing"
forRename(kind: .nas, path: dir + "/a", isDir: false, result: .refused("no")) == []
// "a move notes from and to, with the new name when given"
forMove(kind: .nas, path: "/queue/Media/In/Film.mkv", into: dir + "/Film (2020)", newName: nil,
        overwrite: false, isDir: false, result: .moved(dir + "/Film (2020)"))
    == [.moved(from: "/queue/Media/In/Film.mkv", to: dir + "/Film (2020)/Film.mkv", isDir: false, replaced: false)]
forMove(kind: .nas, path: "/queue/Media/In/Film.mkv", into: dir, newName: "Film (2020).mkv",
        overwrite: false, isDir: false, result: .moved(dir)).first
    == .moved(from: "/queue/Media/In/Film.mkv", to: dir + "/Film (2020).mkv", isDir: false, replaced: false)
// "a replacing move says so": overwrite: true -> replaced: true
// "a clash notes nothing": result .clash(name: "x", existing: "y") -> []
// "a NAS delete notes the removal"
forDelete(kind: .nas, path: dir + "/x", result: .ok("Deleted")) == [.removed(path: dir + "/x")]
forDelete(kind: .nas, path: dir + "/x", result: .refused("no")) == []
// "bulk rename steps carry isDir": var s = BulkRenameSpec(); s.find = "Old"; s.replace = "New"
BulkRenamePlan.make(items: [folder "Old A" (isDir), file "Old b.mkv"], spec: s, existingNames: [])
    .steps.map(\.isDir) == [true, false]
```
- [ ] **Step 2: Run the Files suite.** Expected: BUILD FAILED (`forRename` and the `isDir` labels do not exist).
- [ ] **Step 3: Implement** the signatures and rules above, and pass `isDir` at every call site listed in Files.
- [ ] **Step 4: Run the Files suite, then `macapp/build.sh`.** Expected: every check PASS; the build exits 0 (it catches a call site the suite does not compile).
- [ ] **Step 5: Commit.**
```bash
git commit -m "Files: tell the NAS service about renames, moves and deletes" -- macapp/shuttle/Backend.swift macapp/shuttle/LocalBackend.swift macapp/shuttle/BulkRename.swift macapp/shuttle/Store.swift macapp/shuttle/ShuttleView.swift macapp/shuttle/NfoNotes.swift tools/tests/files/main.swift
```

---

### Task 3: Mac uploads: the arrival note, and the service's .nfo kept

**Owner:** Magnet: Files

**Files:**
- Modify: `macapp/shuttle/LocalTransfers.swift:214-251` (`runUpload`)
- Modify: `macapp/shuttle/NfoNotes.swift`
- Test: `tools/tests/files/main.swift`

**Interfaces:**
- Consumes: `NfoNote.arrived`, `NfoNotes.isMagnetNfo`, `NfoNoteQueue.shared` (Task 1).
- Produces:
```swift
static func forUpload(dest: String, isDir: Bool) -> [NfoNote]            // [] unless dest is under /queue/
static func uploadSkips(name: String, dest: String, remoteExists: Bool?) -> Bool
```
- Rules:
  - `uploadSkips` is true only when `isMagnetNfo(name)`, `dest` is under `/queue/`, and `remoteExists` is true or nil (nil = the stat was unreachable; keep the NAS copy when unsure).
  - In `runUpload`'s loop, for a file whose name `isMagnetNfo` and whose remote is under `/queue/`, ask the relay first. When `uploadSkips`, count its bytes as done and go on to the next file without sending it.
  - Since the review (2026-12-21): the question is `RelayAPI.exists(_:) -> Bool?`, by answer code only (`existence(code:)`: 200 true, 404 false, anything else nil), through `RelayAPI.statPath`, which escapes strictly as uploads do (`.urlQueryAllowed` left & + = ; for the relay to split on). It asks for every path in `NfoNotes.nfoPaths(remote)` (as named, and by its own lowercase name: the NAS's disks care about case) and combines them with `NfoNotes.anyExists`. Tests: `a stat asks about the whole path, & + = ; # included`, `only the relay's 404 means the .nfo is not there`, `a Magnet .nfo in other letters is also checked by its own name`, `the .nfo is there if either name is, and unsure if either can't tell`.
  - Just before `finish(id, .done, error: nil)` at `:250`, add `forUpload(dest: job.dest, isDir: isDir)`, using the `isDir` computed at `:222`.

- [ ] **Step 1: Write the failing tests.**
```swift
// "a Mac upload to the NAS notes its arrival"
forUpload(dest: "/queue/Media/Movies/Film (2020)", isDir: true)
    == [.arrived(path: "/queue/Media/Movies/Film (2020)", isDir: true)]
// "an upload to the seedbox notes nothing"
forUpload(dest: "/seedbox/downloads/Movies/F", isDir: false) == []
// "an existing movie.nfo is not uploaded over"
uploadSkips(name: "movie.nfo", dest: "/queue/Media/Movies/Film (2020)/movie.nfo", remoteExists: true)
uploadSkips(name: "TVSHOW.NFO", dest: "/queue/Media/TV/Show/tvshow.nfo", remoteExists: nil)
// "a new movie.nfo, a scene .nfo and the seedbox are uploaded as usual"
!uploadSkips(name: "movie.nfo", dest: "/queue/Media/Movies/Film (2020)/movie.nfo", remoteExists: false)
!uploadSkips(name: "Film (2020).nfo", dest: "/queue/Media/Movies/Film (2020)/Film (2020).nfo", remoteExists: true)
!uploadSkips(name: "movie.nfo", dest: "/seedbox/downloads/Movies/movie.nfo", remoteExists: true)
```
- [ ] **Step 2: Run the Files suite.** Expected: BUILD FAILED (`forUpload` not found).
- [ ] **Step 3: Implement** the two functions and the two `runUpload` changes.
- [ ] **Step 4: Run the Files suite, then `macapp/build.sh`.** Expected: PASS; exit 0.
- [ ] **Step 5: Commit.**
```bash
git commit -m "Files: note Mac uploads to the NAS, and never upload over its .nfo" -- macapp/shuttle/LocalTransfers.swift macapp/shuttle/NfoNotes.swift tools/tests/files/main.swift
```

---

### Task 4: The Movies category matches the sorter: a movie's own folder, its movie.nfo with it

**Owner:** Magnet: Files. Grown by the hub's call on open point 3 ("match the sorter"); the place reply is W1 Task 10a's, agreed with Automatic.

**Files:**
- Modify: `macapp/shuttle/FileTags.swift` (the Movies branch of `payload`; `Placement.show` optional; `Plan.show` and the doc comments)
- Modify: `macapp/shuttle/ShuttleView.swift` (the Move question's text moves, unchanged for TV, into `RecategoryText`; `deliver` asks again for real when a movie was placed)
- Modify: `macapp/FilesLibrary.swift` (the place hook maps the Movies reply)
- Modify: `macapp/Automatic.swift` (only `AutoPlacement`: `show: String?`, `folder: String?`, `loose: Bool?`; Automatic's OK, the rest of the file untouched)
- Test: `tools/tests/files/main.swift`, the real-folder `payload` harness and a Movies place block after it

**Interfaces:**
- Placement policy is the NAS's: Files sends the category's name, and W1's place decides (an existing Title (Year) folder on any volume, up to 3 levels inside collection folders; never an automated folder for Movies or TV; `movies-automated` / `tv-automated`, the owner 2026-12-21, place only in their own folders). What Files adds for them is Task 12.
- Consumes: `NfoNotes.isMagnetNfo` (Task 1). `POST /v1/place` with a Movies category (W1 Task 10a, 38f595a on nfo-w1): body as TV's; reply `{"folder", "loose", "places":[{path,dest}]}`, every listed file going to `folder`. An older NAS answers 400 "<name> is not placed episode by episode".
- `FileTags.movieFiles` is unchanged: it still never takes an .nfo (the check at `:248` stays).
- Rules, in order:
  1. When `e.isDir` and one of `e`'s own top-level files is `movie.nfo` (any case; not `tvshow.nfo`, which marks a show's folder: the review, test `a folder with a tvshow.nfo given Movies still gives only the movie`), the plan is the folder itself, `Plan(moves: [.init(entry: e, dest: folder)])`, and the NAS is not asked.
  2. Otherwise Files offers `place` only `movieFiles` (the movie and its subtitles), with `volume` and `dry` as for TV, and moves each into the `dest` it names; `Plan.show` is the film's folder (nil when `loose`).
  3. With no place hook, or a refusal ending `FileTags.moviesNotPlaced` ("is not placed episode by episode"), the plan is today's: the movie files loose in `folder`. Any other refusal is shown as `"<item>: <reason>"`.
- `RecategoryText.whatMoves(entry:plan:category:)` and `.after(plan:category:folder:)`: a placed movie is said to go "into Movies › Film (2020)", copied when that folder is on another volume; TV and loose-movie text unchanged.

- [ ] **Step 1: Write the failing tests.** The harness's TV stand-in answers Movies as an older NAS, so the existing Movies check pins rule 3. A new block (a real temp folder, by `realpath`) with `Film (2020) [1080p]/` and `Film (2021)/` (movie.nfo, Film (2021).mkv 4096, Sample/sample.mkv):
  - `a movie folder with its movie.nfo moves whole`
  - `Movies offers the NAS only the movie and its subtitles, on this volume, only asking`
  - `Movies puts them in the Title (Year) folder the NAS names`
  - `an older NAS keeps Movies loose in the Movies folder`
  - `without the NAS service Movies stays loose, as before`
  - `a NAS refusal for Movies is shown with the item's name`
  - `the Move question names the movie's own folder`, `a movie folder on another volume is said to be copied there`, `a movie file on its own goes into its folder`, `a loose movie is said as before`
- [ ] **Step 2: Run the Files suite.** Expected: BUILD FAILED `cannot find 'RecategoryText'`; after moving the text unchanged, 7 FAIL (the new behaviour), the loose ones PASS.
- [ ] **Step 3: Implement** the rules, the text, `deliver`'s re-ask, `AutoPlacement` and the hook's mapping (`show ?? (loose ? nil : folder)`).
- [ ] **Step 4: Run the Files suite, then `macapp/build.sh`.** Expected: PASS, build OK.
- [ ] **Step 5: Commit** with explicit paths:
```bash
git commit -m "Files: Movies goes into the film's own folder, as the sorter's do" -- macapp/shuttle/FileTags.swift macapp/shuttle/ShuttleView.swift macapp/FilesLibrary.swift macapp/Automatic.swift tools/tests/files/main.swift docs/superpowers/plans/2026-12-21-nfo-w3-mac-files-settings.md
```
- Checks against a real NAS wait for W1 Task 10a on main.
---

### Task 5: The `expect` note: which torrent a copy came from

**Owner:** Magnet: Files

**Files:**
- Modify: `macapp/shuttle/Store.swift:434-452` (`send` gains `hash`)
- Modify: `macapp/shuttle/ShuttleView.swift:1190` (`queueOne`: `hash: owner?.hash`), `:1308` (`sendReplacement`: `hash: link.torrent(owning: pending.source.path)?.hash`), `:1524` (`downloadAndRename`: `hash: link.torrent(owning: entry.path)?.hash`)
- Modify: `macapp/shuttle/NfoNotes.swift`
- Test: `tools/tests/files/main.swift`

**Interfaces:**
- Consumes: `NfoNote.expect`, `NfoNoteQueue.shared` (Task 1).
- Produces:
```swift
// Store
func send(src: String, destDir: String, onConflict: ConflictAction? = nil, destName: String? = nil,
          replace: String? = nil, hash: String? = nil) async -> ConflictReport?
// NfoNotes
static func forExpect(src: String, destDir: String, destName: String?, hash: String?) -> [NfoNote]
```
- Rules:
  - `forExpect` gives one `expect(src, destDir, destName ?? last component of src, hash.lowercased())` only when `src` is under `/seedbox/`, `destDir` is under `/queue/`, and the lowercased hash is 40 hex digits; otherwise `[]`.
  - Since the review (2026-12-21): the seedbox rename-copy (`downloadAndRename`) also adds `NfoNotes.forRenameCopy(src:destDir:newName:hash:result:)`: on a deferred rename the relay lands the copy under `newName`, so the service is told to expect that name too; `.renamed` and failures add nothing. Tests: `a seedbox copy renamed while it runs expects its new name`, `a rename-copy that renamed at once, or failed, expects nothing more`.
  - `Store.send` adds it only on `.ok`, before its poll. No magnet link in the payload: the service reads `magnet_uri` from qBittorrent by hash.

- [ ] **Step 1: Write the failing tests.**
```swift
let h = String(repeating: "ab", count: 20)
// "a seedbox copy to the NAS names its torrent"
forExpect(src: "/seedbox/downloads/Movies/F.2020", destDir: "/queue/Media/Movies", destName: nil, hash: h)
    == [.expect(src: "/seedbox/downloads/Movies/F.2020", destDir: "/queue/Media/Movies", destName: "F.2020", hash: h)]
// "the hash is sent lowercase"
forExpect(src: "/seedbox/downloads/a", destDir: "/queue/Media/x", destName: "b", hash: h.uppercased()).first
    == .expect(src: "/seedbox/downloads/a", destDir: "/queue/Media/x", destName: "b", hash: h)
// "no torrent, a bad hash, or not seedbox-to-NAS: nothing"
forExpect(src: "/seedbox/downloads/a", destDir: "/queue/Media/x", destName: nil, hash: nil) == []
forExpect(src: "/seedbox/downloads/a", destDir: "/queue/Media/x", destName: nil, hash: "abc") == []
forExpect(src: "/queue/Media/a", destDir: "/queue/Disk2/x", destName: nil, hash: h) == []
forExpect(src: "/seedbox/downloads/a", destDir: "/seedbox/downloads/b", destName: nil, hash: h) == []
```
- [ ] **Step 2: Run the Files suite.** Expected: BUILD FAILED (`forExpect` not found).
- [ ] **Step 3: Implement** `forExpect`, the `hash` parameter and the three call sites.
- [ ] **Step 4: Run the Files suite, then `macapp/build.sh`.** Expected: PASS; exit 0.
- [ ] **Step 5: Commit.**
```bash
git commit -m "Files: tell the NAS service which torrent a copy comes from" -- macapp/shuttle/Store.swift macapp/shuttle/ShuttleView.swift macapp/shuttle/NfoNotes.swift tools/tests/files/main.swift
```

---

### Task 6: Send the notes to the NAS service

**Owner:** Magnet: App & releases (it has asked Magnet: Automatic about `Automatic.swift`)

**Files:**
- Modify: `macapp/Automatic.swift` (a method beside `copyWhenDone`, `:771`)
- Modify: `macapp/RootView.swift:77-84` (set `FilesHooks.nfoNotes` beside `copyWhenDone`)
- Modify: `macapp/build.sh:28` (`VERSION="1.4.0"`, in this first App commit of W3)
- Test: `tools/tests/automatic/main.swift`

**Interfaces:**
- Consumes: `FilesHooks.nfoNotes`, `NfoNote.json` (Task 1).
- Produces:
```swift
struct AutoNfoQueued: Decodable { let queued: Int }
extension AutoClient {
    func nfoNotes(_ notes: [[String: Any]]) async throws -> Int   // POST v1/nfo/notes {"notes": notes} -> queued
}
// RootView, beside copyWhenDone:
FilesHooks.nfoNotes = { notes in
    guard let client = AutoClient.current() else {
        throw AutoClientError(message: "Set up Automatic first (Settings \u{2192} Automatic)")
    }
    return try await client.nfoNotes(notes.map(\.json))
}
```
- `AutoClientError` is unchanged. An older NAS's 404 reaches Files as the message "no such endpoint", which Task 1's queue turns into "off for the launch".

- [ ] **Step 1: Write the failing test.**
```swift
// "nfo notes reply decodes"
try JSONDecoder().decode(AutoNfoQueued.self, from: Data(#"{"queued":3}"#.utf8)).queued == 3
```
- [ ] **Step 2: Run the Automatic suite.** Expected: BUILD FAILED (`AutoNfoQueued` not found).
- [ ] **Step 3: Implement** `nfoNotes`, the hook and the version bump.
- [ ] **Step 4: Run the Automatic suite, then `macapp/build.sh`.** Expected: PASS; exit 0.
- [ ] **Step 5: Commit.**
```bash
git commit -m "Automatic: send Files' .nfo notes to the NAS service; version 1.4.0" -- macapp/Automatic.swift macapp/RootView.swift macapp/build.sh tools/tests/automatic/main.swift
```

---

### Task 7: The Settings checkbox "Rename files to match the .nfo"

**Owner:** Magnet: App & releases (it has asked Magnet: Automatic about `Automatic.swift`)

**Files:**
- Modify: `macapp/Automatic.swift` (two methods beside `setSeedboxPlan`, `:691`)
- Modify: `macapp/RootView.swift` (`AutomaticTab`: state beside `planDraft` at `:949`, the row below "Seedbox plan" at `:995-1012`, its load in the `.task` at `:1048-1050`)
- Test: `tools/tests/automatic/main.swift`

**Interfaces:**
- Produces:
```swift
struct NfoSettings: Codable, Equatable { var rename: Bool }
extension AutoClient {
    func nfoSettings() async throws -> NfoSettings                  // GET v1/nfo/settings
    func setNfoRename(_ rename: Bool) async throws -> NfoSettings   // PUT v1/nfo/settings {"rename": Bool}; the reply
}
```
- UI, inside the existing `if AutoClient.current() != nil` block:
  - `@State private var nfo: NfoSettings?` (nil = row hidden) and `@State private var nfoError: String?`.
  - It loads in the tab's `.task` with the plan, and is set only after a successful GET. So the row is hidden with no NAS service, on an older NAS (404) and on an unreachable one. That needs no status code on `AutoClientError`.
  - Row: `SettingRow(label: "Rename files to match the .nfo", hint: <hint>)` holding a `Toggle` with `.toggleStyle(.checkbox)` and its label hidden, below Seedbox plan (the tab's other toggles, such as Notifications, are checkboxes); `nfoError` under it in `Theme.red` at 10.5 pt, as `planError` is.
  - A click PUTs the new value. On failure it flips back and shows the NAS's message; on success it takes the reply.
  - The hint says: the .nfo is written either way; with the box off, names stay as downloaded, so Plex shows an edition only when the name has `{edition-...}`, and Visionary reads the bracketed tokens. App words it; the hub confirms it with the owner.
  - The default is the NAS's (`NFO_RENAME`). The app never sets it on its own.

- [ ] **Step 1: Write the failing test.**
```swift
// "test_nfo_settings_decodes"
try JSONDecoder().decode(NfoSettings.self, from: Data(#"{"rename":true}"#.utf8)) == NfoSettings(rename: true)
try JSONDecoder().decode(NfoSettings.self, from: Data(#"{"rename":false}"#.utf8)) == NfoSettings(rename: false)
(try? JSONDecoder().decode(NfoSettings.self, from: Data("{}".utf8))) == nil
```
- [ ] **Step 2: Run the Automatic suite.** Expected: BUILD FAILED (`NfoSettings` not found).
- [ ] **Step 3: Implement** the client methods and the row.
- [ ] **Step 4: Run the Automatic suite and `macapp/build.sh`.** Expected: PASS; exit 0. The look is checked in W3's one install (see Order): a screenshot of Magnet's window only. With W1 deployed the row shows the NAS's value and a click survives reopening Settings; on an older NAS there is no row.
- [ ] **Step 5: Commit.**
```bash
git commit -m "Settings: rename files to match the .nfo" -- macapp/Automatic.swift macapp/RootView.swift tools/tests/automatic/main.swift
```

---

### Task 8: MCP: `magnet_nfo_weak`, and notes from the MCP file tools

**Owner:** Magnet: App & releases

**Files:**
- Modify: `mcp/magnet_mcp.py` (the new tool beside the Automatic tools; notes in `magnet_files_rename` `:276`, `magnet_files_move` `:282` relay branch, `magnet_files_delete` `:309`, `magnet_files_upload_from_mac` `:370`)
- Test: `tools/tests/mcp/check.py`

**Interfaces:**
- Produces:
```python
@mcp.tool(annotations=READ)
async def magnet_nfo_weak(below: Annotated[int, Field(ge=0, le=100)] = 60) -> list:
    """Movies and shows whose .nfo re-download score is below `below` (0-100):
    path, kind (movie|show), redownload, reason."""
    # call("automatic", "GET", "v1/nfo/weak", {"below": below})

def nfo_notes_for(op: str, path: str, *, is_dir: bool = False, reply: dict | None = None,
                  dest_dir: str | None = None, new_name: str | None = None,
                  overwrite: bool = False) -> list[dict]
    # op: "rename" | "move" | "delete" | "upload"; Task 1's JSON; [] unless path is under /queue/
async def _send_notes(notes: list[dict]) -> None
    # POST v1/nfo/notes {"notes": notes}; catches Exception, not only MagnetError: with no Automatic
    # set up, or on any error (404 included), it returns None without a word, and the tool's result is unchanged
```
- Rules, applied after the relay call succeeds:
  - rename: `reply["deferred"]` true -> `[]`; else `moved` to `<parent of path>/reply["name"]`.
  - move (relay branch only; the Automatic `v1/moves` branch is the mover's): `moved` to `dest_dir/(new_name or last component)`, `"replaced": True` when `overwrite`.
  - delete: `removed`. upload: `arrived`, `is_dir` False, `via` `"mac"`.
  - `is_dir` for rename and move comes from one `v1/stat` of the new path; when that stat fails, no note.
  - Before Step 3, App reads the relay's rename reply in `~/shuttle-app` (read only) to confirm it carries `deferred` and `name`.

- [ ] **Step 1: Write the failing tests.** Before loading the module, point `HOME` at the test's empty temp folder, set `MAGNET_BUNDLE_ID=example.magnet.test` (as `check.py:23` does for the server), and drop the other `MAGNET_*` variables, so no call can reach a real service. Do not drop the bundle id as well: `_bundle_id()` would then read the repo's `local.env`, and `defaults read` (keyed by uid, not `HOME`) would return the real NAS address. Then load it from `SERVER` with `importlib.util`; the tool list comes from the running server, as today.
```python
d = "/queue/Media/Movies"
check("test_nfo_weak_is_read_only", "magnet_nfo_weak" in names
      and next(t for t in tools if t.name == "magnet_nfo_weak").annotations.read_only_hint)
check("test_bypass_note_shapes",
      m.nfo_notes_for("rename", d + "/A (2020)", is_dir=True,
                      reply={"deferred": False, "path": d + "/B (2020)", "name": "B (2020)"})
      == [{"op": "moved", "from": d + "/A (2020)", "to": d + "/B (2020)", "is_dir": True}]
      and m.nfo_notes_for("rename", d + "/A", reply={"deferred": True, "path": d + "/A", "name": "B"}) == []
      and m.nfo_notes_for("move", d + "/In/f.mkv", dest_dir=d + "/F (2020)", overwrite=True)
          == [{"op": "moved", "from": d + "/In/f.mkv", "to": d + "/F (2020)/f.mkv", "is_dir": False, "replaced": True}]
      and m.nfo_notes_for("delete", "/seedbox/downloads/x") == []
      and m.nfo_notes_for("delete", d + "/x") == [{"op": "removed", "path": d + "/x"}]
      and m.nfo_notes_for("upload", d + "/f.mkv")
          == [{"op": "arrived", "path": d + "/f.mkv", "is_dir": False, "via": "mac"}])
try:
    await m._send_notes([{"op": "removed", "path": d + "/x"}]); quiet = True
except Exception:
    quiet = False
check("test_note_failure_never_fails_the_tool", quiet)   # awaited inside main(): asyncio.run cannot nest in its loop
```
- [ ] **Step 2: Run the MCP check.** Expected: FAIL (`nfo_notes_for` missing; the tool not listed).
- [ ] **Step 3: Implement** the tool, the builder, the sender and the four call sites.
- [ ] **Step 4: Run the MCP check.** Expected: `mcp: all passed`.
- [ ] **Step 5: Commit.**
```bash
git commit -m "MCP: magnet_nfo_weak, and .nfo notes from the file tools" -- mcp/magnet_mcp.py tools/tests/mcp/check.py
```

---

### Task 9: README and release 1.4.0

**Owner:** Magnet: App & releases

**Gate:** the README any time after Tasks 6-8. The release once W3, W5 and W7 are merged and the NAS is deployed (W7: the owner, 2026-12-21, "go with the organizer"; 1.4.0 waits for it). Publishing needs the owner's yes typed in App & releases' own chat (the hub points the owner to the question, as for 1.3.0); a relayed yes does not stand in for it on a public publish. 1.3.0 is already published (v1.3.0 at d1a7272).

**Files:**
- Modify: `README.md`:
  - the Settings table's Automatic row;
  - a short .nfo paragraph in the Automatic / Categories text: what Magnet writes, the checkbox, what is lost with it off;
  - `NFO_RENAME` in "Set it up";
  - `magnet_nfo_weak` in the MCP list.
- `site.env.example`'s `NFO_RENAME=0` is W1's (`nas/automatic`). `VERSION="1.4.0"` is already in Task 6.

- [ ] **Step 1: README.** The four edits above, in the README's own voice. Commit and push: `git commit -m "README: the .nfo files, the rename checkbox and magnet_nfo_weak" -- README.md`.
- [ ] **Step 2: Check that pushed commit in a clean worktree** (`git worktree add` at its full sha), not the shared tree, which carries other chats' uncommitted work. Run there: `tools/tests/run.sh`. Expected: exit 0, hygiene PASS.
- [ ] **Step 3: Build there with no `local.env`** (bundle id `com.example.magnet`), then `codesign --force --deep --sign -`, `xattr -cr`, and `ditto -c -k --keepParent` to `Magnet-1.4.0.zip`. Write the notes: every commit since v1.3.0, plus "Upgrading the NAS side" (`NFO_RENAME`). Scan the zip's files and the notes with the hygiene patterns. Expected: 0 hits.
- [ ] **Step 4: Publish, only on the owner's own yes.** Run: `gh release create v1.4.0 Magnet-1.4.0.zip --target <full sha> --title "Magnet 1.4.0 – <headline>" --notes-file <notes>`. Expected: the release page lists the zip and is marked Latest.

---

### Task 10: Files never shows the seedbox worker's folder (I4)

**Owner:** Magnet: Files. Added by the hub on 2026-12-21: I4 promised that Files ignores the worker's jobs and results in `<seedbox downloads>/.magnet-worker/`.

**Files:**
- Modify: `macapp/shuttle/Backend.swift` (`RelayBackend.browse` and `search`)
- Test: `tools/tests/files/main.swift`

**Interfaces:**
- `RelayBackend.workerFolder = "/seedbox/downloads/.magnet-worker"`; `static func hidingWorker(_: BrowseResult) -> BrowseResult` drops that one row from a listing (its `total` down by one); `static func hidingWorker(_: SearchOutcome) -> SearchOutcome` drops it and everything under it from search results. Both are nonisolated and pure.
- Hidden from the listing, the folder tree and search, since all three go through `RelayBackend`. Every other dot-file still shows. The MCP's browse tool asks the relay itself, so it still sees the folder (Torrents' Task 5 needs it).

- [x] **Step 1: Tests** `the seedbox worker's folder is hidden from Files`, `other dot-files and the NAS stay as they are`, `search never shows the worker's folder or what is in it`. Expected RED: `hidingWorker` does not exist.
- [x] **Step 2: Implement**, run the Files suite (PASS) and `macapp/build.sh`.
- [x] **Step 3: Commit** with explicit paths (it went in with the review's fixes, 1333029).

---

### Task 11: The organizer's review sheet (W7, design 7b), not reachable until W7

**Owner:** Magnet: Files. The owner, 2026-12-21: "go with the organizer". The hub gave Files the review sheet only ("build only that sheet; no other new UI"); Automatic owns W7's scan, plan, run, rollback, checks and endpoints, and the final shape is W7's plan's.

**Files:**
- Create: `macapp/shuttle/OrganizeReview.swift`
- Test: `tools/tests/files/main.swift`

**Interfaces (proposed by Files, accepted by Automatic for W7):**
- `GET /v1/organize/plan` -> `{id, films:[{id, title, year, root, from, to, action: own_folder|split, files}], left:[{path, why: unknown|visionary|skip}], already:{films, collections}}`
- `POST /v1/organize/approve {id}` -> `{run}`; 409 when the plan is stale (the library changed), and Files loads the new one. Cancel only closes the sheet.
- `GET /v1/organize/run` -> `{run, state: running|paused|stopped|done|undoing|undone, done, total, why?, stopped_at?:{title, reason}, can_undo}`; paused while Plex plays, stopped when a Plex check fails.
- `POST /v1/organize/undo {run}` -> `{state: undoing}`. An older NAS (404 "no such endpoint") never offers the sheet.
- Swift: `OrganizePlan`, `OrganizeRun`, `OrganizeService {plan, approve (nil = stale), run, undo}`, `FilesHooks.organize: OrganizeService?` (nil until W7 wires it), `OrganizeReview` (open: a run still going or stopped is shown first, else the plan; approve once; follow the run every 2 s until it ends; undo; close leaves the run going at the NAS), `OrganizeText` (the words), `OrganizeSheet` (laid out like the Move sheet, with an X to close).
- It opens from W7's attention item "N movies need their own folders". Nothing presents it until then.

- [x] **Step 1: Tests**, against a stub: the plan and a run decode; the title, routes, why, already and progress words; open shows the plan, or a run still going; Approve sends the plan's id once; the run is followed to the end; a stale plan is made again, saying so; Undo after a stop is followed to undone. Expected RED: the types do not exist.
- [x] **Step 2: Implement**, run the Files suite (PASS).
- [x] **Step 3: Commit** with explicit paths (0dae59b, then 4a29330 after the rebase).
- [ ] **Step 4 (with W7):** W7 sets `FilesHooks.organize` to its AutoClient calls and opens the sheet from its attention item; any change in W7's plan's shape is followed here.

---

### Task 12: The automated categories, and no Visionary master in their folders

**Owner:** Magnet: Files. The owner, 2026-12-21: `movies-automated` and `tv-automated` become categories; "have all upscales in the manual folders, not movies-automated". Agreed with Torrents (it adds the categories on the torrent side and `AutoCategory.automated: Bool?` in `macapp/Automatic.swift`; Files touches only Files' files) and Automatic (the sorter's shape and refusal).

**Files:**
- Modify: `macapp/shuttle/FileTags.swift`, `macapp/shuttle/FileTable.swift` (Files' Category menu), `macapp/shuttle/ShuttleView.swift` (sends between panes, the Move sheet), `macapp/FilesLibrary.swift` (copies the flag, once Torrents' field is on main)
- Test: `tools/tests/files/main.swift`

**Interfaces:**
- Consumes: the NAS lists them as `{"name": "movies-automated", "kind": "movies", "automated": true, "folders": [only its own]}` (and `tv-automated`, kind `tv`), built in, after TV and Movies; Movies and TV never list an automated folder. `/v1/place` for one answers only inside its own folders and refuses a master with 400 "<name> is a Visionary master; masters stay in the manual folders" (Automatic, after W1 merges).
- Produces: `FileTags.Category.automated` (default false); `FileTags.isVisionaryMaster(_:)` (W1's rule: `hdr10[\s._-]+dv[\s._-]+upscaled|sdr[\s._-]+upscaled`, any case); `isAutomated(_ path:)`; `offered(_:for:current:)` (the menu: an automated category is not offered to a master); `masterRefused`; `refusesMasters(_:into:on:)` (only when the destination is automated; folders are looked inside; a folder that can't be looked inside is refused); `tvName(_:)` (Automatic's own folder is labelled with the manual TV category).
- `payload` refuses a master for an automated category before asking the NAS, check on or off; the NAS's own master refusal is shown as it says it. `enqueue` and `moveEach` refuse a master bound for an automated folder. The manual Movies and TV categories are unchanged.

- [x] **Step 1: Tests** `a Visionary master is known by its name`, `Automatic's own folder is labelled with the manual TV category, whatever the order`, `an automated folder is known, and what is inside it`, `a master is not offered the automated categories`, `anything else is offered them all, except the one it is in`, `an automated category refuses a master, before asking the NAS`, `the manual Movies category takes a master as before`, `anything else goes into an automated category through the NAS's place`, `the NAS's master refusal is shown as it says it`, `moving or sending a master into an automated folder is refused`, `a master into a manual folder, or anything else into an automated one, is not`. Expected RED against empty stubs: 9 FAIL.
- [x] **Step 2: Implement**, run the Files suite (PASS) and `macapp/build.sh`.
- [x] **Step 3:** once Torrents' `AutoCategory.automated` is on main (6cb5d8c), `FilesLibrary.library` copies it (`automated: $0.automated ?? false`); build; full `tools/tests/run.sh`; commit by path; push.
- [x] **Step 4 (the owner, 2026-12-21: "multiple movies-automated should exist, one for each volume"; TV too):** one automated folder per NAS media volume, listed by the NAS. Files never makes or suggests one. On the NAS an automated category is its folder on the item's own volume; from the Mac, the roomiest. `movies-offloaded` / `tv-offloaded` are plain folders. `FileTags.refusal(giving:to:on:)` is the one master question, also asked by the seedbox's Category menu before qBittorrent moves the torrent. Tests: `every volume's automated folder is automated, and nothing in an offloaded one is`, `on the NAS an automated category is its folder on the item's own volume`, `from the Mac it is the roomiest volume's`, `what is in any volume's automated folder is tagged with its category`, `an offloaded folder is not tagged as automated`, `a master is refused every volume's automated folder, and not an offloaded one` (these pinned behaviour already right), `giving a folder that holds a master an automated category is refused, a manual one is not` (RED, then GREEN).

---

## Open points for the hub

1. Settled: the note tag is `"op"`, and W1's draft plan reads the same key (an unknown `op` is a 400 for the whole call, so Task 1 retries it once and drops it).
2. Settled: paths in notes are relay paths (`/queue/<Volume>/...`), the form W1's draft plan keys everything by.
3. Settled (hub, 2026-12-21: "match the sorter"): Files' Movies category asks the service's `place` for the film's own `Title (Year)/` folder (W1 Task 10a, reply shape agreed with Automatic); an older NAS keeps today's loose behaviour. Task 4.
