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
- It builds on W1's plan, `docs/superpowers/plans/2026-12-21-nfo-w1-service-core.md`. W1 is merged, and every show has a `tvshow.nfo` but a few held on purpose, so nothing waits for G2.

## Global Constraints

- Public repo:
  - no usernames, no personal names, no tailnet IPs, no `*.ts.net` hosts, no NAS volume names, no real library titles;
  - tests use made-up volumes (Media / Disk2 / Disk3), made-up shows and saved made-up TVmaze JSON;
  - `bash tools/tests/run.sh` (hygiene included) passes before every push.
- Git:
  - stage your own files by explicit path;
  - `git pull --rebase --autostash` before push;
  - commit trailer `Co-Authored-By: Claude Code <noreply@anthropic.com>`.
- No emojis.
- Nothing gets downloaded without the owner's pick. The report lists; it never grabs. Picks go through the normal path (seedbox, then the sorter).
- TV episodes are never renamed.
- Uncertain "missing" episodes are marked `missing="unconfirmed"` and kept out of the number until confirmed. The owner can correct one by hand in the file.
- A show can span the manual TV root and `tv-automated` (W8, owner 12-21). Each root's show folder has its own `tvshow.nfo`, listing only its own files. Missing episodes are worked out over the show's files in every root, matched by the show's ids (tvdb, else imdb), so an episode in the other root is never reported missing.
- NAS work: check Plex sessions before deploying; Sonarr calls use the patient client with short retries, because stream-guard freezes Sonarr while someone streams.
- Deploys (the owner, 12-21): ssh deploys are allowed once made reliable (short calls; long steps detached with a log; every step verified; a dropped call is UNKNOWN until checked). Stream-guard first, then the NAS lock (`~/nas-lock` with `--chat "Magnet: Automatic"`). Tell the hub when a deploy starts and again when it is verified.
- TVmaze pacing: at most 1 call a second (its documented limit is 20 per 10 s). Stop that run on a 429.
- Only the Automatic chat deploys `nas/automatic`.

## Decisions folded in (2026-12-22)

These come from the design and master plan as they stand now. Where an older line below disagrees, these win.

1. **Plex's order.** An entry's `key` is always in Plex's order for the show. The source's own number is kept beside
   it, `<episode listed="S00E02">`, written only where it differs. A listed episode is matched to a file by title and
   air date before it is called missing (Task 2). A match that isn't clear leaves it `unconfirmed`.
2. **Kept merged cuts.** `<magnet cuts="kept">` marks a show the owner keeps as merged cuts. It gets no
   missing-episode check, and nothing is searched for it. The mark is set by hand or by a `mark` row, never guessed. A season
   with a cut in an unmarked show has its missing entries `unconfirmed`: the cut may hold them.
3. **Off the NAS on purpose.** `<episode missing="offloaded">` is never counted as missing. W6 sets it for a show
   under a `*-offloaded` root and for a show being brought back (`ctx.bringing`, W9's). It stays until the episode
   lands. A film's `<version on_nas="false">` is the same for films; W9's offload step sets it.
4. **Only some seasons wanted.** `<magnet wanted="S01">` (the `covers` grammar) says which episodes are meant to be here. Listed
   episodes outside it are not missing. The decider queues a `mark` row to set it.
5. **Runtimes** stay in the cached list, not in the `.nfo`. A missing one makes a total unknown.
6. **Confirmed missing episodes are searched** (Task 6), after everything that is on the NAS. Links only; nothing is
   downloaded. An entry with no target quality is not searched, since anything would match it.
7. A show's ids are already indexed (`nfo_ids`), so `siblings` uses that table and no column is added for them.
8. Refreshing waits altogether while someone streams: Sonarr is frozen then, and the rows it makes wait too.

## Changes after the review (2026-12-22)

- A file the list doesn't have puts the whole show in doubt, not only its season: the two may split the seasons in
  different places. Only a special keeps the doubt to the specials.
- Most files have no release name, so an entry this work made is told by having no trace of a file at all (release,
  source release, or anything Plex measured); every other entry keeps its quality.
- Files whose names number no episode count as what Plex says they are; when Plex doesn't, the show is in doubt.
- A `mark` row for a show with no file waits 30 days, then fails with a line in the log.
- No missing episode is searched until the store's `nfo.search.missing` is true: the owner sees the numbers first.
- Each list says whether its show has ended (`EpisodeList.ended`): its source says so, and no air date is still to
  come. Any other status counts as running; `None` is a list kept before this was asked. A running show is asked for
  daily, an ended one (or one neither source knows) weekly. The first tick after the update makes every list due once.
- Sonarr can have another show of the same name in a folder. `same_show(series, doc)` decides everywhere its series is
  looked up by folder: one id both have must agree; with none to compare, the title and the year must both agree.
- A list that changes takes back what the one before it wrote: its titles and dates, and the entries made from it that
  the new one lacks. What was set by hand, and what a file that was here left, stays. (`was` in the kept list.)
- Plex names a file by its number alone, and so does Sonarr, so neither knows a file numbered in another order. In
  `align` the title in the file's own name (`named_title`) comes first when it fits exactly one row and the file holds
  one episode; then Sonarr's record and the rest, as before. A title of five digits or more counts as a title.

## Review Focus

1. A numbering-order mismatch (aired vs DVD vs absolute) faking missing episodes. In a season where any NAS file's key is not on the list, that season's missing entries are `unconfirmed`. Test: Task 3 `test_a_season_with_an_unlisted_nas_key_marks_its_missing_unconfirmed`.
2. Episodes that haven't aired (no air date, or one in the future) never count as missing. Test: Task 3 `test_unaired_episodes_are_not_missing`.
3. A multi-episode file (`S01E02-E03`) satisfies both listed episodes. Test: Task 3 `test_a_multi_episode_file_covers_both_listed_episodes`.
4. A failed lookup (Sonarr frozen, TVmaze 429 or unreachable) keeps the last list. A show never loses its missing entries because one lookup failed, and the writer never waits on a lookup. Test: Task 4 `test_a_failed_lookup_keeps_the_last_list`.
5. The owner confirms an `unconfirmed` entry by hand (sets `missing=""`): a later refresh keeps that value. Test: Task 4 `test_a_hand_confirmed_entry_survives_a_refresh`.
6. A show in both the manual TV root and `tv-automated`: an episode in either root is never missing, and the show is one row in the report. Tests: Task 3 `test_an_episode_in_the_other_root_is_never_missing`; Task 4 `test_a_show_in_both_tv_roots_is_matched_by_its_ids`; Task 5 `test_a_show_in_two_roots_is_one_row`.

---

## File map

All paths are under `nas/automatic/`.

| File | Responsibility |
|---|---|
| `app/automatic/nfo/episodes.py` | `Listed`, `EpisodeList`, `from_sonarr`, `TVMaze`, `from_tvmaze`, `Held`, `align`, `apply_list` |
| `app/automatic/nfo/lists.py` | `Lists`: the cache, the daily or weekly refresh, the pins for hand edits, what the writer calls |
| `app/automatic/nfo/doc.py` | `Episode.listed`, `ShowDoc.cuts`, `ShowDoc.wanted`, `Version.on_nas`, `missing="offloaded"` |
| `app/automatic/nfo/plexinfo.py` | `PlexLibrary.episodes(relay_folder)`: Plex's title and air date for each file |
| `app/automatic/store.py` | the `nfo_lists` table; one new `nfo_items` column |
| `app/automatic/nfo/writer.py`, `nfo/queue.py` | the `episodes` and `mark` rows; one call before `derive`, one after the write |
| `app/automatic/nfo/service.py`, `app/automatic/api.py` | `NfoContext.lists` and `.bringing`; `missing()` and `GET /v1/nfo/missing` |
| `app/automatic/nfo/search.py` | confirmed missing episodes among the search's targets (Task 6) |
| `app/automatic/__main__.py` | builds `Lists`, starts the `nfo-lists` thread |
| `docs/nfo-schema.md` | the new attributes |
| `tests/fixtures/tvmaze/` | made-up TVmaze lookup and episodes JSON |
| `tests/test_nfo_episodes.py`, `test_nfo_lists.py`, `test_nfo_missing.py` | one module per part |

Test commands run from `nas/automatic` as `PYTHONPATH=app:tests python3 -m unittest <module> -v`. "The full suite" is `bash tools/tests/run.sh` from the repo root, and passing means `ALL SUITES PASS`.

---

### Task 1: Episode lists from Sonarr and TVmaze

**Files:**
- Create: `app/automatic/nfo/episodes.py`, `tests/fixtures/tvmaze/lookup.json`, `tests/fixtures/tvmaze/episodes.json`
- Test: `tests/test_nfo_episodes.py` (class `Sources`)

**Interfaces:**
- Consumes: `units.episode_key`; the `Sonarr` client (`get("episode", seriesId=...)`, `get("episodefile", seriesId=...)`).
- Produces:
  - `Listed` (frozen dataclass): `key: str`, `season: int`, `number: int | None`, `abs: int | None`, `title: str`, `aired: str`, `runtime: int | None` (minutes), `kind: str` (`"regular" | "special" | "extra"`), `confirmed: bool`, `listed: str = ""` (the source's own number, when `key` is another), `file: str = ""` (the path Sonarr has for it);
  - `EpisodeList` (frozen): `source: str` (`"sonarr" | "tvmaze"`), `fetched: str` (ISO), `usual_runtime: int | None`, `episodes: tuple[Listed, ...]`;
  - `from_sonarr(sonarr, series: dict, now: float) -> EpisodeList`;
  - `TVMaze(get=..., clock=time.time, sleep=time.sleep, min_gap_s=1.0)` with `show(tvdb: str, imdb: str) -> dict | None` and `episodes(show_id: int) -> list[dict]`. `get(url) -> (status, bytes)`. A 429, a 5xx, a timeout or a reply that isn't JSON raises `ListUnavailable`; a 404 is `None`;
  - `from_tvmaze(tvmaze: TVMaze, ids: dict, now: float) -> EpisodeList | None`, `ids` being `{"tvdb": ..., "imdb": ...}`;
  - `class ListUnavailable(Exception)`.

Rules:
- **Sonarr.** Season 1+ is `regular`. Season 0 is `special` when `runtime >= usual_runtime / 2`, `extra` when shorter, and `special` with `confirmed=False` when either runtime is missing. `usual_runtime` is the series `runtime`; an episode's own `runtime` of 0 is missing. `aired` is `airDate`, `file` is its episode file's `path`, `abs` is `absoluteEpisodeNumber`.
- **TVmaze.** `GET /lookup/shows?thetvdb=<id>`, then `?imdb=<id>`; then `GET /shows/<id>/episodes?specials=1`.
  - `type` `regular` with a `number` is `regular`, keyed by its number. With no number but an air date (a daily show) it is keyed by date and confirmed.
  - `significant_special` is `special` and `insignificant_special` is `extra`. TVmaze gives them no number, so each is keyed by its air date, in season 0, with `confirmed=False`. One with no date is left out.
  - `usual_runtime` is `averageRuntime`, else `runtime`.
- **Fixtures** are a made-up "Example Show" (TVDB id 100001): 2 seasons of 3 regular episodes, the last one unaired, one significant and one insignificant special.

- [ ] **Step 1: Write the failing tests**

```python
def test_sonarr_list_keys_regulars_and_types_specials_by_runtime(self):
    # series runtime 44; (season, number, runtime): (1,1,44) (1,2,44) (0,1,40) (0,2,5) (0,3,None)
    # -> S01E01, S01E02 regular; S00E01 special, S00E02 extra, S00E03 special and not confirmed
def test_sonarr_list_carries_its_file_and_runtime(self):
def test_tvmaze_list_from_saved_json(self):
    # ("S02E03", "regular", True), ("2009-12-24", "special", False), ("2010-03-01", "extra", False)
def test_tvmaze_falls_back_to_the_imdb_id(self):
def test_tvmaze_paces_calls_and_raises_on_429(self):
def test_a_daily_show_is_keyed_by_air_date(self):
def test_unknown_show_gives_no_list(self):              # both lookups 404 -> None
```

- [ ] **Step 2: Run them.** `PYTHONPATH=app:tests python3 -m unittest test_nfo_episodes -v`. Expected: ERROR `No module named 'automatic.nfo.episodes'`.
- [ ] **Step 3: Implement** the sources and the fixtures.
- [ ] **Step 4: Run them.** Expected: all OK.
- [ ] **Step 5: Commit** `episodes.py`, both fixtures and the test: "nfo: a show's real episodes from Sonarr, else TVmaze".

### Task 2: The list in Plex's order

**Files:**
- Modify: `app/automatic/nfo/episodes.py`
- Test: `tests/test_nfo_episodes.py` (class `Align`)

**Interfaces:**
- Produces:
  - `Held` (frozen): `season: int | None`, `number: int | None`, `date: str`, `title: str`, `aired: str`, `file: str`: one episode a file on the NAS holds, numbered as its `.nfo` key has it, with Plex's title and air date ("" when Plex has none);
  - `align(lst: EpisodeList, held: Iterable[Held]) -> EpisodeList`: the same rows with `key` in Plex's order.

Rules, for each `Held`, first that fits:
- **Sonarr's own record.** Rows whose `file` is this file sit at its number (the same number when it has it, else the file's first).
- **The same number**, when nothing says otherwise: the titles agree, or the air dates are within a day and Plex's title is not another row's, or either side has neither title nor date to compare.
- **Another number**, when exactly one unplaced row has the same title and an air date within a day.
- Otherwise the file is unexplained, and the row with its number is not called present by it.

Then:
- A placed row gets the file's key, and `listed` when its own number is another.
- An unplaced row whose number a file holds is keyed by its air date with `confirmed=False` and `listed` its number; with no air date it is left out.
- When every file is keyed by date (a daily show), rows take their air date as key and keep their number in `listed`.
- Titles compare without case, accents, punctuation or a leading article. "Episode 5", "TBA" and "" are no title.

- [ ] **Step 1: Write the failing tests**

```python
def test_the_same_number_with_another_spelling_of_the_title_is_the_same_episode(self):
def test_a_special_plex_files_under_its_season_is_found_by_title_and_date(self):
    # Plex S02E00 "The Winter Special" 2010-12-25; listed S00E03, same title, 2010-12-26
    # -> the row's key is S02E00 and its listed is S00E03
def test_a_title_alone_does_not_move_an_episode(self):  # same title, dates a year apart -> not placed
def test_two_swapped_episodes_are_both_present(self):
def test_a_file_that_is_another_episode_leaves_the_listed_one_unconfirmed(self):
    # Plex S01E02 has neither the title nor the date of any row -> the S01E02 row is keyed by its date, unconfirmed
def test_sonarrs_record_places_two_episodes_in_one_file(self):
def test_one_date_for_a_whole_season_does_not_hide_a_shifted_order(self):
def test_without_plexs_titles_the_number_decides(self):
def test_a_daily_shows_rows_take_their_air_date(self):
```

- [ ] **Step 2: Run them.** Expected: ERROR, no `align`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them.** Expected: all OK.
- [ ] **Step 5: Commit**: "nfo: listed episodes are matched to files in Plex's order".

### Task 3: Applying a list to a show

**Files:**
- Modify: `app/automatic/nfo/doc.py`, `app/automatic/nfo/episodes.py`, `docs/nfo-schema.md`
- Test: `tests/test_nfo_episodes.py` (class `Apply`), `tests/test_nfo_doc.py`

**Interfaces:**
- Produces:
  - `Episode.listed: str`, `ShowDoc.cuts: str` (`"" | "kept"`), `ShowDoc.wanted: str` (the `covers` grammar), `Version.on_nas: bool = True`: each written only when set, so no existing file changes;
  - `derive` counts an entry as missing only when `missing == ""`;
  - `apply_list(doc: ShowDoc, lst: EpisodeList | None, today: str, pins: dict | None = None, others: tuple[ShowDoc, ...] = (), carries: bool = True, away: bool = False) -> None` (it changes `doc` only). `others` are the same show's docs in the other TV roots.

Rules:
- `doc.episode_list` is `lst.source`, or `"none"` when `lst` is None. With no list, nothing else changes.
- **`cuts="kept"`**: entries W6 made are removed and nothing more is done. An entry W6 made is one off the NAS with no `release`.
- **`away`**: every entry off the NAS becomes `offloaded`, and none is added.
- **Present** is every episode an on-NAS key covers, in `doc` or in `others`. A multi-episode file covers each of its numbers; date keys match by date.
- **On-NAS entries** get the list's `title`, `aired` and `abs` where empty, and its `listed`. One whose episodes are all listed as `extra` moves to `doc.extras`. On-NAS entries never become unconfirmed.
- **A listed `regular` or `special`, aired on or before `today`, inside `wanted`, and not present, is a missing entry:** `on_nas="false"`, empty `file`, `size` and `mtime`, in its season's block. A new block's `folder` is `Season NN`, so `weakest` can name it. Date keys sit in season 0, where the writer seats them. A listed `extra` goes to `doc.extras` the same way and is never counted.
- **`missing`** is `""` when the row is confirmed and its season is in no doubt, else `"unconfirmed"`. A season is in doubt when a NAS key in it is not on the list, or a NAS file's own name names no episode (a merged cut). An unlisted `SxxE00` puts the specials in doubt, not its season.
- **Quality** is the target: the most common one among the season's on-NAS files, by the attributes a release can match (group, specials, width and the track lists are left empty). A tie goes to the better one by `match`. A master counts as its source when `made_from` names it, else not at all. A season with none takes the show's.
- **Entries already off the NAS**: one that is now present is removed. One W6 made that is unaired or outside `wanted` is removed. One the list doesn't have stays, `unconfirmed`. `offloaded` stays until it lands.
- **`pins`** (key to the `missing` value the owner set by hand) win over the computed value.
- **`carries=False`** removes every entry off the NAS: the show's doc in another root holds them.

- [ ] **Step 1: Write the failing tests**

```python
# test_nfo_doc.py
def test_the_new_attributes_are_written_only_when_set(self):
def test_only_an_empty_missing_counts(self):              # "", "unconfirmed", "offloaded" -> missing="1"
# test_nfo_episodes.py, class Apply
def test_missing_regulars_get_entries_with_the_seasons_quality(self):
def test_an_upscaled_season_wants_its_source_quality(self):
def test_a_season_with_an_unlisted_nas_key_marks_its_missing_unconfirmed(self):
def test_a_season_with_a_merged_cut_marks_its_missing_unconfirmed(self):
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
def test_a_show_kept_as_merged_cuts_gets_no_check(self):
def test_a_show_that_is_away_has_nothing_missing(self):
def test_only_the_wanted_seasons_can_be_missing(self):
def test_sonarrs_number_is_kept_where_it_differs(self):
def test_derive_lists_the_confirmed_missing_keys(self):
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them, then `test_nfo_doc` and `test_nfo_writer`.** Expected: all OK.
- [ ] **Step 5: Commit**: "nfo: missing real episodes and short extras in tvshow.nfo".

### Task 4: The list cache, the refresh runner and the writer

**Files:**
- Create: `app/automatic/nfo/lists.py`
- Modify: `store.py`, `nfo/plexinfo.py`, `nfo/queue.py`, `nfo/service.py`, `nfo/writer.py`, `__main__.py`
- Test: `tests/test_nfo_lists.py`, `tests/test_nfo_plex.py`

**Interfaces:**
- Produces:
  - **SCHEMA:**

```sql
CREATE TABLE IF NOT EXISTS nfo_lists (     -- each show's episode list, as last fetched, in Plex's order
    target TEXT PRIMARY KEY,
    source TEXT NOT NULL DEFAULT 'none',   -- sonarr | tvmaze | none
    fetched REAL NOT NULL DEFAULT 0, due REAL NOT NULL DEFAULT 0,
    body TEXT NOT NULL DEFAULT '',         -- the EpisodeList as JSON
    derived TEXT NOT NULL DEFAULT '{}',    -- key -> the missing value Magnet last wrote
    pins TEXT NOT NULL DEFAULT '{}'        -- key -> the missing value the owner set by hand
);
```

  - `nfo_items.missing TEXT NOT NULL DEFAULT ''`, added to an older database by `Store._columns(table, columns)` (word for word the helper on the decider's branch): JSON `{"n", "linked", "bytes", "unconfirmed"}`. `nfo_index(..., missing="")` stores it;
  - `PlexLibrary.episodes(relay_folder) -> dict[str, tuple]`: relay file -> `((season, number, title, aired), ...)`, from the hourly index walk, with no request of its own per show;
  - `queue.episodes(target, why)` and `queue.mark(target, at, cuts=None, wanted=None)`;
  - `NfoContext.lists` and `NfoContext.bringing` (`Callable[[], set[str]] | None`, W9's);
  - `Lists(ctx, sonarr, tvmaze, every_days=CHECK_EVERY_DAYS)`:
    - `get(target) -> tuple[EpisodeList | None, dict]`: the list and the pins (search reads it too);
    - `apply(target, doc) -> None`: what the writer calls before `derive`;
    - `saved(target, doc, wrote: bool) -> str`: what it calls after the write: keeps `derived`, flags an unlisted arrival, queues the siblings, and returns the index's `missing` JSON;
    - `pin_hand_edits(target, doc) -> bool`; `siblings(target) -> tuple[str, ...]`; `tick() -> int`; `run(interval=300)`.

Rules:
- **Which list.** Sonarr's when its `series.path`, as a relay path, is the show folder, or its `tvdbId` is the show's. Every other show asks TVmaze with its `uniqueid`s.
- **`tick`** refreshes up to 20 shows whose list is due, never-fetched first, then the oldest. It reads Sonarr's series list once. It does nothing while someone streams. Each refresh aligns the list with the files in this folder and its siblings, stores it, and queues an `episodes` row.
- **A failed lookup** (`ListUnavailable`, `SonarrError`, a Plex error) keeps the stored list, logs once a day per show, and is due again in an hour. After one failure that source is left alone for the rest of the tick.
- **An arrival off the list** makes the show due again, at most once a day.
- **Hand edits.** An entry off the NAS whose `missing` differs from `derived` is pinned, on every apply, so a write never undoes one. A pin goes when its episode lands.
- **Siblings** share this show's tvdb id (its imdb id when it has none) and sit under another TV root. The first folder outside an automated root carries the missing entries, by path; when all are automated, the first by path. After a write each sibling gets an `episodes` row.
- **The writer.** `episodes` and `mark` rows wait during a stream, as the backlog does. `mark` sets `cuts` or `wanted`. A `reread` row that pins something makes the doc be written, so its counts follow. `_move_folder` takes the list row and the counts along.
- **Counts.** `linked` are the confirmed missing with a `covered_by`. `bytes` adds, per missing entry, the smallest estimate among its links: an episode link's size, or a pack's size divided by the entries it covers.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_failed_lookup_keeps_the_last_list(self):
def test_one_failure_leaves_that_source_alone_for_the_tick(self):
def test_a_hand_confirmed_entry_survives_a_refresh(self):
def test_a_write_before_the_reread_keeps_the_hand_edit(self):
def test_sonarr_shows_use_sonarr_and_others_tvmaze(self):
def test_stale_lists_refresh_and_queue_an_episodes_row(self):
def test_nothing_is_refreshed_while_streaming(self):
def test_an_arrival_off_the_list_makes_its_show_due_once_a_day(self):
def test_the_index_carries_missing_counts_and_bytes(self):
def test_an_older_database_gains_the_column_once(self):
def test_a_show_in_both_tv_roots_is_matched_by_its_ids(self):
def test_two_manual_roots_hold_the_missing_entries_once(self):
def test_a_show_being_brought_back_has_nothing_missing(self):
def test_a_show_under_an_offloaded_root_has_nothing_missing(self):
def test_a_mark_row_sets_wanted_and_cuts(self):
def test_a_moved_show_keeps_its_list_and_counts(self):
def test_an_unchanged_show_is_not_written_again(self):
def test_episode_rows_wait_during_a_stream(self):
# test_nfo_plex.py
def test_episodes_give_plexs_title_and_date_per_file(self):
```

- [ ] **Step 2: Run them.** Expected: ERROR / FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them, then the full suite.** Expected: `ALL SUITES PASS`.
- [ ] **Step 5: Commit**: "nfo: episode lists cached, refreshed weekly and applied by the writer".

### Task 5: `GET /v1/nfo/missing`

**Files:**
- Modify: `app/automatic/nfo/service.py` (`Nfo.missing`), `app/automatic/api.py` (route)
- Test: `tests/test_nfo_missing.py`

**Interfaces:**
- Produces: `GET /v1/nfo/missing` returns `[{show, missing_real, with_links, est_bytes, volume, volume_free_bytes}]`:
  - `show` is the folder's name; `missing_real`, `with_links` and `est_bytes` come from `nfo_items.missing`;
  - `volume` is the relay volume root the folder is under (`Paths.relay_map`), and `volume_free_bytes` is `os.statvfs` of it, `null` when it can't be read;
  - only shows with `missing_real > 0`, most first. 404 when the writer is off.

- [ ] **Step 1: Write the failing tests**

```python
def test_missing_lists_shows_with_missing_episodes_most_first(self):
def test_free_space_is_the_shows_own_volume(self):
def test_missing_is_404_when_the_writer_is_off(self):
def test_a_show_in_two_roots_is_one_row(self):
```

- [ ] **Step 2: Run them.** Expected: FAIL (404 on the route).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them, then the full suite.** Expected: `ALL SUITES PASS`.
- [ ] **Step 5: Commit**: "nfo: the missing-episodes report endpoint".

### Task 6: Confirmed missing episodes are searched

`search.py` is being changed by its owner. Rebase onto that push first, and send them this task's diff before it goes to main.

**Files:**
- Modify: `app/automatic/nfo/search.py` (`_items`, `_unit_of`, `backfill_targets`'s order)
- Test: `tests/test_nfo_search.py`

Rules:
- An entry with `on_nas` false, `missing == ""` and a target quality with a resolution is an `episode` item, ordered after every item that is on the NAS. `unconfirmed` and `offloaded` entries, and extras, are not items.
- Its NAS side is a release built from its `<quality>`, with the show's title, its key's numbers and size None.
- A season unit still uses only the episodes on the NAS.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_confirmed_missing_episode_is_searched_after_everything_on_the_nas(self):
def test_unconfirmed_offloaded_and_extra_entries_are_not_searched(self):
def test_a_missing_episode_with_no_target_quality_is_not_searched(self):
def test_a_season_unit_leaves_missing_episodes_out(self):
def test_a_link_found_for_a_missing_episode_is_saved_for_its_key_and_counts(self):
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them, then the full suite.** Expected: `ALL SUITES PASS`.
- [ ] **Step 5: Commit**: "nfo: confirmed missing episodes are searched last".

### Task 7: Deploy and gate G5 (the Automatic chat and the hub)

- [ ] **Step 1: Deploy** by the rules in Global Constraints. Expected: `Up (healthy)`, and the log names `nfo-lists`.
- [ ] **Step 2: Let one refresh cycle run**: about (shows / 20) ticks of 5 minutes, none during a stream. Set `cuts="kept"` on the kept-cuts show first. Then read 3 shows' `tvshow.nfo` (one from Sonarr, one from TVmaze, one with specials). Expected: `episode_list` set, missing entries present, extras outside the counts.
- [ ] **Step 3: G5.** `GET /v1/nfo/missing`, for the owner: per show the missing real episodes, how many have links, the estimated size and the free space on its volume; the totals; and the count of `unconfirmed` entries kept out (`nfo_items.missing`). Nothing is downloaded. The owner picks.
