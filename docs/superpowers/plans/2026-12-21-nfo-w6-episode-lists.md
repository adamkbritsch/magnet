# .nfo W6: episode lists and the missing-episodes report Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** every `tvshow.nfo` counts every REAL episode of its show, on the NAS or not:
- missing real episodes get entries that links can cover;
- short extras sit outside the number;
- `GET /v1/nfo/missing` gives the per-show report the owner picks downloads from.

**Architecture:**
- A new module `automatic.nfo.episodes` builds each show's episode list: from Sonarr for the shows Sonarr manages, else from TVmaze (keyless).
- A runner thread refreshes stale lists into a cache table and queues an `episodes` row for the show.
- W1's single writer applies the cached list when it writes that show's `tvshow.nfo`. It adds the missing entries and the extras and marks uncertain ones `unconfirmed`.
- The index gains the missing counts that the report endpoint reads.

**Tech Stack:**
- Python 3.12 stdlib (`urllib`, `json`, `sqlite3`) in the existing NAS service.
- Tests use `unittest`.

**Spec:**
- The design `~/magnet-hub/projects/nfo/design.md`, sections 2 (decisions 12, 14 and 15), 5 ("Which episodes count", "Missing episodes") and 14.12.
- The master plan `~/magnet-hub/projects/nfo/plans/2026-12-21-nfo-master-plan.md`: I1 tvshow.nfo, the I3 `/v1/nfo/missing` row, and gate G5.
- It builds on W1's plan, `docs/superpowers/plans/2026-12-21-nfo-w1-service-core.md`. W6 starts after W1 is merged and after G2 (every show has a `tvshow.nfo`), in the same chat.

## Global Constraints

- Public repo:
  - no usernames, no personal names, no tailnet IPs, no `*.ts.net` hosts, no NAS volume names, no real library titles;
  - tests use made-up volumes (Media / Disk2 / Disk3), made-up shows and saved made-up TVmaze JSON;
  - `bash tools/tests/run.sh` (hygiene included) passes before every push.
- Git:
  - stage your own files by explicit path;
  - `git pull --rebase --autostash` before push;
  - commit trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- No emojis.
- Nothing gets downloaded without the owner's pick. The report lists; it never grabs. Picks go through the normal path (seedbox, then the sorter).
- TV episodes are never renamed.
- Uncertain "missing" episodes are marked `missing="unconfirmed"` and kept out of the number until confirmed. The owner can correct one by hand in the file.
- A show can span the manual TV root and `tv-automated` (W8, owner 12-21). Each root's show folder has its own `tvshow.nfo`, listing only its own files. Missing episodes are worked out over the show's files in every root, matched by the show's ids (tvdb, else imdb), so an episode in the other root is never reported missing.
- NAS work: check Plex sessions before deploying; Sonarr calls use the patient client with short retries, because stream-guard freezes Sonarr while someone streams.
- Deploys (the owner, 12-21): ssh deploys are allowed once made reliable (short calls; long steps detached with a log; every step verified; a dropped call is UNKNOWN until checked). Stream-guard first, then the NAS lock (`~/nas-lock` with `--chat "Magnet: Automatic"`). Tell the hub when a deploy starts and again when it is verified.
- TVmaze pacing: at most 1 call a second (its documented limit is 20 per 10 s). Stop that run on a 429.
- Only the Automatic chat deploys `nas/automatic`.

## Review Focus

1. A numbering-order mismatch (aired vs DVD vs absolute) faking missing episodes. In a season where any NAS file's key is not on the list, that season's missing entries are `unconfirmed`. Test: Task 2 `test_a_season_with_an_unlisted_nas_key_marks_its_missing_unconfirmed`.
2. Episodes that haven't aired (no air date, or one in the future) never count as missing. Test: Task 2 `test_unaired_episodes_are_not_missing`.
3. A multi-episode file (`S01E02-E03`) satisfies both listed episodes. Test: Task 2 `test_a_multi_episode_file_covers_both_listed_episodes`.
4. A failed lookup (Sonarr frozen, TVmaze 429 or unreachable) keeps the last list. A show never loses its missing entries because one lookup failed, and the writer never waits on a lookup. Test: Task 3 `test_a_failed_lookup_keeps_the_last_list`.
5. The owner confirms an `unconfirmed` entry by hand (sets `missing=""`): a later refresh keeps that value. Test: Task 3 `test_a_hand_confirmed_entry_survives_a_refresh`.
6. A show in both the manual TV root and `tv-automated`: an episode in either root is never missing, and the show is one row in the report. Tests: Task 2 `test_an_episode_in_the_other_root_is_never_missing`; Task 3 `test_a_show_in_both_tv_roots_is_matched_by_its_ids`; Task 4 `test_a_show_in_two_roots_is_one_row`.

---

## File map

All paths are under `nas/automatic/`.

| File | Responsibility |
|---|---|
| `app/automatic/nfo/episodes.py` | `Listed`, `EpisodeList`, `from_sonarr`, `TVMaze`, `from_tvmaze`, `apply_list` |
| `app/automatic/nfo/lists.py` | `Lists`: the cache table, the weekly refresh runner, the pins for hand edits |
| `app/automatic/store.py` | `nfo_lists` table; three new `nfo_items` columns (migration) |
| `app/automatic/nfo/writer.py` | apply the cached list to show docs; the `episodes` kind; the index columns |
| `app/automatic/nfo/service.py`, `app/automatic/api.py` | `missing()` and `GET /v1/nfo/missing` |
| `app/automatic/__main__.py` | start the `nfo-lists` thread |
| `tests/fixtures/tvmaze/` | made-up TVmaze lookup and episodes JSON |
| `tests/test_nfo_episodes.py`, `tests/test_nfo_lists.py`, `tests/test_nfo_missing.py` | one module per task |

Test commands run from `nas/automatic` as `PYTHONPATH=app:tests python3 -m unittest <module> -v`. "The full suite" is `bash tools/tests/run.sh` from the repo root, and passing means `ALL SUITES PASS`.

---

### Task 1: Episode lists from Sonarr and TVmaze

**Files:**
- Create: `app/automatic/nfo/episodes.py`, `tests/fixtures/tvmaze/lookup.json`, `tests/fixtures/tvmaze/episodes.json`
- Test: `tests/test_nfo_episodes.py`

**Interfaces:**
- Consumes: `units.episode_key` (W1 Task 5); the `Sonarr` client (`get("series")`, `get("episode", seriesId=...)`).
- Produces:
  - `Listed` (frozen dataclass): `key: str`, `season: int`, `number: int | None`, `abs: int | None`, `title: str`, `aired: str | None`, `runtime: int | None`, `kind: str` (`"regular" | "special" | "extra"`), `confirmed: bool`;
  - `EpisodeList` (frozen): `source: str` (`"sonarr" | "tvmaze"`), `fetched: str` (ISO), `usual_runtime: int | None`, `episodes: tuple[Listed, ...]`;
  - `from_sonarr(sonarr, series: dict) -> EpisodeList`;
  - `TVMaze(get=urllib-based GET, clock=time.time, min_gap_s=1.0)` with `lookup(tvdb: int | None, imdb: str | None, tvmaze: int | None) -> int | None` and `episodes(show_id: int) -> list[dict]`. It raises `ListUnavailable` on a 429, a 5xx or a timeout;
  - `from_tvmaze(tvmaze: TVMaze, ids: dict) -> EpisodeList | None`;
  - `class ListUnavailable(Exception)`.

Rules:
- **Sonarr.**
  - Every episode of the series is listed. Season 1+ is `regular`.
  - Season 0 is `special` when `runtime >= usual_runtime / 2`, `extra` when shorter, and `special` with `confirmed=False` when either runtime is missing. `usual_runtime` is the series `runtime`.
  - The key is `episode_key(seasonNumber, (episodeNumber,), None)`, and `aired` is `airDate`.
  - The list is `confirmed=True` otherwise: Sonarr's TVDB order is the order its downloads follow.
- **TVmaze.**
  - The id comes from the Sonarr series' `tvMazeId` when there is one. Otherwise `GET /lookup/shows?thetvdb=<id>`, then `?imdb=<id>`, using the show's `uniqueid`s from its `tvshow.nfo`.
  - Episodes come from `GET /shows/<id>/episodes?specials=1`.
  - `type` `regular` with a `number` is `regular`, keyed `episode_key(season, (number,), None)`.
  - `significant_special` is `special`, and `insignificant_special` is `extra`. TVmaze files specials under their airing season with no number, so each is keyed by its `airdate` (`YYYY-MM-DD`, I1's daily grammar) with `confirmed=False`.
  - A show whose regular episodes have no numbers but do have air dates (a daily show) is keyed by date and confirmed.
  - `usual_runtime` is TVmaze's `averageRuntime`, else `runtime`.
- **Fixtures** are a made-up show "Example Show" (a TVDB id of 100001) with:
  - 2 seasons of 3 regular episodes, one of them unaired;
  - one significant and one insignificant special.

- [ ] **Step 1: Write the failing tests**

```python
def test_sonarr_list_keys_regulars_and_types_specials_by_runtime(self):
    lst = from_sonarr(StubSonarr(series_runtime=44, eps=[(1, 1, 44), (1, 2, 44), (0, 1, 40), (0, 2, 5), (0, 3, None)]), SERIES)
    self.assertEqual([(e.key, e.kind, e.confirmed) for e in lst.episodes],
                     [("S01E01", "regular", True), ("S01E02", "regular", True), ("S00E01", "special", True),
                      ("S00E02", "extra", True), ("S00E03", "special", False)])

def test_tvmaze_list_from_saved_json(self):
    lst = from_tvmaze(TVMaze(get=fixture_get), {"tvdb": 100001})
    self.assertEqual(lst.source, "tvmaze")
    self.assertIn(("S02E03", "regular", True), [(e.key, e.kind, e.confirmed) for e in lst.episodes])
    self.assertIn(("2009-12-24", "special", False), [(e.key, e.kind, e.confirmed) for e in lst.episodes])
    self.assertIn(("2010-03-01", "extra", False), [(e.key, e.kind, e.confirmed) for e in lst.episodes])

def test_tvmaze_uses_sonarrs_id_before_a_lookup(self):
def test_tvmaze_paces_calls_and_raises_on_429(self):
def test_unknown_show_gives_no_list(self):              # lookup 404 -> None
```

- [ ] **Step 2: Run them.** `PYTHONPATH=app:tests python3 -m unittest test_nfo_episodes -v`. Expected: ERROR `No module named 'automatic.nfo.episodes'`.
- [ ] **Step 3: Implement** `episodes.py` (no `apply_list` yet) and the fixtures.
- [ ] **Step 4: Run them.** Expected: all OK.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/episodes.py nas/automatic/tests/fixtures/tvmaze/lookup.json nas/automatic/tests/fixtures/tvmaze/episodes.json nas/automatic/tests/test_nfo_episodes.py
git commit -m "NFO: a show's real episodes from Sonarr, else TVmaze"
```

### Task 2: Applying a list to a show: missing entries, extras, unconfirmed

**Files:**
- Modify: `app/automatic/nfo/episodes.py` (add `apply_list`)
- Test: `tests/test_nfo_episodes.py` (class `Apply`)

**Interfaces:**
- Consumes: W1's `ShowDoc`, `Season`, `Episode`, `Quality` (`doc.py`) and `units.key_parts`; Task 1's `EpisodeList`.
- Produces: `apply_list(doc: ShowDoc, lst: EpisodeList | None, today: str, pins: dict[str, str], others: tuple[ShowDoc, ...] = (), carries_missing: bool = True) -> None` (it mutates `doc` only). `others` are the same show's docs in the other TV roots (Task 3 finds them by ids).

Rules:
- `doc.episode_list` is `lst.source`, or `"none"` when `lst` is None. With no list, nothing else changes, and existing missing entries stay as they are.
- **A listed episode is on the NAS** when any on-NAS entry's key, in `doc` or in any of `others`, covers its season and number. A multi-episode file covers each of its numbers; date keys match by date.
- **A show in two roots** (owner, 12-21: `tv-automated`, W8). Each doc lists only its own files. Only one doc holds the show's missing entries (`carries_missing`), so they are counted and searched once. That is the manual root's doc, where picks land, since TV placement never picks an automated folder. A show only in `tv-automated` holds its own. A doc with `carries_missing=False` drops its missing entries, and the carrying doc works them out again.
- **On-NAS entries get the list's `title` and `aired` when empty.** An on-NAS file whose listed `kind` is `extra` moves to `doc.extras`. On-NAS files never become unconfirmed: a file on the NAS is always a unit.
- **A listed `regular` or `special` episode, aired on or before `today` and not on the NAS, becomes a missing entry:**
  - in its season's block (a new `Season` when none exists, `folder=""`), with `on_nas="false"` and empty `file`, `size` and `mtime`;
  - `missing` is `""` when confirmed, else `"unconfirmed"`. Extras go to `doc.extras` instead and are never missing.
  - `quality` is the target, the most common `Quality` among that season's on-NAS files. A tie goes to the better one by `match` order, and a season with none on the NAS takes the show's. `source_from` stays as the files have it.
- **A season where any on-NAS key is not on the list** makes every missing entry in that season `unconfirmed` (Review Focus 1).
- **A missing entry that has since landed** (its key is on the NAS) is removed. One the list no longer has is kept as `unconfirmed`, never silently deleted.
- **`pins`** (key to the `missing` value the owner set by hand) win over the computed value.

- [ ] **Step 1: Write the failing tests**

```python
def test_missing_regulars_get_entries_with_the_seasons_quality(self):
def test_a_season_with_an_unlisted_nas_key_marks_its_missing_unconfirmed(self):
def test_unaired_episodes_are_not_missing(self):
def test_a_multi_episode_file_covers_both_listed_episodes(self):
def test_short_extras_go_to_extras_and_never_count(self):
def test_tvmaze_specials_are_unconfirmed(self):
def test_a_landed_episode_drops_its_missing_entry(self):
def test_an_entry_the_list_dropped_is_kept_unconfirmed(self):
def test_pins_win(self):
def test_no_list_changes_nothing_but_episode_list(self):
def test_daily_show_keys_by_air_date(self):
def test_an_episode_in_the_other_root_is_never_missing(self):
    # "Example Show" S01E01-E02 in the manual root, S01E03 in tv-automated; list S01E01-E04
    # -> the manual doc's missing is S01E04 only; the tv-automated doc (carries_missing=False) has none
```

After `apply_list`, W1's `derive(doc)` must give `missing` = the confirmed missing count, and the summary's `<missing>` must list those keys (", "-separated, I1). One test asserts this through `derive`.

- [ ] **Step 2: Run them.** Expected: FAIL (`apply_list` missing).
- [ ] **Step 3: Implement** `apply_list`.
- [ ] **Step 4: Run them.** Expected: all OK.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/episodes.py nas/automatic/tests/test_nfo_episodes.py
git commit -m "NFO: missing real episodes and short extras in tvshow.nfo"
```

### Task 3: The list cache, the refresh runner and the writer hook

**Files:**
- Create: `app/automatic/nfo/lists.py`
- Modify: `app/automatic/store.py`, `app/automatic/nfo/writer.py`, `app/automatic/__main__.py`
- Test: `tests/test_nfo_lists.py`

**Interfaces:**
- Consumes: W1's `NfoContext`, `Store.nfo_enqueue`, the writer's per-folder apply loop, and its `reread` kind; Task 1-2 functions.
- Produces:
  - **SCHEMA:**

```sql
CREATE TABLE IF NOT EXISTS nfo_lists (
    target TEXT PRIMARY KEY,          -- the show folder, relay path
    source TEXT NOT NULL,             -- sonarr | tvmaze | none
    fetched REAL NOT NULL,
    body TEXT NOT NULL DEFAULT '{}',  -- the EpisodeList as JSON
    derived TEXT NOT NULL DEFAULT '{}',  -- key -> missing value Magnet last wrote
    pins TEXT NOT NULL DEFAULT '{}'   -- key -> missing value the owner set by hand
);
```

  - **The `nfo_items` migration** (`Store._migrate()`, run from `__init__`; `ALTER TABLE ... ADD COLUMN` only when `PRAGMA table_info` lacks it): `missing INTEGER NOT NULL DEFAULT 0`, `missing_linked INTEGER NOT NULL DEFAULT 0`, `missing_bytes INTEGER NOT NULL DEFAULT 0`, and `show_ids TEXT NOT NULL DEFAULT ''` (the show's `uniqueid`s as `tvdb:<id> imdb:<id>`, for finding the same show in another TV root).
  - **`Lists(ctx, sonarr, tvmaze: TVMaze, clock=time.time, every_days=CHECK_EVERY_DAYS)`:**
    - `get(target) -> tuple[EpisodeList | None, dict]` (the list and the pins);
    - `save_derived(target, doc)` stores `derived`;
    - `pin_hand_edits(target, doc)` sets a pin for each entry whose `missing` differs from `derived`;
    - `siblings(target) -> tuple[str, ...]`: the same show's folders in other TV roots, by ids (rules below);
    - `tick() -> int` refreshes up to 20 stale shows a tick (older than `every_days`, or flagged), oldest first;
    - `run(interval=300)`.
  - **Queue kind `episodes`:** target = the show folder; hash = the list's fetch time. A refresh queues one; the writer applies the new list on its next pass.

Rules:
- **Which list.** Sonarr-managed shows are those whose `series.path`, mapped with `Paths.from_sonarr`, equals the show folder; they use `from_sonarr`. Every other show uses `from_tvmaze`, with the ids from its `tvshow.nfo` `uniqueid`s.
- **A failed refresh** (`ListUnavailable`, `SonarrError`, `URLError`) keeps the stored list and its `fetched`, logs once per show per day, and tries again next tick. Sonarr is skipped while `streaming()` is true (it is frozen then).
- **A flagged show.** An arrival in a show whose new key is not on its list flags that show (kv `nfo.lists.flag`) for the next tick.
- **The writer** (one hook in its per-folder loop, for show docs, after the rows are applied and before `derive`): `apply_list(doc, *lists.get(target), today=<today's date on the NAS>)`, then `derive`, write, then `lists.save_derived(target, doc)`.
  - A `reread` row for a show calls `lists.pin_hand_edits(target, doc)` first.
  - **The same show in another TV root** (owner, 12-21; W8's `tv-automated`). `Lists.siblings(target) -> tuple[str, ...]` gives the other show folders whose `show_ids` share this show's tvdb id, or, with no tvdb id, its imdb id, each under a different TV root.
    - The writer reads them with `ctx.read` and passes them to `apply_list` as `others`.
    - `carries_missing` is False when this folder is under `tv-automated` and a sibling is in a manual root.
    - After writing a show that has siblings, it queues an `episodes` row for each one (hash `sibling:<this doc's written>`). A file that lands in one root then leaves the other folder's missing entries on that folder's next pass.
  - After `derive`, `nfo_index` also stores:
    - `missing`: confirmed missing entries;
    - `missing_linked`: those with a non-empty `covered_by`;
    - `missing_bytes`, worked out per missing entry from the links in its `covered_by`: an episode link's size; else a pack's size divided by the number of units it covers, the smallest of those estimates;
    - `show_ids`, from the doc's `uniqueid`s.
- **`__main__`** starts the `nfo-lists` thread when W1's `nfo` thread runs.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_failed_lookup_keeps_the_last_list(self):
def test_a_hand_confirmed_entry_survives_a_refresh(self):
    # written "unconfirmed"; reread shows ""; the next apply keeps ""
def test_sonarr_shows_use_sonarr_and_others_tvmaze(self):
def test_stale_lists_refresh_and_queue_an_episodes_row(self):
def test_sonarr_is_skipped_while_streaming(self):
def test_an_arrival_off_the_list_flags_its_show(self):
def test_index_carries_missing_counts_and_bytes(self):
def test_migration_adds_columns_once(self):             # an old DB file gains the 4 columns; a second open changes nothing
def test_a_show_in_both_tv_roots_is_matched_by_its_ids(self):
    # "Example Show" (tvdb 100001) in the manual root and in tv-automated under another folder name -> siblings;
    # "Other Show" with another tvdb id -> not; a write in one root queues an episodes row for the other
```

- [ ] **Step 2: Run them.** Expected: ERROR / FAIL.
- [ ] **Step 3: Implement** `lists.py`, the SCHEMA and migration, the writer hook and the startup.
- [ ] **Step 4: Run** `test_nfo_lists`, then the full suite. Expected: `ALL SUITES PASS`; W1's writer tests are unchanged and green.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/lists.py nas/automatic/app/automatic/store.py nas/automatic/app/automatic/nfo/writer.py nas/automatic/app/automatic/__main__.py nas/automatic/tests/test_nfo_lists.py
git commit -m "NFO: episode lists cached, refreshed weekly and applied by the writer"
```

### Task 4: `GET /v1/nfo/missing`

**Files:**
- Modify: `app/automatic/nfo/service.py` (`Nfo.missing`), `app/automatic/api.py` (route)
- Test: `tests/test_nfo_missing.py`

**Interfaces:**
- Consumes: `nfo_items` (Task 3 columns); the mover's volume roots (`Mover.volume(path)`, its mounted `/queue/<Vol>` roots).
- Produces:
  - `Nfo.missing() -> list[dict]`;
  - the route `GET /v1/nfo/missing` returns I3's rows `[{show, missing_real, with_links, est_bytes, volume, volume_free_bytes}]`:
    - `show` is the show folder's name;
    - `missing_real` is `nfo_items.missing`, `with_links` is `missing_linked`, and `est_bytes` is `missing_bytes`;
    - `volume` is the relay volume root (`/queue/<Vol>`);
    - `volume_free_bytes` comes from `os.statvfs` on that root.
  - Only shows with `missing_real > 0` are listed, most missing first. Same auth as every `/v1/*`; 404 when the writer is off (W1 Task 11).
  - A show in two TV roots is one row: only the carrying folder (Task 2) has missing entries, so the other folder never appears. `show` and `volume` are the carrying folder's.

- [ ] **Step 1: Write the failing tests**

```python
def test_missing_lists_shows_with_missing_episodes_most_first(self):
def test_free_space_is_the_shows_own_volume(self):        # two made-up volumes Disk2 / Disk3 in temp dirs
def test_missing_is_404_when_the_writer_is_off(self):
def test_a_show_in_two_roots_is_one_row(self):            # "Example Show" in the manual root and tv-automated -> one row, the manual folder's
```

- [ ] **Step 2: Run them.** Expected: FAIL (404 on the route).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them, then the full suite.** Expected: `ALL SUITES PASS`.
- [ ] **Step 5: Commit**

```bash
git add nas/automatic/app/automatic/nfo/service.py nas/automatic/app/automatic/api.py nas/automatic/tests/test_nfo_missing.py
git commit -m "NFO: the missing-episodes report endpoint"
```

### Task 5: Deploy and gate G5

- [ ] **Step 1: Deploy** (the deploy rules in Global Constraints).
  - Pull, run the full suite and push.
  - Tell the hub the deploy is starting.
  - Check Plex sessions (the stream-guard ACTIVE flag absent), and take the NAS lock with `--chat "Magnet: Automatic"`. Then run `bash nas/automatic/deploy.sh` as short ssh calls, any long step detached with a log, each step verified.
  - Expected: `Up (healthy)`, and the log line lists `nfo-lists`.
  - Tell the hub the deploy is verified.
- [ ] **Step 2: Let one refresh cycle run.** Every show's list is fetched within about (shows / 20) ticks of 5 min.
  - Spot-check 3 shows' `tvshow.nfo`: one Sonarr show, one TVmaze show, one with specials. Expected: `episode_list` set, missing entries present, extras outside the summary counts.
  - Read the TVmaze shows' `unconfirmed` counts.
- [ ] **Step 3: G5.** Read `GET /v1/nfo/missing` and send the hub, for the owner:
  - per show: the missing real episodes found, how many have links, the estimated size, and the free space on its volume;
  - the totals;
  - the count of `unconfirmed` entries kept out.

  Nothing is downloaded. The owner picks, and the picks go through the seedbox and the sorter as usual.
