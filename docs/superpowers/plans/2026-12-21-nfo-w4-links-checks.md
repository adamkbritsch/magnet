# .nfo W4: links, checks and scores - implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** every movie version and TV season on the NAS gets up to 5 quality-matched magnet links, each checked
weekly from the seedbox. Each version, season and show gets a 0-100 re-download score, and low scores trigger
more searching.

**Architecture:**
- A stdlib worker runs on the seedbox from cron. It reads job files the NAS service drops through the relay,
  does every tracker scrape and every automatable site search, and writes result files back.
- Three pure service modules turn results into .nfo data:
  - `nfo/check.py`: interpretation, weekly schedule, abandonment, and the qBittorrent metadata check;
  - `nfo/search.py`: queries, matching, ranking, backfill order;
  - `nfo/score.py`: link odds and the re-download score.
  W1 owns the writer and wires these modules in.
- Two small Mac-run tools import the known links and Visionary masters' sources.

**Tech Stack:** Python 3.12 stdlib only (seedbox worker, service modules, tools); Swift for the two Mac
hiding edits.

**Spec:** the master plan `plans/2026-12-21-nfo-master-plan.md` (interfaces I1-I5) and the design `design.md`
(sections 10.2-10.7, 11, 11b), both in the private hub folder `~/magnet-hub/projects/nfo/`. Executors read
both. This plan names private files by their hub path only and never copies their contents.

## Global Constraints

- Public repo: no usernames or family names, no tailnet IPs, no `*.ts.net` hosts, no NAS volume names, no real
  library titles. Tests use made-up volumes (Media / Disk2 / Disk3) and made-up titles. `tools/tests/run.sh`
  (hygiene included) passes before every push.
- Git: stage your own files by explicit path (never `git add -A`); `git pull --rebase --autostash` before push;
  commit trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. No emojis anywhere.
- Private data stays in `~/magnet-hub/projects/nfo/` and never reaches the repo or a free model: the choice log,
  `known-hashes.tsv`, real titles. Tools take the TSV path as an argument; no private path is a default in code.
- Bot checks are never solved, clicked or scripted, and no request goes through FlareSolverr or a
  FlareSolverr-tagged Prowlarr indexer (1337x, EZTV, Nyaa.si).
- Every tracker or swarm contact runs on the seedbox, never on the NAS or the Mac. Seedbox: nothing installed,
  no held ssh sessions (150-thread cap). The worker is single-threaded.
- Deletes on the NAS or the seedbox are permanent and need the owner's yes. The one automated delete here is a
  `magnet-check` torrent the metadata check itself added, guarded as in Task 10.
- Transfers between the Mac, the NAS and the seedbox go through Magnet (the relay / MCP file tools), the worker
  deploy included.
- Magnet's MCP tools are on the deny list in this setup (44 of them as of 2026-12-21). A step that needs one
  (upload, Files reads, posting to the service) waits for the owner's go through the hub. It is never reached
  another way: not the MCP module's `_call`, not curl, not another chat.
- Matching: equal or better on every feature, never worse; exact preferred; "better" marked. `match`/`rank`
  come from W1's `nfo/match.py` and are never re-implemented here.
- Links: up to 5 per version or season. Alive = 2+ seeders, or 1 confirmed on a second tracker. Low-score
  threshold 60.
- Constants come from `nfo/constants.py` (I5): `MAX_LINKS`, `LOW_SCORE`, `CHECK_EVERY_DAYS`, `DEAD_CHECKS`,
  `METADATA_TIMEOUT_S`, `RECHECK_MONTHS`, `REVIVE_SEEDERS`, `ALIVE_MIN_SEEDERS`, `CHECK_CATEGORY`. They are never
  re-typed. W4-only tuning values live at the top of the W4 file that uses them (listed per task).
- Worker pacing (I4): one query every 3 s per site; stop that site on a 429 or a challenge page. Tracker skip
  list: trackers that fail 3 runs in a row.
- UI: nothing new. `magnet-check` is hidden the way Hidden is. No left accent bars.
- Only the Automatic chat deploys `nas/automatic`. Files owned by W1 (`sorter.py`, its tests) and by App
  (`Magnet.swift`, `tools/tests/run.sh`) get small edits here only after telling the owner, as Tasks 10, 11 and 2
  say.

## Interface notes for the hub (send with this plan; tasks that depend on one say so)

- **N1 (I2 types):** `Check` gains `confirmed: int`, the number of answering trackers that reported at least 1
  seeder. In I1 it is the `<check confirmed="N">` attribute, which old readers ignore. Without it, the
  lone-1 rule can't be told apart from a confirmed 1 once only the Check is stored. Tasks 6-9 need it.
- **N2 (I3 `/v1/nfo/known`):** a row may carry `"made_from": {"release": str, "by": "visionary"|"ai"}`, with
  `nas_path` being the master's file name (basename only is allowed). The service attaches that row to the
  master's version as `<made_from>`. It then compares the source's links with `made_from.release`, not with
  the master's own quality: copies of the links of the version whose `<release>` equals it, or the known row
  of that name. Task 14 needs it, and Task 12's backfill reads `<made_from>`.
- **N3 (path):** the service package is `nas/automatic/app/automatic/`. The nfo modules live in
  `nas/automatic/app/automatic/nfo/`, not `nas/automatic/automatic/nfo/` as the master plan writes.
- **N4 (design 11):** the metadata check adds the magnet started, not paused, with
  `stopCondition=MetadataReceived`. A paused torrent never fetches metadata. `Torrents.add(...,
  metadata_only=True)` already sets it only when not paused.
- **N5 (I4 sites, optional):** `"eztv"` as a fifth site for episode targets only, kept only if its API answers
  without a challenge (fail closed). Left out until the hub agrees; nothing below depends on it.

## Review Focus

1. Junk seeder counts: "1 seeder" from a tracker that never saw the hash, "0" from one that doesn't know it.
   Tests (Task 6): `test_scrape_interpretation_lone_one_not_alive`,
   `test_dead_only_when_every_answering_tracker_says_zero`.
2. The metadata check removing a torrent the owner keeps: a link whose infohash is already in qBittorrent (a real
   download, one in Seeding or Hidden) must be read in place, never added or deleted. Test (Task 10):
   `test_metadata_check_never_deletes_existing_torrent`.
3. A challenge, a blank page or HTML-instead-of-JSON being read as "no results". That records `no-match` and
   pushes the next search 30 days out. The worker reports an error, and search treats an error as "not
   searched". Tests: Task 4 `test_challenge_page_stops_site_and_reports_error`,
   `test_unparseable_reply_is_error_not_empty`; Task 12 `test_site_error_does_not_count_as_no_match`.
4. A worker run killed mid-job (box restart, cron overlap): no half-written result read, no job lost, no second
   copy running. Tests (Task 2): `test_second_run_exits_while_locked`,
   `test_result_written_atomically_before_job_deleted`, `test_partial_tmp_result_is_ignored`.
5. Five copies of one fragile release making a file look safe. Test (Task 9):
   `test_shared_group_scores_lower_than_independent`.
6. Names that break queries: `&`, accented letters, colons, a year inside the title. Test (Task 12):
   `test_query_normalises_ampersand_unicode_punctuation`.

---

## File map

| File | Owner | Responsibility |
|---|---|---|
| `seedbox/magnet_worker.py` (create) | W4 | the seedbox worker: job loop, lock, scrape, site search |
| `seedbox/tests/test_worker.py`, `test_scrape.py`, `test_sites.py` (create) | W4 | worker tests, offline (localhost fakes) |
| `seedbox/tests/fixtures/*` (create) | W4 | synthetic site replies built from private captures |
| `nas/automatic/app/automatic/nfo/score.py` (create) | W4 | `link_odds`, `redownload`, `dep_key`, `score_movie`, `score_show` |
| `nas/automatic/app/automatic/nfo/check.py` (create) | W4 | scrape interpretation, schedule, abandonment, `MetadataChecker` |
| `nas/automatic/app/automatic/nfo/search.py` (create) | W4 | queries, jobs, candidates, `pick`, backfill order, `attach_known` |
| `nas/automatic/tests/test_nfo_score.py`, `test_nfo_check.py`, `test_nfo_metadata.py`, `test_nfo_search.py` (create) | W4 | module tests |
| `nas/automatic/app/automatic/sorter.py`, `tests/test_sorter.py` (modify) | W1 (W4 edits, Task 10) | `magnet-check` reserved; worker folder untouched |
| `macapp/Magnet.swift` (modify, App), `macapp/TorrentHistory.swift` (modify) | App / Torrents | hide `magnet-check` in the pane, the question and the bell |
| `tools/nfo/import_known.py`, `tools/nfo/import_visionary.py`, `tools/nfo/tests/*` (create) | W4 | Mac-run importers |
| `tools/tests/run.sh` (modify, App) | App (W4 edits, Task 2) | one "nfo tools (python)" block |

---

### Task 1: Confirm the seedbox scheduler and box facts (gate, no code)

**Files:** private notes only: `~/magnet-hub/projects/nfo/w4-seedbox.md`.

- [ ] **Step 1: Ask the Seedbox chat** (id in the hub README), read-only:
  - Is a user crontab allowed, or another per-user scheduler? A 5-min entry runs one single-threaded process.
  - Which path on the ssh container is the relay's `/seedbox/downloads`? Is it the same storage qB writes to?
  - The `python3` path, and whether outbound HTTPS reaches apibay.org, torrents-csv.com, a LimeTorrents mirror
    and api.knaben.org without a challenge.
  - Does a cron process count against the 150-thread cap like an ssh session?
- [ ] **Step 2: Record the answers** in `w4-seedbox.md`, with the cron line to install. The line holds the real
  root and lives on the box only, never in the repo:
  `*/5 * * * * timeout 285 <python3> <root>/.magnet-worker/magnet_worker.py <root>/.magnet-worker >> <root>/.magnet-worker/worker.log 2>&1`.
- [ ] **Step 3: Decide.** If cron (or an equivalent) is allowed, Task 5 deploys with it. If not, tell the hub
  that I4's fallback is needed (a dedicated ssh key in the service, one short session per batch, W1's side).
  Tasks 2-4 don't change either way.
- [ ] **Step 4: Report** the decision to the hub in 2 lines. In the same report, ask for the owner's go on the
  denied Magnet tools Task 5 needs: `magnet_files_upload_from_mac`, `magnet_files_mkdir`, `magnet_files_browse`.

### Task 2: Worker job loop, lock and atomic results

**Files:**
- Create: `seedbox/magnet_worker.py`, `seedbox/tests/test_worker.py`
- Modify: `tools/tests/run.sh`: after the automatic python block, add an "nfo tools (python)" block running
  `cd seedbox && PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 -m unittest discover -s tests` and the same for
  `tools/nfo` with `PYTHONPATH=.`. Tell App in one line.

**Interfaces:**
- Produces: `main(root: str, now=time.time) -> int` (exit 0, or 0 at once when locked);
  `run_job(job: dict, state: dict, deadline: float) -> dict` (the I4 result);
  `RUN_BUDGET_S = 240` (finish before the next 5-min run); `JOB_GLOB = "jobs/*.json"`.
  Scrape and search bodies are stubs here (Tasks 3-4).

- [ ] **Step 1: Write failing tests** in `seedbox/tests/test_worker.py` (a temp dir as root):
```python
def test_job_becomes_result_and_job_is_deleted(self):
    write(root, "jobs/j1.json", {"id": "j1", "kind": "scrape", "items": []})
    self.assertEqual(magnet_worker.main(root), 0)
    res = read(root, "results/j1.json")
    self.assertEqual((res["id"], res["items"]), ("j1", []))
    self.assertTrue(res["finished"])            # ISO 8601 with offset
    self.assertFalse(exists(root, "jobs/j1.json"))

def test_second_run_exits_while_locked(self):    # holds fcntl.flock on <root>/.lock in-process
    with held_lock(root):
        write(root, "jobs/j1.json", {"id": "j1", "kind": "scrape", "items": []})
        self.assertEqual(magnet_worker.main(root), 0)
        self.assertTrue(exists(root, "jobs/j1.json"))

def test_result_written_atomically_before_job_deleted(self):  # os.replace from results/.j1.json.tmp; job removed after
def test_partial_tmp_result_is_ignored(self):    # results/.j1.json.tmp left by a crash: job still runs, tmp replaced
def test_unknown_kind_gives_error_result(self):  # {"kind":"other"} -> result {"id","finished","error":"unknown kind"}; job deleted
def test_jobs_run_oldest_first_and_stop_at_budget(self):  # now() past RUN_BUDGET_S: remaining jobs stay for the next run
def test_bad_json_job_is_moved_aside(self):      # jobs/j2.json unparseable -> renamed jobs/j2.json.bad, others run
```
- [ ] **Step 2: Run** `cd seedbox && PYTHONPATH=. python3 -m unittest tests.test_worker -v`. Expected: FAIL (no
  module).
- [ ] **Step 3: Implement** `main`/`run_job` in `seedbox/magnet_worker.py`:
  - stdlib only, one thread;
  - `fcntl.flock(LOCK_EX | LOCK_NB)` on `<root>/.lock`, so a crash releases it;
  - jobs sorted by mtime;
  - a result is written to `results/.<id>.json.tmp`, then `os.replace`, then the job is removed;
  - `state.json` in root holds the tracker skip list (Task 3), written the same atomic way.
- [ ] **Step 4: Run** the same command. Expected: 7 tests OK.
- [ ] **Step 5: Commit**
```bash
git add seedbox/magnet_worker.py seedbox/tests/test_worker.py tools/tests/run.sh
git commit -m "Seedbox worker: job loop, lock and atomic results" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task 3: Worker tracker scrape (BEP 15 UDP, HTTP /scrape, skip list)

**Files:** Modify `seedbox/magnet_worker.py`; create `seedbox/tests/test_scrape.py`.

**Interfaces:**
- Consumes: Task 2's `run_job`.
- Produces: `scrape(items: list[dict], state: dict, deadline: float) -> list[dict]`. Each item is
  `{"infohash", "per_tracker": [{"tracker", "ok", "seeders", "leechers", "completed"}]}` (I4).
  `DEFAULT_TRACKERS` = opentrackr :1337, open.stealth.si :80, tracker.torrent.eu.org :451, exodus.desync.com
  :6969, open.demonii.com :1337 (UDP, `/announce`).
  Values: `UDP_BATCH = 70`, `HTTP_BATCH = 40`, `TIMEOUT_S = 3`, `TRIES = 2`, `SKIP_AFTER_RUNS = 3`,
  `SKIP_RETRY_DAYS = 7`.

- [ ] **Step 1: Write failing tests** against a localhost UDP fake tracker (a thread serving BEP 15 connect
  and scrape, configurable replies) and a localhost HTTP fake serving bencoded `/scrape`:
```python
def test_udp_scrape_batches_70_and_reads_triples(self):  # 150 hashes -> 3 scrape packets; values per hash match the fake
def test_http_scrape_uses_scrape_url_and_reads_files_dict(self):
def test_each_item_asks_own_trackers_plus_defaults_once(self):  # duplicates collapsed
def test_tracker_without_answer_is_ok_false_not_zero(self):      # timeout -> {"ok": False} with no counts
def test_tracker_failing_three_runs_is_skipped_then_retried_after_7_days(self):
def test_scrape_stops_at_deadline_and_marks_rest_not_ok(self):
```
- [ ] **Step 2: Run** `cd seedbox && PYTHONPATH=. python3 -m unittest tests.test_scrape -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `scrape`. UDP follows BEP 15:
  - connect: `>QII` with 0x41727101980, 0, tid;
  - scrape: `conn_id + >II(2, tid) + 20-byte hashes`, reply triples `>III` (seeders, completed, leechers);
  - action 3 is an error.
  HTTP replaces `/announce` with `/scrape` and repeats `info_hash`. Bencode decoding is a small local function
  (the worker imports nothing from the service). A run counts as a tracker failure when the tracker gives no
  answer at all; `state["skip"][tracker] = {"fails": n, "since": iso}`.
- [ ] **Step 4: Run** the same command. Expected: 6 tests OK.
- [ ] **Step 5: Commit** `seedbox/magnet_worker.py seedbox/tests/test_scrape.py`, message "Seedbox worker:
  tracker scrape and skip list".

### Task 4: Worker site search, pacing and the fail-closed reply check

**Files:** Modify `seedbox/magnet_worker.py`; create `seedbox/tests/test_sites.py` and
`seedbox/tests/fixtures/{apibay-results.json, apibay-none.json, torrentscsv-results.json, torrentscsv-none.json,
limetorrents-results.html, limetorrents-none.html, knaben-results.json, knaben-none.json, challenge.html,
blank.html}`.

**Interfaces:**
- Produces: `search(items: list[dict], deadline: float, sleep=time.sleep, now=time.monotonic) -> list[dict]`.
  Each item is `{"query", "site", "error", "results": [{name, infohash, magnet, seeders, leechers, size,
  page}]}` (I4); `error` is `""`, `"challenge"`, `"rate-limited"`, `"unrecognised"`, `"network"` or
  `"skipped"`.
  `SITES = {"apibay": ..., "torrents-csv": ..., "limetorrents": ..., "knaben": ...}`: a base URL (tests
  override it) plus a parser each. `QUERY_GAP_S = 3`.

- [ ] **Step 1: Capture real reply shapes, privately.** Run one short ssh session to the seedbox:
  `ssh -o BatchMode=yes -o ControlMaster=no -o ControlPath=none <seedbox> 'timeout 120 python3 -' < capture.py`.
  `capture.py` fetches one results page and one no-results page per site for a public-domain film, plus a
  nonsense query. Save the raw replies to `~/magnet-hub/projects/nfo/fixtures-raw/`, never the repo. If a site
  answers with a challenge, record that and drop it from `SITES` (fail closed).
- [ ] **Step 2: Build the committed fixtures** from the captures. Keep the structure, swap every title for a
  made-up one ("Example Film 2017 2160p UHD BluRay REMUX DV HDR10 TrueHD 7.1 Atmos-GROUP") and every hash for a
  fake one (`"ab" * 20`). `challenge.html` carries `__cf_chl_` and "Just a moment".
- [ ] **Step 3: Write failing tests** (localhost HTTP server serving the fixtures):
```python
def test_each_site_parser_reads_name_hash_seeders_size(self):  # per site: 2 rows, hash 40-hex lowercase
def test_no_results_page_is_empty_not_error(self):           # error == "" and results == []
def test_challenge_page_stops_site_and_reports_error(self):   # error "challenge" for it and every later query to that site
def test_429_stops_site_as_rate_limited(self):
def test_unparseable_reply_is_error_not_empty(self):          # blank.html / HTML on a JSON site -> "unrecognised"
def test_queries_to_one_site_are_3s_apart(self):              # fake clock: gaps >= QUERY_GAP_S per site, sites interleaved
def test_apibay_placeholder_row_means_no_results(self):       # apibay's "No results returned" row
```
- [ ] **Step 4: Run** `cd seedbox && PYTHONPATH=. python3 -m unittest tests.test_sites -v`. Expected: FAIL.
- [ ] **Step 5: Implement** `search` with round-robin across sites and per-site `next_ok` times. A reply
  counts only if its parser recognises the shape: rows, or the site's explicit "no results" form. Challenge
  markers checked first: a `cf-mitigated` header, `__cf_chl_`, `challenge-platform`, the title "Just a moment",
  or status 403/503 with any of them. A 429 means rate-limited.
- [ ] **Step 6: Run** the same command. Expected: 7 tests OK.
- [ ] **Step 7: Commit** the worker, `tests/test_sites.py` and `tests/fixtures/*`, message "Seedbox worker: site
  search with pacing, fail closed".

### Task 5: Deploy the worker and a live smoke run (after Task 1 and the owner's go on the Magnet tools)

**Files:** none in the repo; the box gets `<root>/.magnet-worker/magnet_worker.py` and the cron line.

- [ ] **Step 1: Upload** `seedbox/magnet_worker.py` to `/seedbox/downloads/.magnet-worker/` through Magnet (MCP
  `magnet_files_upload_from_mac`, or Files). Create `jobs/` and `results/` there (`magnet_files_mkdir`).
- [ ] **Step 2: Ask the Seedbox chat to install the cron line** from `w4-seedbox.md`. It's their box.
- [ ] **Step 3: Smoke-test the scrape.** Upload a job of 5 infohashes taken from the hub's `known-hashes.tsv`
  (the file stays private; only the job file travels, and it stays on the box). Within 10 min,
  `results/<id>.json` exists, the job is gone, and the 5 hashes' max seeders match the 2026-12-21 spike
  (`known-hashes-scrape.tsv`) within reason.
- [ ] **Step 4: Smoke-test the search.** Upload a search job for the public-domain film from Task 4. Each site
  returns results or a named error, never an empty list for a challenge.
- [ ] **Step 5: Read `worker.log` once** through Files, then remove the smoke results (W4's own files). Report
  to the hub: deployed, runtime per job, thread use (from the Seedbox chat).

### Task 6: Scrape interpretation (`nfo/check.py`, part 1)

Starts once W1 has merged `nfo/types.py` (with N1) and `nfo/constants.py`.

**Files:** Create `nas/automatic/app/automatic/nfo/check.py`, `nas/automatic/tests/test_nfo_check.py`.

**Interfaces:**
- Consumes: `Check` (types.py, with N1's `confirmed`); `ALIVE_MIN_SEEDERS` (constants.py).
- Produces:
  - `interpret(per_tracker: list[dict], at: str) -> Check`, with `method="scrape"`:
    - seeders = the max over `ok` trackers;
    - leechers and completed from that same tracker;
    - `trackers` = count of ok trackers;
    - `confirmed` = count of ok trackers with seeders >= 1.
  - `interpret_qb(rows: list[dict], at: str) -> Check`: from qB's `torrents/trackers` rows, status 2 only,
    -1 read as no answer, `method="qb"`.
  - `is_alive(c: Check) -> bool`: `c.seeders >= ALIVE_MIN_SEEDERS or (c.seeders >= 1 and c.confirmed >= 2)`.
  - `is_zero(c: Check) -> bool`: `c.trackers >= 1 and c.seeders == 0`.
  - `status(checks: list[Check]) -> str`: the newest check with `trackers >= 1` decides, "alive" or
    "no-seeders"; with none, "unchecked".
  - `add_check(checks: list[Check], c: Check) -> list[Check]`: newest first, at most 8.

- [ ] **Step 1: Write failing tests:**
```python
def test_scrape_interpretation_lone_one_not_alive(self):
    c = interpret([pt(1), pt(0), pt(0)], AT)
    self.assertFalse(is_alive(c)); self.assertFalse(is_zero(c)); self.assertEqual(status([c]), "no-seeders")
def test_one_confirmed_on_second_tracker_is_alive(self):   # [pt(1), pt(1), pt(0)] -> alive, confirmed 2
def test_dead_only_when_every_answering_tracker_says_zero(self):
    self.assertTrue(is_zero(interpret([pt(0), pt(0), nok()], AT)))
    self.assertFalse(is_zero(interpret([pt(0), pt(3)], AT)))
def test_no_answer_is_unchecked_not_dead(self):             # all nok -> trackers 0, not zero, status "unchecked"
def test_counts_come_from_the_best_tracker(self):            # leechers/completed of the max-seeders tracker
def test_qb_rows_skip_disabled_and_minus_one(self):
def test_add_check_keeps_newest_eight(self):
```
- [ ] **Step 2: Run** `cd nas/automatic && PYTHONPATH=app:tests python3 -m unittest test_nfo_check -v`.
  Expected: FAIL.
- [ ] **Step 3: Implement** the six functions.
- [ ] **Step 4: Run** the same command. Expected: 7 tests OK.
- [ ] **Step 5: Commit** `check.py` and `test_nfo_check.py`, message "nfo: scrape interpretation".

### Task 7: Weekly schedule, scrape jobs and abandonment (`nfo/check.py`, part 2)

**Files:** Modify `nfo/check.py`, `tests/test_nfo_check.py`.

**Interfaces:**
- Consumes: Task 6's `Check` helpers (`is_zero`, `add_check`); the I5 constants.
- Produces:
  - `due(link: dict, now: datetime) -> bool`, where link is
    `{"status", "last_check": iso|"", "abandoned": None | {"reason", "since", "recheck_until"}}`:
    - never checked: due;
    - active: due when `CHECK_EVERY_DAYS` days have passed;
    - abandoned "dead-a-month": due every `RECHECK_EVERY_DAYS = 30` days while `now < recheck_until`;
    - any other reason: never due.
  - `scrape_jobs(links: list[dict], make_id) -> list[dict]`: I4 scrape jobs of at most
    `SCRAPE_JOB_MAX = 2000` items, `trackers` = the link's own; the worker adds the defaults.
  - `zero_streak(checks) -> int`: consecutive `is_zero` from the newest, skipping checks with `trackers == 0`.
  - `needs_metadata_check(checks) -> bool`: `zero_streak >= DEAD_CHECKS`.
  - `metadata_verdict(files: list[tuple[str, int]] | None, nas_size: int | None, covers: list[str]) -> str`:
    - `None` (no metadata within `METADATA_TIMEOUT_S`) gives "dead";
    - a movie is "ok" when its largest video file is within `SIZE_TOLERANCE = 0.15` of `nas_size`, else
      "wrong";
    - a pack is "ok" when every key in `covers` appears among its video files' SxxEyy keys, else "wrong".
  - `abandon(checks, verdict: str, now) -> tuple[str, str] | None`:
    - `("dead-a-month", iso(now + RECHECK_MONTHS calendar months))` when `needs_metadata_check` and the
      verdict is "dead";
    - `("wrong", "")` when the verdict is "wrong";
    - otherwise None.
  - `revived(checks_since: list[Check]) -> bool`: the two newest answered checks both have seeders >=
    `REVIVE_SEEDERS`.

- [ ] **Step 1: Write failing tests:**
```python
def test_new_link_is_due_at_once(self):
def test_active_link_due_after_seven_days(self):          # 6 days 23 h -> False; 7 days -> True
def test_dead_link_rechecked_monthly_for_six_months(self): # due at +30 d; not due once now >= recheck_until
def test_wrong_and_displaced_are_never_due(self):
def test_zero_streak_skips_no_answer_and_breaks_on_lone_one(self):  # [0, nok, 0, 0, 1, 0] -> 3
def test_four_zero_weeks_need_metadata_check(self):
def test_dead_a_month_needs_failed_metadata_too(self):    # 4 zeros + verdict "ok" -> None
def test_metadata_wrong_abandons_at_once(self):
def test_recheck_until_is_six_calendar_months(self):       # 2026-08-31 -> 2027-02-28
def test_revived_after_two_checks_of_two_seeders(self):    # [2, 2] True; [2, 1] False; [2, nok, 2] True
def test_scrape_jobs_split_at_2000(self):
def test_pack_missing_a_covered_episode_is_wrong(self):
```
- [ ] **Step 2: Run** `... unittest test_nfo_check -v`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: 19 tests OK.
- [ ] **Step 5: Commit** `check.py` and `test_nfo_check.py`, message "nfo: weekly check schedule and
  abandonment".

### Task 8: `apply_result`, the one call W1 makes per scraped link

**Files:** Modify `nfo/check.py`, `tests/test_nfo_check.py`.

**Interfaces:**
- Produces: `apply_result(link: dict, c: Check, now) -> dict`, which returns the updated
  `{"checks", "status", "needs_metadata": bool, "revive": bool}`.
  - `needs_metadata` is set when `needs_metadata_check` turns true for an active link.
  - `revive` is set when an abandoned dead link meets `revived`.
  - W1 persists the result and recomputes the score with `score_movie` / `score_show`. W1 queues a search
    (Task 12) when the score is below `LOW_SCORE`.

- [ ] **Step 1: Failing tests:** `test_apply_result_appends_and_restatuses`,
  `test_apply_result_flags_metadata_on_fourth_zero`, `test_apply_result_revives_abandoned_dead_link`.
- [ ] **Step 2: Run.** Expected: FAIL. **Step 3: Implement.** **Step 4: Run.** Expected: 22 tests OK.
- [ ] **Step 5: Commit**, message "nfo: apply a scrape result to a link".

### Task 9: Scores (`nfo/score.py`)

Starts after Task 6 (it uses `is_alive`).

**Files:** Create `nas/automatic/app/automatic/nfo/score.py`, `nas/automatic/tests/test_nfo_score.py`.

**Interfaces:**
- Consumes: `Check`, `ScoredLink` (types.py).
- Produces (I2, exact):
  - `link_odds(checks: list[Check], trackers_answering: int, page_alive: bool | None) -> float`;
  - `redownload(units: list[str], links: list[ScoredLink], seed: str) -> int`;
  - `dep_key(group: str | None, size: int | None, infohash: str) -> str`: `"g:" + group.lower()`, else
    `"s:" + str(size)`, else `"h:" + infohash`;
  - `score_movie(versions: list[dict], links: list[dict], seed: str) -> dict[str, int]`, where a version is
    `{"key", "covered_by": [ids]}` and the reply maps each version key to a score, plus `"summary"` (the
    lowest);
  - `score_show(units: list[dict], links: list[dict], seed: str) -> dict`, where a unit is
    `{"key", "season", "covered_by": [ids]}` and the reply is `{"show": int, "seasons": {n: int}}`.
  Each link dict is `{"id", "checks", "trackers_answering", "page_alive", "group", "size", "infohash"}`, with
  abandoned links already removed by the caller.
- Constants at the top: `ODDS_SCALE = 8`, `TREND_FACTOR = 0.7`, `ONE_TRACKER_FACTOR = 0.85`,
  `PAGE_GONE_FACTOR = 0.9`, `ZERO_ODDS = 0.05`, `MAX_ODDS = 0.99`, `SHARED_FATE_P = 0.5`, `EXACT_MAX_LINKS = 12`,
  `MC_DRAWS = 20000`.

Rules (I2, verbatim values):
- `n` = the newest check's seeders if `check.is_alive` holds for it (Task 6), else 0;
- `base = 1 - exp(-n / 8)`;
- x0.7 when 3+ checks exist and the newest is below half of the oldest among the newest 8;
- x0.85 when `trackers_answering == 1`; x0.9 when `page_alive is False` (None = unknown, no factor);
- `n == 0` gives 0.05; capped at 0.99.

Model for `redownload`:
- Links are grouped by `dep_key`. Each group is "coupled" with probability 0.5: one uniform draw `u` decides
  all of it, and link i is alive iff `u < odds_i`. Otherwise its links are independent.
- Score = P(every unit is covered by an alive link) x 100, rounded.
- 12 or fewer links: exact, summing over all alive-subsets with that mixture.
- More than 12: Monte Carlo with `random.Random(seed)`, 20,000 draws.
- Any unit with no link covering it, or an empty `units`, gives 0.

- [ ] **Step 1: Write failing tests** (Checks built with a helper; `N1` field `confirmed` set):
```python
def test_odds_follow_seeders_on_log_scale(self):     # n=8 -> round(1-exp(-1),4)=0.6321; n=40 -> 0.99 cap check: 1-exp(-5)=0.9933 -> 0.99
def test_zero_or_not_alive_gives_005(self):           # seeders 0 -> 0.05; lone 1 (confirmed 1) -> 0.05
def test_falling_trend_needs_three_checks(self):      # [10, 30, 40] newest first -> x0.7; two checks [5, 40] -> no factor
def test_one_tracker_and_page_gone_factors(self):    # n=8, trackers 1, page False -> 0.6321*0.85*0.9
def test_uncovered_unit_gives_zero(self):
def test_single_link_score_is_its_odds(self):         # odds 0.6321 -> 63
def test_shared_group_scores_lower_than_independent(self):  # 5 links odds 0.5, same group vs 5 groups: same (73) < independent (97)
def test_exact_and_monte_carlo_agree_within_one_point(self): # 12 links scored both ways
def test_monte_carlo_is_stable_for_a_seed(self):      # 14 links, same seed twice -> equal; other seed -> may differ
def test_show_score_is_every_episode_and_seasons_are_split(self):
def test_movie_summary_is_lowest_version(self):
```
- [ ] **Step 2: Run** `cd nas/automatic && PYTHONPATH=app:tests python3 -m unittest test_nfo_score -v`.
  Expected: FAIL.
- [ ] **Step 3: Implement** per the rules above.
- [ ] **Step 4: Run** the same command. Expected: 11 tests OK.
- [ ] **Step 5: Commit** `score.py` and `test_nfo_score.py`, message "nfo: link odds and re-download score".

### Task 10: The metadata check in `magnet-check` (`MetadataChecker`) and the sorter's reserved category

**Files:**
- Modify: `nfo/check.py`; create `nas/automatic/tests/test_nfo_metadata.py` (uses `tests/fakes.py`'s qB
  stand-ins).
- Modify (W1-owned; tell Automatic first, then commit only these lines):
  - `sorter.py`: add `CHECK = CHECK_CATEGORY` beside `SEEDING`/`HIDDEN` at line 313, and exclude it in
    `_reconcile` (line 825), `_remember_homes` (1353, 1368) and the superseed skip (1387);
  - `tests/test_sorter.py`.

**Interfaces:**
- Consumes: `Torrents.add(urls, category, metadata_only=True)` (torrents.py:80), the qB client's
  `get_json`/`post`, the store's kv `get`/`put`.
- Produces: `MetadataChecker(torrents, qbit, store, clock=time.time)`:
  - `queue(infohash: str, magnet: str, covers: list[str], nas_size: int | None)`: deduplicated;
    `store` key `nfo.metacheck`;
  - `tick() -> list[dict]`: finished checks as `{infohash, verdict}`, using `metadata_verdict` from Task 7.
  - Values: `AT_ONCE = 3`, `QB_BUSY = 10` (no new check while qB has 10 or more downloading torrents; its
    limit is 12).

Behaviour:
- **Hash already in qB** (any category): read its files in place. It is never added and never deleted.
- **Otherwise:** add with `category=CHECK_CATEGORY` and `metadata_only=True`, not paused (N4). Metadata has
  arrived when `torrents/files?hash=` is non-empty. After `METADATA_TIMEOUT_S` the verdict is "dead".
- **Delete:** with `deleteFiles=true` only when the torrent's category is `magnet-check`, this checker added
  it, and its `downloaded == 0`. Otherwise use `deleteFiles=false`, and the result carries `"left": true` so
  W1 posts an attention item.

- [ ] **Step 1: Failing tests** (`test_nfo_metadata.py`):
```python
def test_metadata_check_never_deletes_existing_torrent(self):  # hash in qB under "Movies": no add, no delete, verdict from its files
def test_check_adds_started_in_magnet_check_with_stop_condition(self):  # posted fields: category magnet-check, stopCondition MetadataReceived, no paused
def test_timeout_gives_dead_and_removes_check_torrent(self):   # fake clock past 300 s
def test_downloaded_bytes_means_keep_files_and_flag(self):     # downloaded > 0 -> deleteFiles false, left True
def test_no_new_checks_while_qb_busy(self):                    # 10 downloading -> nothing added
def test_three_at_once_and_queue_survives_restart(self):       # new checker on same store resumes
```
  And in `tests/test_sorter.py`:
```python
def test_check_category_is_reserved(self):   # qB has "magnet-check": not a custom category, no folder check, no superseed, no parking
def test_sorter_never_touches_worker_folder(self):  # a tick over fake qB + relay: no relay call path contains "/.magnet-worker"
```
- [ ] **Step 2: Run** `cd nas/automatic && PYTHONPATH=app:tests python3 -m unittest test_nfo_metadata
  test_sorter -v`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** `MetadataChecker` and the four sorter exclusions.
- [ ] **Step 4: Run** the whole NAS suite:
  `cd nas/automatic && PYTHONPATH=app:tests python3 -m unittest discover -s tests`. Expected: OK, no
  regressions.
- [ ] **Step 5: Commit** the two W4 files plus `sorter.py` and `test_sorter.py`, message "nfo: metadata check
  in magnet-check; sorter reserves it". Tell Automatic which sorter lines changed.

### Task 11: Hide `magnet-check` on the Mac (pane, category question, bell)

**Files:**
- Modify `macapp/Magnet.swift:224`: `QBApart.categories` gains `QBCheck.category` (= "magnet-check", a new
  `enum QBCheck` beside `QBSeeding`/`QBHidden`). App area: tell it.
- Modify `macapp/TorrentHistory.swift:96-140`: `observe(qb:)` skips torrents whose category is "magnet-check".
- Modify the tests: `tools/tests/history/main.swift`, `tools/tests/newtorrents/main.swift`,
  `tools/tests/qbpane/main.swift`.

- [ ] **Step 1: Failing checks**, in each suite's `check(...)` style:
  - history: `check("a magnet-check torrent never enters the bell", entry(log, "mc") == nil)`;
  - newtorrents: `check("magnet-check is not offered as a category", !NewTorrents.categories(data).contains("magnet-check"))`;
  - qbpane: `check("magnet-check rows are apart like Hidden", QBApart.categories.contains("magnet-check"))`.
- [ ] **Step 2: Run** `bash tools/tests/run.sh > <scratch>/run.log 2>&1` in the background, then read the log.
  Expected: those 3 checks FAIL.
- [ ] **Step 3: Implement** the two edits.
- [ ] **Step 4: Typecheck** from `macapp/` with the README's typecheck command (only the two known `world(name:)`
  warnings), then run the full `run.sh` again. Expected: "ALL SUITES PASS".
- [ ] **Step 5: Commit** the five files, message "Torrents: magnet-check stays out of the pane, question and
  bell". No install from this task; installs are batched with W3's release.

### Task 12: Search (`nfo/search.py`): queries, jobs, candidates, `pick`, backfill order

Starts once W1 has merged `nfo/release.py`, `nfo/match.py`, `nfo/types.py`.

**Files:** Create `nas/automatic/app/automatic/nfo/search.py`, `nas/automatic/tests/test_nfo_search.py`.

**Interfaces:**
- Consumes: `Release`, `parse_release`, `match`, `rank`, `Candidate`; Task 6's `is_alive`.
- Produces:
  - `SITES = ("apibay", "torrents-csv", "limetorrents", "knaben")`.
  - `query_for(target: dict) -> str`:
    - target is `{"kind": "movie"|"season"|"episode", "title", "year", "resolution", "season", "episodes",
      "air_date"}`;
    - movie: `"Title Year Resolution"`, the resolution left out when unknown; season: `"Title S01"`; episode:
      `"Title S01E05"`; daily: `"Title YYYY MM DD"`;
    - normalising: `&` becomes `and`, NFKD with accents dropped, `:'"!?,.()[]{}` become spaces, spaces
      collapsed.
  - `search_jobs(targets: list[dict], make_id) -> list[dict]`: I4 search jobs of at most
    `SEARCH_JOB_MAX = 25` distinct queries, each with `sites=list(SITES)`.
  - `candidates(items: list[dict]) -> list[Candidate]`:
    - takes one query's items (all sites) and merges them by infohash (max seeders, first page);
    - drops rows with no valid hash and converts base32 to hex;
    - a missing magnet is built from the hash, the URL-encoded name and the worker's default trackers.
  - `searched(items) -> bool`: false when every site's item has an `error`, so nothing is recorded and
    `next_search` is not pushed.
  - `@dataclass(frozen=True) class Pick: adds: tuple[tuple[Candidate, str], ...]; displaced: tuple[str, ...]`.
  - `pick(nas: Release, nas_size: int | None, existing: list[dict], cands: list[Candidate], excluded: set[str])
    -> Pick`. Each existing link is `{"id", "infohash", "match", "alive": bool, "candidate": Candidate}`;
    `excluded` holds the infohashes abandoned as wrong or displaced.
  - `next_search(matched: bool, now) -> str`: `""` when matched, else `iso(now + SEARCH_RETRY_DAYS)` with
    `SEARCH_RETRY_DAYS = 30`.
  - `backfill_targets(items: list[dict], now, limit: int) -> list[dict]`:
    - order: movie versions, then seasons, then uncovered episodes; within each, the lowest score and
      never-searched first;
    - skipped: `search.next > now`; versions that already have `MAX_LINKS` alive links and a score >=
      `LOW_SCORE`; versions with `made_from` of unknown source;
    - a version with `made_from` is searched with `parse_release(made_from.release)`;
    - below `LOW_SCORE`, a target is searched again when its last search is at least
      `LOW_SCORE_RESEARCH_DAYS = 7` old.

`pick` rules:
1. Keep candidates whose `match(...)` is not None, that site-report at least `ALIVE_MIN_SEEDERS`, and whose
   hash is neither existing nor excluded.
2. If any existing or candidate match is "exact", drop the "better" ones.
3. Order with `rank`. Fill free slots (`MAX_LINKS` minus existing), taking first the candidates whose group
   isn't held yet, then by rank order.
4. When full, the top remaining candidate displaces the weakest existing link if `rank` puts it first between
   the two. The weakest is the last by `rank`; a not-alive link counts as weaker than any alive one.

- [ ] **Step 1: Failing tests** (made-up names; real `parse_release`/`match`/`rank`):
```python
def test_query_normalises_ampersand_unicode_punctuation(self):  # "Ame & Lie: Deja Vu (Cut)" w/ accents -> "Ame and Lie Deja Vu Cut 2017 2160p"
def test_season_and_episode_and_daily_queries(self):
def test_jobs_dedupe_queries_and_cap_25(self):
def test_candidates_merge_sites_by_hash_and_build_magnet(self):
def test_site_error_does_not_count_as_no_match(self):           # all items error -> searched() False
def test_worse_release_is_never_added(self):                     # 1080p candidate for a 2160p DV remux -> no adds
def test_better_dropped_when_exact_exists(self):
def test_fills_to_five_preferring_new_groups(self):
def test_full_list_displaces_weakest_only_when_beaten(self):
def test_excluded_hash_never_returns(self):
def test_backfill_order_movies_seasons_episodes_lowest_first(self):
def test_made_from_version_searches_its_source_release(self):
def test_low_score_target_researched_after_seven_days(self):
```
- [ ] **Step 2: Run** `cd nas/automatic && PYTHONPATH=app:tests python3 -m unittest test_nfo_search -v`.
  Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: 13 tests OK.
- [ ] **Step 5: Commit** `search.py` and `test_nfo_search.py`, message "nfo: search jobs, candidates and pick".

### Task 13: Known links import (after G2)

**Files:**
- Modify `nfo/search.py`, `tests/test_nfo_search.py`: add `attach_known`.
- Create `tools/nfo/import_known.py`, `tools/nfo/tests/test_import_known.py`.

**Interfaces:**
- Produces:
  - `attach_known(row: dict, versions: list[dict]) -> list[tuple[str, str]]`, returning (version id, match).
    Each version is `{"id", "release": Release, "release_name": str, "size", "infohashes": set}`. W1's
    `/v1/nfo/known` handler calls it.
    1. The row's hash is already linked: return nothing.
    2. The row's name equals a version's `release_name` (case-folded): `"exact"`.
    3. Otherwise parse the row's name. Among versions of the same title and year, keep those where `match` is
       not None.
    The row's `nas_path` is only a hint: sorter paths predate the folder move and the renames.
  - `tools/nfo/import_known.py`:
    - `load_rows(path) -> list[dict]` reads the TSV columns `infohash name sources first_seen nas_path
      trackers magnet`;
    - `payload(rows) -> list[dict]` maps them to I3 rows, with `trackers` and `sources` as lists;
    - `main(argv, post=None) -> int`: `import_known.py <tsv> [--dry-run] [--chunk 200]`. Without `post` it
      lazily imports `mcp/magnet_mcp.py`'s `_call` and posts `v1/nfo/known`. That default is for the owner to
      run, or for a run he has allowed; W4 doesn't use it around the deny list.
    - It prints totals only (rows, attached, unmatched), never names or paths.

- [ ] **Step 1: Failing tests:** `test_attach_by_release_name_is_exact`,
  `test_attach_skips_already_linked_hash`, `test_attach_by_parse_needs_match`, `test_stale_nas_path_is_ignored`
  (search); `test_load_and_payload_from_synthetic_tsv`, `test_dry_run_posts_nothing_and_prints_counts_only`,
  `test_chunks_of_200` (tools, a synthetic TSV with made-up names).
- [ ] **Step 2: Run** both suites. Expected: FAIL. **Step 3: Implement.** **Step 4: Run.** Expected: OK.
- [ ] **Step 5: Commit** the four files, message "nfo: known links import".
- [ ] **Step 6 (live, after W1 deploys `/v1/nfo/known`, with the owner's go through the hub):** first
  `python3 tools/nfo/import_known.py ~/magnet-hub/projects/nfo/known-hashes.tsv --dry-run`, then without
  `--dry-run`. Report attached/unmatched counts to the hub; the design expects about 99+ attached.

### Task 14: Visionary masters' source links (after G2 and N2)

**Files:** Create `tools/nfo/import_visionary.py`, `tools/nfo/tests/test_import_visionary.py`.

- [ ] **Step 1: Ask the Visionary chat** (id in the hub README) which file records
  master -> source, read-only, and its format. Masters reuse the source's stem and end " HDR10 DV upscaled" or
  " SDR upscaled". Write the answer in `~/magnet-hub/projects/nfo/w4-visionary.md`.

**Interfaces:**
- Produces:
  - `MASTER_MARKERS = (" HDR10 DV upscaled", " SDR upscaled")`;
  - `source_stem(master_name: str) -> str | None`: the extension and marker removed, or None when there is no
    marker;
  - `pairs(state_path: str | None, masters: list[str]) -> list[tuple[str, str]]` gives (master file name,
    source release name), from Visionary's state when given, else from `source_stem`;
  - `rows(pairs) -> list[dict]` gives N2 rows `{"infohash": "", "name": source, "nas_path": master_name,
    "made_from": {"release": source, "by": "visionary"}, ...}`;
  - `main(argv, post=None) -> int`: `import_visionary.py --masters <list file> [--state <path>] [--dry-run]`.
    It never writes to Visionary's files.

- [ ] **Step 2: Failing tests:** `test_source_stem_strips_each_marker`, `test_non_master_gives_none`,
  `test_state_pairs_win_over_stem`, `test_rows_carry_made_from` (made-up names).
- [ ] **Step 3: Run** `cd tools/nfo && PYTHONPATH=. python3 -m unittest tests.test_import_visionary -v`.
  Expected: FAIL. **Step 4: Implement.** **Step 5: Run.** Expected: 4 tests OK.
- [ ] **Step 6: Commit**, message "nfo: Visionary masters' source links".
- [ ] **Step 7 (live, with the owner's go through the hub):** get the master list from the NAS through Magnet's
  file search (names ending in a
  marker). Dry run first, then post. Masters whose source can't be found stay "source unknown" and get no
  link. Report counts.

### Task 15: First weekly check and score pass, live (after Task 13, with W1 wiring deployed)

The reads below use Magnet tools (Files, the weak list); they wait for the owner's go like Task 5.

- [ ] **Step 1:** Ask Automatic to confirm that the wiring is deployed: scrape jobs every hour for due links,
  `apply_result`, `MetadataChecker.tick`, scores after each result, `backfill_targets` feeding `search_jobs`,
  and pick results written to the .nfo.
- [ ] **Step 2:** After one cycle, compare with the spike: of the attached known links, the alive/dead split
  should be close to 223/19 out of 242. Read 3 movie.nfo and 1 tvshow.nfo through Files: checks newest first,
  status, odds and redownload present.
- [ ] **Step 3:** Read `GET /v1/nfo/weak?below=60` (via the MCP tool once W3 adds it). It should name the
  low-score items and their reasons.
- [ ] **Step 4:** Let the search backfill run one day. Report to the hub: targets searched, matched,
  no-match, site errors per site, and the share left for W5's live queue. The design expects 10-15% of
  movies.

## Execution order

1. Task 1 (gate), with Tasks 2-4 alongside.
2. Task 5 after Task 1.
3. Tasks 6-10 once W1's types and constants are merged (Tasks 6-9 need N1). Task 11 any time.
4. Task 12 once W1's release/match are merged.
5. Task 13 after G2.
6. Task 14 after G2 and N2.
7. Task 15 last.

W5 starts after Task 12's results flow through `pick`.
