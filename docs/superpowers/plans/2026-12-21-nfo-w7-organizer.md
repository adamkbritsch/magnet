# .nfo W7: the organizer for a new Movies library Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Execution is chosen: superpowers:executing-plans, inline, by Magnet: Automatic, then one fresh reviewer on the finished branch. Tasks 9 and 11 name another owner chat; the executor hands those over and does not do them.

**Goal:** When a Movies library is first added to Magnet, the NAS service finds every film that lacks its own `Title (Year)/` folder, shows the plan for approval in a review sheet in Files, then moves the films into their folders with same-volume renames in batches of at most 50, checking Plex after each batch and able to undo the whole run. Later loose drops get the same offer, or run without review when a service setting (off by default) says so.

**Architecture:**
- Four new modules in the NAS service's `automatic.nfo` package:
  - `classify.py`: the one classifier, shared with W1's .nfo guard (moved out of `writer.py`);
  - `organize_plan.py`: libraries, the scan and the plan;
  - `organize_run.py`: batches, rollback, the Plex check and Undo;
  - `organize.py`: the `organize` thread, the offers, the setting, the `/v1/organize/*` logic and the command line.
- Two more modules gain functions: `plexinfo.py` (Plex items, snapshots, retries) and a new `visionary.py` (the Visionary check, shared with W1 Task 15).
- Moves are `os.rename` inside the service's container, where every relay volume is mounted at its relay path (the mover's mounts). The .nfo writer hears about each move through `NfoHooks.moved` after its batch passes, and writes the .nfo as usual.
- On the Mac, Files builds the review sheet against the endpoints below; Automatic adds the client calls, the bridge and the attention banner.

**Tech Stack:**
- NAS: Python 3.12 stdlib only (`os`, `fcntl`, `json`, `hashlib`, `urllib`, `dataclasses`); tests use `unittest`.
- Mac: Swift 6 / SwiftUI; tests are the `swiftc` suites in `tools/tests/`.

**Spec:**
- `~/magnet-hub/projects/nfo/design.md` (private), section 7b "Organizing a new Movies library", with sections 7, 10 and 14 where 7b points at them.
- `~/magnet-hub/projects/nfo/organizer-lessons.md` (private): the rules and done-checks of the old renamers and the 12-21 move. Its rules are folded into the tasks below with made-up names; nothing from it is copied into this repo.
- The W1 plan beside this file (`2026-12-21-nfo-w1-service-core.md`): `NfoContext`, `NfoHooks`, `PlexLibrary`, `Paths`, `Roots`, the writer, W1 Task 15's Visionary check.

## Hub rulings (2026-12-21) that bind W7

- **Order.** W7 starts after W1 merges to main. Magnet 1.4.0 waits for W7.
- **Lessons that bind:**
  - fsync each rollback line before acting;
  - a 50-per-run guard;
  - one vocabulary: one classifier, one naming function;
  - the folder-vs-Plex year guard;
  - Visionary masters are never renamed; how runs treat them is in "Masters" below (changed 12-21);
  - Plex reads retry, then stop;
  - plan gates: nothing moves without the approved plan, and a dry run comes first.
- **Collection folders** (the owner: "those folders should have folders in them").
  - A film folder can sit at any depth under a Movies root.
  - A folder holding only folders is a collection folder, with no .nfo.
  - A folder whose videos are several films becomes a collection folder, with one `Title (Year)/` folder per film inside it.
  - A new film still gets its folder directly in the Movies root (the sorter's job, unchanged).
- **Never assume only W2 folders loose files.** Anyone may move a file between the plan and its batch (Task 5 re-checks).
- **The Visionary check** (shared with W1 Task 15; the owner: "the mac is a laptop, nothing should rely on it"):
  - one GET of Visionary's `/api/state` per run, its answer saved on the NAS;
  - skip, by file name, the fields organizer-lessons.md lists under "## Visionary", every master, and files modified in the last 6 h;
  - if the page doesn't answer, go ahead using the last saved names;
  - the address is a private NAS setting; empty means off.
  - W1 Task 15 is phase b (after G3), so W7's Task 3 builds `nfo/visionary.py` first. W1 Task 15 consumes it unchanged.
- **Masters** (changes the old assumption 3; question 3 below is settled):
  - Reviewed runs OFFER finished Visionary masters, marked as masters.
  - Automatic runs hold masters until Visionary says its name lookup is live, then treat them like any film.
  - Masters are never renamed and never go into an automated folder.
- **Only the folder organizer** (the owner's hold, 12-21). W7 puts each film in its own folder; nothing is deleted or downloaded. No chat designs or builds the offload/reload ("deciding") mechanism until the owner says so, and W7 adds none of it.
- **Automated folders** (W8, this chat). `movies-automated` and `tv-automated` are Plex library folders.
  - W7's organizer and the .nfo writer cover them like any library folder.
  - W7 never moves a master into one. The sorter never places Movies or TV downloads in them (W8's change, not W7's).
  - For later only: an automated folder holding only an .nfo, while the film is in a manual folder, means moved, not offloaded.
- **The rename record** (hub, 12-21; W1 Task 15 defines it). Every organizer move and every undo of one gets its line in the permanent `DATA_DIR/renames.jsonl` (`by="organizer"`). Another app reads it, so its path and line format stay stable.
- **Where work runs.** Everything runs on the NAS service; nothing waits for the Mac. Only same-volume renames, never a copy. NAS file work goes through the service, never ssh.
- **Streams first.** Batches pause while Plex plays.
- **Deletes are permanent.** The organizer never deletes a file. It may remove a folder only when this run made it, this run made it empty, and it holds nothing (Task 6 states the rule and its test).
- **Other chats' files.**
  - Magnet: App & releases owns the README, release notes, `macapp/build.sh`, `tools/tests/run.sh` and `macapp/RootView.swift`. Task 11 covers telling App. Task 9 touches `RootView.swift` (one line), marked there.
  - The review sheet is Files' (Task 9). Automatic supplies the endpoints (Task 7, interface block) and the Mac client (Task 10).
- **Cross-check rulings (hub, 12-22), folded into the tasks named:**
  1. Reviewed runs offer masters, marked; automatic runs hold them; a master never lands in an automated folder (Tasks 4 and 7, unchanged).
  2. Undo checks Plex afterwards, keeps undone films out of the next offer (`organize.declined`), removes only the folders the run made, applies the Visionary check and the 6-hour rule, and reports what it could not undo (Task 6).
  3. The first deploy's order: `VISIONARY_URL` and `ORGANIZE_LOCK` set first, a Visionary answer saved during the deploy, then the dry run, then the automatic setting (Task 8).
  4. Automated folders are organized like any library folder, and never receive a master, with tests (Task 4).
  5. Automatic mode never creates a collection folder (Task 7).
  6. Every batch of a run and of an Undo takes the shared NAS lock with `--chat "Magnet: Automatic"` (Tasks 5 and 6; question 10).

## Open questions for the hub (the tasks assume the proposals)

1. **The pipeline's maintenance lock.** organizer-lessons.md says a mover must hold the library pipeline's maintenance lock (a flock file in the NAS host's temp folder) so the old renamers don't run mid-move. The service's container can't see that file today. Proposal:
   - `ORGANIZE_LOCK`, a private NAS setting (the host path; empty = no lock);
   - `deploy.sh` mounts the lock's folder at the same path;
   - Update collection is asked to move the lock into a folder of its own, so the whole temp folder isn't mounted.
2. **Pipeline runs queued while W7 held the lock.** The pipeline leaves flag files beside the lock and normally starts them when it lets go. The container can't start host scripts. Proposal:
   - Update collection's watcher drains leftover flags itself whenever the lock is free (their change);
   - until that lands, W7 posts attention `organize-pipeline-pending` when such flags are there after it lets go (Task 5).
3. **Masters in reviewed runs. Settled (hub, 12-21):** reviewed runs offer finished masters, marked as masters; automatic runs hold them until Visionary's name lookup is live (see "Masters" above). Folded into Tasks 3, 4, 7 and 9.
4. **The 6-hour rule and the master rule with the Visionary address empty.** Proposal: both still apply, since they protect any upload in progress; only the page read is off.
5. **Visionary never answered and nothing saved yet.** Proposal: go ahead with an empty name list, as the ruling says; masters and the 6-hour rule still hold, and the plan says `"answered": false`.
6. **A recreated item's art.** Proposal: W7 stops and reports as the spec says, keeping the old poster and art refs in the batch's before-file for a person to restore. No automatic art fix in W7.
7. **Saying "not these".** Proposal: entries left unticked in an approved plan are not offered again until one of their files changes. Cancel closes the sheet and leaves the attention item up. No "Later" button (UI only as named).
8. **A NAS without Plex.** Proposal: the organizer is off (its routes answer 404) when the service has no Plex access, since the check after each batch needs Plex.
9. **How Visionary says its name lookup is live.** Automatic runs hold masters until it does. Open: the hub names the `/api/state` field Visionary will set. Until then `Visionary.lookup_live()` is False, so automatic runs hold every master (Task 3).
10. **The NAS lock from inside the container.** `~/nas-lock` is a host script; the service can't run it. Its state is a JSON file (`{"holder", "since", "chat", "expires"}`, `{}` when free) beside a flock file, in the owner's `~/.local/state`. Proposal:
    - `NAS_LOCK_STATE`, a private NAS setting (the state file's host path; empty = no NAS lock, for tests and other installs);
    - `deploy.sh` mounts that one folder read-write at the same path;
    - `NasLock` (Task 5) takes and releases it the way the script does: the flock held only while reading and writing the state, a take refused while another chat holds an unexpired hold, every take with `chat` and `expires` set;
    - the NAS hub owns the script, so a change to its state format comes to this chat first.

## Global Constraints

- **Public repo:**
  - no usernames, personal names, tailnet IPs, `*.ts.net` hosts, NAS volume names or real library titles;
  - tests use made-up volumes (Media / Disk2 / Disk3) and made-up titles (`Quiet Bay (2015)`, `Sky-Hook (2011)`, `Orchard Signal (1998)`, `Glass Ferry (2003)`);
  - `bash tools/tests/run.sh` (hygiene included) prints `ALL SUITES PASS` before every push.
- **Git:** stage your own files by explicit path (never `git add -A`); `git pull --rebase --autostash` before push; commit trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- **No emojis** anywhere.
- **NAS code:** Python 3.12 stdlib only. Tests first: each test is seen to fail (RED) before the code that makes it pass (GREEN).
- **Test commands** run from `nas/automatic` as `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=app:tests python3 -m unittest <module> -v`. "The full suite" is `bash tools/tests/run.sh` from the repo root, and it passes when it prints `ALL SUITES PASS`.
- **One vocabulary:**
  - the classifier is `nfo/classify.py`, which W1's writer imports too;
  - the folder name is `sorter.film_folder(title, year)` and must match `sorter.FILM_FOLDER`;
  - hold reasons are the one tuple `HOLD_REASONS` in `nfo/constants.py`.
- **File names never change.** The organizer moves files; it never renames one. Editions and brackets stay in names.
- **Moves:**
  - `os.rename` only, on one device (the same `st_dev`); an `EXDEV` is a failure, never a copy;
  - at most `ORGANIZE_BATCH_MAX = 50` films per batch;
  - each rollback line is written and fsynced before its `mkdir` or `rename`;
  - a Plex check after each batch, and the run stops at the first loss;
  - nothing moves without an approved plan, except automatic runs of later loose drops with the setting on;
  - each move, and each undo of one, gets its line in the rename record `DATA_DIR/renames.jsonl` before it is reported done;
  - a Visionary master never goes into an automated folder.
- **Never touched:**
  - service sentinels (`.plexify-*`), NAS upload temp files, partials (`.part`, `.tmp`, `._*`, `.magnet-moving-*`, `.magnet-tmp`);
  - film folders and collection folders (left as they are);
  - anything outside a Movies root.
- **Plex:**
  - every read goes through `with_retry` (3 tries, waits 5, 15 and 45 s), then `PlexDown` stops the work;
  - at most 4 calls a second;
  - refreshes name only the changed folders, by their Plex path.
- **Mac UI:** only the review sheet (the owner named it) and its Undo. A visible close X top-right that does what Esc does. No left accent bars (tint plus type colour). Inert controls are hidden, not disabled.
- **Deploys:** only the Automatic chat deploys `nas/automatic`.
  - ssh deploys are allowed once made reliable (the owner, 12-21): short calls, long steps detached with a log, every step verified, a dropped call UNKNOWN until checked.
  - Stream-guard first, then the NAS lock (`~/nas-lock` with `--chat "Magnet: Automatic"`), for the deploy and for hand-run checks on the NAS.
  - The service's own batches, of a run and of an Undo, take the same lock from inside the container (Task 5's `NasLock`, question 10).
  - Tell the hub when a deploy starts and again when it is verified.
  - Rollback before the first write: the organizer's moves have their own rollback file (Task 5); the .nfo files the writer creates after them are on W1's created list (W1 Task 12).

## Review Focus

1. **Someone else moves a film between the plan and its batch** (W2's sweep, Files, the sorter making the same folder, a hand move). The entry is checked again just before its batch and held as `changed` or `gone`; nothing is overwritten or moved twice. Test: Task 5 `test_entry_changed_since_the_plan_is_held_not_moved`.
2. **A release folder with a `Sample/` subfolder, or a film's video beside a film folder nested in its own folder.** Neither is read as a collection, and the organizer never makes `X/X/`. Tests: Task 1 `test_sample_folder_does_not_make_a_collection`; Task 4 `test_never_makes_a_folder_inside_one_of_the_same_name`.
3. **A restart or deploy mid-batch.** The rollback lines are on disk, the cut-off film is put back, and that batch is checked before anything else moves. Test: Task 5 `test_restart_mid_batch_puts_back_the_cut_off_film_and_checks_the_batch`.
4. **Two different films with one title and year in one folder** (a remake in the same year; Plex has two items). They are never merged into one folder. Test: Task 4 `test_same_name_different_plex_films_are_held_name_shared`.
5. **A mass drop with the automatic setting on** (hundreds of loose films, or films Plex doesn't know). There is no automatic run; the review is offered instead. Test: Task 7 `test_auto_mode_offers_review_for_more_than_fifty_or_name_only_films`.
6. **Masters.** A reviewed run offers a finished master, marked. An automatic run holds it until Visionary's lookup is live. No run puts one in an automated folder. Tests: Task 4 `test_a_finished_master_is_offered_marked_as_a_master`, `test_a_master_in_an_automated_folder_is_held`; Task 7 `test_auto_mode_holds_masters_until_visionarys_lookup_is_live`.
7. **The rename record** is read by another app: one line per move and per undo, in the pinned format, on disk before the move is reported done. Tests: Task 5 `test_each_move_is_in_the_rename_record`; Task 6 `test_undo_puts_backs_are_in_the_rename_record`.

---

## File map

NAS paths are under `nas/automatic/`.

| File | Responsibility |
|---|---|
| `app/automatic/nfo/classify.py` | the one classifier: `film_key`, `film_groups`, `classify`, `film_state` (moved from `writer.py`) |
| `app/automatic/nfo/constants.py` | W7's constants and `HOLD_REASONS` |
| `app/automatic/nfo/plexinfo.py` | adds `PlexItem`, `items`, `item_for`, `film_key_for`, `Snapshot`, `snapshot`, `movie_locations`, `PlexDown`, `with_retry` |
| `app/automatic/nfo/visionary.py` | the Visionary check (W1 Task 15 consumes it) |
| `app/automatic/nfo/renames.py` | the permanent rename record `DATA_DIR/renames.jsonl` (W1 Task 15's interface; built here if W7 lands first) |
| `app/automatic/nfo/organize_plan.py` | libraries, the scan, naming, sidecars, holds, `Plan` |
| `app/automatic/nfo/organize_run.py` | `Run`, `Runner` (batches, gates, rollback, check), `undo_file` |
| `app/automatic/nfo/organize.py` | `Organizer` (thread, offers, setting, endpoint logic), `Conflict`, the command line |
| `app/automatic/nfo/writer.py` | imports the classifier; passes Plex's film key to it |
| `app/automatic/api.py` | `/v1/organize/*` routes; `Conflict` answers 409 |
| `app/automatic/__main__.py` | `start_organize` |
| `site.env.example`, `deploy.sh` | `ORGANIZE_AUTO`, `ORGANIZE_LOCK`, `VISIONARY_URL`; the lock folder's mount |
| `tests/test_nfo_classify.py`, `test_nfo_visionary.py`, `test_nfo_organize_plan.py`, `test_nfo_organize_run.py`, `test_nfo_organize_api.py` | one module per task; `test_nfo_plex.py`, `test_nfo_writer.py` gain cases |
| `macapp/shuttle/OrganizeSheet.swift` | Files: models, `OrganizeService`, `OrganizeReview`, the sheet, its prompt |
| `macapp/Automatic.swift`, `macapp/FilesLibrary.swift`, `macapp/AutomaticViews.swift` | Automatic: client calls, the bridge, the banner |

---

### Task 1: The one classifier

**Files:**
- Create: `app/automatic/nfo/classify.py`
- Modify:
  - `app/automatic/nfo/writer.py`: delete `_film_key` and `film_state`, and import them from `classify`;
  - `app/automatic/nfo/constants.py`: `SAMPLE_DIRS`.
- Test: `tests/test_nfo_classify.py`; `tests/test_nfo_writer.py` unchanged and green.

**Interfaces:**
- Consumes: `release.parse_release`, `EXTRAS_DIRS`, `VIDEO_EXTS`.
- Produces:
  - `SAMPLE_DIRS = frozenset({"sample", "samples"})`. A release's sample video is no film; the classifier skips these folders as it skips extras folders.
  - `film_key(name: str) -> tuple[str, int | None]`: today's `_film_key`, unchanged.
  - `film_groups(paths: list[str], plex_key: Callable[[str], str | None] | None = None) -> list[tuple[str, ...]]`: video paths grouped into films, in name order.
  - `Folder` (frozen dataclass):
    - `kind: str`: "film" | "several" | "collection" | "empty";
    - `groups: tuple[tuple[str, ...], ...]`: its own videos, as disk paths, one tuple per film;
    - `subfolders: tuple[str, ...]`: the child folders that hold videos at some depth (dot, extras and sample folders aside).
  - `classify(host_dir: str, plex_key=None) -> Folder`.
  - `film_state(host_dir: str, plex_key=None) -> str`: `classify(...).kind`. With no `plex_key`, it gives today's answers, except that a sample folder no longer makes a collection (Review Focus 2).
  - `plex_key(disk_path)` returns Plex's base guid for a matched item, else None.

`film_groups`' rule (the signature leaves it open):
1. Videos with a Plex key group by that key.
2. A video without one joins the one Plex group whose name key matches. Names match when the titles are equal and the years are equal or one is missing. Otherwise it groups with the keyless videos whose names match.
3. Two groups may share a name key only when their Plex keys differ; the planner holds those as `name-shared`.

`kind` keeps today's order: any subfolder with videos makes it "collection", even with videos of its own. Otherwise no videos is "empty", one group is "film", and more groups are "several".

- [ ] **Step 1: Write the failing tests**

```python
def test_film_state_answers_as_the_writer_did(self):          # film / several / collection / empty on four temp folders
def test_versions_editions_and_stack_parts_are_one_film(self):
    # "Quiet Bay (2015) [1080p].mkv", "Quiet Bay (2015) {edition-Extended} [2160p].mkv",
    # "Quiet Bay (2015) - cd1.mkv", "Quiet Bay (2015) - cd2.mkv"
    self.assertEqual(classify(d).kind, "film"); self.assertEqual(len(classify(d).groups), 1)
def test_two_titles_are_several_films(self):                   # + "Sky-Hook (2011).mkv" -> "several", 2 groups
def test_same_plex_film_with_different_names_is_one_film(self): # plex_key -> "plex://movie/a" for both -> "film"
def test_same_name_different_plex_films_are_two_groups(self):   # keys a and b -> "several", 2 groups
def test_folder_with_only_folders_is_a_collection(self):        # groups == ()
def test_loose_videos_beside_film_folders_are_a_collection_with_groups(self):
def test_extras_folders_do_not_make_a_collection(self):         # "Featurettes/x.mkv" -> "film"
def test_sample_folder_does_not_make_a_collection(self):
    # "Quiet Bay (2015)/Sample/quiet.bay.sample.mkv" -> classify(...).kind == film_state(...) == "film"
def test_sample_dirs_constant(self):                            # SAMPLE_DIRS == frozenset({"sample", "samples"})
```

- [ ] **Step 2: Run them.** `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=app:tests python3 -m unittest test_nfo_classify -v`. Expected: ERROR `No module named 'automatic.nfo.classify'`.
- [ ] **Step 3: Implement** `classify.py`, then switch `writer.py` to `from .classify import film_key as _film_key, film_state`.
- [ ] **Step 4: Run** `test_nfo_classify test_nfo_writer`. Expected: all OK, with W1's three collection tests unchanged.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/classify.py nas/automatic/app/automatic/nfo/writer.py nas/automatic/app/automatic/nfo/constants.py nas/automatic/tests/test_nfo_classify.py
git commit -m "NFO: one classifier for film, several, collection and empty folders, shared by the writer and the organizer"
```

### Task 2: What the organizer reads from Plex

**Files:**
- Modify:
  - `app/automatic/nfo/plexinfo.py`;
  - `app/automatic/nfo/writer.py`: `_needs_folder` passes the Plex film key;
  - `app/automatic/nfo/constants.py`.
- Test: `tests/test_nfo_plex.py`, `tests/test_nfo_writer.py` (new cases)

**Interfaces:**
- Consumes: `PlexLibrary` (`section_for`, `_full_index`, `paths`), `seasons.Plex.get`.
- Produces:
  - `PLEX_RETRY_WAITS_S = (5, 15, 45)` and `PLEX_CALLS_PER_S = 4`.
  - `PlexItem` (frozen): `rating_key: str, guid: str, title: str, year: int | None, edition: str, parts: tuple[str, ...], matched: bool`.
    - `parts` are Plex paths, optimized versions aside.
    - `matched` is False for a guid starting `local://` or `com.plexapp.agents.none://`.
  - `base_guid(guid: str) -> str`: the guid with any `/edition/...` tail cut off.
  - `PlexLibrary.items(section: str, fresh: bool = False) -> dict[str, PlexItem]`:
    - keyed by Plex part path;
    - one paged walk of `/library/sections/{k}/all?type=1&includeGuids=1` (pages of `INDEX_PAGE`), cached `INDEX_TTL_S`;
    - `_full_index` now derives from it, so a section is walked once.
  - `PlexLibrary.item_for(relay_file: str, fresh: bool = False) -> PlexItem | None`.
  - `PlexLibrary.film_key_for(relay_file: str) -> str | None`: `base_guid` of a matched item, else None.
  - `Snapshot` (frozen): `rating_key, poster, poster_locked, art, art_locked, view_count, view_offset, last_viewed_at`.
  - `PlexLibrary.snapshot(rating_key: str) -> Snapshot`. Three reads:
    - `/library/metadata/{rk}`: the `Field` locks `thumb` / `art`, plus `viewCount`, `viewOffset`, `lastViewedAt` (the service's account);
    - `/library/metadata/{rk}/posters` and `/library/metadata/{rk}/arts`: the `selected` entry's `ratingKey`, or "" when none.
  - `PlexLibrary.movie_locations() -> list[str]`: the relay paths of every `type == "movie"` section's Locations, through `paths.from_plex`. Unmapped locations are dropped.
  - `class PlexDown(Exception)` and `with_retry(fn: Callable[[], T], sleep=time.sleep, waits=PLEX_RETRY_WAITS_S) -> T`: one try, then one more after each wait. The last failure raises `PlexDown`.
  - **Writer:** `_needs_folder` calls `film_state(disk, plex_key=...)`, mapping the disk path to the relay path and then to `self.plex.film_key_for`, when `self.plex` is set. The writer and the organizer then call one folder the same thing.

- [ ] **Step 1: Write the failing tests** (the module's `StubPlex`; made-up `/data/disk2` paths)

```python
def test_items_walks_the_section_once_with_guids(self):     # 2 listing pages -> every part path mapped; find() after it makes no new listing call
def test_base_guid_cuts_the_edition(self):                   # "plex://movie/abc/edition/imax" -> "plex://movie/abc"
def test_unmatched_items_have_no_film_key(self):             # guid "local://77" -> matched False, film_key_for(...) is None
def test_snapshot_reads_selected_poster_art_locks_and_watch_state(self):
    # posters selected "upload://posters/x", thumb locked; arts selected "metadata://art/y" unlocked; viewCount 2
def test_plex_reads_retry_three_times_then_raise_plex_down(self):   # waits == [5, 15, 45], then PlexDown
def test_movie_locations_are_relay_paths(self):              # a TV section and an unmapped location are left out
```

And in `tests/test_nfo_writer.py`:

```python
def test_folder_whose_names_differ_but_plex_says_one_film_gets_its_nfo(self):
    # "Quiet Bay (2015).mkv" + "QB Directors Cut.mkv", both one Plex item -> movie.nfo written, no nfo_needs_folder event
```

- [ ] **Step 2: Run them.** `... -m unittest test_nfo_plex test_nfo_writer -v`. Expected: the new tests FAIL or ERROR; the rest pass.
- [ ] **Step 3: Implement.** Every Plex read in these functions goes through `with_retry`.
- [ ] **Step 4: Run them, then the full suite.** Expected: `ALL SUITES PASS`.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/plexinfo.py nas/automatic/app/automatic/nfo/writer.py nas/automatic/app/automatic/nfo/constants.py nas/automatic/tests/test_nfo_plex.py nas/automatic/tests/test_nfo_writer.py
git commit -m "NFO: Plex items, snapshots and retried reads; the writer's film test asks Plex too"
```

### Task 3: The Visionary check (`nfo/visionary.py`, shared with W1 Task 15)

If W1 Task 15 has already landed `visionary.py`, check it against this interface and its tests, add only what is missing, and skip Step 3's new file. Otherwise this task builds it. Once it merges, tell the hub, so that W1 Task 15's plan reads "consume `nfo/visionary.py` (built in W7 Task 3)".

**Files:**
- Create: `app/automatic/nfo/visionary.py`
- Modify:
  - `app/automatic/nfo/constants.py`;
  - `site.env.example`: `VISIONARY_URL=`, empty, with a comment (the Visionary state page's address; empty means no Visionary). `deploy.sh` copies `site.env` into the container's `.env` whole, so it needs no change for this.
- Test: `tests/test_nfo_visionary.py`

**Interfaces:**
- Consumes: `release.is_visionary_master`, `Store.get/put`.
- Produces:
  - `VISIONARY_RECENT_S = 6 * 3600` and `VISIONARY_TIMEOUT_S = 5`.
  - `busy_names(state: dict) -> tuple[frozenset[str], bool] | None`. It returns the names to skip and whether a revision runs. The names come from:
    - `movies.selected.items[].name`;
    - `orchestrator.current.source_name` when `orchestrator.current.kind == "movie"`;
    - `orchestrator.finishing.source` and `orchestrator.finishing2.source`, each when its `.movie` is true;
    - `dv_convert.queue[].name` when its `state != "done"`.
    - The bool is whether `orchestrator.revising` is set.
    - It returns None when `orchestrator`, `movies.selected` or `dv_convert.queue` is missing. Then a later Visionary change can't read as "nothing in flight".
  - `Visionary(store, url: str, fetch=None, clock=time.time, log=print)`:
    - `on: bool`: True when `url != ""`.
    - `refresh() -> bool`: one GET of `url + "/api/state"` with `VISIONARY_TIMEOUT_S`.
      - An answer that `busy_names` accepts is saved as kv `visionary.state = {"names": [...], "revising": bool, "at": t}`, and it returns True.
      - No answer, bad JSON, or a missing key returns False and keeps the saved state.
      - With `on` False it makes no call.
    - `skip(name: str, mtime: float, masters_ok: bool = False) -> str | None`, checked in this order:
      1. `"visionary-master"` for any master, unless `masters_ok`;
      2. `"visionary-busy"` when the basename, or the name without its extension, is in the saved names;
      3. `"recent"` when `mtime` is within `VISIONARY_RECENT_S` of `clock()`.
      - Rules 1 and 3 apply with `on` False too (question 4).
      - While `revising` is saved, every master answers `"visionary-busy"`.
      - `masters_ok=True` is the organizer's (the Masters ruling): a finished master, neither busy nor recent, answers None. W1 Task 15's renamer keeps the default, so a master is never renamed.
    - `lookup_live() -> bool`: True once the saved state says Visionary's own name lookup is live. The field is open (question 9); until the hub names it, this is False.
    - `status() -> {"on": bool, "answered": bool, "saved_at": float | None}`.

- [ ] **Step 1: Write the failing tests** (a fake `fetch`; made-up names)

```python
def test_queued_movies_are_skipped(self):              # movies.selected.items[].name
def test_current_movie_is_skipped_but_not_a_current_show(self):
def test_finishing_and_finishing2_movies_are_skipped(self):
def test_dv_convert_queue_is_skipped_until_done(self):
def test_every_master_is_busy_while_revising(self):
def test_masters_are_skipped_by_name(self):            # "Quiet Bay (2015) HDR10 DV upscaled.mkv", ".revised.mkv" too
def test_files_modified_in_the_last_6_hours_are_skipped(self):   # mtime now-6h+60 -> "recent"; now-6h-60 -> None
def test_no_answer_still_moves_using_the_saved_names(self):      # refresh() False; skip() answers from kv visionary.state
def test_invalid_or_incomplete_state_counts_as_no_answer(self):  # bad JSON; no dv_convert.queue -> saved state kept
def test_empty_address_makes_no_call(self):            # fetch never called; master and recent rules still apply
def test_one_get_per_refresh(self):                    # 3 skip() calls after one refresh -> fetch called once
def test_masters_ok_lets_a_finished_master_through(self):  # None for a finished master; busy and recent masters still skipped
def test_lookup_is_not_live_until_visionary_says_so(self): # False with no answer, and until the field is named
```

- [ ] **Step 2: Run them.** Expected: ERROR `No module named 'automatic.nfo.visionary'`.
- [ ] **Step 3: Implement** `visionary.py`, the constants, and the env line.
- [ ] **Step 4: Run them, then the full suite.** Expected: `ALL SUITES PASS`.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/visionary.py nas/automatic/app/automatic/nfo/constants.py nas/automatic/site.env.example nas/automatic/tests/test_nfo_visionary.py
git commit -m "NFO: the Visionary check, one state read per run, saved on the NAS, never waiting for the Mac"
```

### Task 4: Libraries, the scan and the plan

**Files:**
- Create: `app/automatic/nfo/organize_plan.py`
- Modify: `app/automatic/nfo/constants.py`
- Test: `tests/test_nfo_organize_plan.py`

**Interfaces:**
- Consumes:
  - `classify`, `film_groups`, `film_key` (Task 1);
  - `PlexLibrary.item_for`, `film_key_for` (Task 2);
  - `Visionary.skip`, `status` (Task 3);
  - `sorter.film_folder`, `sorter.FILM_FOLDER`, `release.parse_release`, `Paths.to_disk`.
- Produces:
  - **Constants.**
    - `HOLD_REASONS = ("unidentified", "year-mismatch", "name-shared", "folder-taken", "target-exists", "other-volume", "same-name-parent", "visionary-master", "visionary-busy", "recent", "changed", "gone", "mkdir-failed", "interrupted")`.
    - `SIDECAR_SEPS = (".", "-", " ")`.
    - `NOT_SIDECAR_PREFIXES = ("._", ".plexify-", ".magnet-moving-")` and `NOT_SIDECAR_SUFFIXES = (".part", ".tmp", ".magnet-tmp")`.
  - `Move(src: str, dst: str, role: str, size: int, mtime: float)`, frozen. Relay paths; role "video" | "sidecar"; `size` and `mtime` as scanned, for the check before its batch.
  - `Entry` (frozen):
    - `id: str`: sha1 of the sorted sources, first 12 hex, so it is stable across scans;
    - `action: str`: "move" | "hold";
    - `kind: str`: "loose" (in a root or a collection folder) | "several";
    - `title: str, year: int | None`;
    - `named_from: str`: "plex" | "name";
    - `folder: str` (relay path), `join: bool`, `files: tuple[Move, ...]`;
    - `reason: str | None`: one of `HOLD_REASONS`;
    - `detail: str`, `rating_keys: tuple[str, ...]`;
    - `master: bool`: any of its videos is a Visionary master (`is_visionary_master`), so the review marks it and automatic runs hold it (Task 7).
  - `Plan` (frozen):
    - `id, root, built_at`;
    - `visionary: dict` (its `status()`);
    - `entries: tuple[Entry, ...]`;
    - `left: dict`: `{"film_folders": n, "collection_folders": n, "listed": [{"path", "why"}]}`;
    - `to_json() -> dict` and `from_json(d) -> Plan`. `to_json` adds `counts {"films_to_move", "files_to_move", "held"}`.
  - `folder_name(item: PlexItem | None, file_name: str) -> tuple[str | None, str, int | None, str]`, giving `(name, title, year, named_from)`.
    - From a matched Plex item: `film_folder(item.title, item.year)`.
    - Otherwise: `parse_release(file_name)`'s title and year, edition dropped.
    - `name` is None unless it matches `FILM_FOLDER`.
  - `sidecars(videos: list[str], others: list[str]) -> dict[str, list[str]]`:
    - a non-video goes with the video whose stem it starts with, followed by one of `SIDECAR_SEPS`;
    - the longest such stem wins;
    - a video is never a sidecar;
    - the `NOT_SIDECAR_*` names never move.
  - `find_libraries(volumes: list[str], plex_locations: list[str], tv_roots: list[str], exists=os.path.isdir) -> list[str]`. It gives the relay paths of:
    - each volume's top-level `Movies` folder;
    - plus Plex's movie locations, which include `movies-automated` (W8): it is organized like any library folder;
    - with each one inside another dropped, and anything under a TV root (`tv-automated` included) dropped.
  - `is_automated(root: str) -> bool`: the root's last part is `movies-automated`.
  - `Planner(paths, plex: PlexLibrary | None, visionary: Visionary | None, clock=time.time, dev=lambda p: os.stat(p).st_dev)` with:
    - `scan(root: str) -> Plan`;
    - `recheck(entry: Entry) -> str | None`: the same rules applied again to one "move" entry just before its batch. It gives `"gone"` (a source is missing), `"changed"` (a size or mtime differs), a hold reason from the list below, or None to go ahead.

**The scan.** It walks the root, skipping dot folders and `@eaDir`, and calls `classify` on each folder with `plex_key` from `film_key_for`.
- The root's own videos, and a collection folder's own videos, are films of kind "loose". Each gets its folder in the folder it is in.
- A "several" folder's groups are films of kind "several". Each gets its folder inside that folder.
- Film folders and collection folders are counted in `left` and never entered.
- An extras folder directly inside a "several" folder is listed in `left.listed`, because its film is unknown.
- Each film's sidecars move with its videos.

**A film is held**, with the first reason that applies, in this order. Each file asks `visionary.skip(name, mtime, masters_ok=True)` (the Masters ruling):
1. any file is a master and the root is automated: `visionary-master`, since a master never goes into an automated folder. Otherwise a finished master no longer holds its film: the film is a "move" entry with `master: true`, offered in the review;
2. `visionary-busy`;
3. `recent`;
4. `folder_name` gives no name: `unidentified`;
5. the name's year and Plex's year differ: `year-mismatch`;
6. two films in one parent get the same folder name, case ignored: both `name-shared`;
7. the folder exists there but holds another film: `folder-taken`.
   - It is joined (`join: true`) only when every Plex item inside has the same base guid, and every video Plex doesn't list has a matching `film_key`.
   - A folder holding no video is joined.
8. a file of that name is already at the destination: `target-exists`;
9. a source and its parent differ in `dev`: `other-volume`;
10. the folder name equals its parent's, case ignored: `same-name-parent`.

`detail` says the reason in words, with the made-up names in tests.

- [ ] **Step 1: Write the failing tests** (a temp library under `/queue/Disk2/Movies`, `Paths(..., on_disk_at_relay=True)`, `StubPlex`, a fake Visionary)

```python
def test_loose_film_in_the_root_gets_its_own_folder_where_it_is(self):
    # "Quiet.Bay.2015.1080p.BluRay-GRP.mkv", Plex "Quiet Bay" 2015
    self.assertEqual(e.folder, root + "/Quiet Bay (2015)"); self.assertEqual(e.named_from, "plex")
    self.assertEqual(e.files[0].dst, root + "/Quiet Bay (2015)/Quiet.Bay.2015.1080p.BluRay-GRP.mkv")
def test_versions_sidecars_and_stack_parts_share_one_folder(self):
def test_extras_named_after_the_film_move_with_it(self):      # "Quiet Bay (2015)-trailer.mkv" lands in "Quiet Bay (2015)/"
def test_recheck_finds_gone_changed_and_taken(self):
def test_sidecar_goes_to_the_longest_matching_stem(self):      # "Sky-Hook.srt" / "Sky-Hook.Returns.en.srt" beside both videos
def test_revised_copy_is_a_video_and_partials_are_never_sidecars(self):
def test_loose_film_in_a_collection_folder_gets_its_folder_inside_it(self):
def test_folder_of_several_films_becomes_a_collection_folder(self):   # "Box Set/" with 3 films -> 3 entries, folders under "Box Set/"
def test_film_and_collection_folders_are_left_as_they_are(self):      # left == {"film_folders": 2, "collection_folders": 1, ...}
def test_folder_names_use_the_sorters_film_folder(self):
    # Plex title "Sky-Hook: Part II/III?" 2011 -> "Sky-Hook - Part II III (2011)", and FILM_FOLDER matches it
def test_named_from_the_file_when_plex_does_not_know_it(self):  # no item, and an unmatched guid -> named_from "name", no {edition-..}
def test_unidentified_is_held(self):                            # "VID_0001.mkv", no Plex -> hold "unidentified"
def test_year_mismatch_is_held(self):                           # name 2014, Plex 2015
def test_same_name_different_plex_films_are_held_name_shared(self):
def test_existing_folder_is_joined_only_when_it_holds_the_same_film(self):   # join True; another film -> "folder-taken"
def test_a_file_already_at_the_destination_is_held(self):       # "target-exists"
def test_other_device_is_held(self):                            # injected dev -> "other-volume"
def test_never_makes_a_folder_inside_one_of_the_same_name(self):  # "Quiet Bay (2015)/Quiet Bay (2015).mkv" beside a nested film folder -> "same-name-parent"
def test_visionary_master_busy_and_recent_films_are_held(self):   # a busy or recent master, or a source beside one: the whole film held
def test_a_finished_master_is_offered_marked_as_a_master(self):   # "Quiet Bay (2015) HDR10 DV upscaled.mkv", not busy or recent -> move, master True
def test_a_master_in_an_automated_folder_is_held(self):           # loose in "movies-automated" -> hold "visionary-master"; never a folder made there
def test_a_loose_film_in_movies_automated_gets_its_folder_there(self):   # organized like any library folder: "movies-automated/Quiet Bay (2015)/"
def test_extras_folder_in_a_folder_of_several_films_is_left_and_listed(self):
def test_libraries_are_top_level_movies_folders_and_plex_movie_locations(self):
def test_plan_round_trips_through_json(self):
def test_hold_reasons_constant(self):                           # exactly the 14 codes above, in order
```

- [ ] **Step 2: Run them.** Expected: ERROR `No module named 'automatic.nfo.organize_plan'`.
- [ ] **Step 3: Implement** `organize_plan.py` and the constants. The scan reads folder listings and `os.stat` only, never file contents.
- [ ] **Step 4: Run them, then the full suite.** Expected: `ALL SUITES PASS`.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/organize_plan.py nas/automatic/app/automatic/nfo/constants.py nas/automatic/tests/test_nfo_organize_plan.py
git commit -m "Organizer: find Movies libraries and plan a Title (Year) folder for every loose film"
```

### Task 5: The run: batches, gates, rollback and the Plex check

**Files:**
- Create: `app/automatic/nfo/organize_run.py`; `app/automatic/nfo/renames.py` unless W1 Task 15 has landed it (build it to W1 Task 15's interface, with its `test_rename_record_format_is_pinned`)
- Modify: `app/automatic/nfo/constants.py`
- Test: `tests/test_nfo_organize_run.py`

**Interfaces:**
- Consumes:
  - `Plan`, `Entry`, `Move` (Task 4);
  - `PlexLibrary.items(fresh=True)`, `item_for`, `snapshot`, `refresh`, `with_retry`, `PlexDown` (Task 2);
  - `renames.record_rename` (W1 Task 15's interface: `DATA_DIR/renames.jsonl`, one `O_APPEND` write and an fsync per line, never pruned);
  - `NfoHooks.moved(src, dest, is_dir)`;
  - `attention_post` / `attention_clear` (`writer.py`);
  - the posted attention items (kv `attention.posted`).
- Produces:
  - **Constants:** `ORGANIZE_BATCH_MAX = RENAME_GUARD_MAX` (50 films), `ORGANIZE_CHECK_WAIT_S = 1800`, `ORGANIZE_CHECK_POLL_S = 30`.
  - **`Run`:**
    - fields: `id, plan, root, auto: bool, state, note: str | None, batches: int, batches_done: int, films_moved: int, held: list[dict], halt: dict | None, undo: dict | None, started_at, finished_at`;
    - `to_json()` and `from_json()`; saved atomically (temp file, then `os.replace`) as `<data_dir>/<id>.json`;
    - `RUN_STATES = ("queued", "waiting", "moving", "checking", "done", "halted", "undoing", "undone")`.
  - **`art_lost(before: str, locked: bool, after: str) -> bool`.** Lost when:
    - `after` is empty and `before` was not;
    - or `before` starts `upload://` or was locked, and `after` differs.
    - An unlocked `metadata://` default changing to another non-empty one is not a loss (a known false alarm).
  - **`film_loss(before: Snapshot, after: Snapshot | None) -> str | None`.** None means the film is fine. Otherwise one of:
    - `"not scanned"`;
    - `"recreated: <old rk> -> <new rk>"`;
    - `"poster lost"` / `"art lost"` (through `art_lost`);
    - `"watch state changed"` (view count, offset or last viewed).
  - **`MaintenanceLock(path: str)`** with `try_take() -> bool` (`fcntl.flock`, `LOCK_EX | LOCK_NB`) and `release() -> None`. With an empty path it always takes. `pending() -> list[str]` lists the files beside the lock whose names start with its name and a dot (question 2).
  - **`NasLock(state_path: str, chat: str = "Magnet: Automatic", clock=time.time)`** (question 10) with `try_take(what: str, minutes: int) -> bool`, `holder() -> str | None` and `release() -> None`.
    - `try_take` writes `{"holder": f"{chat}: {what}", "since", "chat", "expires"}` under the state's flock, unless another chat holds an unexpired hold. Holding it already is a take.
    - `release` writes `{}` only when the hold is this chat's; another chat's hold is never touched.
    - With an empty path it always takes.
  - **`Runner`:**
    - `Runner(store, paths, plex, hooks, streaming: Callable[[], bool], recheck: Callable[[Entry], str | None], log, data_dir: str, lock_path: str = "", nas_lock: NasLock | None = None, clock=time.time, sleep=time.sleep, rename=os.rename, mkdir=os.mkdir, dev=lambda p: os.stat(p).st_dev, record: Callable[[str, str], None] | None = None)`. `recheck` is `Planner.recheck` (Task 4). `record(old, new)` writes one rename-record line with `by="organizer"`, `kind="file"`; `start_organize` binds `record_rename` to the service's `DATA_DIR`, not the organizer's own `data_dir`;
    - `start(plan: Plan, exclude: frozenset[str], auto: bool) -> Run`: the plan's "move" entries not in `exclude`, in plan order, in batches of `ORGANIZE_BATCH_MAX`;
    - `step(run_id: str) -> Run`: one batch through every gate below, or one wait;
    - `stop(run_id: str) -> Run`: halts before the next batch, with reason "stopped";
    - `recover() -> None`: at startup (see below).
  - **Rollback file** `<data_dir>/<run>.rollback.jsonl`. One JSON line per action, written, flushed and fsynced before the action:
    - `{"op": "mkdir", "path", "at"}`;
    - `{"op": "mv", "src", "dst", "size", "entry", "batch", "at"}`.
    - The directory is fsynced when the file is created.
  - **Attention keys:** `organize-halted`, `organize-plex`, `organize-pipeline-pending`.

**One batch (`step`), gate by gate.** Anything that blocks a gate makes `step` return with the state `waiting` and a `note`, so the thread never blocks for long.
1. **Streams.** While `streaming()`: note "waiting for Plex to finish streaming". It is checked again before each film.
2. **Open alarms.** An open attention item whose key starts `poster-guard` refuses the batch: halt "poster-guard".
3. **The locks.** First `nas_lock.try_take(f"organizer batch {n} of run {run_id}", 30)`, else note "waiting for the NAS lock (<holder>)". Then `MaintenanceLock.try_take()`, else let go of the NAS lock and note "waiting for the library's maintenance lock". Both are held until the batch's check ends.
4. **Check the batch again.** `recheck(entry)` for each film. A reason holds that film with it (`changed`, `gone`, `target-exists`, ...), and the batch goes on without it.
5. **Before.** `snapshot` of each film Plex lists, saved to `<data_dir>/<run>-b<n>-before.json` before anything moves.
6. **Moves**, film by film:
   - `mkdir` the folder, unless joining. A failing mkdir holds that film as `mkdir-failed`, and the batch goes on.
   - Rename the videos, then the sidecars, each only after its own rollback line. Each successful rename gets its rename-record line (`record(src, dst)`) before the next action, so it is on disk before the move is reported done.
   - A failed rename puts that film's moved files back from its own rollback lines, and halts the run "move failed". Every put-back (here, in `recover()` and in Undo) gets its rename-record line too.
7. **Refresh.** `refresh` the batch's new folders and the folders the films left, deduplicated, each by its Plex path, never the whole section.
8. **Check.**
   - Poll `items(section, fresh=True)` every `ORGANIZE_CHECK_POLL_S` until every moved video's new path is listed, for up to `ORGANIZE_CHECK_WAIT_S`. Time while Plex plays doesn't count.
   - Then compute `film_loss` for every film of the batch.
   - A film Plex didn't list before has nothing to lose.
9. **Pass.**
   - Call `hooks.moved(src, dst, False)` for each moved video; the writer then writes the .nfo files as usual.
   - Let go of the maintenance lock, then the NAS lock.
   - Post `organize-pipeline-pending` if `pending()` is not empty.
   - `batches_done += 1`; after the last batch the state is `done`.
10. **Loss.**
    - The run halts, holding `{"film", "reason", "detail"}` (the first loss, with "and N more" when there are others).
    - It posts attention `organize-halted`: the film, what changed, and "Undo puts this run's films back."
    - It lets go of both locks. No notes go for that batch: a kept batch is found by W1's sweep, and an undone one needs none.
11. **`PlexDown`** anywhere halts the run with reason "plex" and posts `organize-plex`.

**`recover()`** handles a run left in `moving` or `checking` by a restart. Any film whose rollback lines show only some of its moves is put back from those lines and held `interrupted`. The batch then goes through steps 7-10 before anything else moves.

- [ ] **Step 1: Write the failing tests** (a temp library, a `StubPlex` whose items change after `refresh`, a fake clock and sleep, `rename` and `mkdir` wrappers that record calls)

```python
def test_batches_hold_at_most_fifty_films(self):             # 120 films -> batches == 3, sizes 50, 50, 20
def test_rollback_line_is_on_disk_before_each_mkdir_and_rename(self):   # the wrappers read the file before acting
def test_renames_never_copy(self):                            # rename raising OSError(EXDEV): no copy call exists, film put back, halted "move failed"
def test_waits_while_plex_plays_and_moves_nothing(self):      # state "waiting", note set, no rename
def test_waits_for_the_maintenance_lock_and_holds_it_through_the_check(self):
def test_takes_the_nas_lock_around_every_batch(self):         # state file: holder "Magnet: Automatic: organizer batch 1 of run r1", chat and expires set; {} after the check
def test_waits_while_another_chat_holds_the_nas_lock(self):  # holder "Magnet: Files: ..." -> "waiting", note names the holder, no rename, the file untouched
def test_an_expired_nas_lock_hold_is_free(self):
def test_releasing_never_frees_another_chats_hold(self):
def test_entry_changed_since_the_plan_is_held_not_moved(self):  # a source resized, and one folded by someone else -> "changed" / "gone"
def test_sidecars_move_only_after_their_video(self):          # the video's rename fails -> the .srt is not moved
def test_a_failing_mkdir_holds_the_film_not_the_run(self):    # "mkdir-failed"; the next film moves
def test_refreshes_only_the_changed_folders(self):            # StubPlex.refreshed == the new folders and the left root, Plex paths
def test_check_passes_and_notes_go_to_the_nfo_writer(self):   # hooks.moved called once per moved video, after the check
def test_recreated_item_halts_after_its_batch_with_an_attention_item(self):   # batch 2 never starts; "organize-halted" posted
def test_lost_poster_art_or_watch_state_halts(self):
def test_unlocked_default_art_change_is_not_a_loss(self):     # art_lost("metadata://art/a", False, "metadata://art/b") is False
def test_not_scanned_after_the_wait_halts(self):              # 1800 s of non-streaming time, then "not scanned"
def test_plex_down_halts_with_organize_plex(self):
def test_open_poster_guard_item_refuses_the_next_batch(self):
def test_stop_halts_before_the_next_batch(self):
def test_restart_mid_batch_puts_back_the_cut_off_film_and_checks_the_batch(self):
def test_pending_pipeline_runs_are_reported_after_the_lock_is_released(self):
def test_organize_constants(self):                            # (50, 1800, 30)
def test_each_move_is_in_the_rename_record(self):
    # one line per moved video and sidecar, pinned format, by "organizer", kind "file", on disk before the next rename;
    # a failed rename's put-back gets its line too
```

- [ ] **Step 2: Run them.** Expected: ERROR `No module named 'automatic.nfo.organize_run'`.
- [ ] **Step 3: Implement** `organize_run.py`, the constants, and `renames.py` if W1 Task 15 hasn't landed it.
- [ ] **Step 4: Run them, then the full suite.** Expected: `ALL SUITES PASS`.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/organize_run.py nas/automatic/app/automatic/nfo/renames.py nas/automatic/app/automatic/nfo/constants.py nas/automatic/tests/test_nfo_organize_run.py
git commit -m "Organizer: batches of 50 under the stream and lock gates, a rollback line before every move, a Plex check after each batch"
```

### Task 6: Undo

**Files:**
- Modify: `app/automatic/nfo/organize_run.py`
- Test: `tests/test_nfo_organize_run.py` (new cases)

**Interfaces:**
- Consumes: the rollback file (Task 5).
- Produces:
  - `undo_file(rollback_path: str, rename=os.rename, rmdir=os.rmdir, lexists=os.path.lexists, record=None) -> dict`. It returns `{"put_back": n, "left": [{"path", "why"}], "folders_removed": [...], "folders_left": [...]}`. It replays the lines newest first:
    - **`mv`:** put `dst` back at `src` only when `dst` exists and `src` is free. Otherwise list it ("its old place is taken", "it is no longer there"). It never overwrites. Each file put back gets its rename-record line, `record(dst, src)` (`by="organizer"`), before the next action; Task 8's command line passes the same `record`.
    - **`mkdir`:** this is the only delete the organizer makes. It is `rmdir` of a folder this run made (the line is the proof), after this run's moves out of it, when `os.listdir` is empty. A folder holding anything stays and is listed: a `movie.nfo` the writer put there, the NAS's `@eaDir`, a dot file.
    - A folder the run joined is never removed, even when empty.
    - No file is ever deleted.
  - `Runner.undo(run_id: str) -> Run`:
    - allowed for a `done` or `halted` run, else `ValueError`;
    - sets `undoing`, and `step` then replays it in slices of `ORGANIZE_BATCH_MAX` films, under the stream gate and both locks of Task 5 (the NAS lock first);
    - before each slice, one `visionary.refresh()`; a file Visionary is busy with, or one modified in the last 6 hours, is not put back and is listed ("Visionary is using it", "changed in the last 6 hours"), with the rest of its film;
    - after each slice, the Plex check of Task 5 steps 5, 7 and 8 on the films put back (before-file `<run>-u<n>-before.json`); a loss halts the undo with `organize-halted`, as a run's would;
    - afterwards it refreshes the touched folders, calls `hooks.moved(dst, src, False)` for each file put back, and adds each film put back to kv `organize.declined` (src -> `[size, mtime]`), so the next scan doesn't offer it again until a file changes;
    - anything it could not undo (files and folders left) is posted as attention `organize-undo-left`: the count and the first paths, "Files that could not go back are listed in Files." Nothing left clears it;
    - then it clears `organize-halted` and stores the result in `run.undo`, with state `undone`.

- [ ] **Step 1: Write the failing tests**

```python
def test_undo_puts_every_file_back_newest_first(self):
def test_undo_never_overwrites(self):                         # a new file at the old place -> left, listed, the moved file untouched
def test_undo_removes_only_folders_it_made_and_only_when_empty(self):
    # made + empty -> removed; made + "movie.nfo" -> left and listed; made + "@eaDir/" -> left;
    # a joined folder emptied by the undo -> kept; no unlink/remove call is ever made
def test_undo_waits_while_plex_plays(self):
def test_undo_tells_the_nfo_writer_and_clears_the_halt(self):
def test_undo_of_a_running_run_is_refused(self):
def test_undo_puts_backs_are_in_the_rename_record(self):     # one line per file put back, old = the moved path, new = the old place
def test_undo_takes_the_nas_lock_around_every_slice(self):
def test_undo_leaves_a_film_visionary_is_using_or_changed_in_6_hours(self):   # listed with its reason; its other files stay put too
def test_undo_checks_plex_after_each_slice_and_halts_on_a_loss(self):
def test_undone_films_are_not_offered_again_until_a_file_changes(self):        # organize.declined holds them; a resized source is offered
def test_what_undo_could_not_put_back_is_an_attention_item(self):              # "organize-undo-left"; a clean undo clears it
```

- [ ] **Step 2: Run them.** Expected: the new tests FAIL.
- [ ] **Step 3: Implement** `undo_file` and `Runner.undo`.
- [ ] **Step 4: Run them, then the full suite.** Expected: `ALL SUITES PASS`.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/organize_run.py nas/automatic/tests/test_nfo_organize_run.py
git commit -m "Organizer: Undo replays the rollback newest first, never overwrites, removes only empty folders it made"
```

### Task 7: The organizer service: offers, the setting, endpoints and startup

**Files:**
- Create: `app/automatic/nfo/organize.py`
- Modify:
  - `app/automatic/api.py`: `api.organize = None`, the routes, `Conflict` answering 409;
  - `app/automatic/__main__.py`: `start_organize`;
  - `app/automatic/nfo/constants.py`;
  - `site.env.example` and `deploy.sh`: `ORGANIZE_AUTO=0` and `ORGANIZE_LOCK=`, each with a comment; `deploy.sh` mounts the lock's folder at the same path when `ORGANIZE_LOCK` is set, refusing a folder the service uses itself, as it does for library mounts (question 1).
- Test: `tests/test_nfo_organize_api.py` (the real handler on a free port, as `test_nfo_api` does)

**Interfaces:**
- Consumes:
  - `NfoContext` (`store, paths, roots, plex, log, streaming, clock, attention`);
  - `NfoHooks(ctx.store, ctx.roots, ctx.paths, ctx.log)`, built here as `watch_run` builds its own;
  - `Planner`, `find_libraries`, `Runner`, `Visionary`;
  - `sorter.relay_map` (the relay volumes).
- Produces:
  - `ORGANIZE_EVERY_H = 6`: how often already-known libraries are scanned for new loose films. The scan is deferred, not skipped, while Plex plays.
  - `class Conflict(Exception)`: the route answers 409 `{"error": str(e)}`.
  - **`Organizer(ctx, runner: Runner, planner: Planner, visionary: Visionary, volumes: list[str], env_auto: bool, data_dir: str)`:**
    - **`tick()`** does three things.
      1. **New libraries.** It finds libraries. A root not in kv `organize.libraries` is new: one `visionary.refresh()`, then `scan`.
         - Any "move" entry means state `offered`, and attention `organize-review` is posted. Its title is "Films to put in their own folders"; its detail is "<n> films in <root>. Nothing moves until you approve the plan in Files."
         - No "move" entry means state `organized`.
         - The first organize of a library always needs review.
      2. **Known libraries**, every `ORGANIZE_EVERY_H`: the same scan. Entries in kv `organize.declined` (src -> `[size, mtime]`, unchanged since) are left out.
         - With `auto` on, the new move entries named from Plex run without review: one `visionary.refresh()` per run, and the plan is kept as the run's record.
         - Masters (the Masters ruling): until `visionary.lookup_live()`, an automatic run holds every `master: true` entry as `visionary-master`, leaves it out of the run, and finds it again at the next scan. Once the lookup is live, a master entry runs like any film. A reviewed plan still offers it, marked.
         - Collection folders (cross-check ruling 5): an automatic run never makes one. Every entry of kind "several" (its folder would become a collection folder) is left out of the run, and its folder is offered for review instead. A loose film inside an existing collection folder still runs; that makes no new collection folder.
         - With more than `ORGANIZE_BATCH_MAX` of them, or any named from the file name, nothing runs and the review is offered.
         - With `auto` off, the review is offered.
      3. **Runs.** One `runner.step` for the active run or undo, if any.
    - `run(interval=60)`: the loop. It calls `runner.recover()` once first.
    - `overview()`, `plan(pid)`, `scan(body)`, `approve(body)`, `run_status(rid)`, `undo(body)`, `stop(body)`, `settings()`, `set_settings(body)`: the routes below.
    - kv `organize.auto` defaults to `env_auto`.
    - **Approving:**
      - one `visionary.refresh()` (the run's own state read), then `runner.start`;
      - the library becomes `organized`;
      - `organize-review` is cleared once no library is `offered`;
      - the approve body's `exclude` ids go into `organize.declined` (question 7).
  - **`start_organize(ctx, api, volumes) -> Organizer | None`** in `__main__.py`. Called after `start_nfo`, only when the .nfo writer is on and `ctx.plex` is set (question 8). It builds the parts from:
    - `ORGANIZE_AUTO` ("1", "true" or "yes" is on; default off);
    - `ORGANIZE_LOCK`;
    - `VISIONARY_URL`;
    - `DATA_DIR + "/organize"`;
    - the runner's `record`: `record_rename` bound to `DATA_DIR` itself, so the rename record is the service's one `DATA_DIR/renames.jsonl`.
    - Then it starts the thread named `organize`. The startup log line gains `organizer on|off`.

**Interface block for Files (Task 9) and Automatic's Mac client (Task 10).** Wire keys are snake_case. Every route needs the token like every `/v1` route. Every route answers 404 `{"error": "no such endpoint"}` when the organizer is off; an older NAS answers the same.

| Route | Body | Answer |
|---|---|---|
| `GET /v1/organize` | | `{"auto": bool, "libraries": [{"root", "state": "new"\|"offered"\|"organized", "plan": id\|null, "moves": n, "held": n}], "run": Run\|null, "last": Run\|null}` |
| `GET /v1/organize/plan?id=P` | | Plan (below); 404 for an unknown id |
| `POST /v1/organize/scan` | `{"root"?: str}` | `{"queued": true}`; the `organize` thread builds the plan, and `GET /v1/organize` shows its id |
| `POST /v1/organize/approve` | `{"plan": P, "exclude": [entry id]}` | `{"run": R}`, or `{"run": null, "declined": n}` when nothing is left to move; 409 when a newer plan exists for the root or a run is active |
| `GET /v1/organize/run?id=R` | | Run (below) |
| `POST /v1/organize/undo` | `{"run": R}` | `{"undo": R}`; 409 unless the run is `done` or `halted` |
| `POST /v1/organize/stop` | `{"run": R}` | Run (halts before its next batch; no Mac UI, for the hub) |
| `GET` / `PUT /v1/organize/settings` | `{"auto": bool}` | `{"auto": bool}`; 400 unless `auto` is a bool (no Mac UI) |

```json
Plan: {"id", "root", "built_at",
       "visionary": {"on", "answered", "saved_at"},
       "counts": {"films_to_move", "files_to_move", "held"},
       "left": {"film_folders", "collection_folders", "listed": [{"path", "why"}]},
       "entries": [{"id", "action": "move"|"hold", "kind": "loose"|"several", "title", "year",
                    "named_from": "plex"|"name", "folder", "join", "master": bool,
                    "files": [{"src", "dst", "role": "video"|"sidecar", "size", "mtime"}],
                    "reason": null|<HOLD_REASONS code>, "detail"}]}
Run:  {"id", "plan", "root", "auto", "state": <RUN_STATES>, "note", "batches", "batches_done",
       "films_moved", "held": [{"entry", "reason", "detail"}],
       "halt": null|{"film", "reason", "detail"},
       "undo": null|{"put_back", "left", "folders_removed", "folders_left"},
       "started_at", "finished_at"}
```

- [ ] **Step 1: Write the failing tests**

```python
def test_a_new_library_is_scanned_and_offered_for_review(self):   # attention "organize-review"; GET /v1/organize: state "offered", moves 2
def test_an_organized_library_offers_nothing(self):               # all films in folders -> "organized", no attention
def test_nothing_moves_without_approve(self):                     # 10 ticks over an offered plan -> no rename call
def test_approve_starts_a_run_with_the_excluded_entries_left(self):
def test_approve_refuses_a_stale_plan_or_a_second_run(self):      # 409 both
def test_excluded_entries_are_not_offered_again_until_they_change(self):
def test_later_loose_films_get_the_same_offer(self):
def test_auto_mode_runs_later_drops_without_review(self):
def test_auto_mode_is_off_by_default_and_never_runs_a_first_organize(self):
def test_auto_mode_offers_review_for_more_than_fifty_or_name_only_films(self):
def test_auto_mode_never_makes_a_collection_folder(self):         # a folder of 3 films -> left out, offered for review; a loose film in a collection folder still runs
def test_auto_mode_holds_masters_until_visionarys_lookup_is_live(self):
    # a finished master loose in a root: auto run leaves it held "visionary-master"; a reviewed plan offers it with master True;
    # once lookup_live() is True the next auto run moves it
def test_scan_waits_while_plex_plays(self):
def test_undo_and_stop_routes(self):                              # undo of a done run -> {"undo": R}; of a running one -> 409
def test_settings_default_from_env_and_put_persists(self):        # PUT {"auto": "yes"} -> 400
def test_routes_are_404_when_the_organizer_is_off(self):          # exactly {"error": "no such endpoint"}
def test_organizer_needs_plex_to_start(self):                     # start_organize(ctx with plex None) is None
```

- [ ] **Step 2: Run them.** Expected: FAIL (404 on every new route).
- [ ] **Step 3: Implement** `organize.py`, the routes, `start_organize`, and the env and mount lines.
- [ ] **Step 4: Run them, then the full suite.** Expected: `ALL SUITES PASS`.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/organize.py nas/automatic/app/automatic/nfo/constants.py nas/automatic/app/automatic/api.py nas/automatic/app/automatic/__main__.py nas/automatic/site.env.example nas/automatic/deploy.sh nas/automatic/tests/test_nfo_organize_api.py
git commit -m "Organizer: new Movies libraries offered for review, later drops too, an automatic setting off by default, /v1/organize"
```

### Task 8: The dry run, the deploy and the first real checks

**Files:**
- Modify: `app/automatic/nfo/organize.py` (the command line), `app/automatic/__main__.py` (`start_organize` uses `organize_parts()`)
- Test: `tests/test_nfo_organize_api.py` (new cases)

**Interfaces:**
- Consumes: `organize_parts()`, the one helper `start_organize` uses to build `Paths`, `PlexLibrary`, `Planner` and `Runner` from the env (factored out in this task); `step1.describe`; `PlexLibrary.find`.
- Produces:
  - **`python3 -m automatic.nfo.organize plan [--root R] [--rename-check]`**, run inside the container.
    - It scans every library (or `R`), writes nothing to the library, and saves each plan under `DATA_DIR/organize/`.
    - It prints one JSON line: `{"libraries": n, "films_to_move": n, "files_to_move": n, "held": {reason: n}, "left": {"film_folders": n, "collection_folders": n}, "rename_risk": n}`.
    - With `--rename-check`, each moved video Plex lists is described twice with `describe(name, folder, streams, "movie")`: once with its old folder's name and once with the planned one. `rename_risk` counts the files whose `planned_name` differs, since a new folder must not change what the renamers do next. The target is 0.
    - Pacing: `PLEX_CALLS_PER_S`, and it stops while `streaming()`.
  - **`python3 -m automatic.nfo.organize undo RUN`:** `undo_file` on that run's rollback, for when the service can't run its own Undo, with the same rename-record `record` as the service. It prints the result dict and exits 1 when anything was left.

- [ ] **Step 1: Write the failing tests:** `test_plan_command_counts_and_moves_nothing` (a temp library, `StubPlex`; no rename or mkdir call); `test_rename_check_counts_a_folder_that_would_change_a_name`; `test_undo_command_exits_nonzero_when_something_is_left`.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement** the command line and `organize_parts()`.
- [ ] **Step 4: Run them, then the full suite.** Expected: `ALL SUITES PASS`.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/organize.py nas/automatic/app/automatic/__main__.py nas/automatic/tests/test_nfo_organize_api.py
git commit -m "Organizer: a dry run over the real library, and Undo from the command line"
```

- [ ] **Step 6: Deploy with the automatic setting off** (the deploy rules in Global Constraints; no owner's OK to wait for). The order is the hub's (cross-check ruling 3).
  - First, the owner's private `site.env` gets `VISIONARY_URL`, `ORGANIZE_LOCK` and `NAS_LOCK_STATE` (questions 1, 4 and 10), with `ORGANIZE_AUTO` left off.
  - Pull, run the full suite and push.
  - Tell the hub the deploy is starting.
  - Check Plex sessions, and take the NAS lock with `--chat "Magnet: Automatic"`. Then run `bash nas/automatic/deploy.sh` as short ssh calls, any long step detached with a log, each step verified; a dropped call is UNKNOWN until checked.
  - Nothing moves at this deploy: a first organize always waits for review, and the setting is off.
  - Expected:
    - the container is `Up (healthy)`;
    - the log line says `organizer on`;
    - `GET /v1/organize/settings` answers `{"auto": false}`;
    - a Visionary answer is saved on the NAS during the deploy (one `visionary.refresh()` from the command line, with `"answered": true`), so the first runs have names to skip even if the Mac is closed;
    - `NasLock` sees the shared lock: `nas-lock status` on the host names the deploy's hold while the container reads the same holder.
  - Tell the hub the deploy is verified.
- [ ] **Step 7: The dry run on the owner's library** (Plex sessions checked, the NAS lock taken with `--chat "Magnet: Automatic"`): `docker exec magnet-automatic python3 -m automatic.nfo.organize plan --rename-check`.
  - Expected: `"rename_risk": 0`, and `films_to_move` equal to the loose count the hub expects. Every film has had its own folder since 12-21, apart from new drops.
  - Report the counts (counts only) to the hub.
  - Any `rename_risk` above 0 is a bug: fix it with a failing synthetic test first, then rerun.
- [ ] **Step 8: Watch the first offer.**
  - Only after the dry run checks out, and with the owner's yes through the hub, the owner's private `site.env` gets `ORGANIZE_AUTO=1` (the other settings went in at Step 6).
  - Deploy again under Step 6's checks.
  - Expected for the next loose film:
    - an automatic run of one batch;
    - its check passes;
    - `movie.nfo` appears in the new folder;
    - `GET /v1/organize` shows `last.state == "done"`.
- [ ] **Step 9: Tell Magnet: Update collection** (through the hub):
  - W7's automatic mode is live, so W2's weekly loose-movies sweep can be retired (their change);
  - questions 1 and 2 (the lock's folder, and draining queued pipeline runs).
- [ ] **Step 10: Report to the hub** in 3-5 lines: the suite, the dry-run counts, the first automatic run, anything held and why.

### Task 9: The review sheet (owner: Magnet: Files)

Files builds it; Automatic supplies the endpoints (Task 7's interface block) and the client (Task 10). The executor hands this task to Files through the hub with this section and Task 7's interface block.

**Files:**
- Create: `macapp/shuttle/OrganizeSheet.swift`. A new shuttle file needs no `build.sh` or `run.sh` change; both glob `shuttle/*.swift`.
- Modify: `macapp/RootView.swift`, one line: `.modifier(OrganizeReviewPrompt())` beside `.modifier(UnmatchedReviewPrompt())`. **This is App & releases' file: tell App before this edit (Task 11b).**
- Test: `tools/tests/files/main.swift`

**Interfaces:**
- Consumes: the `/v1/organize/*` replies (Task 7). They are decoded with `Wire.decoder` (snake_case keys), as `NASMove` is.
- Produces (Files never imports Automatic; Task 10 fills the service, as with `NASMoveService`):

```swift
struct OrganizeMove: Decodable, Hashable { let src: String; let dst: String; let role: String }
struct OrganizeEntry: Decodable, Identifiable, Hashable {
    let id, action, kind, title, namedFrom, folder, detail: String
    let year: Int?; let join: Bool; let master: Bool; let files: [OrganizeMove]; let reason: String?
}
struct OrganizePlan: Decodable { let id, root: String; let builtAt: Double; let counts: Counts; let entries: [OrganizeEntry]
    struct Counts: Decodable { let filmsToMove, filesToMove, held: Int } }
struct OrganizeRun: Decodable { let id, plan, state: String; let note: String?; let batches, batchesDone, filmsMoved: Int
    let halt: Halt?; struct Halt: Decodable { let film, reason, detail: String } }
struct OrganizeOverview: Decodable { let libraries: [Library]; let run: OrganizeRun?; let last: OrganizeRun?
    struct Library: Decodable { let root, state: String; let plan: String?; let moves, held: Int } }
struct OrganizeService {
    var overview: () async throws -> OrganizeOverview
    var plan: (String) async throws -> OrganizePlan
    var approve: (_ plan: String, _ exclude: [String]) async throws -> String?   // run id; nil when nothing is left to move
    var run: (String) async throws -> OrganizeRun
    var undo: (String) async throws -> Void
}
@MainActor final class OrganizeReview: ObservableObject {
    static let shared: OrganizeReview
    static var service: OrganizeService?          // nil until Automatic is set up: open() does nothing
    func open() async                              // loads every offered plan and shows the sheet
}
struct OrganizeSheet: View
struct OrganizeReviewPrompt: ViewModifier         // .sheet(isPresented: $review.showing)
```

**The sheet**, built like `MoveToFolderSheet`:
- one section per offered library;
- each "move" entry is a row with a checkbox (ticked by default), the new folder's name, and the files under it in a disclosure;
- a `master` entry's row is marked as a Visionary master (hub, 12-21: reviewed runs offer finished masters, marked). The wording is Files';
- the "hold" entries in a section "Left where they are", each with its `detail`, and no checkbox;
- a close X top-right that does what Esc does (Cancel: nothing changes, the attention item stays);
- the confirm button "Organize N Films", where N is the ticked count. It sends the unticked ids as `exclude`.
- After approval the sheet follows the run: its state and `note`, polled every 5 s while open.
- Undo shows only for a `done` or `halted` run, with a confirmation: "Put the N films of this run back where they were?"
- No other controls (UI only as named). The rest of the copy is Files' call, within the Global Constraints' UI rules.

- [ ] **Step 1: Write the failing tests** in `tools/tests/files/main.swift`:
  - `organize plan decodes` (a made-up plan with one move and one hold);
  - `unticked entries go as exclude`;
  - `held entries are listed and never tickable`;
  - `a master entry decodes and its row is marked`;
  - `undo shows only for a done or halted run`;
  - `no service: open does nothing`.
- [ ] **Step 2: Run the Files suite.** `tools/tests/run.sh 2>&1 | sed -n '/= files =/,/= proxy discipline =/p'`. Expected: BUILD FAILED (`OrganizePlan` not found).
- [ ] **Step 3: Implement** `OrganizeSheet.swift`. Tell App (Task 11b), then add the RootView line.
- [ ] **Step 4: Run the Files suite, then `macapp/build.sh`.** Expected: PASS; exit 0.
- [ ] **Step 5: Commit**

```bash
git add macapp/shuttle/OrganizeSheet.swift macapp/RootView.swift tools/tests/files/main.swift
git commit -m "Files: the organizer's review sheet: approve the plan, follow the run, undo it"
```

### Task 10: Automatic's Mac side: client, bridge and banner

**Files:**
- Modify:
  - `macapp/Automatic.swift`: `AutoClient` calls, beside `movesJSON`;
  - `macapp/FilesLibrary.swift`: fill `OrganizeReview.service` in `FileTagsFeed.connect`, beside `RelayStore.nasMoves`;
  - `macapp/AutomaticViews.swift`: `AutoBanners`.
- Test: `tools/tests/automatic/main.swift`

**Interfaces:**
- Consumes: Task 9's `OrganizeService`, `OrganizeReview`; Task 7's routes.
- Produces:

```swift
extension AutoClient {
    func organizeJSON() async throws -> Data                        // GET v1/organize
    func organizePlanJSON(_ id: String) async throws -> Data        // GET v1/organize/plan?id=
    static func organizeApproveBody(plan: String, exclude: [String]) -> [String: Any]
    func organizeApprove(plan: String, exclude: [String]) async throws -> Data   // POST v1/organize/approve
    func organizeRunJSON(_ id: String) async throws -> Data         // GET v1/organize/run?id=
    func organizeUndo(_ run: String) async throws                   // POST v1/organize/undo
}
```

- **Banner.** Every attention item whose key starts `organize-` shows as an `AutoBanner` with its title and detail:
  - `organize-review` uses tint warn, with the action "Review..." running `Task { await OrganizeReview.shared.open() }`;
  - `organize-halted` uses tint bad, with the same action;
  - `organize-plex` and `organize-pipeline-pending` use tint warn and have no action.
- An older NAS never posts these keys, so nothing shows.

- [ ] **Step 1: Write the failing tests:** `organize approve body carries plan and exclude` (`organizeApproveBody(plan: "p1", exclude: ["a"])` gives `["plan": "p1", "exclude": ["a"]]`); `organize paths` (the plan id is percent-encoded in the query).
- [ ] **Step 2: Run the Automatic suite.** `tools/tests/run.sh 2>&1 | sed -n '/= automatic =/,/= tailnet =/p'`. Expected: BUILD FAILED.
- [ ] **Step 3: Implement** the calls, the bridge and the banner.
- [ ] **Step 4: Run the Automatic and Files suites, then `macapp/build.sh`.** Expected: PASS, PASS; exit 0.
- [ ] **Step 5: Commit**

```bash
git add macapp/Automatic.swift macapp/FilesLibrary.swift macapp/AutomaticViews.swift tools/tests/automatic/main.swift
git commit -m "Automatic: the organizer's client calls, its Files bridge and its attention banners"
```

- [ ] **Step 6: Install and try it** (after Task 8's deploy; installs only via the hub's install tool).
  - With the owner's yes through the hub, Files makes a test folder inside a Movies root holding two tiny made-up files, `Quiet Bay (2015).mkv` and `Sky-Hook (2011).mkv`. That is a folder of several films, so the reviewed path is offered.
  - Open the sheet from the banner, approve, and follow the run to `done`. Then Undo it: its two folders go when they are empty. If the writer has already put a `movie.nfo` in one, Undo leaves that folder and lists it.
  - Take a screenshot of each state for the hub.
  - Deleting the test folder afterwards is the owner's call (deletes are permanent).

### Task 11: Tell App & releases

- [ ] **(a) When W7 is done** (Tasks 1-10 merged and Task 8's checks reported), send Magnet: App & releases these lines through the hub, for the README and the 1.4.0 release notes:
  - "New Movies libraries: Magnet offers to give every film its own Title (Year) folder. You approve the plan in Files; the NAS moves the films in batches, checks each one in Plex, and can undo the whole run."
  - "Films dropped in loose later get the same offer."
- [ ] **(b) Before touching** `macapp/build.sh`, `tools/tests/run.sh`, `macapp/RootView.swift` or the README, tell App first, with the exact change. In W7 that is only Task 9's RootView line (`.modifier(OrganizeReviewPrompt())`). No W7 task touches `build.sh`, `run.sh` or the README.
