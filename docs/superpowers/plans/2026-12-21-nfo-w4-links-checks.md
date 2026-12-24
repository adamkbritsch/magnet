# .nfo W4: links, checks and scores - implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** every movie version and TV season on the NAS gets up to 5 quality-matched magnet links, each checked
weekly from the seedbox. Each version, season and show gets a 0-100 re-download score, and low scores trigger
more searching.

**Architecture:**
- A stdlib worker runs on the seedbox in a screen loop (the owner's choice, Task 1). It reads job files the NAS service drops through the relay,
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
- Deletes on the NAS or the seedbox are permanent and need the owner's yes. The automated deletes here are:
  - a `magnet-check` torrent the metadata check itself added, guarded as in Task 10;
  - Magnet's own scratch files on the seedbox: the worker's result files (the owner, 2026-12-21: "yes, the result
    file deletes are fine") and the job files Magnet created (the hub's ruling the same day: the same kind of file,
    covered by that yes). Task 16's guard: only files Magnet created, only inside `.magnet-worker/`, only job- or
    result-pattern names, and a test that it refuses anything else. No other delete on the box is covered.
- ssh: only the one short command that starts the worker's screen loop (Task 1). Any other ssh route needs the
  owner's OK first.
- Folders (the owner, 2026-12-21, protected vs automated): links, checks and searches cover every library folder,
  `movies-automated` and `tv-automated` included. W4 never adds or removes library files. Visionary masters live
  only in the manual Movies and TV folders.
- Transfers between the Mac, the NAS and the seedbox go through Magnet (the relay / MCP file tools), the worker
  deploy included.
- Magnet's MCP tools are on the deny list in this setup (44 of them as of 2026-12-21). A step that needs one
  (upload, Files reads, posting to the service) waits for the owner's go through the hub. It is never reached
  another way: not the MCP module's `_call`, not curl, not another chat.
- Matching: equal or better on every feature, never worse; exact preferred; "better" marked. `match`/`rank`
  come from W1's `nfo/match.py` and are never re-implemented here.
- Frame rate, in every search (backfill, stand-ins, one-off replacements): the original's class must match. A
  60fps, HFR or interpolated release is never better (the owner, 2026-12-21: "60 fps is a unique feature that
  isn't necessarily better than regular fps"). Stand-in sources are regular frame rate unless the name says the
  original was 60fps. W1 adds the rule to I2's match; W4 relies on it.
- Links: up to 5 per version or season. Alive = 2+ seeders, or 1 confirmed on a second tracker. Low-score
  threshold 60.
- Constants come from `nfo/constants.py` (I5): `MAX_LINKS`, `LOW_SCORE`, `CHECK_EVERY_DAYS`, `DEAD_CHECKS`,
  `METADATA_TIMEOUT_S`, `RECHECK_MONTHS`, `REVIVE_SEEDERS`, `REVIVE_CHECKS`, `ALIVE_MIN_SEEDERS`, `CHECK_CATEGORY`. They are never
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

## The W1 contract (hub ruling and Automatic's surface, 2026-12-21; W1 plan: Hub rulings, Tasks 6 and 11)

W4's modules keep their pure functions and add `run(ctx: NfoContext) -> None` for their queue kinds. They read and
save only through `ctx`; only W1's writer writes .nfo files.
- `ctx.read(target) -> MovieDoc | ShowDoc | None`: read-only; None when the file is absent or unreadable.
- `ctx.enqueue(row) -> bool`, where `row` is a `queue.py` builder's tuple: `link(target, unit, link)`,
  `check(target, infohash, check, status, odds)`, `abandon(target, infohash, reason, since, recheck_until)`,
  `search(target, unit, last, result, next)`. The writer applies them.
- `ctx.store.nfo_links(kind=None, target=None) -> list[dict]`: the writer's index of every live link, keys `target,
  link_id, kind, covers, infohash, uri, name, size, status, odds, checked, since, recheck_until`; reset on every write
  of that .nfo.
- `ctx.store.nfo_items(kind=None) -> list[dict]`: per .nfo `path, kind, redownload, reason`.
- `ctx.store.nfo_check_log(target, link_id, infohash, units: list[str], check: Check) -> None`: the never-pruned check
  log (the owner's yes). Called once per result, beside `enqueue(check(...))`. `nfo_check_history(target, link_id)`
  reads it, oldest first.
- `ctx.store.get/put` for W4's own state under `nfo.check.*`, `nfo.search.*` (the metadata check: `nfo.check.metacheck`).
- `ctx.attention(key, title, detail)`, `ctx.attention_clear(key)`, keys `nfo-*`.
- `ctx.streaming()`, `ctx.clock()`, `ctx.log(msg)`.
- Kinds by module: `check.py` enqueues `check` and `abandon`; `search.py` enqueues `search` and `link`. `score.py` stays
  pure and W1's `derive` calls it (W1 Task 13). `search.live_next(store, site, limit) -> list[dict]` and
  `search.live_result(store, body) -> dict` are W4's; W1 routes `/v1/nfo/live/*` and passes each item's optional `page`
  and the reply's optional `remaining` straight through.
- `Candidate` gains `size_tol: int = 0` (bytes); W1's `rank` treats sizes within it as the same. The worker's site
  results carry `size_tol` (Task 4).
- I5 gains `REVIVE_CHECKS = 2` (Task 7).
- I4 search items gain an optional `imdb` (W1 fills it from Plex guids or Sonarr). EZTV uses it; the other
  sites ignore it (hub ruling on N5).

Open with Automatic (PENDING, asked 2026-12-21; Tasks 8, 10, 12 and 16 assume the proposals):
- P1: `nfo_links` keeps links abandoned as `dead-a-month` while `recheck_until` is in the future (status
  `dead-a-month`, `since`/`recheck_until` set), so the monthly recheck needs no `ctx.read` of every .nfo.
- P2: raw job files on the seedbox: `Relay.upload(path, data: bytes)` (POST `v1/upload?path=`), `Relay.fetch(path,
  limit=4 MiB) -> bytes` (GET `v1/fetch?path=`); `WORKER_ROOT = "/seedbox/downloads/.magnet-worker"` in constants.
- P3: `NfoContext.torrents` (the existing `Torrents`) for the metadata check's add, and `NfoContext.qbit` (the
  existing `QBit`) for its `torrents/info`, `torrents/files` and delete.
- P4: `search.py` also enqueues `abandon(target, infohash, "displaced", since, "")` when `pick` displaces a link.
- P5: `live_next` returns `{"items": [...], "remaining": N}` rather than a bare list, so the reply can carry
  `remaining`.
- P6: when an abandoned `dead-a-month` link revives (Task 8's `revive`), the writer restores it to the live
  links on a `check` row whose status is alive. If W1 wants a separate builder for this, name it.
- P7: the format of `covers` in `nfo_links`. W4 assumes comma-joined unit keys.
- P8: the attention key `nfo-worker-stale` (the hub's ruling), posted and cleared by W4's runners.
- P9 (hub ruling): a `made_from` row on `/v1/nfo/known` with `infohash` "" sets the version's `made_from` and adds
  no link row. The item counts as having no link, so the search backfill treats it like any other.
- P10: `nfo_links` rows also carry `trackers` (a list): most known rows have no magnet, so `uri` alone would
  lose their own trackers.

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
4. A worker run killed mid-job (box restart, `timeout 285`, an overlapping start): no half-written result read, no job lost, no second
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

### Task 1: The seedbox scheduler and box facts (gate, no code) — decided 2026-12-21

**Files:** private notes only: `~/magnet-hub/projects/nfo/w4-seedbox.md`.

- [x] **Step 1: Asked the Seedbox chat** (read-only). Its answers:
  - The box runs cron, but the provider's FAQ bars ssh users from cron jobs, so there is no crontab.
  - The relay's `/seedbox/downloads` is the container's `/downloads`, the same storage qB writes to.
  - `python3` is 3.12, stdlib only.
  - Every process counts against `pids.max = 150` threads. 82-102 are in use, and the cap has been hit twice
    since 11-20.
  - Nothing restarts user processes after a container restart.
- [x] **Step 2: The owner chose the screen loop** ("use the screen loop on the seedbox"), the way the engine
  already runs:
  - a `while true` loop with a 5-minute sleep in a detached screen session, each run wrapped in `timeout 285`;
  - `sleep 300 || break`, so the loop ends instead of spinning when the thread cap makes a fork fail;
  - one short ssh command starts it, and that command refuses to start a second copy. The owner's yes covers
    that one command and nothing else over ssh;
  - no ticket, no crontab. The worker needs only one change for it: it caps the `worker.log` the loop
    appends to (past 1 MiB it keeps the last 256 KiB; the Seedbox chat's ask).

  The command, with the real root only in `w4-seedbox.md`:
  `screen -ls | grep -q '[.]magnet-worker[[:space:]]' && echo 'magnet-worker already running' || screen -dmS magnet-worker sh -c 'while true; do timeout 285 <python3> <root>/.magnet-worker/magnet_worker.py <root>/.magnet-worker >> <root>/.magnet-worker/worker.log 2>&1; sleep 300 || break; done'`
- [x] **Step 3: Restarts.** A box restart stops the loop.
  - Task 16's `nfo-worker-stale` attention item says so after 30 minutes without results.
  - The Seedbox chat has offered to add the worker to its `start-all.sh`, so the same single restart brings it
    back. That waits on the hub's go.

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

### Task 5: Deploy the worker and a live smoke run (after the owner has cleared the Magnet tools)

**Files:** none in the repo. The box gets `<root>/.magnet-worker/magnet_worker.py`, plus `jobs/` and
`results/`, through Magnet's upload only.

- [ ] **Step 1: Wait for the hub's word** that the owner has cleared the blocked tools themselves:
  `magnet_files_upload_from_mac`, `magnet_files_mkdir`, `magnet_files_browse`.
- [ ] **Step 2: Upload** `seedbox/magnet_worker.py` to `/seedbox/downloads/.magnet-worker/` through Magnet.
  Create `jobs/` and `results/` there.
- [ ] **Step 3: Check with the Seedbox chat first:** the thread count right then, and the start command from
  `w4-seedbox.md` (Task 1).
- [ ] **Step 4: Start the loop** with that one short ssh command: the only ssh step the owner's yes covers,
  with nothing held open. Then `screen -ls` (still within that one command) shows `magnet-worker`.
- [ ] **Step 5: Smoke-test the scrape.**
  - Upload a job of 5 infohashes from the hub's `known-hashes.tsv`. The file stays private: only the job file
    travels, and it stays on the box.
  - Within 10 min, `results/<id>.json` exists and the job is gone.
  - The 5 hashes' max seeders match the 2026-12-21 spike (`known-hashes-scrape.tsv`) within reason.
- [ ] **Step 6: Smoke-test the search.**
  - Upload a search job for the public-domain film from Task 4, with every site.
  - Add an EZTV episode query with an IMDb id. This checks EZTV's domain and reply shape, which come from docs,
    not a capture.
  - Each site returns results or a named error, never an empty list for a challenge.
- [ ] **Step 7: Read `worker.log` once** through Files. Leave the smoke results where they are. The owner's
  yes on deletes covers only Task 16's guarded deletes of Magnet's own result and job files; any other delete
  on the box needs its own yes. Report to the hub: deployed, the runtime per job, and thread use from the
  Seedbox chat.

**The owner's yes on result deletes** (2026-12-21, verbatim): "yes, the result file deletes are fine". It
covers the NAS runner deleting worker result files after saving them. The hub ruled the same day that it also
covers the job files Magnet created (a job dropped as stale, and a late result for one). Task 16's guard: only
files Magnet created, only inside `.magnet-worker/` (`jobs/` and `results/`), only job- or result-pattern names,
and a test proving it refuses anything else. It covers no other delete on the box.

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
  - `revived(checks_since: list[Check]) -> bool`: the `REVIVE_CHECKS` newest answered checks all have seeders
    >= `REVIVE_SEEDERS` (I5; `REVIVE_CHECKS = 2`, never a literal 2).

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
  - Task 16's `check.tick(ctx)` saves it: `ctx.store.nfo_check_log(...)` and `ctx.enqueue(check(...))`, with
    `odds` from Task 9's `link_odds`. W1's `derive` recomputes the scores (W1 Task 13), and Task 12's
    `backfill_targets` picks up a score below `LOW_SCORE`.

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

### Task 10: The metadata check in `magnet-check` (`MetadataChecker`)

**Files:**
- Modify: `nfo/check.py`; create `nas/automatic/tests/test_nfo_metadata.py` (uses `tests/fakes.py`'s qB
  stand-ins).
- The sorter's part is in W1 Task 10 (agreed with Automatic 2026-12-21, so `sorter.py` has one writer):
  `CHECK = CHECK_CATEGORY` beside `SEEDING`/`HIDDEN`, excluded in `_reconcile`, the `_home` lookup, the
  per-torrent homes record and the superseed skip, plus W4's two tests in `test_sorter.py` under W4's names
  (`test_check_category_is_reserved`, `test_sorter_never_touches_worker_folder`). Automatic sends the commit.

**Interfaces:**
- Consumes: `Torrents.add(urls, category, metadata_only=True)` (torrents.py:80), the qB client's
  `get_json`/`post`, the store's kv `get`/`put`.
- Produces: `MetadataChecker(torrents, qbit, store, clock=time.time)`:
  - `queue(infohash: str, magnet: str, covers: list[str], nas_size: int | None)`: deduplicated;
    `store` key `nfo.check.metacheck`;
  - `tick() -> list[dict]`: finished checks as `{infohash, verdict}`, using `metadata_verdict` from Task 7.
  - Values: `AT_ONCE = 3`, `QB_BUSY = 10` (no new check while qB has 10 or more downloading torrents; its
    limit is 12).
  - Task 16 builds it from `ctx.torrents` (P3), `ctx.qbit`, `ctx.store` and `ctx.clock`.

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
- [ ] **Step 2: Run** `cd nas/automatic && PYTHONPATH=app:tests python3 -m unittest test_nfo_metadata -v`.
  Expected: the new tests FAIL.
- [ ] **Step 3: Implement** `MetadataChecker`.
- [ ] **Step 4: Run** the whole NAS suite:
  `cd nas/automatic && PYTHONPATH=app:tests python3 -m unittest discover -s tests`. Expected: OK, no
  regressions.
- [ ] **Step 5: Commit** the two W4 files, message "nfo: metadata check in magnet-check".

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
  - `SITES = ("apibay", "torrents-csv", "limetorrents", "knaben", "eztv")`. EZTV (N5) answers only episode
    queries that carry an IMDb id; the worker skips it for anything else.
  - `query_for(target: dict) -> str`:
    - target is `{"kind": "movie"|"season"|"episode", "title", "year", "resolution", "season", "episodes",
      "air_date", "imdb"?}`, where `imdb` comes from W1 (Plex guids or Sonarr, hub ruling 2026-12-21);
    - movie: `"Title Year Resolution"`, the resolution left out when unknown; season: `"Title S01"`; episode:
      `"Title S01E05"`; daily: `"Title YYYY MM DD"`;
    - normalising: `&` becomes `and`, NFKD with accents dropped, `:'"!?,.()[]{}` become spaces, spaces
      collapsed.
  - `search_jobs(targets: list[dict], make_id) -> list[dict]`: I4 search jobs of at most
    `SEARCH_JOB_MAX = 25` distinct queries, each with `sites=list(SITES)` and the target's `imdb` when
    known.
  - `candidates(items: list[dict]) -> list[Candidate]`:
    - takes one query's items (all sites) and merges them by infohash (max seeders, first page);
    - drops rows with no valid hash and converts base32 to hex;
    - a missing magnet is built from the hash, the URL-encoded name and the worker's default trackers;
    - the merged name is the longest one seen (Knaben cuts TPB titles at 64 characters, LimeTorrents' list
      cuts with ".."), and `size_tol` comes from the row the size came from (Task 4; 0 = exact).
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
      `LOW_SCORE`; versions with `made_from` of unknown source (until Task 18: the owner's 2026-12-21 ruling
      gives them a stand-in source link);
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
def test_episode_job_items_carry_the_imdb_id_when_known(self):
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
- [ ] **Step 4: Run.** Expected: 14 tests OK.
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
      run, or for a run the owner has allowed; W4 doesn't use it around the deny list.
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

- [x] **Step 1: Ask the Visionary chat** which file records master -> source, read-only, and its format. Answer
  (private, `~/magnet-hub/projects/nfo/w4-visionary.md`): only its history file, capped at 200 rows. A movie
  row keeps the source's stem; an episode row keeps only the SxxExx key. A master's own name can't give its
  source: Visionary rewrites the codec, resolution and bit depth in it (x264 -> x265, 1080p -> 2160p).

**Interfaces:**
- Produces:
  - `is_master(name) -> bool`: W1's `is_visionary_master` pattern;
  - `pairs(history_path) -> list[tuple[str, str]]` gives (master basename, source stem) from `kind` "movie"
    rows only, the newest row winning for one master. Episode and other rows give none;
  - `rows(pairs) -> list[dict]` gives N2 rows `{"infohash": "", "name": source, "nas_path": master basename,
    "made_from": {"release": source, "by": "visionary"}, "sources": ["visionary"], ...}` (P9);
  - `main(argv, post=None) -> int`: `import_visionary.py --history <path> [--masters <list file>] [--dry-run]`.
    `--masters` only counts the masters with no pair. It never writes to Visionary's files, and prints counts only.

- [x] **Step 2: Failing tests:** `test_is_master_matches_w1s_markers`, `test_movie_rows_pair_master_with_source_stem`,
  `test_episode_and_youtube_rows_give_no_pair`, `test_newest_row_wins_for_the_same_master`,
  `test_rows_carry_made_from`, `test_master_name_alone_never_gives_a_source`,
  `test_dry_run_posts_nothing_and_prints_counts_only` (made-up names).
- [x] **Steps 3-6:** red, implement, 7 tests OK, commit "nfo: Visionary masters' source links".
- [ ] **Step 7 (live, with the owner's go through the hub):** dry run on the history file, then post. Masters
  with no pair are "source unknown". Design rule 6 (no link) is superseded by the owner's 2026-12-21 ruling
  ("sounds good do what's best"): they get a stand-in source link, searched by Task 18. Report counts.

### Task 15: First weekly check and score pass, live (after Task 13, with W1 wiring deployed)

The reads below use Magnet tools (Files, the weak list); they wait for the owner's go like Task 5.

- [ ] **Step 1:** Ask Automatic to confirm the NAS runs W1 Task 13's wiring: the `check` and `search` threads
  started on W4's `run(ctx)` (Task 16), and `derive` scoring from the checks.
- [ ] **Step 2:** After one cycle, compare with the spike: of the attached known links, the alive/dead split
  should be close to 223/19 out of 242. Read 3 movie.nfo and 1 tvshow.nfo through Files: checks newest first,
  status, odds and redownload present.
- [ ] **Step 3:** Read `GET /v1/nfo/weak?below=60` (via the MCP tool once W3 adds it). It should name the
  low-score items and their reasons.
- [ ] **Step 4:** Let the search backfill run one day. Report to the hub: targets searched, matched,
  no-match, site errors per site, and the share left for W5's live queue. The design expects 10-15% of
  movies.

### Task 16: The runners: `check.run(ctx)`, `search.run(ctx)` and the live endpoints' functions

Starts once W1's `NfoContext` (W1 Task 11) and `queue.py` (W1 Task 6) are merged and P1-P5 are agreed. It
consumes Tasks 6-10 and 12. It runs on the NAS and contacts no tracker or site: only the relay (job files)
and qB through `ctx.torrents`/`ctx.qbit`.

**Files:** Modify `nfo/check.py`, `nfo/search.py`. Create `nas/automatic/tests/test_nfo_runners.py`, with a
`FakeCtx`: a dict store with `get/put`, `nfo_links`, `nfo_items`, `nfo_check_log`; a relay holding files in a
dict; and lists recording `enqueue`, `attention` and `log` calls.

**Interfaces:**
- Consumes: the W1 contract above; I4 job and result files under `WORKER_ROOT` (P2); `ctx.relay.upload`,
  `ctx.relay.fetch`, `ctx.relay.call` (`v1/browse`, `v1/rename`, `v1/delete`); `ctx.torrents` (P3).
- Produces:
  - `check.tick(ctx) -> float` and `search.tick(ctx) -> float`, each returning the seconds until its next tick;
  - `check.run(ctx, sleep=time.sleep) -> None` and `search.run(ctx, sleep=time.sleep) -> None`: forever
    `sleep(tick(ctx))`. An exception goes to `ctx.log` and the runner waits `TICK_S`, so it never dies.
  - `search.live_next(store, site: str, limit: int) -> dict`: `{"items": [{"id", "query", "target",
    "min_seeders", "page"?}], "remaining": int}` (P5). It takes the oldest unleased items for that site and
    leases each for `LIVE_LEASE_S`. `page` appears only when an item carries one; nothing fills it yet.
  - `search.live_result(store, body: dict) -> dict`: stores the I3 result under `nfo.search.live_results` for
    the next `search.tick`, and returns `{"queued": 1}`. A late result (its lease ran out, but the item was not
    leased again) is accepted, since those pages may have cost the owner a bot check (hub ruling). The reply is
    `{"error": "unknown id"}` only when the item is gone or leased to another batch; W5 treats that as
    acknowledged and drops it.
  - `delete_result(ctx, key: str, job_id: str) -> bool` (in `check.py`; `search.py` uses it too). The guard
    (the owner's yes, Task 5):
    - it deletes `WORKER_ROOT + "/results/" + job_id + ".json"` only when `job_id` matches
      `[A-Za-z0-9_-]{1,64}`;
    - and only when the job is recorded under the runner's store key `key` with `"saved": true`. The runner sets
      that in the same store write that saves the result;
    - it builds the path itself, never from a browse listing;
    - anything else is refused, logged with `ctx.log`, and returns False.
  - Values: `TICK_S = 3600` (checks), `SEARCH_TICK_S = 300`, `STREAM_WAIT_S = 60`, `JOB_STALE_S = 2 * 86400`, `LIVE_LEASE_S = 1800`,
    `LIVE_SITES = ("1337x",)`, `WORKER_STALE_S = 1800`.
  - Load on trackers: each check tick submits at most one scrape job, so no more than 2000 hashes an hour reach
    trackers from the seedbox's IP (the same IP qB announces from). Each hash is scraped about once a week
    (`CHECK_EVERY_DAYS`).
  - Search jobs contact only the search sites, never trackers (hub ruling and the Seedbox chat, 2026-12-21).
    `search.tick` runs every `SEARCH_TICK_S = 300` and keeps one search job in flight: it submits the next one as
    soon as the last one's result is saved, so the first pass over about 1,700 targets takes hours, not days.
    The worker paces each site (3 s apart) and rests a site that rate-limits or challenges, across runs.

`check.tick`, in order:
1. While `ctx.streaming()`: return `STREAM_WAIT_S` and do nothing else.
2. **Results.** Browse `WORKER_ROOT/results`. Take only files whose id is in `nfo.check.jobs`, and leave every
   other file alone.
   - Each item becomes `interpret(per_tracker, at)`.
   - Then, for each `(target, link_id, units)` waiting on that hash:
     - `apply_result`;
     - `ctx.store.nfo_check_log(...)`;
     - `ctx.enqueue(check(target, infohash, c, status, link_odds(...)))`;
     - when `needs_metadata`, `MetadataChecker.queue(...)` with the link's `uri` as the magnet.
   - Mark the job `saved` in the same store write. Then `delete_result` removes the file, and the id is
     dropped.
   - Each saved result also sets `nfo.worker.last_result` to now. Both runners do this.
3. **Stale jobs.** An id older than `JOB_STALE_S` without a result is dropped, so its links are due again.
   - **Worker health:** when a job has waited longer than `WORKER_STALE_S` and `nfo.worker.last_result` is
     older than `WORKER_STALE_S`, post `ctx.attention("nfo-worker-stale", ...)`. It says no result has come
     back from the seedbox worker for 30 minutes, and a restart there may have stopped its screen loop.
   - Once a result arrives, `attention_clear("nfo-worker-stale")`. The key is P8 below.
4. **Metadata.** For each finished check from `MetadataChecker.tick()`:
   - `abandon(...)` gives the reason and recheck date; enqueue `abandon(target, infohash, reason, since,
     recheck_until)` when it isn't None;
   - `"left": true` posts `ctx.attention("nfo-check-left-<first 8 of hash>", ...)`.
5. **Submit.**
   - Take the links in `ctx.store.nfo_links()` (P1: with `dead-a-month` rows) for which `due` holds and that
     no pending job already has. Each link's trackers are its `uri`'s `tr=` values.
   - `scrape_jobs` builds the jobs, and at most one goes up per tick. It goes up as `jobs/<id>.json.part`
     with `upload`, then `v1/rename` to `<id>.json`, so the worker never reads half a file.
   - Record each job in `nfo.check.jobs` as `{id: {"at", "links": [[target, link_id, infohash, units]]}}`.
6. Return `TICK_S`.

`search.tick`, in order:
1. While streaming: return `STREAM_WAIT_S`.
2. **Results** (jobs in `nfo.search.jobs` as `{id: {"at", "queries": {query: [[target, unit]]}}}`), and the
   live results that `live_result` stored. For each `(target, unit)` of a query:
   - When `searched(items)` is False, nothing is recorded.
   - Otherwise read the doc with `ctx.read(target)`. Take `pick`'s inputs from it: the NAS release, its size,
     the existing links and the excluded hashes. Enqueue one `link(target, unit, link)` for each add, and one
     `abandon(target, infohash, "displaced", now, "")` for each displaced link (P4).
   - Then enqueue `search(target, unit, now, "matched" | "no-match", next_search(...))`.
   - A box search with no match adds one live item for each site in `LIVE_SITES` to `nfo.search.live`.
     A live result then goes through the same steps.
   - Mark the job `saved`, `delete_result` its file, then drop the id (or drop the live result).
3. **Stale jobs**, as in `check.tick`.
4. **Submit.** Read the docs from `ctx.store.nfo_items()`, lowest `redownload` first, until `backfill_targets`
   has `SEARCH_JOB_MAX` targets, and only when no search job is pending. Then `search_jobs` builds one job,
   which goes up like a scrape job.
5. Return `TICK_S`.

- [ ] **Step 1: Failing tests** (`test_nfo_runners.py`, made-up names, `FakeCtx`):
```python
def test_ticks_do_nothing_while_streaming(self):                 # no relay call, no enqueue; returns 60
def test_due_links_go_up_as_part_files_then_renamed(self):       # upload jobs/<id>.json.part, rename to <id>.json, nfo.check.jobs records the links
def test_scrape_result_is_logged_enqueued_and_deleted(self):     # one nfo_check_log + one check row per waiting link; v1/delete of results/<id>.json
def test_result_files_not_ours_are_left_alone(self):             # an unknown results/x.json: no fetch, no delete
def test_stale_job_is_dropped_and_its_links_are_due_again(self):
def test_result_delete_refuses_anything_else(self):              # "../x", "a/b", ".x.json.tmp", an unsaved id, an id not ours: no v1/delete, ctx.log says so
def test_worker_stale_posts_then_clears_attention(self):         # job waiting 31 min, last result 31 min old -> nfo-worker-stale; a result -> cleared
def test_one_scrape_job_per_tick(self):                          # 4500 due links -> one job of 2000 this tick
def test_next_search_job_goes_up_once_the_last_is_saved(self):  # one pending -> none; its result saved -> the next, same tick
def test_dead_verdict_abandons_and_left_posts_attention(self):   # fake MetadataChecker: "dead" -> abandon row; left -> nfo-check-left-*
def test_dead_a_month_link_is_rechecked_monthly(self):           # P1 row: due after 30 days, not before
def test_search_result_adds_links_and_records_the_search(self):
def test_all_sites_failed_records_nothing(self):
def test_displaced_link_is_abandoned_as_displaced(self):         # P4
def test_no_box_match_queues_a_live_item_per_live_site(self):
def test_live_next_leases_and_counts_remaining(self):            # second call within LIVE_LEASE_S gets other items; remaining counts pending
def test_live_result_is_picked_on_the_next_tick(self):
def test_live_result_after_its_lease_ran_out_is_accepted(self):   # not leased again: queued, picked on the next tick
def test_live_result_for_an_item_leased_to_another_batch_is_unknown(self):
def test_live_result_with_unknown_id_is_refused(self):
def test_run_logs_an_exception_and_keeps_going(self):            # tick raises once: ctx.log has it, sleep(TICK_S), next tick runs
```
- [ ] **Step 2: Run** `cd nas/automatic && PYTHONPATH=app:tests python3 -m unittest test_nfo_runners -v`.
  Expected: FAIL.
- [ ] **Step 3: Implement.** **Step 4: Run** it, then the whole NAS suite. Expected: OK, no regressions.
- [ ] **Step 5: Commit** `check.py`, `search.py` and `test_nfo_runners.py` by path, message "nfo: the check
  and search runners".
- [ ] **Step 6:** Before Task 5's deploy, ask the owner through the hub to approve that the runner deletes
  `results/<id>.json` files on the seedbox. It deletes only result files whose ids it uploaded itself. These
  deletes are permanent, like every delete on the box.

**Task 16, after the whole-W4 review (Fable, 2026-12-21; fix pass `c54ec6a`, rulings in the ledger):**
- A saved check or search counts at once (`nfo.check.recent`, `nfo.search.recent`) until W1's index or the
  .nfo shows it, so the next job never re-sends what the writer hasn't applied yet.
- One scrape job in flight; none within the hour after a restart (`nfo.check.last_submit`).
- Results are read up to 64 MiB; a larger one is set aside with a log. Each link and query saves on its own; a
  check already in the log is not logged again; a result that fails twice is set aside; a live result that
  fails goes to the back and is dropped after two tries.
- Unchecked links are never displaced. No match while a site errored retries in a day. One search row per unit
  per tick. Apostrophes are dropped from queries.
- The metadata size rule compares with the link's own recorded size; covers or file names the check can't read
  give "ok"; a check torrent gone from qB is "unknown".
- Live items carry `nfo_target`, the .nfo folder of their first unit (W1's route fills `imdb` from it).
- Stale jobs (the hub's ruling on job files): a job dropped as stale has its job file deleted, and a late result
  for a dropped id is deleted unread, under the guard in Global Constraints. Test:
  `test_stale_job_file_and_late_result_are_deleted_and_nothing_else`. Done: `230e5d1` (`delete_worker_file`
  is the one guard; a delete that keeps failing is given up after 3 tries).

### Task 17: The metadata check when a primary link is first recorded (hub ruling 2026-12-21; W9 needs it)

The approved design (section "Schedule": weekly, and right after a link is first recorded) and the hub's ruling:
when a primary link is first recorded, its torrent's metadata is fetched within the current pacing, checked, and
its file list and sizes are stored, so the link is known to hold that film or those episodes. W9's bring-back
places each file from that list. The design's "unless its size already equals the NAS file's" is dropped: an
offloaded item has no NAS file, and W9 needs the list either way. The fetch is Task 10's `MetadataChecker` (qB on
the seedbox, `magnet-check`, metadata only), so tracker and swarm contact stays on the seedbox.

**Files:** Modify `nas/automatic/app/automatic/nfo/check.py`; tests in `test_nfo_runners.py`, `test_nfo_metadata.py`.

**Interfaces:**
- Produces:
  - `MetadataChecker.tick()` results gain `"files": [[name, size], ...]` when metadata came back;
  - `link_files(store, infohash) -> dict | None`: `{"at", "verdict", "files"}` for a hash checked by metadata,
    stored per hash under `nfo.meta.files.<infohash>` (every finished metadata check, weekly ones included);
  - `primary_links(doc) -> list[Link]`: per movie version or covered unit, the link W1's `rank` puts first among
    the live links that match it (W1 sets no `Link.rank`, so W4 ranks).
- The check tick: a target whose link set in the index changed since the last look (`nfo.meta.seen`, at most
  `META_SCAN_MAX` = 100 targets a tick) is read; each primary link with no stored file list is queued with its
  covers and its own recorded size. "wrong" abandons the link at once (design: "Wrong at once"); "dead" and
  "unknown" do nothing for a new link.

- [x] **Step 1: Failing tests:** `test_a_new_primary_link_gets_a_metadata_check`,
  `test_a_link_that_becomes_primary_is_checked_then`, `test_a_link_with_a_stored_file_list_is_not_checked_again`,
  `test_finished_checks_store_their_file_list`, `test_metadata_results_carry_the_file_list`, plus
  `test_each_season_gets_its_primary_checked` (an offloaded season ranks by .nfo order) (made-up names).
- [x] **Steps 2-4:** red, implement, the NAS suite green, commit `cae1657`. Pacing is the checker's own: 3 at
  once, on the hourly check tick.

### Task 18: Stand-in source search for masters with an unknown source (after Automatic's I1 shape)

The owner's ruling (2026-12-21, "sounds good do what's best"): every Visionary master still gets a link.
- The highest-ranked available release of the same film or episode and edition, at least as good as everything
  the name still says about the original (source, audio, channels, atmos, specials; the group preferred, not
  required). With no bracket in the name: the highest-ranked available release.
- A master's video fields (resolution, codec, HDR, DV, bit depth, fps, scan) are its own, so they never constrain
  the search or the match.
- The .nfo marks these links as a stand-in source (original unknown); the big number counts them, flagged.
- W1 builds the match and the .nfo mark. Automatic's I1 shape (2026-12-22): the link carries
  `match="stand-in"` (KIND_ORDER after source-unverified); the version keeps `made_from` by "visionary" with
  release "". W4 calls `match(..., stand_in=True)` and `rank(..., stand_in=True)` with the master's release from
  `step1.describe(...).release`, never `parse_release` on the full master name (it reads no group).
- Frame rate (hub ruling 2026-12-21): the 60fps class must match, never "better"; stand-ins are regular fps.
  That is W1's match.
- W4 builds the search: `backfill_targets` stops skipping `made_from` with an empty release; the query leaves
  out the master's resolution; `pick` uses W1's stand-in match; the link row carries W1's flag. A season is
  stand-in when every episode on the NAS is such a master; episode masters are also spotted by
  `is_visionary_master`, since W1 sets no `made_from` for them.

- [x] **Step 1:** Automatic's match function name and the I1 flag shape (above).
- [x] **Steps 2-4:** failing tests (`test_master_with_an_unknown_source_is_searched_without_its_resolution`,
  `test_stand_in_pick_with_no_bracket_takes_the_top_ranked_release`,
  `test_stand_in_pick_meets_the_bracket_but_never_the_masters_video`,
  `test_a_master_with_an_unknown_source_gets_a_stand_in_link`, `test_a_season_of_masters_is_matched_as_stand_in`),
  implement, suite green, commit `408eec8`.

### Task 19: The metadata check's safety and pace (hub rulings 2026-12-22) - done

- (a) A hash already in qB, in any category (magnet-check too), is read where it is: nothing added or removed.
- (b) Only a torrent the checker recorded adding is removed (the add goes on record before it is made), and a
  metadata check never deletes with deleteFiles on. Each check has its own folder, `<qB default>/magnet-check/<hash>`,
  with automatic management off.
- (c) Checks stop at metadata (`stopCondition=MetadataReceived`).
- Pace: one check at a time; while checks wait, the runner comes back every 5 minutes (`CHECK_FAST_S = 300`) and
  the next check starts in the tick that finishes one, so 288 a day. Scrape jobs keep their hour. No new check
  while one of the owner's own downloads waits for a qB slot (`queuedDL` outside magnet-check).
- Links that gate an action go first: targets in the store key `nfo.meta.first` (W1 writes it, through an
  authenticated `PUT /v1/nfo/first`; W4 only reads it) are read every tick until checked and queued first.

### Task 20: The worker stays under the seedbox's task cap (hub and Plexify hub, 2026-12-22) - done

- The account's container allows 150 tasks, threads included. Before each job the worker reads its cgroup's
  `pids.current`; above 125 the job waits for a later run. An unreadable count does not block. Each run's log
  line carries the count. The worker is one process, one thread; outside load (bot ssh logins, ssh sessions)
  is why the margin is kept.

### Task 21: Evidence for what release names leave out (the owner's ruling, 2026-12-22)

The owner: "intelligence bug, make it smarter so it knows how to handle this". W1's `match_detail(nas, cand, *,
stand_in=False, cand_name=None, evidence=None) -> (kind, states)` gives each floor attribute stated, evidenced,
inferred or unknown, and `unconfirmed(states)` the unknown ones; an unknown is no longer a refusal: the link is
kept as unconfirmed and ranked lower, and W4 looks for evidence, in this order, stopping when none is unknown:
1. The full name from the torrent's metadata (site titles get cut).
2. The search result's own page, read on the seedbox by the worker, when it carries a description or mediainfo.
   A page behind a bot check is skipped, never solved.
3. The release's own notes: only its text `.nfo` or mediainfo `.txt`, fetched by file priorities (every other
   file 0), so no payload is written beyond the pieces that file sits in. The file is read through the relay,
   then the torrent is removed; deleteFiles is on only when its save path is the check's own folder
   (`magnet-check/<hash>`), which never holds a real download, with a test. One at a time, in Task 19's pace,
   gating links first.
Each finding goes to W1 as `queue.evidence(target, infohash, {"name", "attrs": {attr: {"value", "source":
"metadata-name" | "detail-page" | "nfo-file" | "mediainfo"}}, "at"})` once W1 adds that builder; W4 never builds
the row itself. Waits on W1's `match_detail`, `unconfirmed` and `queue.evidence` on main.

### Task 22: The worker ships as a zipapp until the relay's upload fix (hub and Seedbox chat, 2026-12-22)

Uploads from the Mac to the seedbox fail past about 16 KB (the FTP server drops the TLS 1.3 data connection);
Files fixes it inside Magnet. Until then the worker goes up as `magnet_worker.pyz` (about 11 KB, one
`__main__.py`, built with a fixed timestamp so the same source gives the same bytes):
- check the copy on the box against the built file's sha256 before the first start; record the build commit and
  the sha256 in the private seedbox notes;
- updates go up as `magnet_worker.pyz.new`, are checked, then moved over the old file, so the loop never starts a
  half-written one;
- all state lives under the folder given as its argument; nothing reads or writes relative to `__file__`;
- the loop runs `/usr/bin/python3 <folder>/magnet_worker.pyz <folder>`. Once the fix lands, the plain file returns.

## Related workstreams (2026-12-21)

- **W8, the automated folders and categories** (Automatic leads, with Torrents and Files). Torrents' Mac side is
  on main (`6cb5d8c`): `AutoCategory.automated`, the Settings card, the category question's order. Automatic's
  sorter side places each category only in its own folders; Files has its part. Nothing in W4 changes for it
  beyond the folder rule in Global Constraints.
- **W9, bring-back** (Automatic, with Torrents; Automatic writes the plan): one idempotent service operation turns
  an offloaded item into a real on-NAS folder by grabbing the .nfo's best link. It places files from Task 17's
  file list. Its first test case is prepared privately.

## Execution order

1. Task 1 (gate), with Tasks 2-4 alongside.
2. Task 5 after Task 1.
3. Tasks 6-10 once W1's types and constants are merged (Tasks 6-9 need N1). Task 11 any time.
4. Task 12 once W1's release/match are merged.
5. Task 13 after G2.
6. Task 14 after G2 and N2.
7. Task 16 once W1's `NfoContext` and `queue.py` are merged and P1-P5 are agreed.
8. Task 15 last.
9. Tasks 17 and 18 after Task 16 (done 2026-12-22). Tasks 19 and 20 done 2026-12-22; Task 22 before the first
   start; Task 21 once W1's match_detail is on main.

W5 starts after Task 12's results flow through `pick`.

**Merging (hub ruling, 2026-12-22).** main must never carry `e73f888`, a W1 plan commit with a personal name in
a quote. nfo-w4 holds it through its merges of nfo-w1. When nfo-w4 merges, after W1's squash-merge:
- replay only W4's own commits onto main, e.g. `git rebase --onto origin/main <the nfo-w1 commit last merged>
  <a local copy of nfo-w4>`;
- push the result to main, never over nfo-w4, and with no force-push; then delete nfo-w4;
- `git merge-base --is-ancestor e73f888 origin/main` is false before and after the push.
