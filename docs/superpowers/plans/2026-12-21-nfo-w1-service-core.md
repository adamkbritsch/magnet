# .nfo W1: service core and step 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Magnet's NAS service becomes the only writer of `movie.nfo` / `tvshow.nfo`. It describes every new file from Plex plus its name, records the magnet link before the seedbox copy is deleted, and (phase b, behind a setting) renames new movie files from the .nfo.

**Architecture:**
- A new package `automatic.nfo` holds the parts:
  - the shared release-name code (parse, format, match);
  - the .nfo document model;
  - a single-writer queue in sqlite and one `nfo` thread that writes per folder;
  - the ported step 1 (the four old renamers' rules);
  - hooks in the sorter, the Sonarr transfer watcher, the mover and the season tidy;
  - a watcher of the relay's finished jobs, a safety-net sweep, and the `/v1/nfo/*` endpoints.
- Every producer only queues. Only the `nfo` thread touches .nfo files and (phase b) renames.

**Tech Stack:**
- Python 3.12 stdlib only: `xml.etree.ElementTree`, `sqlite3`, `dataclasses`, `urllib`.
- The existing service container (python:3.12-alpine).
- Tests use `unittest`.

**Spec:**
- The design: `~/magnet-hub/projects/nfo/design.md` (private).
- The master plan: `~/magnet-hub/projects/nfo/plans/2026-12-21-nfo-master-plan.md` (private). Its interfaces I1-I5 are binding; their names are used here unchanged.
- The prep notes with file:line: `~/magnet-hub/projects/nfo/prep-automatic.md`, `prep-files.md`.
- The private golden set: `~/magnet-hub/projects/nfo/golden-renames.tsv`. It is never copied into this repo.

## Hub rulings (2026-12-21, cleared to build Tasks 0-11)

- **Questions 1-5 below: all accepted as proposed.** For question 3, the users are poster_guard (W2, keys `poster-guard*`) and W1's own `nfo-*` keys. W5 is out: its pause notice stays local on the Mac.
- **W4's runners (question 4).** W4's modules keep their pure functions and add `run(ctx: NfoContext)` for their queue kinds. They read and save only through the context below (Task 11), and only W1's writer writes .nfo files.
  - `ctx.read(target) -> MovieDoc | ShowDoc | None`: read-only; None when the file is absent or unreadable.
  - `ctx.enqueue(row) -> bool`, where `row` is a `queue.py` builder's tuple.
  - `ctx.store.nfo_links(kind=None, target=None) -> list[dict]`: the writer's index of every link (Task 6).
  - `ctx.store.nfo_items(kind=None)`: the per-.nfo summary.
  - `ctx.store.nfo_check_log(target, link_id, infohash, units, check) -> None`: the check log (Task 6).
  - `ctx.store.get/put` for a runner's own state under `nfo.<module>.*` keys.
  - `ctx.attention(key, title, detail)` and `ctx.attention_clear(key)` (keys `nfo-*`).
  - `ctx.streaming()`, `ctx.clock()`, `ctx.log(msg)`.
  - Kinds by module: `check.py` enqueues `check` and `abandon`; `search.py` enqueues `search` and `link`. `score.py` stays pure, and `derive` calls it (Task 13).
- **The check log (owner's yes).** Every link-check result is kept in the service DB and never pruned: the link, its units and every `Check` field. The .nfo still keeps only the last `CHECKS_KEPT`. Table and method in Task 6.
- **The play log (owner's yes, no UI).** Every 60 s the service reads Plex's `/status/sessions` with the token read at run time as now. Each new play is recorded and never pruned: time, ratingKey, the part file played, the client's product, platform and device name, and the account. It keeps running during streams; one light request a minute is the whole load. Task 11a.
- **Sizes.** `Candidate` gains `size_tol: int = 0` (bytes; 0 means exact). `rank` treats sizes within `size_tol` as the same size. Sites that show rounded sizes, and W5's live results, send half a unit of the last shown digit, in the site's own unit base. The metadata check still confirms the exact size later. Tasks 1 and 4.
- **`/v1/nfo/live/next`.** Items may carry an optional `page` (a known detail page) and the reply an optional `remaining` (pending items for that site). W4's `live_next` fills both, and the endpoint passes them through. Task 11.
- **Movies `place`.** Files' Movies category still drops movie files loose in the Movies root. `POST /v1/place` gains a Movies branch that returns the same `Title (Year)/` folder the sorter uses; Files' Task 4 calls it, and an older NAS keeps today's behaviour. Task 10a.
- **From Update collection's step-1 prep (hub, W1 additions 13-17).**
  - `<quality specials>` is ", "-separated (Task 5).
  - `<quality>` gains `fps`, the video frame rate Plex reports as a plain number, "" when unknown (Tasks 5 and 8). The 60fps label reads it from the .nfo.
  - Addition 18 (hub, 12-21 night): interlacing is its own `<quality>` attribute, `scan="progressive|interlaced"`, from Plex's `scanType`, right after `fps`; "" when unknown. fps never carries a trailing "i" (Update collection's proposal is not used).
  - An empty attribute means unknown.
  - A Visionary master's `<quality>`: resolution, width, hdr, dv, codec and bitdepth from the master's own Plex streams; source, audio, channels, atmos, specials and group from the source's bracket kept in its name (`source_from="name"`). With no bracket, those stay empty (Task 8).
  - Editions and brackets stay in file names.
  - The private golden set is Update collection's curated `golden-renames.tsv` (102 tagged pairs: `category, step, old_name, new_name, outcome, source, note`). W1's own collected pairs (rollbacks, the old dry-run plan, every current name) are in `golden-sources/w1-pairs.tsv` beside it. Task 12 checks both.
- **Task 12 no longer waits for an OK** (the owner, 12-21: ssh deploys are fine once made reliable). It deploys under the deploy rules in Global Constraints, runs G1's checks, sends the numbers to the hub, and carries on when G1 holds; when G1 fails it stops. Tasks 13-15 follow their own gates.

## Interface questions for the hub (asked before execution; the tasks below assume the proposals)

1. **Package path: settled (hub ruling N3, 2026-12-21).** The package is `nas/automatic/app/automatic/nfo/`, and the master plan now says so. The import name `automatic.nfo` is unchanged.

   The hub's other rulings from W4's notes are folded into the tasks below: N1 `Check.confirmed` (Tasks 1 and 5) and N2 `made_from` on `/v1/nfo/known` rows (Task 11). The W4 sorter change agreed with Torrents is in Task 10.
2. **Two more source names.** Some current movie names carry the bare tokens `WEB` and `REMUX`. I2's source list has neither, so those names can't round-trip, and G1's "plan 0 renames" would fail on them. Proposal:
   - add both to `Release.source`;
   - `SOURCE_RANK`: UHD BluRay REMUX 90, BluRay REMUX 80, REMUX 80, UHD BluRay 70, BluRay 60, WEB-DL 50, WEBRip 40, WEB 40, HDTV 30, DVD 20, DVDRip 10.
   - In `match`, a NAS file whose source is the ambiguous `WEB` needs WEB-DL or better; a candidate's `WEB` counts as WEBRip. A worse release can then never pass.
3. **`POST /v1/attention` does not exist yet.** api.py:537 is only the computed list that GET `/v1/activity` returns. W1 adds the POST:
   - `{"key","title","detail"}` adds or replaces an item;
   - `{"key","clear":true}` removes it;
   - items are stored in kv `attention.posted` and listed after the computed items.

   W2 (poster_guard) and W5 (`search-queue-paused`) use this body.
4. **The W1 to W4 contract.** W1 defines it here, and W4's plan should use the same names:
   - the queue kinds W4 enqueues (`link`, `check`, `abandon`, `search`, with payloads in Task 6);
   - `NfoContext`, and the rule that each W4 runner module exposes `run(ctx: NfoContext) -> None`;
   - the two functions the live endpoints call: `search.live_next(store, site: str, limit: int) -> list[dict]` and `search.live_result(store, body: dict) -> dict`;
   - one I5 addition, `REVIVE_CHECKS = 2` (the "2 checks in a row" of `REVIVE_SEEDERS`).
5. **The golden set does not exist yet.** Task 0 builds it privately. One of its sources is the rollback scripts in Sonarr's `_backup`, which `maint_cleanup.sh` deletes after 30 days. Copying them into the private folder now loses fewer pairs.

## Global Constraints

- Public repo:
  - no usernames, no personal names, no tailnet IPs, no `*.ts.net` hosts, no NAS volume names, no real library titles;
  - tests use made-up volumes (Media / Disk2 / Disk3) and made-up titles;
  - `bash tools/tests/run.sh` (hygiene included) passes before every push.
- Git:
  - stage your own files by explicit path (never `git add -A`);
  - `git pull --rebase --autostash` before push;
  - commit trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- No emojis anywhere.
- Private data stays in `~/magnet-hub/projects/nfo/` and never goes to the repo or to a free model:
  - the choice log, `known-hashes.tsv`, `golden-renames.tsv`, real titles, Plex captures.
  - The Plex token is read at runtime from Plex's Preferences.xml (`__main__.py` `plex_access`) and is never stored or printed.
- NAS heavy work:
  - check Plex sessions first (stream-gate) and take the NAS lock (`~/nas-lock` with `--chat "Magnet: Automatic"`; release with the same chat name);
  - write .nfo files in batches (Plex file-change scans are on);
  - deletes on the NAS are permanent and need the owner's yes. NAS file work (deletes, moves) never goes over ssh.
- Deploys (the owner, 12-21; hub rulings):
  - ssh deploys are allowed once made reliable: short calls; long steps detached with a log; every step verified; a dropped call is UNKNOWN until checked;
  - stream-guard first, then the NAS lock as above;
  - tell the hub when a deploy starts and again when it is verified;
  - before the writer's first write, a rollback list of every .nfo path it creates is on the NAS (Task 12).
- Automated folders (W8, this chat, after W1 merges). `movies-automated` and `tv-automated` are Plex library folders:
  - the writer, the sweep and the organizer (W7) cover them like any library folder;
  - Movies and TV placement (the sorter, Task 10a's `place`, Task 14) never picks a folder in one, and a Visionary master never goes into one;
  - the offload/reload ("deciding") mechanism is not designed here or anywhere until the owner says so;
  - for later only: an automated folder holding only an .nfo, while the film is in a manual folder, means moved, not offloaded.
- Renames:
  - only on a new arrival or a replaced file (size/mtime changed); never on a re-check, never library-wide because a rule changed;
  - at most 50 per run, a rollback written before each, poster_guard after each batch;
  - a new rule must plan 0 renames on the real library before going live;
  - never rename Visionary masters (" HDR10 DV upscaled" / " SDR upscaled"), multi-part stacks, extras, or any TV episode;
  - every rename uses the shared Visionary check (Task 15);
  - every rename or move of an existing library file or folder gets one line in the permanent record `DATA_DIR/renames.jsonl`, never pruned. Another app reads it, so its path and line format stay stable (Task 15).
- `.nfo` file names: `movie.nfo` (one per movie folder) and `tvshow.nfo` (one per show folder). Release scene .nfo files are never touched.
- Matching: equal or better on every feature, never worse; exact preferred; "better" marked.
- Links: up to 5 per version or season. Alive = 2+ seeders, or 1 confirmed on a second tracker. Low-score threshold 60.
- No tracker or swarm contact from the NAS: W1 never scrapes. qB's own API (torrents/info, torrents/trackers) is fine.
- Only the Automatic chat deploys `nas/automatic`. Deploy with `nfo.rename` OFF until G3.

## Review Focus

1. Plex recreating items while files are renamed (posters, watch state, addedAt lost): the rename runner refuses the next batch when the ratingKey check fails or a `poster-guard` attention item is open. Test: Task 15 `test_rename_batch_stops_on_guard_failure`.
2. Two producers writing one tvshow.nfo at once (sorter, Sonarr import, Mac notes): every entry survives. Test: Task 6 `test_concurrent_queue_entries_same_show_all_land`.
3. Names the parser can't round-trip make renamers fight. The cases:
   - fan-cut titles, `&`, unicode;
   - years in titles, "(Year)" twice;
   - specials words before the year.

   Tests: Task 3 `test_roundtrip_property_edge_names`; Task 5 `test_writer_escapes_file_attr` (`& < > "` in `file=`).
4. Plex scans paused by stream-guard: the readiness poll never blocks the writer. Test: Task 9 `test_readiness_poll_requeues_without_blocking`.
5. A hand-edited .nfo that no longer parses is left untouched, the folder skipped and reported; it is never replaced by a fresh file. Test: Task 9 `test_unreadable_nfo_is_left_alone_and_reported`.
6. A replaced file (same name, new size/mtime: a Visionary swap-in-place or a Sonarr upgrade) rebuilds only its own entry, and links that no longer match leave its covered_by. Test: Task 9 `test_replaced_file_rebuilds_only_its_entry`.
7. A movie or show folder moved or renamed rewrites nothing, because names inside are relative; only the index follows. Test: Task 9 `test_folder_move_rewrites_nothing`.
8. The same arrival seen three ways (sorter hook, relay job, Mac note) gives one entry and one link. Test: Task 10 `test_one_arrival_seen_three_ways_lands_once`.
9. Someone else's Movies library: collection folders (several films, each in its own folder inside) and folders holding several loose films. A film folder can sit at any depth and gets its movie.nfo; a folder whose videos are several films, or that holds only folders, gets none, and its loose films wait. Tests: Task 7b `test_folder_with_two_films_gets_no_movie_nfo`, `test_film_folder_inside_a_collection_folder_gets_its_nfo`, `test_collection_folder_gets_no_nfo`.
10. A backfilled file older than the newest 200 in its Plex section is found, not described from its name after a 2.4-day wait. Test: Task 7b `test_find_locates_an_item_older_than_the_newest_200`.
11. A file renamed behind the service's back (the old renamers, a hand rename) keeps its entry and links. Test: Task 10 `test_sweep_follows_a_rename_made_behind_its_back`.
12. The first run after the deploy writes .nfo files across the library, because the sweep queues every file with no entry. Each new .nfo path is on the rollback list before the file exists. Test: Task 12 `test_a_new_nfo_is_listed_before_it_is_created`.
13. A master whose source is unknown is covered by its stand-in links, and its number says so. Test: Task 13 `test_stand_in_links_cover_a_master_and_the_reason_says_so`.
14. The rename record is an interface another app reads: its path and line format never change, and each line is on disk before the rename is reported done. Tests: Task 15 `test_rename_record_format_is_pinned`, `test_each_rename_is_recorded_before_it_is_reported_done`.
15. A file Visionary is working on, a master, or a file modified in the last 6 h is never renamed, and a Visionary page that doesn't answer never stops the runner. Tests: Task 15 `test_visionary_busy_and_recent_files_keep_their_names`, `test_no_visionary_answer_renames_with_the_saved_names`.

---

## File map

All paths are under `nas/automatic/`.

| File | Responsibility |
|---|---|
| `app/automatic/nfo/__init__.py` | empty package marker |
| `app/automatic/nfo/constants.py` | I5 constants, plus W1's own (`NFO_MOVIE`, `NFO_SHOW`, `SCHEMA_VERSION`, `CHECKS_KEPT`, `VIDEO_EXTS`) |
| `app/automatic/nfo/types.py` | I2 `Candidate`, `Check`, `ScoredLink` |
| `app/automatic/nfo/release.py` | I2 `Release`, `parse_release`, `format_movie_name`, `SOURCE_RANK`; the phrase vocabulary; `is_visionary_master`, `leave_alone` |
| `app/automatic/nfo/units.py` | episode `key` and `covers` grammar (I1) |
| `app/automatic/nfo/match.py` | I2 `match`, `rank` |
| `app/automatic/nfo/doc.py` | the .nfo model: read, render, derive covered_by and the summary |
| `app/automatic/nfo/paths.py` | relay / host / Plex / Sonarr path conversions; movie and show roots |
| `app/automatic/nfo/plexinfo.py` | finding a file's Plex item, readiness, stream fields |
| `app/automatic/nfo/step1.py` | the port: one file described from Plex + name + folder; edition promotion; group stripping; the planned name |
| `app/automatic/nfo/queue.py` | queue kinds and payload builders used by every producer |
| `app/automatic/nfo/writer.py` | the `nfo` thread: merge queue rows per folder, write, index |
| `app/automatic/nfo/watch.py` | the relay finished-jobs watcher and the periodic sweep |
| `app/automatic/nfo/service.py` | `Nfo` (endpoint logic) and `NfoContext` |
| `app/automatic/nfo/rename.py` | phase b: the guarded rename runner |
| `app/automatic/nfo/renames.py` | the permanent rename record `DATA_DIR/renames.jsonl` (Task 15; W7's organizer writes it too) |
| `app/automatic/nfo/dryrun.py` | `python3 -m automatic.nfo.dryrun`: G1's real-library plan, plus the private Plex capture |
| `app/automatic/store.py` | `nfo_queue` and `nfo_items` tables and their methods |
| `app/automatic/api.py` | `/v1/nfo/*` and `POST /v1/attention` routes, `do_PUT`, posted attention items |
| `app/automatic/sorter.py`, `api.py`, `mover.py`, `seasons.py` | one queue call at each hook |
| `app/automatic/__main__.py` | builds `NfoContext`, starts the `nfo` and `nfo-watch` threads |
| `docs/nfo-schema.md` | the repo copy of I1, made-up names only |
| `nfo_golden.py` | runs the private golden set locally (path given on the command line) |
| `rollback_nfo_renames.py` | replays a phase-b rename rollback file newest-first |
| `site.env.example`, `deploy.sh` | `NFO_RENAME` (0) and `NFO_WRITE` (true) |
| `tests/test_nfo_*.py` | one test module per task |

Test commands below run from `nas/automatic` as `PYTHONPATH=app:tests python3 -m unittest <module>[.<Class>.<test>] -v`. "The full suite" means `bash tools/tests/run.sh` from the repo root, and passing means it prints `ALL SUITES PASS`.

---

## Phase a (gate G1)

### Task 0: The private golden set (no repo change)

**Files:**
- Create (private): `~/magnet-hub/projects/nfo/golden-renames.tsv`

Tab-separated columns: `old_name`, `new_name`, `source` (`rollback:<file>` | `dryrun-plan` | `current`).

- [ ] **Step 1: Collect the pairs from the NAS, read-only.** Sources:
  - every `R 'new' 'old'` line in the rollback `.sh` files in Sonarr's `_backup` folder;
  - every `old`/`new` pair in the pipeline's `logs/mediainfo-dryrun-plan.json`;
  - one `current` row (old = new) per movie file in the library today. The library has converged: Movies runs plan 0 renames apart from new drops.

  Basenames only, no paths. Check the stream-guard ACTIVE flag first.
- [ ] **Step 2: Check the file.** `wc -l` and one `awk -F'\t' 'NF!=3'` that prints nothing. It is never staged.

### Task 1: Package, constants, types

**Files:**
- Create: `app/automatic/nfo/__init__.py`, `app/automatic/nfo/constants.py`, `app/automatic/nfo/types.py`
- Test: `tests/test_nfo_basics.py`

**Interfaces:**
- Produces:
  - **I5 constants:** `MAX_LINKS`, `LOW_SCORE`, `CHECK_EVERY_DAYS`, `DEAD_CHECKS`, `METADATA_TIMEOUT_S`, `RECHECK_MONTHS`, `REVIVE_SEEDERS`, `REVIVE_CHECKS` (question 4), `ALIVE_MIN_SEEDERS`, `RENAME_GUARD_MAX`, `CHECK_CATEGORY`.
  - **W1's own constants:** `NFO_MOVIE = "movie.nfo"`, `NFO_SHOW = "tvshow.nfo"`, `SCHEMA_VERSION = 1`, `CHECKS_KEPT = 8`, `VIDEO_EXTS = (".mkv", ".mp4", ".avi", ".m4v", ".mov", ".wmv")`.
  - **Types:** I2's `Candidate`, `Check`, `ScoredLink`, as frozen dataclasses with exactly I2's fields and order.

- [ ] **Step 1: Write the failing test**

```python
class Basics(unittest.TestCase):
    def test_constants_match_the_master_plan(self):
        from automatic.nfo import constants as c
        self.assertEqual((c.MAX_LINKS, c.LOW_SCORE, c.CHECK_EVERY_DAYS, c.DEAD_CHECKS, c.METADATA_TIMEOUT_S,
                          c.RECHECK_MONTHS, c.REVIVE_SEEDERS, c.REVIVE_CHECKS, c.ALIVE_MIN_SEEDERS,
                          c.RENAME_GUARD_MAX, c.CHECK_CATEGORY),
                         (5, 60, 7, 4, 300, 6, 2, 2, 2, 50, "magnet-check"))

    def test_types_are_frozen_with_the_master_plans_fields(self):
        from dataclasses import fields, FrozenInstanceError
        from automatic.nfo.types import Candidate, Check, ScoredLink
        self.assertEqual([f.name for f in fields(Candidate)],
                         ["name", "infohash", "magnet", "seeders", "leechers", "size", "page", "site", "size_tol"])
        self.assertEqual(Candidate("n", "h", None, 1, 0, 10, None, "s").size_tol, 0)
        self.assertEqual([f.name for f in fields(Check)],
                         ["at", "seeders", "leechers", "completed", "trackers", "method", "confirmed"])
        self.assertEqual([f.name for f in fields(ScoredLink)], ["id", "covers", "odds", "dep_key"])
        with self.assertRaises(FrozenInstanceError):
            Check("t", 1, 0, 0, 1, "qb", 1).seeders = 2
```

- [ ] **Step 2: Run it.** `PYTHONPATH=app:tests python3 -m unittest test_nfo_basics -v`. Expected: ERROR `No module named 'automatic.nfo'`.
- [ ] **Step 3: Implement** the three files with exactly the names and values above.
- [ ] **Step 4: Run it.** Expected: 2 tests OK.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/__init__.py nas/automatic/app/automatic/nfo/constants.py nas/automatic/app/automatic/nfo/types.py nas/automatic/tests/test_nfo_basics.py
git commit -m "NFO: package, shared constants and types"
git pull --rebase --autostash && git push
```

W4's Tasks 6-15 wait for `types.py` and `constants.py`, so push this task at once, on its own, and tell Magnet: Torrents the commit.

### Task 2: `parse_release`

**Files:**
- Create: `app/automatic/nfo/release.py`
- Test: `tests/test_nfo_release.py`

**Interfaces:**
- Produces:
  - I2's `Release` dataclass (frozen; I2's fields in I2's order) and `parse_release(name: str) -> Release`.
  - Helpers used by later tasks:
    - `is_visionary_master(name: str) -> bool` ("hdr10 dv upscaled" / "sdr upscaled", case-insensitive);
    - `leave_alone(name: str, folder_title: str | None) -> bool` (multi-part stack or extra; a port of the renamers' `leave_alone`, `STACK_RE` and `EXTRA_RE`);
    - `SPECIALS_ORDER`.

Decisions the implementer cannot make alone:
- **Canonical names.** Matched with
  `^(?P<t>.+) \((?P<y>(?:19|20)\d{2})\)(?:\s*\{edition-(?P<e>[^}]*)\})?(?:\s*\[(?P<s>[^\]]*)\])?(?:-(?P<g>[A-Za-z][A-Za-z0-9]+))?$`
  on the name without its extension. The greedy title makes the LAST "(Year)" the year.
- **Scene names (dots, or no brackets).** Port the renamers' shared `find_year` / `tail_after_title` and `rename_movies._finish_parse`:
  - tokens are read only from the text after the year;
  - a year-less name starts at its first quality word;
  - the group is a trailing `-GROUP` not in `BAD_GROUPS` (port that set).
- **Bracket tokens are phrases, matched longest first.**
  - Sources: `UHD BluRay REMUX`, `BluRay REMUX`, `REMUX`, `UHD BluRay`, `BluRay`, `WEB-DL`, `WEBRip`, `WEB`, `HDTV`, `DVD`, `DVDRip`.
  - Audio: the values of the old renamer's `AUDIO_CODECS` (`TrueHD`, `DTS-HD MA`, `DTS`, `DDP`, `AC3`, `AAC`, `FLAC`, `Opus`, `VORBIS`, `PCM`, `MP3`, `MP2`, `ALAC`, `WMA`).
  - Codecs: the values of `VIDEO_CODECS`, plus `x265`. `10bit` sets `bitdepth=10`.
  - Channels: `7.1`, `5.1`, `2.0`, `1.0`.
  - HDR: `HDR10+`, `HDR10`, `HDR`. `DV` sets `dv`; `Atmos` sets `atmos`.
- **Specials vocabulary.** `SPECIALS_ORDER` = (`AI-Enhanced`, `60fps`, `RIFE`, `OpenMatte`, `Remastered`, `REPACK`, `PROPER`, `IMAX`, `Extended`, `Final Cut`, `Directors Cut`, `Collectors Cut`, `Theatrical`, `Unrated`), the old renamer's order. `specials` keeps the name's own order.
- **TV.**
  - Keys: `S(\d{1,2})E(\d{2,3})` with further `-E\d+` or `E\d+` giving `episodes`.
  - Daily: `YYYY-MM-DD` or `YYYY.MM.DD` gives `air_date`.
  - Packs: a bare `S01` gives `pack="season-pack"`; `S01-S05` or `S01-05` gives `multi-season`; "Complete Series" or "Complete" gives `complete-series`.
  - A TV title is the text before the key, with dots as spaces.
- **Defaults.** `hdr=""` (unknown) when no HDR token; `dv` and `atmos` are `True` when the token is there, else `None` (unknown), never `False` from a name (hub ruling 7). `hdr="none"` and `False` come only from Plex's streams (known SDR, known no DV). `edition=""` when none; empty `specials`/`episodes` are `()`. Built (d9cc792; `test_name_only_describe_leaves_unknown_empty`).

- [ ] **Step 1: Write the failing tests** (made-up titles only)

```python
P = parse_release

def test_canonical_bracket_name(self):
    r = P("Harbor Lights (2019) {edition-IMAX} [2160p UHD BluRay REMUX HDR10 DV HEVC 10bit TrueHD 7.1 Atmos Remastered]-GROUP.mkv")
    self.assertEqual((r.title, r.year, r.edition, r.resolution, r.source, r.hdr, r.dv, r.codec, r.bitdepth,
                      r.audio, r.channels, r.atmos, r.specials, r.group),
                     ("Harbor Lights", 2019, "IMAX", "2160p", "UHD BluRay REMUX", "HDR10", True, "HEVC", 10,
                      "TrueHD", "7.1", True, ("Remastered",), "GROUP"))

def test_scene_name_reads_tokens_only_after_the_year(self):
    r = P("An.Extended.Evening.2011.1080p.BluRay.x264.DTS-GRP.mkv")
    self.assertEqual((r.title, r.year, r.source, r.specials, r.group),
                     ("An Extended Evening", 2011, "BluRay", (), "GRP"))

def test_hyphenated_title_word_is_not_a_group(self):
    self.assertIsNone(P("Sky-Hook (1999) [1080p BluRay x264 AC3 5.1].mkv").group)

def test_last_year_in_parentheses_is_the_year(self):
    r = P("Night Train (1984) (2020) [1080p WEB-DL x264 AAC 2.0].mkv")
    self.assertEqual((r.title, r.year), ("Night Train (1984)", 2020))

def test_bare_web_and_remux_are_kept(self):          # question 2
    self.assertEqual(P("Quiet Bay (2015) [1080p WEB x264 AAC 2.0].mkv").source, "WEB")
    self.assertEqual(P("Quiet Bay (2015) [1080p REMUX AVC DTS-HD MA 5.1].mkv").source, "REMUX")

def test_tv_keys_and_packs(self):
    self.assertEqual(P("Example.Show.S01E02-E03.1080p.WEB-DL.DDP5.1-GRP.mkv").episodes, (2, 3))
    self.assertEqual(P("Example Show S01E100 720p HDTV.mkv").episodes, (100,))
    self.assertEqual(P("Example.Show.2024.01.05.720p.WEB.mkv").air_date, "2024-01-05")
    self.assertEqual(P("Example.Show.S02.1080p.BluRay.x264-GRP").pack, "season-pack")
    self.assertEqual(P("Example.Show.S01-S05.1080p.WEB-DL-GRP").pack, "multi-season")
    self.assertEqual(P("Example Show Complete Series 1080p BluRay").pack, "complete-series")

def test_visionary_masters_stacks_and_extras(self):
    self.assertTrue(is_visionary_master("Quiet Bay (2015) [2160p ...] HDR10 DV upscaled.mkv"))
    self.assertTrue(leave_alone("Quiet Bay (2015) - cd1.avi", "Quiet Bay"))
    self.assertTrue(leave_alone("Trailer.mkv", "Quiet Bay"))
    self.assertFalse(leave_alone("Quiet Bay (2015) [1080p BluRay x264].mkv", "Quiet Bay"))
```

- [ ] **Step 2: Run them.** `PYTHONPATH=app:tests python3 -m unittest test_nfo_release -v`. Expected: ERROR `No module named 'automatic.nfo.release'`.
- [ ] **Step 3: Implement** `release.py` per the decisions above. Port the old parsing functions rather than inventing new rules. The private golden set (Task 12) checks the port.
- [ ] **Step 4: Run them.** Expected: all OK.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/release.py nas/automatic/tests/test_nfo_release.py
git commit -m "NFO: one release-name parser for bracket and scene names"
```

### Task 3: `format_movie_name`, `SOURCE_RANK` and the round-trip property

**Files:**
- Modify: `app/automatic/nfo/release.py`
- Test: `tests/test_nfo_release.py` (class `RoundTrip`)

**Interfaces:**
- Consumes: Task 2's `Release` and `parse_release`.
- Produces: `format_movie_name(r: Release, ext: str) -> str`, and `SOURCE_RANK: dict[str, int]` with question 2's values.

Format: `Title (Year)`, then ` {edition-X}` when `edition`, then ` [tokens]` when any token, then `-GROUP`, then `ext`. The title is written as given; step1 sanitizes it first. Token order (today's renamers):
1. resolution;
2. source;
3. hdr unless `""` or `"none"`;
4. `DV`;
5. codec, plus ` 10bit` when `bitdepth == 10` and codec is `HEVC` or `x264`;
6. audio;
7. channels;
8. `Atmos`;
9. specials in their own order, without duplicates.

- [ ] **Step 1: Write the failing tests**

```python
EDGE_TITLES = ["Fox & Hound Redux", "Café Müller", "Station 2049", "Night Train (1984)",
               "Extended Stay", "IMAX Pioneers", "Harbor Lights - The Long Cut"]

def releases():
    """A grid of formattable movie releases: every edge title x a spread of token sets."""
    for t in EDGE_TITLES:
        for res, src, hdr, dv, codec, bd, audio, ch, atmos, spec, grp, ed in TOKEN_GRID:
            yield Release(t, 2001, ed, res, src, hdr, dv, codec, bd, audio, ch, atmos, spec, grp,
                          None, (), None, None)

def test_roundtrip_property_edge_names(self):
    for r in releases():
        name = format_movie_name(r, ".mkv")
        self.assertEqual(parse_release(name), r, name)

def test_token_order_is_todays(self):
    r = parse_release("Quiet Bay (2015) [2160p WEB-DL HDR10+ DV HEVC 10bit DDP 5.1 Atmos REPACK]-GRP.mkv")
    self.assertEqual(format_movie_name(r, ".mkv"),
                     "Quiet Bay (2015) [2160p WEB-DL HDR10+ DV HEVC 10bit DDP 5.1 Atmos REPACK]-GRP.mkv")

def test_source_rank_is_best_first(self):
    order = ["UHD BluRay REMUX", "BluRay REMUX", "UHD BluRay", "BluRay", "WEB-DL", "WEBRip", "HDTV", "DVD", "DVDRip"]
    self.assertEqual(sorted(order, key=SOURCE_RANK.get, reverse=True), order)
    self.assertEqual(SOURCE_RANK["REMUX"], SOURCE_RANK["BluRay REMUX"])
    self.assertEqual(SOURCE_RANK["WEB"], SOURCE_RANK["WEBRip"])
```

`TOKEN_GRID` is a list of about 20 tuples in the test module. It covers:
- every source and HDR value, DV on and off;
- multi-word audio and specials (`DTS-HD MA`, `Directors Cut`);
- no group, and no tokens at all;
- an edition with spaces (`"Long Night Cut"`).

- [ ] **Step 2: Run them.** Expected: FAIL / ERROR (`format_movie_name` missing).
- [ ] **Step 3: Implement** `format_movie_name` and `SOURCE_RANK`.
- [ ] **Step 4: Run** `test_nfo_release`. Expected: all OK.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/release.py nas/automatic/tests/test_nfo_release.py
git commit -m "NFO: movie names written from a release, round-trip proven"
```

### Task 4: `match` and `rank`

**Files:**
- Create: `app/automatic/nfo/match.py`
- Test: `tests/test_nfo_match.py`

**Interfaces:**
- Consumes: `Release`, `parse_release`, `SOURCE_RANK` (Tasks 2-3); `Candidate` (Task 1).
- Produces (I2):
  - `match(nas: Release, cand: Release, nas_size: int | None, cand_size: int | None, stand_in: bool = False) -> str | None`;
  - `rank(nas: Release, nas_size: int | None, cands: list[Candidate], stand_in: bool = False) -> list[Candidate]`.

Rules (design 10.5 and 10.7):
- **Title, year and edition must agree.**
  - Titles compare as lowercase alphanumerics.
  - The years must be equal when both are known. A missing candidate year passes only for TV (`nas.season is not None` or `nas.air_date`).
  - The edition compares together with the edition-like specials, as one set that must be equal. The edition-like specials: IMAX, Extended, Final Cut, Directors Cut, Collectors Cut, Theatrical, Unrated, OpenMatte, Remastered.
- **Equal or better on each feature.**
  - Resolution: 2160p > 1080p > 720p > 576p > 480p.
  - Source: `SOURCE_RANK`, with question 2's WEB rule.
  - `dv` when the NAS has it; `HDR10+` when the NAS has it; HDR present when the NAS has any.
  - Unknown and known-none read alike (hub ruling 7): `dv`/`atmos` `None` and `False` are the same, and so are `hdr` `""` and `"none"`. `Quality.to_release` maps `"true"`/`"false"`/`""` to `True`/`False`/`None` and keeps `hdr` `""` and `"none"` apart; `Quality.from_release` maps them back. Tests: `test_unknown_and_known_none_are_alike`, `test_to_release_keeps_unknown_apart_from_known_none`, `test_a_name_alone_never_writes_false_or_none`, `test_plex_knows_sdr_and_no_dv_but_not_that_atmos_is_absent` (Plex never says Atmos is absent).
  - Lossless audio (TrueHD, DTS-HD MA, FLAC, PCM, ALAC) when the NAS has it; `atmos` when the NAS has it.
  - Channels: numerically, equal or more.
  - A NAS feature that is `None` constrains nothing. A candidate `None` where the NAS has a value fails.
- **Not compared:** codec, bitdepth, REPACK, PROPER.
- **Result:**
  - `"source-unverified"` when the NAS source is `None` and everything else passes;
  - else `"exact"` when every compared feature is equal;
  - else `"better"`;
  - `None` when anything fails.
- **`rank`:**
  - parses each `cand.name`;
  - drops non-matches, and duplicates by `infohash` (keeping the most seeders);
  - applies "better only when no exact exists" (10.5) here, so every caller gets it;
  - orders by: same size as the NAS file, then same group, then exact before better before source-unverified, then seeders, highest first.
  - "Same size" means `abs(cand.size - nas_size) <= cand.size_tol` (hub ruling; `size_tol` 0 = exact). A `None` size on either side is never the same size.
- **Stand-in source match (design 10.6; the owner, 12-21: "sounds good do what's best").** With `stand_in=True`, `nas` is a Visionary master's name parse and the question is whether `cand` could make the master again.
  - Title, year, edition and episode identity hold as above, except that the edition set leaves out what was made here (`LOCAL_SPECIALS`: AI-Enhanced, 60fps, RIFE; also an edition of `60 FPS`).
  - The master's own video fields constrain nothing: resolution, codec, hdr, dv, bitdepth, fps, scan. The HDR-presence rule is skipped.
  - What the name says about the original must be met or bettered: source by `SOURCE_RANK` with the WEB rule; audio (lossless needs lossless); channels equal or more; Atmos when the name says Atmos; every special except the made-here ones and REPACK/PROPER. Today every such special is edition-like, so the edition rule is what requires it (a test pins that vocabulary split).
  - The group is preferred, not required. A master with no bracket takes any release of the same film, episode and edition.
  - The kind is `"stand-in"`, after `source-unverified` in `KIND_ORDER`. `rank(..., stand_in=True)` orders by: the master's group first, then `SOURCE_RANK` highest first, then resolution highest first, then seeders; size says nothing.
  - I1 shape: the link carries `match="stand-in"`; the version's `made_from` is not filled from it (it stays Visionary's pairing, W4). A master whose source is unknown keeps `<made_from by="visionary">` with an empty `release`, which means "source unknown".
  - Callers (W4's search) pass step1's `describe(...).release` for the master as `nas`, never `parse_release` of the full file name.
  - Built in `match.py` (485ccac, 64b93f4). Its coverage and score in the .nfo are Task 13's.
  - Tests: `test_stand_in_ignores_the_masters_own_video_fields`, `test_stand_in_needs_what_the_name_says_about_the_original`, `test_stand_in_keeps_the_edition_but_not_what_was_made_here`, `test_stand_in_with_no_bracket_takes_any_release_of_the_film`, `test_stand_in_rank_prefers_the_group_then_the_highest_ranked`.

- [ ] **Step 1: Write the failing tests**

```python
NAS = parse_release("Quiet Bay (2015) [2160p UHD BluRay REMUX HDR10 DV HEVC 10bit TrueHD 7.1 Atmos]-GRP.mkv")

def test_same_release_is_exact(self):
    self.assertEqual(match(NAS, parse_release("Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HDR10.DV.HEVC.TrueHD.7.1.Atmos-GRP"),
                           None, None), "exact")

def test_missing_dv_or_lossless_or_atmos_is_no_match(self):
    for worse in ("Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HDR10.HEVC.TrueHD.7.1.Atmos-X",
                  "Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HDR10.DV.HEVC.DDP.7.1.Atmos-X",
                  "Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.HDR10.DV.HEVC.TrueHD.7.1-X"):
        self.assertIsNone(match(NAS, parse_release(worse), None, None), worse)

def test_sdr_never_matches_hdr(self):
    hdr = parse_release("Quiet Bay (2015) [1080p WEB-DL HDR x264 AAC 2.0].mkv")
    self.assertIsNone(match(hdr, parse_release("Quiet.Bay.2015.1080p.WEB-DL.x264.AAC2.0-X"), None, None))

def test_edition_like_specials_must_match(self):
    imax = parse_release("Quiet Bay (2015) {edition-IMAX} [1080p BluRay x264 DTS 5.1].mkv")
    self.assertIsNone(match(imax, parse_release("Quiet.Bay.2015.1080p.BluRay.x264.DTS-X"), None, None))

def test_codec_and_repack_are_ignored_and_more_channels_is_better(self):
    nas = parse_release("Quiet Bay (2015) [1080p BluRay x264 DTS 5.1].mkv")
    self.assertEqual(match(nas, parse_release("Quiet.Bay.2015.REPACK.1080p.BluRay.HEVC.DTS.7.1-X"), None, None), "better")

def test_unknown_nas_source_is_source_unverified(self):
    nas = parse_release("Example Show - S01E01 [1080p x264 AAC 2.0].mkv")
    self.assertEqual(match(nas, parse_release("Example.Show.S01.1080p.BluRay.x264.AAC2.0-X"), None, None),
                     "source-unverified")

def test_rank_orders_size_then_group_then_exact_then_seeders_and_hides_better_when_exact_exists(self):
    ...  # 5 Candidates: same size (low seeders), same group, exact (many seeders), better, worse
    self.assertEqual([c.infohash for c in rank(NAS, 1000, cands)], ["size", "group", "exact"])

def test_rank_counts_a_rounded_size_within_its_tolerance_as_the_same_size(self):
    # cand size 1050, size_tol 50 -> same size as NAS 1000; size_tol 49 -> not

```

- [ ] **Step 2: Run them.** Expected: ERROR `No module named 'automatic.nfo.match'`.
- [ ] **Step 3: Implement** `match.py`.
- [ ] **Step 4: Run them.** Expected: all OK.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/match.py nas/automatic/tests/test_nfo_match.py
git commit -m "NFO: the equal-or-better match rule and link ranking"
```

### Task 5: The .nfo document (I1), units grammar and the schema doc

**Files:**
- Create: `app/automatic/nfo/units.py`, `app/automatic/nfo/doc.py`, `docs/nfo-schema.md`
- Test: `tests/test_nfo_doc.py`

**Interfaces:**
- Consumes: `Release`, `match`, `Check`, constants.
- Produces:
  - **`units.py`:**
    - `episode_key(season: int, episodes: tuple[int, ...], air_date: str | None) -> str`: `S01E01`, `S01E100`, `S01E02-E03`, `YYYY-MM-DD`;
    - `key_parts(key: str) -> tuple[int | None, tuple[int, ...], str | None]`;
    - `covers(spec: str, key: str) -> bool`, for I1's `covers` grammar: `S01`, `S01-S05`, `S02E03`, `S02E03-E05`, `S00E01`, `YYYY-MM-DD`, comma-separated. An empty spec covers a movie version.
  - **`doc.py`** (dataclasses, mutable; every field named as in I1):
    - `Quality` maps the `<quality>` attributes to and from `Release` plus `width` and `source_from`;
    - `Version(file, size, mtime, quality, release, made_from, search, covered_by, redownload)`;
    - `Episode(key, abs, on_nas, missing, file, title, aired, size, mtime, quality, release, made_from, search, covered_by)`;
    - `Season(number, folder, episodes, redownload)`;
    - `Link(id, kind, covers, covers_from, rank, match, status, odds, uri, infohash, name, size, quality, found, checks, reason, since, recheck_until)`;
    - `MovieDoc(title, year, ids, written, versions, links, history, foreign)`;
    - `ShowDoc(title, year, ids, written, episode_list, seasons, extras, links, history, foreign)`;
    - `class NfoUnreadable(Exception)`;
    - `read_doc(path: str) -> MovieDoc | ShowDoc | None` (None when absent; raises `NfoUnreadable` on bad XML or an unknown root);
    - `render(doc) -> bytes`;
    - `derive(doc, match_fn=match) -> None`.

Rules:
- **Rendering.**
  - `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>`; I1's element and attribute names and order; 2-space indent.
  - Absent optional values are empty attributes. Elements marked optional (`made_from`, `search`) are omitted when absent.
  - ElementTree does the escaping; there is no string templating.
  - `foreign` keeps, verbatim, every top-level element other than `title`, `year`, `uniqueid` and `magnet` (hand-added Kodi fields), and every unknown element inside `<magnet>`.
- **`derive`.**
  - It rebuilds every `covered_by` from each link's `covers` plus `match_fn(entry_quality, link_quality, entry.size, link.size) is not None`. Links with status `abandoned` live in `history` and never count.
  - It rebuilds the summary counts: movie `versions`/`covered`/`links`/`checked`; TV `files`/`covered`/`missing`/`seasons`/`links`/`checked`, with `uncovered`, `missing` and `weakest`.
  - It fills `redownload` only through the score hook (Task 13); until then the attribute is empty.
  - `checked` is the newest `check at`, and `checks` are trimmed to `CHECKS_KEPT`, newest first.
  - Each `<check>` carries all seven `Check` fields, `confirmed` included (N1: the answering trackers that reported 1+ seeder). A `<check>` without `confirmed`, written before N1, reads as `confirmed=0`. Task 5's round-trip test includes a check with `confirmed="2"`.
- **`docs/nfo-schema.md`.** I1 with made-up names (the "Example Show" sample shape), plus one paragraph on "Magnet's .nfo vs a release's scene .nfo".

- [ ] **Step 1: Write the failing tests**

```python
def test_movie_doc_round_trips_through_xml(self):        # written, read back, equal; one check has confirmed="2"
def test_a_check_without_confirmed_reads_as_zero(self):
def test_show_doc_round_trips_through_xml(self):
def test_writer_escapes_file_attr(self):
    d = movie_doc(versions=[version(file='A & B <x> "q" (2001) [1080p BluRay x264].mkv')])
    self.assertEqual(read_doc(write(d)).versions[0].file, 'A & B <x> "q" (2001) [1080p BluRay x264].mkv')
def test_foreign_elements_survive_a_rewrite(self):       # <plot> at the top, <note> inside <magnet>
def test_unreadable_file_raises_nfo_unreadable(self):
def test_covered_by_is_derived_and_ignores_a_stale_value(self):
    # the link covers S01; S01E02 is covered; a hand-written covered_by="L9" on S02E01 is cleared
def test_a_worse_pack_does_not_cover_a_better_file(self):
def test_tv_summary_lists_uncovered_missing_and_weakest(self):
    # uncovered "S00E02", missing "S02E05, S03E01" (on_nas false, missing ""), weakest "Specials"
def test_units_grammar(self):
    self.assertEqual(episode_key(1, (2, 3), None), "S01E02-E03")
    self.assertEqual(episode_key(1, (100,), None), "S01E100")
    self.assertTrue(covers("S01-S05", "S03E07"))
    self.assertTrue(covers("S02E03-E05", "S02E04"))
    self.assertFalse(covers("S02E03-E05", "S02E06"))
    self.assertTrue(covers("2024-01-05", "2024-01-05"))
```

- [ ] **Step 2: Run them.** Expected: ERROR (modules missing).
- [ ] **Step 3: Implement** `units.py`, `doc.py`, and write `docs/nfo-schema.md`.
- [ ] **Step 4: Run** `test_nfo_doc`. Expected: all OK.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/units.py nas/automatic/app/automatic/nfo/doc.py nas/automatic/docs/nfo-schema.md nas/automatic/tests/test_nfo_doc.py
git commit -m "NFO: movie.nfo and tvshow.nfo read, written and derived (schema v1)"
```

### Task 6: The queue and the index in the store

**Files:**
- Modify: `app/automatic/store.py` (SCHEMA and methods)
- Create: `app/automatic/nfo/queue.py`
- Test: `tests/test_nfo_queue.py`

**Interfaces:**
- Produces, in `store.py` SCHEMA:

```sql
CREATE TABLE IF NOT EXISTS nfo_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target TEXT NOT NULL,            -- the .nfo's folder, as a relay path
    kind TEXT NOT NULL,
    hash TEXT NOT NULL DEFAULT '',   -- infohash, or the entry key below
    body TEXT NOT NULL DEFAULT '{}',
    state TEXT NOT NULL DEFAULT 'queued',   -- queued | written | waiting | failed
    tries INTEGER NOT NULL DEFAULT 0,
    due REAL NOT NULL DEFAULT 0,
    created REAL NOT NULL, updated REAL NOT NULL,
    UNIQUE (target, kind, hash)
);
CREATE TABLE IF NOT EXISTS nfo_items (
    path TEXT PRIMARY KEY,           -- the .nfo file, relay path
    kind TEXT NOT NULL,              -- movie | show
    redownload INTEGER,              -- NULL until scored
    reason TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL DEFAULT 0, mtime REAL NOT NULL DEFAULT 0,   -- of the file as last written
    written REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS nfo_links (     -- the writer's index of every link, rebuilt per .nfo on each write
    target TEXT NOT NULL, link_id TEXT NOT NULL,
    kind TEXT NOT NULL, covers TEXT NOT NULL DEFAULT '',
    infohash TEXT NOT NULL DEFAULT '', uri TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
    size INTEGER, status TEXT NOT NULL DEFAULT '', odds REAL,
    checked TEXT NOT NULL DEFAULT '', since TEXT NOT NULL DEFAULT '', recheck_until TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (target, link_id)
);
CREATE TABLE IF NOT EXISTS nfo_checks (    -- the check log: every result, never pruned
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recorded REAL NOT NULL,
    target TEXT NOT NULL, link_id TEXT NOT NULL, infohash TEXT NOT NULL DEFAULT '', units TEXT NOT NULL DEFAULT '',
    at TEXT NOT NULL, seeders INTEGER NOT NULL, leechers INTEGER NOT NULL, completed INTEGER NOT NULL,
    trackers INTEGER NOT NULL, method TEXT NOT NULL, confirmed INTEGER NOT NULL
);
```

- Store methods:
  - `nfo_enqueue(target: str, kind: str, hash: str, body: dict, due: float = 0) -> bool` (INSERT OR IGNORE; True when added);
  - `nfo_due(now: float, limit: int) -> list[dict]` (queued or waiting, `due <= now`, oldest first, with `body` decoded);
  - `nfo_mark(ids: list[int], state: str, due: float = 0) -> None` (also bumps `tries` for `waiting` and `failed`);
  - `nfo_prune(older_than: float) -> int` (written rows only);
  - `nfo_item(path) -> dict | None`, `nfo_index(path, kind, redownload, reason, size, mtime) -> None`, `nfo_items(kind: str | None = None) -> list[dict]`;
  - `nfo_links_set(target, links: list[dict]) -> None` (replaces that target's rows in one transaction; the writer calls it after each write) and `nfo_links(kind: str | None = None, target: str | None = None) -> list[dict]`;
  - `nfo_check_log(target, link_id, infohash, units: list[str], check: Check) -> None` (one INSERT; nothing ever deletes from `nfo_checks`) and `nfo_check_history(target, link_id) -> list[dict]` (oldest first).
- `queue.py`. Builders return `(target, kind, hash, body)`; producers pass them to `nfo_enqueue`.
  - The entry key for a file is `sha1(f"{relpath}|{size}|{mtime}")[:16]`, so a replaced file is a new row and a retry is not.
  - Every file row (`arrival`, `process`, `moved`, `removed`) uses the file key as `hash`, and carries the infohash in its body. Keyed by infohash, a season pack's files would collapse into one row, and the sorter, the relay watcher and a Mac note for one file would be three rows.
  - W1 kinds:
    - `arrival(file: str, infohash: str | None, magnet: str | None, release: str | None, via: str, replaced: bool = False)`;
    - `moved(src: str, dest: str, is_dir: bool, replaced: bool = False)`;
    - `removed(path: str)`;
    - `expect(src: str, dest_dir: str, dest_name: str | None, infohash: str)`;
    - `process(path: str, reason: str)`;
    - `reread(nfo_path: str)`.
  - W4 kinds (question 4):
    - `link(target, unit: str, link: dict)` (I1 link fields; `hash` = infohash);
    - `check(target, infohash: str, check: Check, status: str, odds: float)` (`hash` = `f"{infohash}@{check.at}"`);
    - `abandon(target, infohash: str, reason: str, since: str, recheck_until: str)`;
    - `search(target, unit: str, last: str, result: str, next: str)` (`hash` = `f"{unit}@{last}"`).
  - The target of a file is its movie folder (a `Title (Year)` folder under a Movies root) or its show folder (the first folder under a TV root). `Roots` (Task 7) computes it.
  - Every builder takes that target as its first argument. A loose movie file has no target: its rows use the file's own folder, with `body["loose"] = true`.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_retry_adds_nothing_but_a_replaced_file_does(self):
    self.assertTrue(store.nfo_enqueue(*arrival_for(size=1, mtime=1)))
    self.assertFalse(store.nfo_enqueue(*arrival_for(size=1, mtime=1)))
    self.assertTrue(store.nfo_enqueue(*arrival_for(size=2, mtime=5)))

def test_concurrent_queue_entries_same_show_all_land(self):
    # 4 threads x 50 distinct episode arrivals for one show folder, started together
    ...
    self.assertEqual(len(store.nfo_due(now, 1000)), 200)

def test_waiting_rows_come_back_when_due(self):
def test_prune_keeps_queued_and_failed_rows(self):
def test_links_index_is_replaced_per_target(self):      # set 3 links, then 1: one row left; another target untouched
def test_check_log_keeps_every_result_and_prune_never_touches_it(self):
    # 3 results logged for one link; nfo_prune(far future) -> nfo_check_history still has 3, every Check field intact
```

- [ ] **Step 2: Run them.** Expected: FAIL (`Store` has no `nfo_enqueue`).
- [ ] **Step 3: Implement** the SCHEMA additions, the store methods and `queue.py`.
- [ ] **Step 4: Run** `test_nfo_queue`, then the full suite. Expected: OK; the existing store tests still pass.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/store.py nas/automatic/app/automatic/nfo/queue.py nas/automatic/tests/test_nfo_queue.py
git commit -m "NFO: a single-writer queue and an index in the store"
```

### Task 7: Paths, roots and Plex reading

**Files:**
- Create: `app/automatic/nfo/paths.py`, `app/automatic/nfo/plexinfo.py`
- Test: `tests/test_nfo_plex.py`

**Interfaces:**
- Consumes:
  - `seasons.Plex` (`get`, `refresh`) and `seasons.LibraryMap`;
  - the sorter's `relay_map` (relay prefix -> host) and `plex_map` (host -> Plex);
  - `Sorter.categories()` (kinds TV and Movies with their `folders`, as relay paths).
- Produces:
  - **`Paths(relay_map: dict, plex_map: dict, library: LibraryMap | None)`**, with `to_host(relay)`, `to_relay(host)`, `to_plex(relay)`, `from_plex(plex)` and `from_sonarr(path)`. Each returns `str | None`.
  - **`Roots(movies: list[str], tv: list[str])`**, with `target(file_relay: str) -> tuple[str, str] | None` giving `(folder, "movie" | "show")`. A movie file directly in a Movies root returns None (loose: its .nfo waits, design section 7). It also has `roots_from(categories: list[dict]) -> Roots`.
  - **`PlexStreams`** (frozen dataclass): `rating_key, title, year, edition, guids, width, video_resolution, video_codec, video_profile, bitrate, audio_codec, audio_channels, dovi, display_title, color_trc, ready`.
  - **`PlexLibrary(plex: Plex, paths: Paths, clock=time.time)`:**
    - `section_for(plex_path) -> str | None` (cached an hour, like `Sorter._tell_plex`);
    - `refresh(relay_path) -> None` (only that path);
    - `find(relay_file: str, kind: str) -> PlexStreams | None`.
      - It lists `/library/sections/{k}/all?type=1|4&sort=addedAt:desc` in pages of 50 and finds the Part whose `file` equals the Plex path.
      - It then reads `/library/metadata/{ratingKey}` for streams.
      - The stream fields come from that Part's Media. `ready` is True once the Part carries `Stream` entries.
      - It looks at most 4 pages, then gives None.

- [ ] **Step 1: Write the failing tests** against a `StubPlex` in the test module (dict-backed `get`, in the style of `test_seasons.StubPlex`)

```python
def test_loose_movie_has_no_target_and_a_film_folder_does(self):
def test_tv_target_is_the_show_folder_even_inside_a_release_subfolder(self):
def test_find_returns_the_part_with_this_file_among_two_versions(self):
def test_an_item_without_streams_is_not_ready(self):
def test_find_gives_up_after_four_pages(self):
def test_paths_round_trip_relay_host_plex(self):     # made-up /queue/Disk2 <-> /vol/Disk2 <-> /data/disk2
```

- [ ] **Step 2: Run them.** Expected: ERROR (modules missing).
- [ ] **Step 3: Implement** both modules. Every Plex call uses the `Plex` client's own timeout. Build the client with `timeout=10` for the `nfo` thread.

**Automated folders (owner, 12-21; W8).** Task 7 is built and reads only the Movies and TV categories. When W8 adds the `movies-automated` and `tv-automated` categories (this chat, after W1 merges), `Roots.roots_from` takes their folders as Movies and TV roots, so the writer and the sweep cover them like any library folder.
- [ ] **Step 4: Run them.** Expected: all OK.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/paths.py nas/automatic/app/automatic/nfo/plexinfo.py nas/automatic/tests/test_nfo_plex.py
git commit -m "NFO: where a file's .nfo lives, and what Plex knows about it"
```

### Task 7b: Collection folders, the full Plex index, and files Plex will never list (hub, 12-21 evening)

**Files:** Modify `app/automatic/nfo/paths.py`, `app/automatic/nfo/plexinfo.py`, `app/automatic/nfo/writer.py`. Test: `tests/test_nfo_plex.py`, `tests/test_nfo_writer.py`.

- **Film folders at any depth** (the owner: "those folders should have folders in them"). `Roots.target(file)` for Movies is the video's own folder, skipping an extras folder (`EXTRAS_DIRS`: Behind The Scenes, Deleted Scenes, Featurettes, Interviews, Scenes, Shorts, Trailers, Other, Extras), at any depth under the root. A video directly in a root is loose. TV is unchanged (the show folder).
  - The writer writes a movie.nfo only when the folder is one film: every video in it (extras aside) parses to the same title and year, or is the same Plex item. Otherwise its rows wait like loose ones (`LOOSE_WAIT_S`) and the event `nfo_needs_folder` counts it. A folder holding only folders is a collection folder and never gets a .nfo.
  - Tests: `test_folder_with_two_films_gets_no_movie_nfo`, `test_film_folder_inside_a_collection_folder_gets_its_nfo`, `test_collection_folder_gets_no_nfo`.
- **Full Plex index** (addition 10). When `find`'s newest `MAX_PAGES` pages miss, it looks the file up in a per-section index of Part file -> ratingKey, built by one paged walk of the section and cached for an hour. Test: `test_find_locates_an_item_older_than_the_newest_200`.
- **No pointless wait.** A file in an extras folder, or a row whose file is missing from a fresh full index (Plex had its chance), is described from its name at once instead of after `READY_WAITS_MIN`. TV extras go under `<extras>`. Tests: `test_tv_extras_folder_file_is_listed_without_waiting`, `test_file_missing_from_the_full_index_is_described_from_its_name`.
- **A waiting loose row follows a moved note** (addition 11): covered by Task 9's `_arrive_moved`, which absorbs the pending row for the moved file. Test: Task 9 `test_loose_movie_lands_with_its_link_once_foldered`.

### Task 8: Step 1, ported

**Files:**
- Create: `app/automatic/nfo/step1.py`
- Test: `tests/test_nfo_step1.py`

**Interfaces:**
- Consumes: `PlexStreams`, `Release`, `parse_release`, `format_movie_name`, `is_visionary_master`, `leave_alone`.
- Produces:
  - `Described` (frozen dataclass): `release: Release`, `width: int | None`, `source_from: str`, `release_name: str`, `made_from: tuple[str, str] | None`, `keep_name: str | None` (why the name must stay, or None), `planned_name: str | None`.
  - `describe(file_name: str, folder_name: str | None, plex: PlexStreams | None, kind: str, sonarr_quality: str | None = None, release_name: str | None = None) -> Described`.
  - `promote_edition(r: Release, title_year: str) -> Release`.
  - `strip_group(group: str | None) -> str | None`.

The port, in today's order (rename_via_mediainfo, then rename_movies, strip_groups, promote_editions):
- **From Plex:**
  - resolution from `video_resolution` (`4k`/`2160` -> 2160p, `1080`, `720`, `480`; `sd` -> 720p when width >= 1280, else 480p);
  - codec from `VIDEO_CODECS`, with 10-bit from the profile;
  - HDR from `display_title` (HDR10+ > HDR10 > HDR), else from `color_trc` `smpte2084` / `arib-std-b67` -> `HDR`;
  - `DV` from `dovi`;
  - audio from `AUDIO_CODECS`, and channels 8/6/2/1 -> 7.1/5.1/2.0/1.0.
- **Source.**
  - The name's claim (`infer_source`'s order) sets `source_from="name"`. A `UHD ` prefix is dropped when the file is not 4K.
  - Else the bitrate thresholds set `source_from="plex"`:
    - 4K: >= 60 Mbps REMUX, >= 35 UHD BluRay, >= 18 WEB-DL, else WEBRip;
    - other resolutions: >= 30 BluRay REMUX, >= 12 BluRay, >= 5 WEB-DL, else WEBRip.
  - TV: the name, else `sonarr_quality` mapped to a source (`source_from="sonarr"`), else `None` and `"unknown"`.
- **From the old name, after the year only:** specials, Atmos (moved after the channels), and the group. The group is stripped when it is in the ported `STRIP_GROUPS` set.
- **Edition.** Plex's `editionTitle`, else the name's `{edition-X}`, else `promote_edition`: the first of the ported `EDITION_TAGS` order found in the specials and not in the title. `60fps` becomes `60 FPS`.
- **Title.**
  - A `Title (Year)` folder whose normalized title equals Plex's supplies the casing; Plex's title otherwise.
  - A substantively different embedded title (fan cuts) is kept.
  - It is sanitized: `/` -> space, `:` -> ` -`, illegal characters dropped, spaces collapsed (the same as `sorter.film_folder`).
- **`keep_name`.** `"visionary-master"`, `"stack"`, `"extra"`, `"year-mismatch"` (folder year != Plex year), `"tv"`, or `"no-plex"`. When it is set, `planned_name` is None.
- **`made_from`.** `("", "visionary")` for a master and `("", "ai")` for AI-Enhanced / 60fps / RIFE specials (design 10.6; the source release is filled later by W4 from Visionary's pairing state).

- [ ] **Step 1: Write the failing tests.** Synthetic cases, each modelled on a golden pattern:

```python
def test_plex_streams_and_name_tokens_give_todays_name(self):
    d = describe("Quiet.Bay.2015.2160p.UHD.BluRay.REMUX.TrueHD.Atmos-GRP.mkv", "Quiet Bay (2015)",
                 streams(res="4k", codec="hevc", profile="main 10", title="4K DoVi/HDR10", dovi=True,
                         audio="truehd", ch=8), "movie")
    self.assertEqual(d.planned_name, "Quiet Bay (2015) [2160p UHD BluRay REMUX HDR10 DV HEVC 10bit TrueHD 7.1 Atmos]-GRP.mkv")
def test_an_already_canonical_name_plans_itself(self):              # the converged library: no rename
def test_folder_title_supplies_casing(self):
def test_a_fan_cut_title_is_kept(self):
def test_year_mismatch_keeps_the_name(self):
def test_specials_and_group_only_after_the_year(self):
def test_edition_promotion_skips_a_title_word(self):                # "Extended Stay (2004)" never gets {edition-Extended}
def test_junk_group_is_stripped(self):
def test_uhd_claim_on_a_1080p_file_is_bluray(self):
def test_bitrate_decides_the_source_when_the_name_says_nothing(self):
def test_visionary_master_stack_extra_and_tv_keep_their_names(self):
def test_tv_source_from_sonarr_then_unknown(self):
```

- [ ] **Step 2: Run them.** Expected: ERROR (module missing).
- [ ] **Step 3: Implement** `step1.py`. Port the old functions' logic; the vocabularies are copied once into `step1.py` and `release.py`, not re-typed elsewhere.
- [ ] **Step 4: Run them.** Expected: all OK.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/step1.py nas/automatic/tests/test_nfo_step1.py
git commit -m "NFO: step 1 of the collection pipeline, ported into the service"
```

### Task 8b: fps and "empty means unknown" (hub additions 13-16, 12-21 evening)

**Files:** Modify `app/automatic/nfo/plexinfo.py`, `app/automatic/nfo/step1.py`, `app/automatic/nfo/doc.py`. Test: `tests/test_nfo_step1.py`, `tests/test_nfo_plex.py`.

- `PlexStreams` gains `frame_rate` and `scan_type` (the first video stream's `frameRate` and `scanType`). `<quality fps>` is the frame rate as Plex gives it, a plain number, and "" while Plex has none. `<quality scan>` is `progressive` or `interlaced` from `scanType`; any other value, or none, is "" (addition 18). The I1 line reads `hdr="HDR10+|HDR10|HDR|none" dv="true|false" codec="HEVC" bitdepth="10" fps="23.976" scan="progressive|interlaced"`. Test: `test_fps_is_plexs_frame_rate_and_scan_is_separate`; `test_scan_survives_a_round_trip`. Built (7332c33).
- Empty means unknown, everywhere. From a name alone, a missing HDR, DV or Atmos token is "", not none/false; an unknown source is "", not "unknown". true/false/none only when Plex's streams, a token in the name or Sonarr say so. `specials="none"` is known-none; specials stay ", "-separated. Test: `test_name_only_describe_leaves_unknown_empty`.
- A Visionary master: technical fields from its own streams, the rest from its kept bracket; no bracket leaves those fields "" (already in Task 8; test kept).

### Task 9: The writer (`nfo` thread) and the readiness poll

**Files:**
- Create: `app/automatic/nfo/writer.py`
- Test: `tests/test_nfo_writer.py`

**Interfaces:**
- Consumes: Tasks 5-8; `Store`; `QBit` (`torrents/info` by hash, for `magnet_uri` and size).
- Produces:
  - `NfoWriter(store, roots: Callable[[], Roots], plex: PlexLibrary | None, qbit, log, clock=time.time, batch_folders: int = 20, plex_calls: int = 40, rename=None)`;
  - `tick() -> int` (folders written);
  - `run(interval: int = 60) -> None`;
  - `READY_WAITS_MIN = (2, 5, 15, 30, 60, 120, 240, 480, 1440)`.

Rules:
- **Each tick:**
  - It takes `nfo_due` rows grouped by `target`, oldest first, for at most `batch_folders` folders and at most `plex_calls` Plex lookups. It idles while kv `paused` is true.
- **Per folder:**
  1. `read_doc` the existing .nfo. On `NfoUnreadable`: mark the rows `failed`, store event `nfo_unreadable`, post attention `nfo-unreadable-<sha1(folder)[:8]>`, and never write.
  2. Apply the rows in id order:
     - **`arrival` / `process`:** describe the file via `PlexLibrary.find` + `describe`, then add or replace its `Version` / `Episode`.
       - With an infohash: add a `Link` with `found how="original-download"`. The magnet comes from the body, else qB by hash. The link's quality is parsed from the torrent name, and its kind and covers come from that parse (`movie` with `""`; `season-pack` with `S0N`; `episode` with the key). Links dedupe by infohash.
       - Not ready: the row goes `waiting`, with `due = now + READY_WAITS_MIN[tries]*60`, and the tick moves on.
       - After the last wait: describe from the name alone and store event `nfo_no_plex`.
     - **`moved`:**
       - Same parent (a rename): re-parse the new name into the entry. Every field the name carries overrides; `source_from="name"`. This is the owner's correction path.
       - Another folder: remove the entry from the source doc and add it to the destination's. Links that covered only that entry move with it; shared ones are copied.
       - `is_dir`: index paths only.
     - **`removed`:** drop a movie version. TV: `on_nas="false"`, and `file`, `size`, `mtime` emptied.
     - **`expect`:** kv `nfo.expect[dest] = infohash`, pruned after 7 days. A later arrival at that dest picks it up.
     - **`reread`:** index only (the hand edit is the new truth).
     - **W4 kinds:** apply to `links`, `checks` (newest first, `CHECKS_KEPT`), `history` and `search`.
  3. `derive(doc)`.
  4. Render the doc. When it equals the file on disk, ignoring the `written` attribute, write nothing. This keeps Magnet's own .nfo write, seen by the nas-watcher and sent back through `/v1/nfo/process`, from looping. Otherwise write `<folder>/<name>.magnet-tmp`, fsync, `os.replace` to `movie.nfo` / `tvshow.nfo`, then `nfo_index` and `nfo_links_set(target, <every link in the doc, history excluded>)`. The links index is set even when nothing was written, so it always matches the file.
  5. Mark the rows `written`.
- **Phase b** hooks `rename` in between steps 3 and 4 (Task 15). In phase a `rename` is None.
- **A loose movie** (no target) stays `waiting` with daily `due`. It lands once it is foldered: by W7's organizer, which replaces W2's weekly loose-movies sweep (the owner: "go with the organizer"; W2's sweep only reports until W7 deploys). Built; only who folders it changed.

- [ ] **Step 1: Write the failing tests.** A temp dir stands for the relay mounts; `StubPlex` and `FakeQB` stand for Plex and qB.

```python
def test_a_new_movie_gets_its_movie_nfo_with_the_link_from_qb(self):
def test_two_versions_in_one_folder_are_two_version_sections(self):
def test_readiness_poll_requeues_without_blocking(self):
    # Plex has no streams for file A (and times out for B); C is ready.
    # One tick writes C's folder, leaves A and B waiting with due = now + 2 min, and returns in < 1 s.
def test_after_the_last_wait_the_name_alone_describes_the_file(self):
def test_unreadable_nfo_is_left_alone_and_reported(self):
    # bytes on disk unchanged; rows failed; event nfo_unreadable; attention item posted
def test_replaced_file_rebuilds_only_its_entry(self):
    # S01E02 replaced by a 720p file: its covered_by loses the 1080p pack; S01E01 untouched
def test_folder_move_rewrites_nothing(self):          # the .nfo mtime is unchanged; the index path follows
def test_mac_rename_in_place_reparses_the_new_name(self):
def test_episode_moved_into_a_season_folder_keeps_its_links(self):
def test_removed_episode_stays_as_not_on_nas(self):
def test_paused_writer_writes_nothing(self):
def test_writes_are_atomic(self):                      # a crash between write and replace leaves the old file intact
def test_an_unchanged_doc_is_not_rewritten(self):      # a process row for an unchanged file: the .nfo bytes and mtime unchanged
```

- [ ] **Step 2: Run them.** Expected: ERROR (module missing).
- [ ] **Step 3: Implement** `writer.py`.
- [ ] **Step 4: Run** `test_nfo_writer`, then the full suite. Expected: OK.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/writer.py nas/automatic/tests/test_nfo_writer.py
git commit -m "NFO: the single writer, with Plex's analysis awaited and never blocking"
```

### Task 10: Hooks, the relay watcher and the sweep

**Files:**
- Modify:
  - `app/automatic/sorter.py`: `_advance`, the copying-to-done branch; before `_tell_plex` (1261) and `qbit.delete` (1266) as of 6d7ab24. It also gets W4's reserved category (below), so only this chat edits sorter.py;
  - `tests/test_sorter.py`: W4's two reserved-category tests;
  - `app/automatic/api.py`: `check_transfers`, the three `update_transfer(..., "done", ...)` calls (729/748/779);
  - `app/automatic/mover.py`: `_finish` on `state == "done"` (259);
  - `app/automatic/seasons.py`: `_move` / `_after_move` (387/414).
- Create: `app/automatic/nfo/watch.py`
- Test: `tests/test_nfo_hooks.py`

**Interfaces:**
- Consumes: `queue.py` builders; `Store.nfo_enqueue`; `Relay.call("GET", "v1/jobs")`; the sorter's `finder` (`api.torrents.find`, which resolves a torrent from a seedbox `src` as `copy_when_done` does).
- Produces:
  - each hook gets an optional `nfo` attribute (`None` = off), so existing tests run unchanged;
  - `RelayWatch(store, relay, roots, finder, log)` with `tick()`;
  - `Sweep(store, roots, streaming: Callable[[], bool], log, every_hours=6)` with `tick()`;
  - `watch_run(ctx)` runs both.

The hooks only queue:
- **Sorter done.** One `arrival` per copied video file. Its infohash is the torrent's, and its magnet is `t["magnet_uri"]`, read from the torrent row BEFORE the delete. `release` is `t["name"]`, `via` is `"sorter"`, and `replaced` is true for a Replace.
- **Sonarr done.** One `arrival` per imported path, made a relay path with `Paths.from_sonarr`. The torrent is still in qB, so the writer reads `magnet_uri` itself; `via` is `"sonarr"`.
- **Mover done.** `moved(src, dest, is_dir)`. A loose file moves alone; its folder's .nfo is fixed by the moved row.
- **Season tidy.** One `moved` per file it moved (inside the show folder; paths only).
- **`RelayWatch`** (every 60 s):
  - It takes done relay jobs not yet seen (kv `nfo.relay_seen`: job ids, the last 2000) whose destination is under a Movies or TV root. Each video file under `dest_dir/dest_name` becomes an `arrival` with `via="relay"`, `replaced` from the job's `replace`, and the infohash from `finder(src)` when the source is on the seedbox.
  - Sorter copies are caught twice; the queue key makes that harmless.
- **`Sweep`** (every 6 h, deferred while `streaming()`; it lists folders with `os.scandir`, never reads file contents):
  1. a video file with no entry gets `process(reason="sweep")`;
  2. an entry whose file is gone gets `removed`;
  3. a .nfo whose size or mtime differs from `nfo_items` gets `reread`;
  4. a movie file whose name disagrees with its .nfo entry gets event `nfo_mismatch` (for the hub report), and is never renamed from here.
- **W4's reserved category** (W4 Task 10's sorter part, done here instead, by agreement with Magnet: Torrents). The metadata check puts its torrents in `CHECK_CATEGORY` (`magnet-check`), and the seedbox worker keeps its job files in `.magnet-worker`. The sorter must leave both alone:
  - `CHECK = CHECK_CATEGORY` beside `SEEDING` and `HIDDEN` (sorter.py 309-313);
  - excluded wherever those two are: `_reconcile`'s reserved names (825), the `_home` lookup (about 1353), the per-torrent homes record (about 1368) and the superseed skip (about 1387);
  - no relay call from the sorter ever names a path containing `/.magnet-worker`.
  - When this commit lands, tell Torrents the commit and the lines, because W4's Task 10 then keeps only `check.py` and its own test.

- [ ] **Step 1: Write the failing tests**

```python
def test_sorter_records_the_magnet_before_deleting_the_torrent(self):
    # FakeQB records call order: the nfo_queue row exists (with magnet_uri) before torrents/delete is called
def test_sonarr_import_queues_each_imported_file(self):
def test_mover_done_queues_a_move_and_a_failed_move_queues_nothing(self):
def test_season_tidy_queues_one_move_per_file(self):
def test_relay_watch_queues_finished_jobs_once_and_resolves_the_hash(self):
def test_one_arrival_seen_three_ways_lands_once(self):
    # sorter hook + relay job + Mac "arrived" note for one file -> one Version, one Link after a writer tick
def test_sweep_finds_strays_gone_files_hand_edits_and_mismatches(self):
def test_sweep_waits_while_someone_streams(self):
def test_hooks_are_inert_without_nfo(self):            # nfo=None: existing behaviour, no rows
```

And in `tests/test_sorter.py`, W4's two tests with W4's names:

```python
def test_check_category_is_reserved(self):   # qB has "magnet-check": not a custom category, no folder check, no superseed, no parking
def test_sorter_never_touches_worker_folder(self):  # a tick over fake qB + relay: no relay call path contains "/.magnet-worker"
```

- [ ] **Step 2: Run them.** Expected: FAIL (hooks don't queue yet).
- [ ] **Step 3: Implement** the hook lines (one queue call each, guarded by `if self.nfo`) and `watch.py`.
- [ ] **Step 4: Run** `test_nfo_hooks`, then the full suite. Expected: OK. `test_mover`, `test_seasons` and `test_autocopy` are unchanged and green, and `test_sorter` is green with only W4's two tests added.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/sorter.py nas/automatic/app/automatic/api.py nas/automatic/app/automatic/mover.py nas/automatic/app/automatic/seasons.py nas/automatic/app/automatic/nfo/watch.py nas/automatic/tests/test_nfo_hooks.py nas/automatic/tests/test_sorter.py
git commit -m "NFO: every arrival and move is queued, magnet links recorded before the seedbox copy goes"
```

### Task 10a: A movie's own folder for Files (`POST /v1/place`, Movies)

**Files:**
- Modify: `app/automatic/sorter.py` (`place`, and the movie-folder choice the copy plan already makes, factored out so both use it)
- Test: `tests/test_sorter.py`

**Interfaces:**
- Consumes: the sorter's `_film_folder`, `FILM_FOLDER`, `display_title`, `_roomiest`, `_free`, `floor` and `relay.mkdir`.
- Produces: `POST /v1/place` with a Movies category: body `{category, name, files: [{path, size}], volume?, dry?}`, as for TV. Reply:
  - `{"folder": <relay path>, "loose": bool, "places": [{"path", "dest"}]}`, with every listed file going to `folder` (Files chooses which files to send);
  - `folder` is the library's existing `Title (Year)` folder for the film on any volume, as the sorter does. Otherwise it is a new `Title (Year)` folder under `volume`'s Movies folder when given, else under the roomiest;
  - a name with no year gives `loose: true` and the Movies root as `folder`, as the sorter does;
  - `dry` plans and creates nothing; otherwise the new folder is made with `relay.mkdir`;
  - 400 with the sorter's own reason when there is no room or the volume is under the floor.
- The TV reply (`{show, places}`) is unchanged. An older NAS answers 400 "is not placed episode by episode" for Movies, which Files reads as "keep today's behaviour". The reply shape is agreed with Magnet: Files.

- [ ] **Step 1: Write the failing tests**

```python
def test_place_movies_joins_the_existing_title_year_folder_on_any_volume(self):
def test_place_movies_makes_a_new_folder_on_the_roomiest_volume_or_the_one_given(self):
def test_place_movies_without_a_year_is_loose_in_the_root(self):
def test_place_movies_dry_creates_nothing(self):
def test_place_tv_reply_is_unchanged(self):
```

- [ ] **Step 2: Run them.** `PYTHONPATH=app:tests python3 -m unittest test_sorter -v`. Expected: the new tests FAIL (400 "is not placed episode by episode").
- [ ] **Step 3: Implement** the Movies branch, using the same folder choice as the copy plan so the two can never disagree.
- [ ] **Step 4: Run** `test_sorter`, then the full suite. Expected: `ALL SUITES PASS`.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/sorter.py nas/automatic/tests/test_sorter.py
git commit -m "Place: a movie from Files gets its own Title (Year) folder, as the sorter's do"
```

**Collection folders (hub, 12-21 evening).** The existing-film-folder lookup that this task factors out finds a film's folder inside a collection folder too, and the sorter's upgrade and Keep Both lookups use the same function. A new film still gets its folder directly in the Movies root. Test: `test_place_movies_joins_a_film_folder_inside_a_collection_folder`.

**Automated folders (owner, 12-21; W8).** Built as above, before any automated folder exists. W8 makes the Movies branch, and the sorter's own Movies and TV placement, never pick or join a folder under `movies-automated` or `tv-automated`: downloads chosen in Magnet's manual browser always go to the manual folders. Only the automated categories place there.

### Task 11: Endpoints, settings and startup

**Files:**
- Create: `app/automatic/nfo/service.py`
- Modify: `app/automatic/api.py` (routes, `do_PUT`, attention), `app/automatic/__main__.py`, `site.env.example`, `deploy.sh`
- Test: `tests/test_nfo_api.py`

**Interfaces:**
- Consumes: everything above; the router in `api.make_handler`.
- Produces:
  - **`NfoContext`** (dataclass): `store, relay, qbit, paths, roots, plex, log, streaming, clock`, plus the methods W4's runners use (Hub rulings): `read(target)`, `enqueue(row)`, `attention(key, title, detail)` and `attention_clear(key)`. W4's runners get it (question 4).
  - **`Nfo(ctx, env_rename: bool)`:**
    - `settings() -> dict` and `set_settings(body) -> dict`. kv `nfo.rename`, defaulting to `env_rename`. Setting `rename` to true also clears kv `nfo.rename.halted` (Task 15).
    - `notes(body) -> dict`, `process(body) -> dict`, `known(body) -> dict`, `weak(below: int) -> list`.
    - `live_next(site, limit)` and `live_result(body)`: they delegate to `automatic.nfo.search`, and raise `NotBuilt` when it is absent. The route then answers 404.
  - **`API.post_attention(body) -> dict`:** question 3's body. `API.attention()` lists the posted items after the computed ones.

| Route | Answer |
|---|---|
| `GET /v1/nfo/settings` | `{"rename": bool}` |
| `PUT /v1/nfo/settings` | the same after setting it; 400 unless `rename` is a bool |
| `POST /v1/nfo/notes` | `{"queued": N}`. Each note maps to a queue builder. `arrived` with `is_dir` queues every video file inside. Unknown `op`: 400, and nothing is queued. |
| `POST /v1/nfo/process` | `{"queued": N}`. `reason` must be `watcher`, `backfill` or `manual`. At most 500 paths per call (W2 batches). |
| `POST /v1/nfo/known` | `{"attached": N, "unmatched": N}`. A row is attached when its `nas_path` has an entry and `match(entry, parse_release(row.name), entry.size, None)` passes; it then queues a `link` with `found how="known-record"`. Otherwise it counts as unmatched. A row with `made_from {release, by}` (N2) may give `nas_path` as the master's basename alone, which is looked up in `nfo_items`. It is unmatched when that basename matches no file or 2+ files, never guessed. Otherwise the row attaches to that version: its `<made_from release by>` is set, and the link is matched against `parse_release(made_from.release)`, not the master's own quality. |
| `GET /v1/nfo/live/next`, `POST /v1/nfo/live/result` | W4's functions, or 404 `{"error": "live search is not built on this NAS yet"}`. The reply is passed through as W4 returns it, including each item's optional `page` and the optional top-level `remaining`. |
| `GET /v1/nfo/weak?below=60` | scored `nfo_items` below `below`: `[{path, kind, redownload, reason}]`; unscored items are left out |
| `POST /v1/attention` | `{"ok": true}` |

- **`/v1/nfo/known` rows (hub, 12-21). Built in the review fix pass (1f66374).**
  - P9: a `made_from` row with an empty infohash sets the version's `made_from` and adds no link. It counts as attached, and the search backfill (W4) treats the item as having no link. Its queue row is keyed `made_from:<for_file>`. Test: `test_known_made_from_rows_with_no_hash_set_made_from_and_add_no_link`.
  - A row with no magnet gets `magnet:?xt=urn:btih:<hash>&dn=<name, url-encoded>&tr=<each tracker, url-encoded>`. Test: `test_known_row_with_no_magnet_gets_one_with_its_trackers`.
- Every `/v1/nfo/*` route answers 404 when `NFO_WRITE` is false or the volumes are not mounted. The Mac reads a 404 as "older NAS".
- **`__main__.py`:**
  - It builds `Paths` and `Roots` from the sorter, and `PlexLibrary` with `Plex(*px, timeout=10)`.
  - It passes `nfo=ctx` into the sorter, the API, the mover and the seasons.
  - It starts the `nfo` thread (`NfoWriter.run`) and the `nfo-watch` thread (`watch_run`). Both start only when `NFO_WRITE` is true, the sorter exists, and the mover's volumes are mounted.
- **`site.env.example`:** `NFO_WRITE=true` and `NFO_RENAME=0`, with a comment naming what renaming does and that a fresh install leaves it off. `deploy.sh` passes both through like `SEASON_FOLDERS`.

- [ ] **Step 1: Write the failing tests.** They use the real handler on a free port, as the existing API tests do.

```python
def test_settings_default_from_env_and_put_persists(self):
def test_settings_put_rejects_a_non_bool(self):
def test_notes_queue_each_kind_and_reject_an_unknown_op_whole(self):
def test_process_rejects_an_unknown_reason_and_more_than_500_paths(self):
def test_known_attaches_matching_rows_and_counts_the_rest(self):
def test_known_made_from_row_attaches_by_basename_and_matches_the_source(self):
    # a master "Example Movie (2001) [... AI-Enhanced ...].mkv" + made_from BluRay: <made_from> set, link matched against the BluRay
def test_known_made_from_basename_on_two_files_is_unmatched(self):
def test_live_endpoints_say_not_built_until_w4(self):
def test_weak_lists_scored_items_below_the_threshold(self):
def test_posted_attention_items_show_and_clear(self):
def test_live_next_passes_page_and_remaining_through(self):   # a stub search module returns them; the reply has both
def test_context_reads_docs_and_enqueues_builder_rows(self):  # ctx.read(target) on a written movie; ctx.enqueue(queue.check(...)) -> True
def test_nfo_routes_are_404_when_the_writer_is_off(self):
def test_put_needs_the_token_like_every_v1_route(self):
```

- [ ] **Step 2: Run them.** Expected: FAIL (404 on every new route).
- [ ] **Step 3: Implement** `service.py`, the routes, `do_PUT` (reading the body as POST does), attention, startup and env.
- [ ] **Step 4: Run** `test_nfo_api`, then the full suite. Expected: `ALL SUITES PASS`.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/service.py nas/automatic/app/automatic/api.py nas/automatic/app/automatic/__main__.py nas/automatic/site.env.example nas/automatic/deploy.sh nas/automatic/tests/test_nfo_api.py
git commit -m "NFO: settings, notes, process, known and weak endpoints; posted attention items"
```

**Additions (12-21 evening).** `/v1/nfo/*` answers 404 with exactly `{"error": "no such endpoint"}` when off (Files reads that text). Live search items carry an optional `imdb` (tt...): the .nfo's `uniqueid type="imdb"` (from Plex's guids), else Sonarr's series `imdbId`. `NfoContext` landed early (d4df5e1) with an optional last field `torrents`; `watch_run(ctx, finder=sorter.torrent_for)`.

### Task 11a: The play log (owner's yes; no UI)

**Files:**
- Create: `app/automatic/plays.py`
- Modify: `app/automatic/store.py` (table `plays`), `app/automatic/__main__.py` (the `plays` thread)
- Test: `tests/test_plays.py`

**Interfaces:**
- Consumes: the service's Plex access (`plex_access()`: url and token read at run time, never stored or printed).
- Produces:
  - **SCHEMA:**

```sql
CREATE TABLE IF NOT EXISTS plays (       -- every play Plex reported; never pruned
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL,                    -- when this poll first saw it
    session TEXT NOT NULL DEFAULT '', rating_key TEXT NOT NULL DEFAULT '',
    file TEXT NOT NULL DEFAULT '',       -- the Part file being played
    product TEXT NOT NULL DEFAULT '', platform TEXT NOT NULL DEFAULT '', device TEXT NOT NULL DEFAULT '',
    account TEXT NOT NULL DEFAULT ''
);
```

  - `Store.play_add(at, session, rating_key, file, product, platform, device, account) -> None` and `Store.plays(since: float = 0) -> list[dict]`;
  - `PlayLog(store, fetch, clock=time.time, log=print)` with `tick() -> int` (new plays recorded) and `run(interval=60)`. `fetch()` returns the parsed JSON of `GET /status/sessions` (Accept: application/json, timeout 10).

Rules:
- A play is `(sessionKey, ratingKey)`. It is new when the previous poll didn't list it. The set seen last is kept in kv `plays.seen`, so a restart mid-stream doesn't record it twice.
- Fields: `Metadata[].Media[0].Part[0].file`; `Player.product`, `Player.platform` and `Player.title` (the device name); `User.title` (the account). A missing field is stored empty.
- A failed or slow fetch logs once an hour and keeps the seen set, so a play is never recorded twice across a Plex hiccup.
- One request a minute, during streams too; the thread never waits on the stream gate. It runs whether or not `NFO_WRITE` is on.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_new_play_is_recorded_once_across_polls(self):     # same session 3 polls -> 1 row with every field
def test_a_second_episode_in_the_same_session_is_a_new_play(self):
def test_a_restart_mid_stream_records_nothing_new(self):     # new PlayLog on the same store sees the kv set
def test_a_failed_fetch_records_nothing_and_keeps_the_seen_set(self):
def test_play_rows_are_never_pruned(self):                   # nothing in the service deletes from plays
```

- [ ] **Step 2: Run them.** `PYTHONPATH=app:tests python3 -m unittest test_plays -v`. Expected: ERROR `No module named 'automatic.plays'`.
- [ ] **Step 3: Implement** `plays.py`, the table and methods, and the thread in `__main__`.
- [ ] **Step 4: Run them, then the full suite.** Expected: `ALL SUITES PASS`.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/plays.py nas/automatic/app/automatic/store.py nas/automatic/app/automatic/__main__.py nas/automatic/tests/test_plays.py
git commit -m "Play log: every Plex play, recorded once a minute, never pruned"
```

### Task 12: G1. Dry run on the real library, golden set, deploy with renaming off

**Files:**
- Create: `app/automatic/nfo/dryrun.py`, `nfo_golden.py`
- Modify: `app/automatic/nfo/writer.py` (the created list, below)
- Test: `tests/test_nfo_dryrun.py`, `tests/test_nfo_writer.py`

**Interfaces:**
- Produces:
  - **`python3 -m automatic.nfo.dryrun movies [--capture PATH]`**, run inside the container.
    - It walks every movie file under the Movies roots and describes each with `describe`. It writes nothing to the library.
    - It prints one JSON line: `{"files", "would_rename", "keep_name": {reason: n}, "no_plex"}`.
    - It writes its plan to `/data/nfo-dryrun-<YYYYMMDD>.json`.
    - `--capture` also writes the `PlexStreams` of each file (basename-keyed) for the golden runner. That file is private: it is copied only into `~/magnet-hub/projects/nfo/`.
    - Pacing: 4 Plex calls a second, and it stops while `streaming()` is true.
  - **`python3 nfo_golden.py --tsv PATH [--tsv PATH ...] --capture PATH`**, run on the Mac.
    - It reads each TSV's columns by header name (`old_name`, `new_name`), so both private golden files run: the curated `golden-renames.tsv` (7 columns) and W1's own pairs, `golden-sources/w1-pairs.tsv` beside it (3 columns).
    - For each golden row it checks `format_movie_name(parse_release(new)) == new`, then `describe(old, folder, capture[new]).planned_name == new` for rows whose file still exists.
    - It prints only the counts, per file, unless `--show`, and exits 1 on any failure.
  - **The created list** (hub, 12-21: a rollback list of every .nfo path the first run creates, saved before the first write). The sweep's first pass queues every library file with no entry, so the first run writes .nfo files across the library.
    - Before the `os.replace` that creates a .nfo where none was, the writer appends `{"at": <UTC ISO-8601>, "path": <relay path>}` to `DATA_DIR/nfo-created.jsonl`: one `os.write` per line on an `O_APPEND` descriptor, then fsync.
    - Rewriting an existing .nfo adds no line. The list is never pruned.
    - Undoing a run means deleting the listed files: a NAS delete, so it needs the owner's yes.

- [ ] **Step 1: Write the failing tests:** `test_dryrun_counts_and_writes_nothing` (a temp library, a `StubPlex`); `test_golden_runner_exits_nonzero_on_a_mismatch` (a 2-row made-up TSV); `test_golden_runner_reads_columns_by_header` (a made-up 7-column and a 3-column TSV); and in `test_nfo_writer.py`, `test_a_new_nfo_is_listed_before_it_is_created` (the line is on disk when `os.replace` runs; a rewrite adds none).
- [ ] **Step 2: Run them.** Expected: ERROR (modules missing).
- [ ] **Step 3: Implement** both.
- [ ] **Step 4: Run them, then the full suite.** Expected: `ALL SUITES PASS`.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/dryrun.py nas/automatic/nfo_golden.py nas/automatic/app/automatic/nfo/writer.py nas/automatic/tests/test_nfo_dryrun.py nas/automatic/tests/test_nfo_writer.py
git commit -m "NFO: a dry run over the real library, a private golden-set runner, and a list of every .nfo created"
```

- [ ] **Step 6: Deploy with the writer off** (the deploy rules in Global Constraints; no owner's OK to wait for).
  - Pull, run the full suite and push.
  - Tell the hub the deploy is starting.
  - Check Plex sessions (the stream-guard ACTIVE flag absent), and take the NAS lock with `--chat "Magnet: Automatic"`.
  - The owner's private `site.env` has `NFO_WRITE=false` for this deploy, so nothing is written yet. Run `bash nas/automatic/deploy.sh` as short ssh calls, any long step detached with a log. Verify each step; a dropped call is UNKNOWN until checked.
  - Expected: the container is `Up (healthy)`, and `GET /v1/nfo/settings` answers 404 `{"error": "no such endpoint"}` (the writer is off).
- [ ] **Step 7: The G1 checks** (under stream-gate and the NAS lock):
  - `docker exec magnet-automatic python3 -m automatic.nfo.dryrun movies --capture /data/nfo-capture.json`. Expected: `"would_rename": 0`.
  - Copy the capture into `~/magnet-hub/projects/nfo/`, then run `python3 nas/automatic/nfo_golden.py --tsv ~/magnet-hub/projects/nfo/golden-renames.tsv --tsv <golden-sources/w1-pairs.tsv beside it> --capture ~/magnet-hub/projects/nfo/nfo-capture.json`. Expected: exit 0 for both files.
  - Send the numbers to the hub (counts only): the suite, the round trip, the dry run, each golden file.
  - G1 holds: carry on to Step 8 without waiting.
  - G1 fails: stop, with the writer still off, and tell the hub. Any `would_rename` above 0, or any golden failure, is a parser bug. Fix it with a failing synthetic test first, then rerun from Step 6.
- [ ] **Step 8: Turn the writer on.**
  - The owner's private `site.env` gets `NFO_WRITE=true`; renaming stays off.
  - Deploy again under Step 6's rules.
  - Expected: `Up (healthy)`; the log line lists the nfo thread; `GET /v1/nfo/settings` answers `{"rename": false}`; and `DATA_DIR/nfo-created.jsonl` lists each new .nfo before it appears.
  - Tell the hub the deploy is verified.
- [ ] **Step 9: Watch the first new arrival.** Expected: its folder gets `movie.nfo` (or its show `tvshow.nfo`) with a `link` whose `found how="original-download"`, written before the seedbox copy was removed.
- [ ] **Step 10: Report G1 to the hub** in 3-5 lines: the suite, the round trip, the golden results as counts only, the dry-run count, the created-list count so far, the first arrival.

---

## After G1

### Task 13: Wire W4's modules (after W4 merges `score.py`, `check.py`, `search.py`)

**Files:**
- Modify: `app/automatic/nfo/doc.py` (`derive`), `app/automatic/nfo/writer.py`, `app/automatic/__main__.py`
- Test: `tests/test_nfo_wiring.py`

**Interfaces:**
- Consumes:
  - I2 `score.link_odds(checks, trackers_answering, page_alive) -> float`;
  - I2 `score.redownload(units, links: list[ScoredLink], seed) -> int`;
  - W4's runner modules' `run(ctx: NfoContext)`.
- Produces:
  - `derive(doc, match_fn=match, score=None)`. With `score` given:
    - each link's `odds` comes from `link_odds` over its `checks`;
    - movies: each version's `redownload` is `score.redownload(units=[version.file], links=[ScoredLink(id, frozenset({version.file}) if id in version.covered_by else frozenset(), odds, dep_key)], seed=nfo_path)`;
    - the movie summary is the lowest version number;
    - TV: units are every counted episode file plus every confirmed missing episode (W6), with season numbers over each season's units;
    - `dep_key` is the link's quality `group`, else its `size`;
    - `nfo_index` stores the summary number and a reason (`"uncovered: <keys>"`, `"no links"`, or `"low odds"`).
  - **Stand-in links (design 10.6; the owner, 12-21: "sounds good do what's best").** A master's stand-in source links count toward its coverage and its number, flagged:
    - `derive` matches a `match="stand-in"` link to a version whose `made_from` is `by="visionary"` with an empty `release` using `match(..., stand_in=True)` against the version's own quality. Today's regular match against the master's video fields would leave such a link covering nothing.
    - The link keeps `match="stand-in"` in the .nfo, which is the flag.
    - When the movie's lowest version is covered only by stand-in links, the index reason ends `" (stand-in)"`, so the weak list says so.
  - `__main__` starts each W4 runner as a thread named after its module, only when the module imports.

- [ ] **Step 1: Write the failing tests:** `test_scores_fill_redownload_and_the_index`; `test_uncovered_unit_scores_zero_and_says_why`; `test_missing_w4_modules_change_nothing`; `test_stand_in_links_cover_a_master_and_the_reason_says_so` (a made-up master with an empty `made_from` release and one 1080p BluRay stand-in link: covered, scored, reason ends "(stand-in)").
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them, then the full suite.** Expected: `ALL SUITES PASS`.
- [ ] **Step 5: Commit** (`git add` those three files and the test by path). Message: `NFO: re-download scores from W4's checks fill the .nfo and the weak list`.

### Task 14: Magnet's own sorting reads the .nfo (after G2, when every item has one)

**Files:**
- Modify: `app/automatic/sorter.py` (`_film_folder`, the lookalike / Keep Both "same movie already here" test), `app/automatic/seasons.py` (`_plex_files` / `_plan`)
- Test: `tests/test_sorter.py`, `tests/test_seasons.py` (new cases)

**Interfaces:**
- Consumes: `read_doc`, `parse_release`, `units.key_parts`.
- Produces: no new names. Design section 9 says the existing decisions read the .nfo first and the name second:
  - the sorter's match against an existing film folder compares the incoming torrent's `parse_release(name)` with that folder's `movie.nfo` title, year and edition. With no or an unreadable .nfo, it falls back to today's folder-name test;
  - Keep Both pools a version only when the folder's `movie.nfo` names the same film;
  - the season tidy takes an episode's season and episode from the file's `tvshow.nfo` entry (`key`), else from the name as today;
  - it keeps W8's rule (owner, 12-21): a Movies or TV download never joins a folder under `movies-automated` or `tv-automated`, whatever that folder's .nfo says, and a master never goes into one.

- [ ] **Step 1: Write the failing tests:**
  - `test_a_film_folder_is_joined_by_its_nfo_even_when_its_name_differs` (folder "Quiet Bay Redux (2015)", movie.nfo title "Quiet Bay", year 2015);
  - `test_without_an_nfo_the_folder_name_decides_as_before`;
  - `test_keep_both_refuses_a_folder_whose_nfo_is_another_film`;
  - `test_season_tidy_reads_the_key_from_tvshow_nfo`;
  - once W8 has landed: `test_a_download_never_joins_a_film_folder_under_an_automated_folder` (a made-up `movies-automated` folder whose movie.nfo names the same film).
- [ ] **Step 2: Run them.** `PYTHONPATH=app:tests python3 -m unittest test_sorter test_seasons -v`. Expected: the new tests FAIL; the rest pass.
- [ ] **Step 3: Implement.** One `read_doc` per candidate folder, cached for the tick.
- [ ] **Step 4: Run them, then the full suite.** Expected: `ALL SUITES PASS`.
- [ ] **Step 5: Commit** (`git add` `sorter.py`, `seasons.py` and both test files by path). Message: `Sorter, season tidy: read the .nfo first, the name second`.

## Phase b (after G3; gate G4)

### Task 15: The guarded rename runner

**Hub rulings (12-22), binding on this task:**
- **Order:** G4's week of arrivals comes first and stays clean; a rename of an unchanged file during G4's week
  counts as a failure. The first correction batch, the HDR/DV words (85 after Plex pipeline restored one
  name), runs only after G4 passes. Tell the hub the count before the first run.
- **Tags:** a name gains an HDR or DV word only when the file's streams prove it: Plex's streams, and ffprobe at
  rename time (Plex can be stale). A name never loses a stated word on Plex's word alone. If the streams
  contradict a stated word, the name stays and an attention item says so.
- **Never rename onto an existing name** (the dry run's collision guard, 13f551a, carries into the runner).
- **Before the first run:** Visionary's renames reader is live, and a rollback is ready.
- **ffprobe (Automatic's choice):** a pinned static ffprobe binary on the NAS, mounted read-only into the
  service container at `/opt/ffprobe/ffprobe`. Not a one-shot container: that would need the Docker socket
  inside the service. It reads headers only (`-show_streams -select_streams v:0`), one file at a time, under
  stream-guard, on the NAS, never the Mac. The binary's version and sha256 are written here when it is
  installed; the runner's start check refuses to run unless `/opt/ffprobe/ffprobe` has that sha256.

**The Visionary check (hub, 12-21; shared with W7's organizer; the owner: "the mac is a laptop, nothing should rely on it").** Task 15 consumes `nfo/visionary.py` as W7 Task 3 builds it, with its tests. If Task 15 comes first, build it here to W7 Task 3's interface and tests. The rules:
- one GET of Visionary's `/api/state` per run, its answer saved on the NAS;
- skip by file name the fields organizer-lessons.md lists under "## Visionary", Visionary masters by name, and any file modified in the last 6 h;
- if the page doesn't answer, go ahead with the last saved names; never wait for the Mac;
- the address is a private NAS setting (`VISIONARY_URL`); empty means no Visionary, and the page read is off.

**Files:**
- Create: `app/automatic/nfo/rename.py`, `app/automatic/nfo/renames.py` (unless W7 landed it first), `rollback_nfo_renames.py`
- Modify: `app/automatic/nfo/writer.py` (call the runner between `derive` and the write), `app/automatic/__main__.py` (give the runner the Visionary check and `DATA_DIR`)
- Test: `tests/test_nfo_rename.py`

**Interfaces:**
- Consumes: `Described.planned_name`, `keep_name`; `PlexLibrary.find` / `refresh`; the posted attention items (`API.attention()`), and kv `nfo.rename`; `Visionary.refresh`, `skip` and `VISIONARY_RECENT_S` (W7 Task 3).
- Produces:
  - `Renamer(store, plex: PlexLibrary, attention: Callable[[], list[dict]], log, clock=time.time, rollback_dir="/data/nfo-rollback", data_dir="/data", visionary: Visionary | None = None)`;
  - `plan(rows, doc) -> list[tuple[str, str]]`;
  - `apply(folder, pairs) -> dict` (`{"renamed": n, "halted": reason | None}`);
  - `verify_pending() -> None`;
  - **`renames.py`:** `RENAMES_FILE = "renames.jsonl"` and `record_rename(data_dir: str, old: str, new: str, by: str, kind: str, clock=time.time) -> None`. `by` is `"rename" | "organizer" | "backfill"`, `kind` is `"file" | "folder"`; anything else raises `ValueError`.

Rules:
- **Eligible only when all hold:**
  - kv `nfo.rename` is true and kv `nfo.rename.halted` is unset;
  - the row is an `arrival` (new, or `replaced`), never `process`, `reread`, `moved` or a sweep;
  - the doc is a movie;
  - `keep_name` is None, and the planned name differs from the current one;
  - no file of that name exists in the folder.
- **Guard.** More than `RENAME_GUARD_MAX` eligible in one tick renames none. It stores event `nfo_rename_guard` and posts attention `nfo-rename-guard`.
- **The Visionary check.** A tick with at least one eligible rename is one run: one `visionary.refresh()`, before its first rename. Each file then asks `visionary.skip(name, mtime)`. Any answer keeps the name this time and stores event `nfo_rename_skip` with the reason. A failed refresh goes ahead with the saved names.
- **Open, asked of the hub: new arrivals are nearly always "recent".** A file that has just arrived was usually modified within the last 6 h, so the 6-hour rule would skip almost every rename. Proposal: a `recent` skip defers the rename and doesn't drop it.
  - kv `nfo.rename.deferred` keeps `{path: {new, size, mtime, due}}`, with `due = mtime + VISIONARY_RECENT_S`.
  - The first tick after `due` renames it under every rule above, if the file's size and mtime are unchanged. It is still that arrival, so "only on a new arrival" holds.
- **Each rename:**
  - before it, record `{old, new, rating_key, at}` and fsync it to `rollback_dir/<YYYYMMDD-HHMMSS>.jsonl`;
  - then `os.rename`, then its line in the rename record (below), then set the entry's `file`, and `PlexLibrary.refresh(new path)` (only that path).
- **The rename record** (hub, 12-21). Another app reads it, so its path and line format are an interface and stay stable.
  - `DATA_DIR/renames.jsonl`: permanent and append-only, never pruned or rewritten.
  - One line per rename or move of an existing library file or folder: `{"at": "<UTC ISO-8601>", "old": "<relay path>", "new": "<relay path>", "by": "rename|organizer|backfill", "kind": "file|folder"}`. Keys are in that order, with `json.dumps`' default separators, and `at` is `YYYY-MM-DDTHH:MM:SSZ`.
  - Each line is one `os.write` on an `O_APPEND` descriptor, then fsync. It is written after the change succeeds and before the change is reported done: before the entry's `file` is set and before `apply` returns.
  - Writers: this runner and `rollback_nfo_renames.py` (`by="rename"`); W7's organizer moves and undos (`by="organizer"`, W7 Tasks 5 and 6); the backfill's renames (`by="backfill"`). W7 runs before phase b and may land `renames.py` first; if so, consume it unchanged.
- **`verify_pending`** runs on the next tick for each renamed file. A different or missing ratingKey, or any attention item whose key starts `poster-guard`, sets kv `nfo.rename.halted = {reason, at}` and posts attention `nfo-rename-halted`. Every later batch is then refused until the owner sets `rename` true again (Task 11).
- **`rollback_nfo_renames.py FILE`** undoes the lines newest-first. It never overwrites, and exits 1 if any file can't be put back. Each file it puts back gets its line in the rename record (`by="rename"`).

- [ ] **Step 1: Write the failing tests**

```python
def test_rename_batch_stops_on_guard_failure(self):
    # batch 1 renamed; Plex shows a new ratingKey for one file -> halted, attention posted, batch 2 renames nothing
def test_poster_guard_attention_halts_the_next_batch(self):
def test_a_recheck_never_renames(self):                 # process / reread / sweep rows with a different planned name
def test_masters_stacks_extras_and_tv_are_never_renamed(self):
def test_more_than_fifty_renames_none(self):
def test_rollback_line_is_on_disk_before_the_rename(self):
def test_a_name_clash_skips_that_file(self):
def test_renaming_off_writes_the_nfo_and_keeps_the_name(self):
def test_rollback_script_undoes_newest_first_and_never_overwrites(self):
def test_rename_record_format_is_pinned(self):
    # fixed clock -> exactly one line:
    # '{"at": "2026-01-02T03:04:05Z", "old": "/queue/Disk2/Movies/Quiet Bay (2015)/a.mkv",
    #   "new": "/queue/Disk2/Movies/Quiet Bay (2015)/b.mkv", "by": "rename", "kind": "file"}\n'
def test_each_rename_is_recorded_before_it_is_reported_done(self):   # the line is on disk when the entry's file is set
def test_rollback_script_records_each_put_back(self):
def test_rename_record_rejects_an_unknown_by_or_kind(self):
def test_visionary_busy_and_recent_files_keep_their_names(self):     # busy, master and recent -> no rename, event nfo_rename_skip
def test_one_visionary_read_per_run(self):                           # 3 eligible renames in one tick -> fetch called once
def test_no_visionary_answer_renames_with_the_saved_names(self):
def test_a_recent_arrival_is_renamed_once_it_is_six_hours_old(self): # the proposal above; unchanged size and mtime
```

- [ ] **Step 2: Run them.** Expected: ERROR (module missing).
- [ ] **Step 3: Implement** `rename.py`, `renames.py` (unless W7 landed it), the writer call, the startup wiring, and the rollback script.
- [ ] **Step 4: Run them, then the full suite.** Expected: `ALL SUITES PASS`.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/rename.py nas/automatic/app/automatic/nfo/renames.py nas/automatic/rollback_nfo_renames.py nas/automatic/app/automatic/nfo/writer.py nas/automatic/app/automatic/__main__.py nas/automatic/tests/test_nfo_rename.py
git commit -m "NFO: new movie files renamed from their .nfo, behind the setting, the guard and the Visionary check, each in the rename record"
```

- [ ] **Step 6: Go live, after G3 only.**
  - Deploy under the same rules as Task 12 Step 6 (tell the hub at the start and once verified).
  - The owner's private `site.env` has `VISIONARY_URL` (set in W7 Task 8).
  - Set the owner's `site.env` `NFO_RENAME=1` and `PUT /v1/nfo/settings {"rename": true}`.
  - Confirm with Magnet: Update collection that the old renamers have left the nas-watcher path (their change).
  - Expected: `GET /v1/nfo/settings` answers `{"rename": true}`.
- [ ] **Step 7: G4, a week later.**
  - Expected:
    - every arrival's rollback line pairs with a correct new name;
    - 0 renames of unchanged files (no rollback line without an `arrival` row);
    - every rename has its line in `DATA_DIR/renames.jsonl`;
    - no `nfo-rename-halted`.
  - Report to the hub in 3-5 lines.

---

## Phase c: what W4 needs from W1 (hub and the owner, 2026-12-22)

W4 Task 21 waits on Tasks 16-18. The owner's ruling: "intelligence bug, make it smarter so it knows how
to handle this". The hub's points, verbatim in substance:
- each floor attribute is stated, evidenced, inferred or unknown; an unknown is never worse;
- an unknown floor attribute makes the link "unconfirmed": kept, ranked lower, and W4 looks for evidence;
- rank: stated or evidenced, then inferred, then unconfirmed;
- spec rules: a UHD BluRay with DV has an HDR10 base; DV profile 7 or 8 has an HDR10 base, profile 5 none; DV
  with HDR in the name has both; streaming DV with no HDR word and no evidence is unconfirmed;
- a learned rules table, starting at 3 agreeing findings;
- full names from the torrent's metadata; the spelling variants (DDP5 1, DD+5.1, EAC3, E-AC-3, DoVi, DV.HDR10,
  HDR10Plus, the Atmos spellings);
- the .nfo records each attribute's state;
- a size check: a release under half the owner's copy's bitrate (size over runtime) counts as worse; Automatic
  sets the threshold and records it;
- the new accept count on the 31 candidates of the first test show goes to the hub.

**Rulings Automatic made (sent to the hub with this section):**
- **P1. Floor attributes:** resolution, source, hdr, dv, audio, channels, atmos (names from `doc.QUALITY_ATTRS`;
  a DV profile is the dv value, `"P5"`, `"P7"`, `"P8"`, or `"DV"` with no profile).
- **P2. Rank order:** same size as the NAS file first, as now, then the tier (stated or evidenced 0, inferred 1,
  unconfirmed 2), then group, kind and seeders. Same size first because it is the strongest sign of the same
  release.
- **P3. Size floor:** `BITRATE_FLOOR = 0.5`. A candidate under half the NAS size is worse (no match). Runtime is
  the same film, so the bitrate ratio is the size ratio. It is checked only when both sizes are known and both
  cover the same thing: two films, or the same season and episodes. Never for a stand-in, since a master's size
  says nothing.
- **P4. Learned rules:** keyed by (group, source, attribute), in store kv `nfo.learned`. A rule infers its value
  once `LEARN_MIN = 3` findings agree and none disagrees; one disagreement retires it.

### Task 16: `PUT /v1/nfo/first`, the links that gate an action

**Files:** Modify `app/automatic/nfo/service.py`, `app/automatic/api.py`; Test `tests/test_nfo_api.py`.

**Interfaces:**
- Consumes: `check.META_FIRST_KEY` (`"nfo.meta.first"`, W4 reads it every tick).
- Produces: `PUT /v1/nfo/first {"targets": [relay path, ...]}` -> 200 `{"targets": [...]}`. It replaces the
  list: each a string starting `/queue/`, deduplicated in order, at most `FIRST_MAX = 500`; anything else 400 and
  nothing changes. W9's offload and bring-back call `Nfo.set_first(targets)` directly.

- [ ] **Step 1: Write the failing tests:** `test_put_first_replaces_the_list`, `test_put_first_refuses_a_path_outside_the_relay`
  (nothing stored), `test_put_first_needs_the_token` (401), `test_put_first_dedupes_and_caps`.
- [ ] **Step 2: Run** `python3 -m unittest test_nfo_api`. Expected: FAIL (404).
- [ ] **Step 3: Implement.** **Step 4: Run.** Expected: PASS. **Step 5: Commit.**

### Task 17: `match_detail`, attribute states and the size floor

**Files:** Modify `app/automatic/nfo/match.py`, `app/automatic/nfo/release.py`; Test `tests/test_nfo_match.py`, `tests/test_nfo_release.py`.

**Interfaces:**
- Produces:
  - `FLOOR_ATTRS = ("resolution", "source", "hdr", "dv", "audio", "channels", "atmos")`; `STATES = ("stated", "evidenced", "inferred", "unknown")`; `BITRATE_FLOOR = 0.5`.
  - `match_detail(nas, cand, *, stand_in=False, cand_name=None, evidence=None, learned=None, nas_size=None, cand_size=None) -> tuple[str | None, dict[str, str]]`:
    the kind (as `match` gives it) and `{attr: state}` for every floor attribute the NAS file has. `evidence` is
    `{attr: value}` from the link (Task 18's `link_evidence`); `learned` is the table (Task 18's `learned_rules`).
    Order per attribute: the candidate's name (stated), then evidence (evidenced), then the spec rules and the
    learned table (inferred), else unknown. A stated or evidenced value that is worse is still no match; an
    unknown one is never a refusal.
  - `unconfirmed(states) -> list[str]`: the unknown attributes, in `FLOOR_ATTRS` order.
  - `match(...)` keeps its signature and answers `match_detail(...)[0]`; `rank(nas, nas_size, cands, stand_in=False, learned=None, evidence_of=None)`
    adds the tier (P2); `evidence_of(cand) -> dict | None` gives a candidate's evidence by infohash.
  - The parser reads `E-AC-3` as DDP and `DDPA` / `DD+A` as DDP with Atmos.

- [ ] **Step 1: Write the failing tests** (made-up names only):
  - `test_an_unknown_floor_attribute_is_unconfirmed_not_refused`: NAS 2160p WEB-DL DDP5.1 Atmos; candidate without
    Atmos in its name -> `("exact", {..., "atmos": "unknown"})`, `unconfirmed == ["atmos"]`.
  - `test_a_stated_worse_value_is_still_refused`: candidate 1080p for a 2160p NAS -> `(None, ...)`.
  - `test_uhd_bluray_dv_infers_an_hdr10_base`, `test_dv_profile_8_infers_hdr10_and_profile_5_none`,
    `test_dv_with_hdr_in_the_name_states_both`, `test_streaming_dv_alone_leaves_hdr_unknown`.
  - `test_evidence_fills_an_unknown`: `evidence={"atmos": "true"}` -> `"atmos": "evidenced"`, not unconfirmed.
  - `test_a_learned_rule_infers_after_three_agreeing_findings`: 3 agree -> inferred; 2 -> unknown; 3 agree and 1 disagree -> unknown.
  - `test_under_half_the_size_is_worse`: 40 GB NAS film, 19.9 GB candidate -> None; 20 GB -> a match.
  - `test_the_size_floor_skips_different_covers_and_stand_ins`: a single episode against a season's total -> no size check.
  - `test_rank_puts_confirmed_before_inferred_before_unconfirmed`, `test_rank_keeps_same_size_first`.
  - In `test_nfo_release.py`: `test_eac3_spellings_and_ddpa`: `E-AC-3.5.1` -> DDP 5.1; `DDPA5.1` and `DD+A.5.1` -> DDP 5.1 Atmos.
  - Every existing match and rank test keeps passing unchanged, except the ones that pinned an unknown as a
    refusal: each of those becomes an unconfirmed test, listed in the commit message.
- [ ] **Step 2: Run** `python3 -m unittest test_nfo_match test_nfo_release`. Expected: FAIL.
- [ ] **Step 3: Implement.** **Step 4: Run them, then the full suite.** Expected: PASS. **Step 5: Commit.**

### Task 18: Evidence, the learned table and states in the .nfo

**Files:** Modify `app/automatic/nfo/queue.py`, `nfo/writer.py`, `nfo/doc.py`; Test `tests/test_nfo_queue.py`, `tests/test_nfo_writer.py`, `tests/test_nfo_doc.py`.

**Interfaces:**
- Produces:
  - `queue.evidence(target, infohash, payload) -> row`, the payload `{"name", "attrs": {attr: {"value", "source": "metadata-name" | "detail-page" | "nfo-file" | "mediainfo"}}, "at"}`;
    the row's key is `f"{infohash}@{at}"`, so a repeat is one row.
  - `Link.states: str` (", "-separated `attr:state`), written as the `<link states="...">` attribute; an old .nfo
    without it reads as "".
  - The writer's `evidence` kind: on the link with that infohash, fills each attribute whose quality value is ""
    (a stated value is never overwritten), marks it evidenced, replaces `name` with the metadata name when it is
    longer and parses to the same title and year, and adds one finding per attribute to `nfo.learned` (P4).
    A finding for an infohash the doc doesn't know is dropped with an event.
  - `link_evidence(link) -> dict`, `learned_rules(store) -> dict`, for W4's calls to `match_detail` and `rank`.
- [ ] **Step 1: Write the failing tests:** `test_evidence_row_key_is_infohash_at`; `test_evidence_fills_only_unknowns`;
  `test_metadata_name_replaces_a_cut_site_title`; `test_a_finding_for_an_unknown_link_is_dropped`;
  `test_learned_table_counts_agree_and_disagree`; `test_link_states_round_trip`; `test_an_old_link_reads_without_states`.
- [ ] **Step 2: Run** them. Expected: FAIL. **Step 3: Implement.** **Step 4: Run them, then the full suite.** Expected: PASS. **Step 5: Commit.**

### Task 19: The first test show's 31 candidates, and the hand-off

- [ ] **Step 1:** Run `rank` and `match_detail` over the saved candidate list (private, in the hub's project folder)
  against the show's NAS files, old code and new. Report to the hub: accepted before and after, how many
  unconfirmed and on which attributes. Counts only.
- [ ] **Step 2:** Push Tasks 16-18 to main (suite green, hygiene scan, the history gate), deploy under the usual
  rules, and tell Magnet: Torrents the names are on main: `match_detail`, `unconfirmed`, `queue.evidence`,
  `link_evidence`, `learned_rules`, `PUT /v1/nfo/first`.
