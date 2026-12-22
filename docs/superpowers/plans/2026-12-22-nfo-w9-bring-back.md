# .nfo W9: bringing an offloaded item back Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One idempotent NAS-service operation turns an offloaded film or show (only its .nfo left, in a
`movies-offloaded` or `tv-offloaded` folder) back into a real folder in an automated root: it chooses the links
that fit, grabs them on the seedbox, lets the sorter place the files, and moves the .nfo in beside them. A
minimal Offloaded list in Magnet is its first caller; the future offload mechanism will call the same operation.

**Architecture:**
- New NAS modules in `automatic.nfo`:
  - `offload.py`: the offloaded items (read from every volume's offloaded folders), strays, and the guarded
    delete step for the first test;
  - `bringback.py`: link choice (`choose`), the operation (`BringBack.start`, `BringBack.tick`) and its rows.
- `sonarr.py` gains series lookup, monitoring and series-path calls; `nfo/service.py` gains the endpoints;
  `nfo/score.py` gets a stable seed.
- On the Mac, Automatic gets the Offloaded list (one action) against the endpoints.
- Nothing here decides what to offload or when: the offload mechanism stays on hold (design 7c).

**Tech Stack:** NAS: Python 3.12 stdlib, `unittest`. Mac: Swift 6 / SwiftUI, the `swiftc` suites in `tools/tests/`.

**Spec:**
- `~/magnet-hub/projects/nfo/design.md` (private), sections 7c and 7d, with 10.5 (stated or evidenced values
  for anything destructive).
- The master plan's W9 and L1b rows (private), and the hub's rulings of 2026-12-22 (below).
- W1 (on main since the squash): `NfoHooks.moved`, `attention_post` / `attention_clear`, `Link`, `units.covers`,
  the sorter's `place_tv`, `copy_when_done`, `_roomiest` and `FLOOR_BYTES`.

## Hub rulings (2026-12-22) that bind W9

- **Folders:** each volume holding a manual Movies or TV folder has `movies-automated` / `tv-automated` (Plex
  locations) and `movies-offloaded` / `tv-offloaded` (not in Plex, not watched). Moves between them are
  same-volume renames. All twelve exist (W8, verified 2026-12-22).
- **Offloaded** means the .nfo sits in an offloaded folder: `tv-offloaded/<Show>/tvshow.nfo`,
  `movies-offloaded/Title (Year)/movie.nfo`. An .nfo-only folder inside a library root is a stray: an attention
  item, never offloaded.
- **Room (A15 amended):** the best links go on the .nfo's own volume if they fit with the margin; else the
  roomiest other volume that fits (its automated folder; the .nfo moves with it); a smaller link only if the
  best fits nowhere; nothing fits: no grab, an attention item with the sizes. The seedbox must have room too.
  The chosen links and target are reported before any grab.
- **Sonarr:** before an offloaded show's files are deleted, its episodes are unmonitored; on bring-back the
  series path follows the new folder and the episodes are re-monitored. W6's missing-episode check skips
  offloaded shows.
- **Visionary** may move an item out of an automated folder into the manual root on the same volume; for TV,
  Sonarr's series path follows.
- **The first test** (design 7d): two shows stored as whole-season files are replaced by individual episodes
  and start as offloaded. The owner's yes covers exactly the four named files. Their links are checked before
  any delete (alive with seeders from the seedbox, each episode its own file, the quality bar met on stated or
  evidenced values).

## Rulings Automatic made for this plan (sent to the hub with it)

- **R1. The .nfo moves first.** Bring-back moves the .nfo into the new folder before it grabs, so every arrival
  updates that same doc (W1 writes an arrival into the folder's .nfo; arriving into a folder with no .nfo would
  start a second one). A folder with an active bring-back row is not a stray. Cost if wrong: an .nfo-only folder
  sits in an automated root for the length of the download, and Plex ignores it because it holds no media.
- **R2. Margin:** the sorter's floor (`FLOOR_BYTES`, 50 GB) plus 10% of the grab, on the target volume. Seedbox:
  its free space minus its minimum free must hold the whole grab, or the row waits and checks again on each
  tick, never taking a worse link. A grab larger than the seedbox can ever hold (its quota minus the minimum)
  is split into per-season links; with none, nothing is grabbed and an attention item says why.
- **R3.** A link with no known size is never chosen. Its target is put in `nfo.meta.first`, so W4 fetches the
  torrent's metadata first.
- **R4.** Sonarr is touched only when it has the series (found by the .nfo's tvdb id). The path is set and the
  episodes re-monitored when the row is done, never before the files land, so Sonarr has nothing to grab by
  itself. Sonarr has to see the automated folders (its container mounts them). Until it does, each Sonarr
  step raises one attention item ("Sonarr can't see tv-automated") and bring-back carries on.
- **R5. Visionary's moves:** Automatic acts on the `moved` note Visionary already sends to `/v1/nfo/notes`. No
  new endpoint.
- **W6's skip** of offloaded shows is folded into the W6 plan, not built here: W6's missing-episode check
  passes over any show whose tvshow.nfo sits in an offloaded folder.
- **R6. Stable seed:** the big number's Monte Carlo seed is the doc's first external id (tvdb, tmdb, imdb, then
  the Plex guid). The .nfo path is used only when it has none.

### The hub's answer to R1-R6 (12-22)

- **R1 accepted, with two additions.** W6's missing-episode check also skips a show with an active bring-back
  row: once its .nfo is in the automated folder it is no longer in an offloaded folder, and W6 would see a show
  with no episodes and start grabs of its own. A bring-back that ends with no files landed (cancelled, or no
  link left) moves the .nfo back to its offloaded folder, with an attention item saying why. Tests (Task 3):
  `test_w6_skips_a_show_being_brought_back`, `test_a_bring_back_with_nothing_landed_puts_the_nfo_back`.
- **R2, R3, R6 accepted.** For R3, the Offloaded list (Task 7) shows why each row is waiting (link details,
  seedbox room, and so on), so a row never just looks idle.
- **R4, fixed:** re-monitor only after `set_path` succeeded and a rescan shows Sonarr sees the files at the new
  path. If Sonarr can't see the folder, the episodes stay unmonitored and the attention item says so; otherwise
  Sonarr, still pointing at the old empty path, would search for every episode and grab the whole show again.
  Test (Task 4): `test_no_remonitor_when_sonarr_cannot_see_the_folder`. Sonarr's tv-automated mounts are the
  NAS hub's (`/tv1-automated`, `/tv2-automated`, `/tv3-automated`), added on Automatic's go; adding them as
  root folders and moving series paths stays here.
- **R5, corrected:** Visionary sends no moved note today (it skips `/v1/nfo/notes`, OK'd 12-22, since W1's sweep
  catches moves). Sonarr's path follows any move W1 detects, by note or by sweep, whoever made it (Visionary,
  Files, by hand). Visionary will post the moved note for its TV moves as a fast path. Tests (Task 5): the note
  test and `test_sonarr_follows_a_move_the_sweep_found`.
- **Before W9 runs anything that takes the NAS lock from inside the container:** the container runs as
  `hostname: magnet-automatic` (done in compose, 7d624c4), the hostname the NAS lock allows.

## Global Constraints

- NAS: Python 3.12 stdlib only. Every new behaviour is test-first (`unittest`, a failing test seen before the code).
- Public repo: no real titles, usernames, hostnames, tailnet addresses or NAS volume names in code, tests or
  this plan; made-up titles only ("Made Up Show (2019)").
- Deletes are permanent. The only delete in W9 is Task 4's, and it takes an explicit file list, refusing any path
  or size not on it.
- Every batch that moves or deletes takes `nas-lock` with `--chat "Magnet: Automatic"`, waits for no Plex
  stream (stream-guard idle), and logs each path before acting.
- A Visionary master is never placed in, or moved into, an automated folder.
- Panels in Magnet: a visible X (= Esc), no left accent bars, SF Symbols or SVG icons, no emoji; inert controls
  are hidden, not disabled.

## Review Focus

- **The same call twice:** a second `start` for an item already in progress returns the existing row and grabs
  nothing new; a second `start` after done says done.
- **A link already in qBittorrent** (same infohash, from an earlier try or by hand) is reused, not added again.
- **The target volume fills up between choice and copy:** the sorter's floor refuses the copy; the row reports
  "waiting for room" with the sizes and never deletes or moves the .nfo back on its own.
- **A show split across links** (season packs plus one complete-series pack): choice never grabs two links for
  the same episode; the cover is checked against every unit in the .nfo.
- **An offloaded folder holding more than its .nfo** (a stray video left behind): it is not listed as
  offloaded; an attention item names what else is there.

---

### Task 1: Offloaded items and strays

**Files:**
- Create: `nas/automatic/app/automatic/nfo/offload.py`
- Modify: `nas/automatic/app/automatic/nfo/service.py` (endpoint), `nas/automatic/app/automatic/api.py` (route)
- Test: `nas/automatic/tests/test_nfo_offload.py`

**Interfaces:**
- Produces:
  - `OFFLOADED = {"movies": "movies-offloaded", "tv": "tv-offloaded"}`, `AUTOMATED = {"movies": "movies-automated", "tv": "tv-automated"}`
  - `@dataclass Offloaded(kind: str, volume: str, folder: str, nfo: str, title: str, year: int | None, size: int | None, links: int, alive: int)`.
    Paths are relay paths (`/queue/<Volume>/...`); `size` is the sum of the chosen cover's sizes (Task 2), or None.
  - `offloaded_items(volumes: list[str], read=...) -> tuple[list[Offloaded], list[str]]`: (items, odd folders).
  - `strays(roots: list[str], active: set[str]) -> list[str]`: .nfo-only folders inside library roots, minus active bring-back folders.
  - `GET /v1/nfo/offloaded` -> `{"items": [asdict(Offloaded)...], "odd": [path...]}`

- [ ] **Step 1: Write the failing tests** in `test_nfo_offload.py`, on a temp tree with two volumes:
  - `test_an_item_is_its_nfo_in_an_offloaded_folder`: `tv-offloaded/Made Up Show (2019)/tvshow.nfo` gives one
    `Offloaded(kind="tv", folder=".../tv-offloaded/Made Up Show (2019)", ...)` with the doc's title and year.
  - `test_a_folder_with_more_than_its_nfo_is_odd_not_offloaded`: add `S01E01.mkv` beside it: no item, the
    folder is in `odd`.
  - `test_an_nfo_only_folder_in_a_library_root_is_a_stray`: `TV-Shows/Made Up Show (2019)/tvshow.nfo` alone is
    returned by `strays`, and posts attention key `nfo-stray:<path>`.
  - `test_an_active_bring_back_folder_is_not_a_stray`: the same folder in `tv-automated`, listed in `active`:
    not returned.
  - `test_the_endpoint_lists_items_and_odd_folders`: `GET /v1/nfo/offloaded` -> 200 with both lists; 404 while the writer is off.
- [ ] **Step 2:** Run `PYTHONPATH=app:tests python3 -m unittest test_nfo_offload`. Expected: FAIL (no module).
- [ ] **Step 3:** Implement `offload.py` and the route. The writer's existing stray sweep (if any) calls `strays`.
- [ ] **Step 4:** Run the same command. Expected: PASS.
- [ ] **Step 5:** Commit `nfo/offload.py`, `service.py`, `api.py`, `test_nfo_offload.py`.

### Task 2: Choosing what to grab

**Files:**
- Create: `nas/automatic/app/automatic/nfo/bringback.py` (the `choose` half)
- Test: `nas/automatic/tests/test_nfo_bringback.py`

**Interfaces:**
- Consumes: `Link` (`status`, `match`, `rank`, `size`, `covers`, `infohash`, `uri`), `units.covers(spec, key)`, the
  doc's episode keys (`on_nas=False` entries) or its versions' units.
- Produces:
  - `MARGIN_SHARE = 0.10`; `margin(grab: int) -> int` = `FLOOR_BYTES + int(grab * MARGIN_SHARE)`.
  - `@dataclass Choice(links: list[Link], size: int, volume: str, folder: str, fallback: bool)`;
    `@dataclass Refusal(reason: str, sizes: dict)`.
  - `choose(doc, kind, home: str, free: dict[str, int], seedbox_room: int, seedbox_cap: int) -> Choice | Refusal`.
    `home` is the .nfo's volume; `free` is `{volume: bytes}` from the relay.

- [ ] **Step 1: Write the failing tests**, with made-up links (sizes in GB as `n * 1000**3`):
  - `test_the_best_cover_goes_on_the_home_volume_when_it_fits`: three season packs, ranks 1, sizes 30 each,
    home free 200: `Choice(volume=home, fallback=False)`, size 90.
  - `test_the_roomiest_other_volume_takes_it_when_home_is_short`: home free 100, others 300 and 900: volume
    with 900, `fallback=False`.
  - `test_a_smaller_link_only_when_the_best_fits_nowhere`: best covers 480, next-best per season 3 x 40 meeting
    the floor; every volume under 480 + margin: the 120 GB cover, `fallback=True`.
  - `test_nothing_fits_is_a_refusal_with_sizes`: `Refusal`, `sizes` lists the cover and every volume's free.
  - `test_a_link_without_a_size_is_never_chosen`: the only link has `size=None`: `Refusal("no size known")`.
  - `test_no_episode_is_grabbed_twice`: a complete-series link (rank 2) and season packs (rank 1): the packs
    are chosen, and no unit is covered twice.
  - `test_dead_and_wrong_links_are_never_chosen`: `status` "no-seeders" or "abandoned", and `match` outside
    exact / better / stand-in, are skipped.
  - `test_the_seedbox_cap_splits_a_whole_series_link`: a 480 GB complete-series link, `seedbox_cap` 400: the
    per-season links are chosen instead; with none, `Refusal("too big for the seedbox")`.
- [ ] **Step 2:** Run `python3 -m unittest test_nfo_bringback`. Expected: FAIL.
- [ ] **Step 3:** Implement `choose`: candidates are alive links with a size and an allowed match, by `rank`
  then size; build the best cover per unit group (one link per season, or one wider link when it ranks at least
  as well as every season it covers); try home, then the other volumes by free space; on no fit, swap the
  largest link for the next-best that meets the floor, until it fits or there is none.
- [ ] **Step 4:** Run the same command. Expected: PASS.
- [ ] **Step 5:** Commit `bringback.py`, `test_nfo_bringback.py`.

### Task 3: The operation and its endpoint

**Files:**
- Modify: `nas/automatic/app/automatic/nfo/bringback.py`, `nfo/service.py`, `api.py`, `__main__.py` (thread)
- Test: `nas/automatic/tests/test_nfo_bringback.py`

**Interfaces:**
- Consumes: `choose` (Task 2), `offloaded_items` (Task 1), `Torrents.add(urls, category)`, `QBit.torrents(category)`,
  `Sorter.place_tv(name, cat, picked, volume=, title=)`, `Sorter.copy_when_done(src, dest_dir)`,
  `Relay.move(path, dest_dir)`, `Relay.mkdir`, `NfoHooks.moved(src, dest, is_dir)`, `attention_post`.
- Produces:
  - store rows `nfo.bringback.<sha1(nfo path)>`: `{"nfo", "state", "choice", "target", "at", "why"}`, with
    state `planned | moving-nfo | grabbing | waiting-seedbox | placing | done | refused`.
  - `BringBack.start(nfo: str, confirm: bool) -> dict`: without `confirm`, the plan only (chosen links, sizes,
    target folder), nothing changes. With it, the row is written and the first steps run.
  - `BringBack.tick(now) -> None`: advances every open row (seedbox room, torrent progress, placement).
  - `BringBack.active_folders() -> set[str]` for Task 1's `strays`.
  - `POST /v1/nfo/bring-back {"nfo": path, "confirm": bool}` -> the row or the plan; `GET /v1/nfo/bring-back` -> open and recent rows.

- [ ] **Step 1: Write the failing tests** (fake relay, fake qB, fake sorter):
  - `test_without_confirm_nothing_changes`: returns the plan; no store row, no relay call, no torrent added.
  - `test_the_nfo_moves_into_the_new_folder_before_any_grab` (R1): calls in order are mkdir target, move .nfo,
    `NfoHooks.moved`, then `Torrents.add` with category `tv-automated` / `movies-automated`.
  - `test_the_same_call_twice_grabs_once`: two confirmed starts: one row, one add per link.
  - `test_a_link_already_in_qbittorrent_is_reused`: its infohash is listed: no add.
  - `test_it_waits_for_seedbox_room_and_never_takes_a_worse_link` (R2): room short: state `waiting-seedbox`,
    same choice on every tick until room appears.
  - `test_a_finished_torrent_is_placed_by_the_sorter_into_the_target`: TV files go through `place_tv` with
    `volume` = the target's and `title` = the folder name; a film through `copy_when_done` into the target.
  - `test_done_when_every_unit_is_on_the_nas`: the doc shows every unit `on_nas`: state `done`, attention cleared.
  - `test_a_refusal_raises_an_attention_item_with_the_sizes`: `nfo-bringback:<folder>` with the sizes text.
  - `test_a_master_is_never_brought_back_into_an_automated_folder`: a chosen file that is a Visionary master
    name is refused.
- [ ] **Step 2:** Run `python3 -m unittest test_nfo_bringback`. Expected: FAIL.
- [ ] **Step 3:** Implement `BringBack` and the routes; its tick runs on the writer's thread between batches.
- [ ] **Step 4:** Run the same command. Expected: PASS.
- [ ] **Step 5:** Commit.

### Task 4: Offloading the first test's files (the guarded delete)

**Files:**
- Modify: `nas/automatic/app/automatic/nfo/offload.py` (`offload_now`, command line)
- Modify: `nas/automatic/app/automatic/sonarr.py` (`series_by_tvdb`, `episodes`, `set_monitored`)
- Test: `nas/automatic/tests/test_nfo_offload.py`, `tests/test_sonarr.py`

**Interfaces:**
- Produces:
  - `Sonarr.series_by_tvdb(tvdb: int) -> dict | None`; `Sonarr.episodes(series_id: int) -> list[dict]`;
    `Sonarr.set_monitored(episode_ids: list[int], monitored: bool) -> None` (`PUT episode/monitor`).
  - `offload_now(folder: str, allowed: list[tuple[str, int]], checks) -> dict`: the steps of design 7d, in order:
    1. refuse unless every path in the folder is on `allowed` with its exact size, a season folder, or the .nfo;
    2. refuse unless every unit has a checked alive link whose file list has it as its own file, on stated or
       evidenced quality (W4's rows), and no file is a master and no stream is on;
    3. write the episode keys as `on_nas=False` (from Sonarr's episodes when it has the series, else the links'
       file lists) and the links into the .nfo;
    4. unmonitor the episodes in Sonarr (R4);
    5. delete the allowed files, logging each path and size first;
    6. move the folder, now holding only its .nfo, into the volume's offloaded folder.
  - `python3 -m automatic.nfo.offload <folder> --allowed <file of path<TAB>size> --confirm`

- [ ] **Step 1: Write the failing tests:**
  - `test_a_file_not_on_the_list_refuses_everything`: an extra `.srt`: nothing deleted, the reason names it.
  - `test_a_size_that_differs_refuses`: one byte off: refused.
  - `test_an_unchecked_episode_refuses`: one unit without an alive own-file link: refused, nothing changes.
  - `test_the_order_is_unmonitor_delete_move`: recorded calls in that order; the log lines come before each delete.
  - `test_sonarr_is_skipped_when_it_lacks_the_series`: no Sonarr call, the rest runs.
  - `Sonarr` tests: `set_monitored` sends `{"episodeIds": [...], "monitored": false}` with `PUT episode/monitor`.
- [ ] **Step 2:** Run `python3 -m unittest test_nfo_offload test_sonarr`. Expected: FAIL.
- [ ] **Step 3:** Implement. Without `--confirm` it prints the plan only.
- [ ] **Step 4:** Run the same command. Expected: PASS.
- [ ] **Step 5:** Commit.

### Task 5: Sonarr follows a moved show folder

**Files:**
- Modify: `nas/automatic/app/automatic/sonarr.py` (`set_path`), `nfo/service.py` (notes), `nfo/bringback.py` (done step)
- Test: `tests/test_sonarr.py`, `tests/test_nfo_api.py`, `tests/test_nfo_bringback.py`

**Interfaces:**
- Produces: `Sonarr.set_path(series_id: int, path: str) -> None` (`PUT series/{id}?moveFiles=false` with the full
  series body, only `path` changed); `Sorter.sonarr_folder(relay_path)` maps the relay path to Sonarr's.

- [ ] **Step 1: Write the failing tests:**
  - `test_a_moved_show_folder_note_sets_the_series_path` (R5): a `moved` note, `is_dir`, from a show folder
    Sonarr has to one in the manual root: `set_path` with the new Sonarr path; files are not moved by Sonarr.
  - `test_a_folder_sonarr_cannot_see_raises_one_attention_item` (R4): no Sonarr mount for the new root: one
    attention item `sonarr-cannot-see:<root>`, no call.
  - `test_bring_back_done_sets_the_path_and_monitors`: at `done`, `set_path` then `set_monitored(True)`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run them. Expected: PASS.
- [ ] **Step 5:** Commit.

### Task 6: A stable seed for the big number

**Files:** Modify `nas/automatic/app/automatic/nfo/score.py` callers in `writer.py`; Test `tests/test_nfo_score.py`.

- [ ] **Step 1:** `test_the_seed_survives_a_move` (R6): the same doc under two paths scores the same; a doc with no
  external id falls back to its path. Run: FAIL.
- [ ] **Step 2:** Implement `seed_of(doc, path) -> str`. Run: PASS. Commit.

### Task 7: The Offloaded list in Magnet

**Files:**
- Modify: `macapp/Automatic.swift` (client calls), the Automatic window's views
- Test: `tools/tests/automatic/main.swift`

**Interfaces:**
- Consumes: `GET /v1/nfo/offloaded`, `POST /v1/nfo/bring-back`, `GET /v1/nfo/bring-back`.
- Produces: `struct OffloadedItem: Decodable` (the Task 1 fields); `func offloaded() async throws -> [OffloadedItem]`;
  `func bringBack(_ nfo: String, confirm: Bool) async throws -> BringBackRow`.

- [ ] **Step 1:** Suite tests: decoding a sample `/v1/nfo/offloaded` reply; a 404 means the NAS predates W9 and the
  list is hidden (not disabled).
- [ ] **Step 2:** Run `tools/tests/run.sh`. Expected: FAIL.
- [ ] **Step 3:** Build the list: title, year, size, how many links are alive, and one button, "Bring back". The
  button first shows the plan (links, size, target volume), and its confirm runs it. Rows in progress show their
  state. A visible X closes the panel.
- [ ] **Step 4:** Run the suite. Expected: PASS.
- [ ] **Step 5:** Commit.

### Task 8: Deploy and the first test

- [ ] **Step 1:** Full NAS suite green; deploy under stream-guard and nas-lock; `GET /v1/nfo/offloaded` answers.
- [ ] **Step 2:** Ask the NAS hub to mount the automated folders in Sonarr's container (R4); confirm with `rootfolder`.
- [ ] **Step 3:** For each of the two first-test shows, once W4 reports its links checked: run `offload` without
  `--confirm`, send the plan to the hub, then run it with `--confirm` on the owner's four-file list. Tell the NAS
  hub to clear those Plex items from the trash.
- [ ] **Step 4:** `POST /v1/nfo/bring-back` without `confirm` for the first test show; send the chosen links,
  sizes and target to the hub before any grab.
- [ ] **Step 5:** On the hub's go: confirm, follow the row to `done`, then check Plex (one item, every episode,
  parts in the automated folder) and Sonarr (path, monitored).
