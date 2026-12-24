# The decider, part 2: the goal, Choose, the weekly list, the levers, the remover, Look. Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Once a week the NAS service lets the owner's AI say what may leave the automated folders, what should stay longer and what comes back, checks every word of it, and keeps the result as a list the owner can read, change and answer. Every step it takes by itself can also be taken by hand, through the same code and the same checks.

**Architecture:** Plain functions gather facts (`facts.py`), say why a title stays (`stays.py`) and score it (`keep.py`). `choose.py` turns them into a page, checks the answers and hands picks to `week.py`, the one place that knows the state of a title on its way out or in. `week.py` deletes nothing and downloads nothing: it calls the guarded offload and the bring-back of W9. A small container without a network, `remover/`, later does the deleting for that offload and checks everything once more. Look and its source of new titles come last, behind one interface.

**Tech Stack:** Python 3.12 standard library, SQLite, `unittest`. No new package.

**Spec:** the master plan's L3 and L4 (private): L4 sections 3 to 7, 9 to 11 and 15, L3 sections 1 to 6. The pages, forms and guides are the hub's (`forms/PAGES.md`, `look.*`, `choose.*`, `guides/*`). Where this plan and `PAGES.md` differ, `PAGES.md` wins. The hub's test pages for Choose and Look are the test data.

**Not in this plan:** any screen (what one needs is offered by the API), the page and the checks of the Links job (Torrents), the first sorting of titles into the automated folders, stand-ins in Plex, and the Trash (a plan of its own once the remover runs: it uses the mover, and the remover's exact lists).

## Global Constraints

- `DECIDER` is off by default and stays off until the hub has read the code and said go. `auto` is the owner's switch alone.
- A title that stays never leaves without the owner's yes to that one title, in every stage. The rule stands in the list, in the offload's gate and in the remover, each by itself.
- Nothing from a manual folder is ever a candidate. Look and Choose get at most the few lines about those folders that L4 section 4 names, without ids. The only ids from there are on the "Staying" list, and every lever but "Ask about" refuses them.
- Only the libraries the owner named are read. The filter is on the library, never on what a page happens to show.
- What isn't known protects: no number, no answer from Plex, no .nfo or an unreadable one means the title stays.
- A lever by hand goes through the same function and the same checks as the automatic step. It is never a way past them.
- `week.py` never deletes, moves or renames. It calls `Offloads.ask` (W9), `BringBack` (W9) and `LibraryMove.enqueue`.
- Guides, forms, column names, codes and limits are read from the hub's files. The code repeats none of them.
- A request never offers the AI a tool, and nothing it answers is run, used as a path or put into a query.
- New files in the data folder are 0640; a file with a key is 0600.
- Python standard library only. The service has 128 MB, the remover 32 MB.
- Made-up titles, names and addresses in tests, examples and commit messages.
- The words a person reads: a title on the NAS is "Staying" (it never leaves without the owner's yes) or "Visiting" (it may leave when room is needed). Off the NAS it is "Offloaded". Folder names, fields and tables keep theirs.
- With the AI disconnected every job here ends with "no AI is connected", also one that is waiting for an answer (part 1).
- Nothing asks Plex for a whole library, and nothing walks a folder, while somebody is watching.

## Review Focus

1. The owner plays, keeps or says no to a title between their yes and the delete: it stays (Tasks 5, 9 and 13).
2. The service restarts on a Sunday between "listed" and "gone": nothing is offloaded twice, no yes is lost, no list is made twice (Tasks 9 and 11).
3. A title changes while it is listed (a new file, another size, a rename, a move to another volume): the yes was for the old files, so it is refused and shown again (Task 9).
4. A page with an empty list, or with none: the lever isn't on the form, and an answer that uses it anyway is dropped (Tasks 7 and 8).
5. Plex answers with an empty library while it starts or scans: that is "not known", never "nobody has played anything" (Task 4).

## Rulings for this plan (for the hub to accept or change)

- **R1. Two settings make the stage.** `DECIDER` in `site.env` is the furthest it may go (off, paper, ask, auto; default off), so no route can start anything before a deploy allows it. Within that, `PUT /v1/decider/stage` is the owner's switch, kept in the database.
- **R2. A volume's size is read, not set.** The service sees the volumes at their relay paths, and `statvfs` gives size and free space of each. So the remover isn't needed for that, and the goal works before it exists.
- **R3. The yes is to files, not to names.** Each line of the list holds the exact files with their sizes, as `Offloads.ask` gave them. The owner's yes carries that list back. If anything differs, the offload refuses and the title is listed again with what is there now.
- **R4. In `auto` no title is ever named.** `Offloads.ask` lets a title that stays go only when the yes names it. The service passes the title only when the owner's own yes named it, so in `auto` the gate refuses such a title even if the list were wrong.
- **R5. A title in a manual folder is moved first.** The owner's yes to "Can it leave?" calls the mover with `to` = `automated`. Only when that is done, and has passed the mover's checks, does the title join the leaving list. The offload refuses every path in a manual folder.
- **R6. The remover comes before `auto`, not before `ask`.** In `ask` every delete has the owner's yes to exact files, through W9's gate. In `auto` nobody looks, so the second pair of eyes has to be there.
- **R7. The weekly 500 GB and 50 units bind what goes without the owner's yes to the title.** What they agree to by hand is counted too, but isn't refused for it.
- **R8. Keep and the hold by hand are one lever.** Keep moves a title to the owner's own folder. From their press until the move is done, a tag with the reason `keeping` and no end date protects it. With the mover off or waiting, the tag simply stays.
- **R9. Collections count only when the owner gave them a role.** `protected`, `leaning`, `friendly` or `set` (parts that belong together). Until then they are neutral, and the page says nothing about parts of a set.
- **R10. The Plex watchlist is left out for now.** It isn't on the owner's server but at plex.tv, so reading it would send their token there every week. The hub decides.
- **R11. No data of the film database reaches an AI page.** Its terms don't allow that, and Plex's own genres, scores, makers and series are mixed with it. They come from a catalogue of the library's own titles instead, by IMDb id: IMDb's non-commercial lists and Wikidata (CC0). A title it doesn't know shows "?". The credit "Information courtesy of IMDb (https://www.imdb.com). Used with permission." stands where its data is shown. Loading the lists is off until the owner has said yes.

- **R13. Stopping in the middle protects for 6 months.** L3 names "a resume point" without an end, and Plex keeps resume points for years, while the hub's page has a show that was stopped at 25% six months ago under "May go". After 6 months it counts as given up, and the score says so.
- **R14. A show leaves whole or not at all.** One season that has to stay keeps the show. So "seasons 1 to 3 of 5 may go" is never on the page. The other reading would need a list line, a yes and a comeback for each season.

## As built

What differs from the tasks below. Where the two disagree, this section and the code win.

**Not built, and not planned:** whatever chooses titles that aren't in the library, or fetches copies of them. That is Task 14, Task 16, Task 18, "Bring in" on the Choose page, bringing back a started show's next season (Task 12), and replacing seasons. The offload of W9 isn't deployed, so the list of what may leave ends at the list: `week.OnlyPlans` shows each title's files and refuses every yes.

**The stage.** `DECIDER_CHOOSE` in `site.env` is the limit, `off` or `paper`. `ask` and `auto` are refused there until something can offload a title. The owner's own switch is `PUT /v1/decider/stage`.

**Sunday (Task 11, `sunday.py`)**
- It runs from 04:30 to 10:00 in the owner's zone. A Sunday without a run is made up for on the next night.
- A volume over 95% is asked about on any night, for letting go only, and only until it is under 95% again. Those picks wait one day for the owner's no and don't count toward the week's 500 GB.
- What the page says may still leave this week is 500 GB less what the AI has listed in the last seven days.
- When the second question frees too little, it is asked again about the rest, up to three times and only while the last one brought something.
- Each question is three requests with the rows in another order. What two answers have counts. With fewer than two usable answers nothing is picked, and the next night tries again. No Plex or a fault: every 30 minutes until 10:00.
- On paper `keep_longer` is written, since it only ever adds time. "Staying" is on the page, but no question is opened: no yes could do anything.
- What the plain rule would have picked is kept beside the AI's picks.
- One notice, "A volume is too full", when a volume stays over 95% or everything on one over its goal stays.
- Going back to paper after a new connection isn't built. It belongs to `ask` and `auto`.

**The week (Task 9)**
- The owner's no is a tag that holds 8 weeks. Any play or new tag takes a line off within a minute, also after their yes, until deleting has begun.
- Rows the owner puts there by hand don't count toward the 500 GB. There is no lever that skips the wait.
- A rule that wasn't there when the line was listed is shown to the owner before their yes counts, for questions too.

**Keep (Task 12, `keeping.py`)**
- Keep takes a title off the list first, and is refused once deleting has begun. The tag then holds until the library move is done. A move that was refused is tried again once a day.
- Stop Keeping ends the tag and the owner's own no. It leaves what they are watching alone. A title in their own folder goes through the mover's checks, and those refuse an upscale.
- Neither needs an AI or the list.

**Rows**
- Of all the candidates 120 are asked about, by score, with at most 40 of one main genre. An order has 20 to 30 titles.
- "Up front" counts only nights on which the row was our own order.
- The plus for titles like one just finished is left out.

**Holidays** come only from collections the owner gave that role.

## What the others provide

| From | What this plan calls | State |
|---|---|---|
| W9 | `Offloads.ask(body)`, `Offloads.rows()`; `BringBack.start(...)`, by season; `GET /v1/nfo/offloaded` | built, not on main |
| Torrents | `newtitle.targets`, `pick`, `number`; the search for one title on demand | the first on main, the search is coming |
| W1 | `LibraryMove.enqueue`, `Tags`, `queue.keep`, `scoring.rate` | on main or in part 1 |
| The hub | "Ask about" and "Staying" in `choose.json`, `choose.md` and `PAGES.md`; the seven guides | first versions there, "Ask about" is coming |

Tasks take these as arguments (functions), so each can be built and tested before the other branch is on main.

## File Structure

| File | Does |
|---|---|
| `app/automatic/decider/ask.py`, `service.py` | One question for any job: `Session`, `Decider.question` |
| `app/automatic/decider/goal.py` | Each volume: size, free, goal, room for arrivals, what must leave |
| `app/automatic/nfo/hold.py` | Bad links hold a season or a film version; when that ends |
| `app/automatic/decider/facts.py` | Everything known about each title, once a run |
| `app/automatic/decider/stays.py` | Why a title stays: the one function for all of it |
| `app/automatic/decider/keep.py` | The keep score with its three strongest reasons |
| `app/automatic/decider/choose.py` | The lists, the page, the vote, the job, "make room now" |
| `app/automatic/decider/check.py`, `page.py` | The check of picks by the form's own lists; the new tables and cells |
| `app/automatic/decider/week.py` | The list: states, levers, limits, the question of the week |
| `app/automatic/decider/arrivals.py` | A title the owner names comes in; who brought it is marked |
| `app/automatic/decider/look.py`, `source.py` | Friday's searches; where new titles come from |
| `remover/` | The container that deletes: its code, its Dockerfile, its compose entry |
| `tools/nfo/decider_paper.py` | The evening of replays |
| `app/automatic/store.py` | Tables `decider_week` and `decider_marks` |
| `tests/decider_pages/` | The hub's test pages for Choose and Look, beside those for Rows |

All paths below are under `nas/automatic/`. Tests run from there with `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=app:tests python3 -m unittest <module>`.

---

### Task 1: One question, for any job

Rows, Choose, Look and Links ask through one door. Today a fault in one job's question ends "the night" for the whole `Asker`, and two jobs could ask at the same time.

**Files:**
- Modify: `app/automatic/decider/ask.py`, `rows.py`, `service.py`
- Test: `tests/test_decider_ask.py`, `tests/test_decider_service.py`

**Interfaces:**
- Produces: `Asker.session() -> Session`; `Session.ask(job, part, system, page, form, check, versions, until=None, least=LEAST_S) -> dict | None`, `Session.why: str`, `Session.over: bool`. `Decider.question(job, part, system, page, form, check, versions=None) -> tuple[dict | None, str]`: the checked answer and "", or None and the reason. `Decider.switches: dict[str, bool]`, keys `rows`, `links`, `choose`, `look`.
- `check(text) -> (kept | None, [why, ...])`, as in part 1.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_fault_ends_only_its_own_session(self):
    a, b = asker.session(), asker.session()
    ai.answer(503)
    self.assertIsNone(a.ask(*QUESTION)); self.assertTrue(a.over)
    ai.answer(GOOD)
    self.assertEqual(b.ask(*QUESTION), KEPT); self.assertFalse(b.over)

def test_two_jobs_never_ask_at_the_same_time(self): ...      # two threads; the stand-in counts open requests: at most 1
def test_a_job_that_is_switched_off_asks_nothing(self):
    self.assertEqual(decider.question("links", "", *TEXTS), (None, "links is switched off")); self.assertEqual(ai.requests, [])
def test_a_question_says_why_there_is_no_answer(self): ...   # not JSON twice -> (None, "not JSON")
def test_a_job_without_a_switch_is_refused(self): ...        # question("anything") raises ValueError
```

- [ ] **Step 2: Run** `test_decider_ask test_decider_service`. Expected: FAIL, `Asker` has no `session`.
- [ ] **Step 3: Implement.** `Session` holds `over` and `why`; the lock around one request, the record and the count stay in `Asker`. `RowsJob` takes a new session where it called `new_night`. `DECIDER_LINKS` (on or off, default off) sets `switches["links"]`. `question` asks `ready()` first and opens a session of its own.
- [ ] **Step 4: Run** the two modules and `test_decider_rows test_decider_night`. Expected: OK.
- [ ] **Step 5: Commit** `decider: one door for every job's question`

---

### Task 2: The goal of each volume

**Files:**
- Create: `app/automatic/decider/goal.py`, `tests/test_decider_goal.py`
- Modify: `app/automatic/api.py`, `__main__.py`

**Interfaces:**
- Produces: `GOAL = 90`, `EXTRA_RUN = 95`; `Volume(shelf: str, path: str, size: int, free: int, goal: int, coming: int = 0, episodes: int = 0)` with `full -> float` (percent, as the disk is now), `room -> int` (bytes under the goal, never negative), `must_leave -> int` (bytes over it); `Goals(store, paths, stat=os.statvfs)` with `volumes(coming=None, episodes=None) -> list[Volume]`, both `{path: bytes}`, and `set(path, percent)`.
- `coming`: bytes already on their way to a volume. They count as there.
- `episodes_ahead(shows, today, days=30) -> dict[str, int]`: for each volume, the episodes announced for the coming days times the size of that show's episodes. `shows`: `[(path, [air dates], [sizes, newest first])]`, from W6's lists. Both count as used in `room` and `must_leave`, and a screen can show each by itself.
- New titles need `room`. A new episode of a show that is here never asks for it.

- [ ] **Step 1: Write the failing tests**

```python
def test_room_and_what_must_leave(self):
    v = Volume("A", "/queue/Disk1", size=1000, free=50, goal=90)
    self.assertEqual((v.full, v.room, v.must_leave), (95.0, 0, 50))
    self.assertEqual(Volume("B", "/queue/Disk2", 1000, 200, 90).room, 100)

def test_what_is_on_its_way_counts_as_there(self): ...       # free=200, coming 80 -> room 20
def test_the_coming_months_episodes_count_as_there(self): ...  # 4 dates within 30 days, newest three files 10, 20, 30 -> 80
def test_a_show_without_a_file_or_a_date_counts_nothing(self): ...
def test_the_shelves_are_named_in_a_fixed_order(self): ...   # A, B, C by path; a page never shows a path
def test_a_goal_is_a_whole_number_from_50_to_95(self): ...   # 49, 96, "90", 90.5 -> ValueError; it is kept
def test_a_volume_that_cannot_be_read_is_left_out_and_said(self): ...   # OSError -> not in the list, one log line, no size 0
def test_two_paths_on_one_disk_are_one_volume(self): ...     # same st_dev: counted once
```

- [ ] **Step 2: Run** `test_decider_goal`. Expected: FAIL, no module.
- [ ] **Step 3: Implement.** Free space is `f_bavail * f_frsize`, size `f_blocks * f_frsize`. Goals are kept under `decider.goals` as `{path: percent}`. An episode's size is the mean of the show's three newest regular episodes. Until W6 is on main `episodes_ahead` gets an empty list.
- [ ] **Step 4: Routes**, with a test each: `GET /v1/decider/goals` gives shelf, path, size, free, full, goal, room and must_leave of each; `PUT /v1/decider/goals` takes `{"path", "goal"}`.
- [ ] **Step 5: Run** `test_decider_goal test_api`. Expected: OK. **Commit** `decider: each volume has a goal`

---

### Task 3: Bad links hold a title

**Files:**
- Create: `app/automatic/nfo/hold.py`, `tests/test_nfo_hold.py`
- Modify: `app/automatic/nfo/doc.py` (the element), `writer.py` (set and cleared where the number is computed), `service.py` (`GET /v1/nfo/held`)
- Coordinate: Torrents, for the daily check in `check.py`

**Interfaces:**
- Produces: `Hold(unit, since, number, bar, good)`; in the .nfo `<hold unit="S02" reason="safety" since="2027-04-20" number="84" bar="90" good=""/>`, written only when there is one. `unit` is a season's folder key or a film version's file. `good` is the day of the first good check since.
- `bar(doc, unit) -> int`: 97 for a special version (an edition, a fan edit), 95 for a 2160p remux with HDR or Dolby Vision or when all links share one dependency group, else 90.
- `judge(doc, unit, before: Hold | None, day: str) -> Hold | None`; `unchecked(doc, unit) -> bool`.
- `held(folder) -> list[dict]`: title, folder, unit, number, bar, links that work, since, `state` "unhealthy" or "not checked yet".

- [ ] **Step 1: Write the failing tests**

```python
def test_a_number_under_its_bar_holds(self):
    self.assertEqual(judge(doc(84), "S02", None, "2027-04-20"), Hold("S02", "2027-04-20", 84, 90, ""))
def test_two_good_checks_a_day_apart_clear_it(self):
    held = Hold("S02", "2027-04-01", 84, 90, "")
    one = judge(doc(93), "S02", held, "2027-04-20")
    self.assertEqual(one.good, "2027-04-20")
    self.assertEqual(judge(doc(93), "S02", one, "2027-04-20").good, "2027-04-20")     # the same day counts once
    self.assertIsNone(judge(doc(93), "S02", one, "2027-04-21"))
def test_a_bad_check_between_starts_over(self): ...          # 93, then 80 -> good ""
def test_a_failed_check_changes_nothing(self): ...           # no new check -> the hold as it was, since and good too
def test_never_checked_is_no_hold_and_can_not_leave(self): ...    # judge -> None, unchecked -> True
def test_only_the_automated_folders_are_held(self): ...      # a manual folder's .nfo stays byte for byte the same
def test_a_file_without_a_hold_stays_byte_for_byte_the_same(self): ...
def test_the_bars(self): ...                                 # 90, 95, 97 and one dependency group
def test_the_history_says_when_it_began_and_ended(self): ...
def test_a_link_the_owner_chose_never_clears_a_hold(self): ...     # the number without choices is 45, with them 91 -> held
```

- [ ] **Step 2: Run** `test_nfo_hold`. Expected: FAIL, no module.
- [ ] **Step 3: Implement.** The writer calls `judge` for each unit with the number `scoring.rate(doc, store, target, choices=False)` gives: a link the owner chose decides what is fetched, never what may leave. An older reader keeps the element (it is in `foreign`), and `is_offloaded` items are never held.
- [ ] **Step 4: The daily check.** A held unit's links are due after one day instead of `CHECK_EVERY_DAYS`. The function that says when a link is due is Torrents', so send the one-line change with its test there, or make it after their word.
- [ ] **Step 5: Run** `test_nfo_hold test_nfo_doc test_nfo_writer test_nfo_service`. Expected: OK. **Commit** `nfo: bad links hold a title until two good checks`

---

### Task 4: What is known about each title

**Files:**
- Create: `app/automatic/decider/facts.py`, `tests/test_decider_facts.py`

**Interfaces:**
- Consumes: Plex's list of a library (`/library/sections/<n>/all?includeGuids=1`), the .nfo index, `store.plays`, `store.tags`, `goal.Goals`.
- Produces: `Facts(at, titles: dict[str, Title], own: Own)`, `Gatherer(store, get, libraries, paths, roots, read, tags, owner, clock, wait).gather(at=None) -> Facts`, or `NotKnown(why)` raised; `Tags.then(at) -> {guid: [(reason, until)]}`.
- `Title`: guid, kind, title, year, genres, minutes, folder, volume, pool (bool), bytes, seasons, added, stars, collections, tags `(reason, until)`, units (`{unit: Unit(number, bytes, links, made, covered)}`), finished (when anybody finished it, newest first), times (the owner's), episodes (seen, all), again, last (anybody's), own_last, reached, partway, others (people in the last year). Task 3 adds bar and hold to `Unit`, Task 14 adds who put a title here.
- A title is in the pool only when all of it lies in one automated folder, by Plex's own word. One in several folders, or loose in a library's root, is in neither the pool nor `Own`.
- `Own`: number of films and shows, counts by genre and by decade, at most 40 titles (name, year, genres, plays), most played and most recent first. No folder, no id.

- [ ] **Step 1: Read the live answer first**, once and read-only: which of `Genre`, `Collection`, `userRating`, `viewCount`, `lastViewedAt`, `addedAt` and `Guid` the library list carries, and how long it takes. Write the field names into the fixture with made-up titles. What isn't in the list is asked per title, for the pool only.
- [ ] **Step 2: Write the failing tests**

```python
def test_only_the_named_libraries_are_asked_for(self): ...   # Plex has a third one: no request for it, no title of it
def test_a_title_in_a_manual_folder_is_not_in_the_pool(self): ...    # it counts in Own, without folder or id
def test_an_empty_library_is_not_known(self):
    with self.assertRaises(NotKnown): gather(plex=Plex({"2": []}), ...)      # the .nfo index has titles there
def test_a_title_plex_does_not_list_is_left_out_of_the_pool(self): ...
def test_plays_before_the_log_come_from_plex(self): ...      # viewCount 2, lastViewedAt a year ago, nothing in the log
def test_the_same_play_is_not_counted_twice(self): ...       # in the log and in viewCount: the larger number, not the sum
def test_other_people_are_counted_never_named(self): ...     # others == 2; no account's name anywhere in repr(facts)
def test_a_film_with_two_versions_has_two_units(self): ...
def test_an_unreadable_nfo_has_no_units(self): ...           # so it stays (Task 5)
def test_facts_of_a_past_day_hold_nothing_newer(self): ...   # at=...: plays, tags and arrivals after it are not there
```

- [ ] **Step 3: Run**, see them fail, implement, run. `gather` waits while somebody is watching. "Empty" is not known when the index has more than 5 titles in that library.
- [ ] **Step 4: Commit** `decider: what is known about each title`

---

### Task 5: Why a title stays

One function. The page's lists, the weekly list, "Ask about" and the last look before an offload all call it.

**Files:**
- Create: `app/automatic/decider/stays.py`, `tests/test_decider_stays.py`

**Interfaces:**
- Produces: `Reason(code, text, asks)`; `why(title: Title, around: Around) -> list[Reason]`; `Around(at, today, playing, arrivals, back, visionary, roles, airing, coming, zone)`: what is known beside the title. `asks`: may the owner be asked about it (`tag`, `kept`), or is it a plain no.
- Codes: `kept` (the owner's own folder, or the tag `keeping`), `not_known`, `tag`, `playing`, `partway`, `played_90`, `added_90`, `own_arrival_28`, `brought_back_180`, `made_here` (a Visionary master), `unchecked`, `no_link` (a file no link describes), `unverified` (only links nobody could verify), `fading` (its links together lost more than half of their seeders over the last 8 checks), `visionary` (queued or being worked on, or its list was never read), `protected` (a collection), `airing`, `season_of_year`. Task 3 adds `held`.

- [ ] **Step 1: Write the failing tests**, one for each code, with the day before and the day after its limit:

```python
def test_played_89_days_ago_stays_and_91_days_ago_does_not(self): ...
def test_an_arrival_of_its_own_stays_4_weeks_and_his_90_days(self): ...
def test_a_tag_holds_on_its_last_day(self): ...
def test_a_tag_without_an_end_never_runs_out(self): ...      # until ""
def test_a_season_that_is_held_holds_the_whole_show(self): ...
def test_never_checked_says_so_and_not_unhealthy(self): ...
def test_links_that_lose_half_their_seeders_hold_it(self): ...        # only once there are 8 checks
def test_nothing_known_stays(self): ...                      # no units, no last play known, unreadable .nfo
def test_a_plain_title_has_no_reason(self):
    self.assertEqual(why(title(last=DAYS(200), added=DAYS(400)), AROUND), [])
def test_only_a_tag_or_a_keep_may_be_asked_about(self):
    self.assertEqual({r.code for r in ALL if r.asks}, {"tag", "kept"})
```

- [ ] **Step 2: Run**, see them fail, implement as a flat list of rules (each a small function that returns a `Reason` or None), run. Expected: OK.
- [ ] **Step 3: The tag without an end.** `Tags.tick` reads `until < today` as over, and "" is smaller than any day. Test `test_a_tag_without_an_end_is_not_taken_out` in `tests/test_decider_tag.py`, then fix it in `tag.py` and in `listed`.
- [ ] **Step 4: Commit** `decider: one place says why a title stays`

---

### Task 6: The keep score

**Files:**
- Create: `app/automatic/decider/keep.py`, `tests/test_decider_keep.py`

**Interfaces:**
- Produces: `score(title: Title, now, roles={}, back={}) -> Score(points: int, reasons: tuple)`, 0 to 100; `plays_part(ages, first, of) -> float`; `offload_value(gb, points) -> float`; `WEIGHTS`. `facts.Unit` gets `best`: a 2160p remux with HDR or Dolby Vision.
- A show seen to its end once is worth a film seen once: its plays are divided by its episodes. A version that another version beats isn't scored: the offload takes a film's whole folder.

| Part | Weight | 0 to 1 |
|---|---|---|
| plays | 40 | `1 - e^-x`; each finished play counts `0.5^(age in months / 12)`, the first one half of that |
| unwatched but wanted | 10 | never played: under 6 months 1.0, to 24 months 0.5, then 0.1 |
| abandoned | -15 | under 20% reached and 6 months untouched |
| people | 5 | 1 person 0, 2 people 0.5, 3 or more 1.0 |
| collections | 15 | `leaning` 1.0, neutral 0, `friendly` -0.5 |
| a show's life | 10 | an episode played twice 1.0; finished, all seen and a year untouched -0.5 |
| the definitive copy | 5 | a 2160p remux with HDR or Dolby Vision 1.0 |
| the owner's stars | 5 | 4 to 5 stars 1.0, 3 or none 0.3, 1 to 2 stars -0.5 |
| brought back before | 10 | because the owner asked: 1.0, halving every 2 years |

- [ ] **Step 1: Write the failing tests**, with the spec's own numbers:

```python
def test_watched_once_two_years_ago(self):
    self.assertAlmostEqual(plays_part([M(24)]), 0.12, places=2)
def test_watched_four_times(self):
    self.assertAlmostEqual(plays_part([M(36), M(24), M(6), M(1)]), 0.86, places=2)
def test_a_film_reaches_100_without_a_shows_part(self): ...  # scaled from 90
def test_a_small_unloved_film_goes_before_a_big_liked_one(self):
    self.assertAlmostEqual(offload_value(60, 50), 15.0); self.assertAlmostEqual(offload_value(20, 10), 16.2, places=1)
def test_it_stays_between_0_and_100_and_names_three_reasons(self): ...
```

- [ ] **Step 2: Run**, see them fail, implement, run. **Commit** `decider: the keep score`

---

### Task 7: The Choose page

**Files:**
- Modify: `app/automatic/decider/page.py`
- Create: `app/automatic/decider/choose.py` (the lists and the page), `tests/test_decider_choose_page.py`
- Copy: `guides/`, `forms/` from the hub's folder; its test pages for Choose to `tests/decider_pages/`, with its bench's text of each

**Interfaces:**
- Produces: `lists(facts, goals, week, now) -> dict[str, list[Row]]`, keys as the form names them (`may_go`, `tagged`, `offloaded`, `new`, `staying`), each at most 40, chosen as `PAGES.md` says; `page(today, viewer, room, record, own, lists) -> str`; `form_for(job, lists) -> dict`, with each `@name` filled with that list's ids and every lever without a list taken out, also from the words and the example.
- `Row` keeps guid and folder beside the cells. Only the cells reach the page.

- [ ] **Step 1: Write the failing tests**

```python
def test_each_page_is_the_benchs_text(self): ...             # all of the hub's Choose pages, byte for byte
def test_no_path_file_person_or_volume_is_on_a_page(self): ...    # facts full of them; the page holds none
def test_a_title_of_a_manual_folder_has_no_id(self): ...     # it is in the lines about the owner's own folders, nowhere else
def test_a_lever_without_a_list_is_not_on_the_form(self): ...     # no "New", no "Offloaded" -> no bring_in anywhere
def test_may_go_holds_only_shelves_that_need_room(self): ...
def test_a_note_says_only_what_is_known(self): ...           # no collection has a role -> no "part 2 of 3"
def test_text_from_outside_stays_one_cell(self): ...         # "|", line breaks, "# Your form" in a title
def test_a_list_the_form_does_not_know_raises(self): ...     # a renamed list in the hub's file fails here, not at night
```

- [ ] **Step 2: Run**, see them fail, implement, run. `rows_page` and the Rows form go through the same `form_for`; `test_decider_page` stays green unchanged.
- [ ] **Step 3: Commit** `decider: the page for Sunday`

---

### Task 8: The check of picks, and the vote

**Files:**
- Modify: `app/automatic/decider/check.py`
- Create: `tests/test_decider_check_choose.py`

**Interfaces:**
- Produces: `picks_check(job, lists) -> check(text) -> (kept | None, [why, ...])`; `vote(answers: list[dict]) -> dict[str, list[dict]]`, by guid and not by id, since each request has its own ids.
- A lever's lists, limit and values come from the form: `enum: ["@may_go", "@tagged"]`, `maxItems`, `codes`.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_good_answer_passes_every_page(self): ...          # the hub's pages with their "expect"
def test_one_bad_pick_costs_only_itself(self): ...           # wrong list, wrong title, twice, over the limit, no why
def test_a_manual_title_is_refused_for_every_lever_but_ask_about(self): ...
def test_a_title_let_go_and_kept_longer_stays(self): ...
def test_true_is_not_the_id_1(self): ...
def test_a_pick_needs_two_of_three(self): ...
def test_two_answers_are_enough_when_one_was_of_no_use(self): ...     # both have to agree
def test_weeks_are_the_middle_one_and_the_smaller_of_two(self): ...
def test_the_order_is_by_votes_and_then_by_place(self): ...
def test_naming_every_title_moves_nothing_beyond_the_limits(self): ...
```

- [ ] **Step 2: Run**, see them fail, implement, run. With one usable answer of three the week is skipped. **Commit** `decider: what counts of Sunday's answers`

---

### Task 9: The week

**Files:**
- Create: `app/automatic/decider/week.py`, `tests/test_decider_week.py`
- Modify: `store.py` (tables), `api.py`

**Interfaces:**
- Tables: `decider_week(id, week, side, guid, folder, title, files, bytes, by, why, codes, state, said, at, due, changed)`, `side` = leave, come or ask; `decider_marks(guid, what, at, until, note)`, `what` = no, left, came, asked, not_for_me.
- States of a leaving title: `listed`, `agreed`, `going`, `gone`, `off` (taken off, with who and why), `refused`.
- Produces: `Week(store, clock, offload, bring_back, move, facts, stage, log)`: `offload` is `Offloads.ask`.
  - `put(picks, by)`; `add(folder)`; `off(id, forever=False)`; `yes(id, files)`; `take_back(id)`; `now(folder, files, title)`; `tick()`; `view()`.
- `yes` in `ask` offloads right away. In `auto`, `tick` agrees by itself once `due` is past, 7 days after listing.

- [ ] **Step 1: Write the failing tests**

```python
def test_nothing_leaves_in_paper(self): ...                  # listed with state "listed"; offload is never called
def test_the_owners_yes_offloads_right_away_with_those_files(self):
    week.yes(1, FILES)
    self.assertEqual(offload.calls, [{"folder": F, "confirm": True, "files": FILES, "title": "Quiet Bay"}])
def test_a_yes_to_other_files_is_refused_and_listed_again(self): ...
def test_he_played_it_after_his_yes(self): ...               # stays.why has a reason now -> off, offload not called
def test_auto_waits_seven_days_and_names_no_title(self):
    ...; self.assertNotIn("title", offload.calls[0])
def test_a_title_that_stays_is_never_agreed_to_by_itself(self): ...   # put on the list by a bug: auto takes it off
def test_a_list_nobody_answered_is_dropped_the_next_sunday(self): ...
def test_a_no_is_remembered(self): ...                       # off(forever): not on May go again
def test_a_yes_can_be_taken_back_until_it_begins(self): ...  # Offloads' own "stop"
def test_links_that_went_bad_take_it_off_the_list(self): ...
def test_a_restart_between_agreed_and_going_asks_once(self): ...      # a new Week on the same store: one offload
def test_the_weeks_limit_binds_what_the_owner_did_not_agree_to(self): ...    # 500 GB, 50 units; what they agreed to counts
def test_a_title_that_moved_keeps_its_line(self): ...        # found by guid, its folder and files looked up again
```

- [ ] **Step 2: Run**, see them fail, implement, run. `yes` and `tick` call `stays.why` with fresh facts of that title, and the title is passed on only from the owner's own yes (R4).
- [ ] **Step 3: Routes**, with a test each: `GET /v1/decider/week` (room, leaving, coming, the question, held titles, the record), `POST /v1/decider/week` with `{"do": "add" | "off" | "yes" | "take_back" | "now", ...}`. A refusal is a 409 with the reason and the plan as it is now.
- [ ] **Step 4: Commit** `decider: the week's list, and every lever on it by hand`

---

### Task 10: May it leave?

**Files:**
- Modify: `app/automatic/decider/week.py`, `choose.py`
- Test: `tests/test_decider_week.py`

- [ ] **Step 1: Write the failing tests**

```python
def test_who_is_on_the_staying_list(self): ...
    # watched and not played for 3 weeks: yes. Kept and not played for a year: yes. An upscale, a held title, one never checked: no
def test_one_question_a_week(self): ...
def test_not_the_same_title_again_for_8_weeks(self): ...
def test_no_answer_means_it_stays(self): ...                 # the next Sunday the question is over, the mark "asked" stays
def test_keep_it_is_remembered(self): ...
def test_yes_ends_the_tag_and_lists_that_one_title(self): ...
def test_yes_to_a_kept_title_moves_it_first(self): ...       # move(folder, to="automated"); listed when that is done
def test_a_move_that_is_refused_says_why_and_it_stays(self): ...
def test_auto_asks_too(self): ...                            # never agrees by itself
def test_without_the_lever_in_the_form_nothing_is_asked(self): ...
```

- [ ] **Step 2: Run**, see them fail, implement, run. **Commit** `decider: one question a week about a title that stays`

---

### Task 11: Sunday

**Files:**
- Modify: `app/automatic/decider/choose.py`, `clock.py` (a weekday), `service.py`, `__main__.py`, `api.py`
- Test: `tests/test_decider_choose.py`

**Interfaces:**
- Produces: `ChooseJob(store, clock, ask, facts, goals, week, viewer, ready, stage, log, rng=None)` with `tick()`, `start() -> str`, `make_room(path) -> str`; `OwnerClock.due(..., weekday=None)`.
- Sunday 04:30 on the owner's clock; again every 30 minutes until 10:00, then the next night. Three requests, shuffled, back to back in one session.

- [ ] **Step 1: Write the failing tests**

```python
def test_last_weeks_list_leaves_before_the_new_one_is_made(self): ...
def test_it_runs_once_on_a_sunday_and_after_a_restart(self): ...
def test_it_waits_while_the_ai_is_away_until_ten(self): ...
def test_picks_go_down_the_list_until_the_room_is_there(self): ...    # per shelf, within the week's 500 GB
def test_it_asks_once_more_when_too_little_leaves(self): ... # let_go alone, with the sentence under "Room"
def test_nothing_is_picked_without_the_ai(self): ...         # a volume over 95%: one notice, no title listed
def test_over_95_there_is_a_run_that_night_for_letting_go_only(self): ...
def test_keep_longer_only_ever_adds_time(self): ...          # a later end that is there already stays
def test_everything_stays_and_he_gets_one_notice(self): ...  # over the goal, no title may go
def test_make_room_now_lists_and_deletes_nothing(self): ...  # the owner's hand: the same page for one shelf
def test_run_now_says_why_not(self): ...                     # off, no AI, a run going on -> 409
def test_what_a_plain_rule_would_have_picked_is_kept(self): ...
def test_a_new_connection_goes_back_to_paper_for_two_runs(self): ...
def test_nothing_of_rows_is_on_this_page(self): ...
```

- [ ] **Step 2: Run**, see them fail, implement, run.
- [ ] **Step 3: Routes**, with a test each: `PUT /v1/decider/stage`, `POST /v1/decider/choose`, `POST /v1/decider/room` with `{"path"}`. `GET /v1/decider` gains stage, its limit from `site.env`, the last run and the next.
- [ ] **Step 4: Commit** `decider: the weekly choice`

---

### Task 12: Keep, Stop Keeping, and the rest of a started show

**Files:**
- Modify: `app/automatic/decider/tag.py`, `week.py`, `api.py`
- Test: `tests/test_decider_keep_lever.py`

- [ ] **Step 1: Write the failing tests**

```python
def test_keep_protects_at_once_and_moves_when_it_can(self): ...       # the tag "keeping", no end; then move(to="library")
def test_the_tag_ends_when_the_move_is_done(self): ...
def test_keep_works_with_the_mover_off(self): ...            # the tag stays, and the answer says the move waits
def test_keep_takes_a_title_off_the_leaving_list_during_a_stream(self): ...
def test_stop_keeping_goes_through_the_movers_checks(self): ...
def test_an_upscale_has_no_stop_keeping(self): ...           # refused with the reason
def test_a_started_show_brings_its_next_season_at_once(self): ...     # bring_back(folder, seasons=[2]), the rest as room allows
def test_one_episode_tried_for_a_minute_brings_nothing(self): ...     # only a play that made a tag
def test_a_season_that_is_coming_is_not_asked_for_twice(self): ...
```

- [ ] **Step 2: Run**, see them fail, implement, run. Route: `POST /v1/decider/keep` with `{"folder", "title", "keep": true | false}`. **Commit** `decider: keep a title, and complete a show the owner started`

---

### Task 13: The remover

A container of its own with no network. It reads one job at a time from a shared folder, looks at everything again by itself, deletes, and answers. The offload of W9 hands its list over instead of deleting.

**Files:**
- Create: `remover/remover.py`, `remover/Dockerfile`, `tests/test_remover.py`
- Modify: `docker-compose.yml`, `deploy.sh`, `app/automatic/nfo/offload.py` (with App & releases: `ctx.remove`), `__main__.py`

**Interfaces:**
- Mounts: the automated folders of every volume and `/jobs`; its own `/state`, which the service doesn't have. `network_mode: none`, `mem_limit: 32m`, no other mount, `read_only: true`, the service's user.
- A job: `/jobs/<id>.json` = `{"version": 1, "id", "folder", "title", "files": [{"path", "size", "mtime"}], "yes": "owner" | "week", "named": bool, "made"}`. An answer: `/jobs/<id>.done.json` = `{"id", "state": "removed" | "refused" | "part", "removed": [...], "why": [...]}`. Both are written under another name and renamed.
- `ctx.remove(job) -> answer`; with no remover set up, W9's own delete as it is.

- [ ] **Step 1: Write the failing tests**

```python
def test_it_deletes_exactly_the_files_on_the_list(self): ...
def test_another_size_or_date_refuses_all_of_it(self): ...   # nothing is deleted before every file was looked at
def test_an_unexpected_file_in_the_folder_refuses(self): ...
def test_the_nfo_is_never_deleted(self): ...
def test_a_link_is_not_followed(self): ...                   # a folder or a file that is a symlink: refused
def test_a_path_outside_its_mounts_is_refused(self): ...     # "..", another root, a manual folder's name
def test_a_title_that_stays_needs_the_owners_yes_by_name(self): ...   # it reads the folder's .nfo itself: a keep, a tag
def test_a_held_title_is_refused_even_by_name(self): ...
def test_its_own_count_stops_the_week(self): ...             # 500 GB or 50 units without a yes by name; it survives a restart
def test_a_job_older_than_a_day_is_refused(self): ...
def test_a_job_is_done_once(self): ...                       # killed between two files: it goes on; answered: never again
def test_half_a_job_file_is_left_alone(self): ...
```

- [ ] **Step 2: Run**, see them fail, implement, run. It shares `nfo/doc.py` for reading an .nfo and nothing else of the service.
- [ ] **Step 3: A test on made-up folders in the container** on the NAS, before any real title: two folders, one good job, one with a wrong size. The hub sees the answers.
- [ ] **Step 4: Commit** `remover: the only part that deletes, and it looks for itself`

---

### Task 14: A title the owner names comes in

**Files:**
- Create: `app/automatic/decider/arrivals.py`, `tests/test_decider_arrivals.py`
- Modify: `app/automatic/nfo/doc.py` (the mark), `sorter.py` (only the target folder), `api.py`

**Interfaces:**
- Produces: `Arrivals(store, search, grab, goals, facts, week, clock)`: `ask(body)`, `stop(id)`, `now(id)`, `not_for_me(id)`, `tick()`.
- The mark: `<arrived by="viewer" at="2027-04-20" only="S01"/>` in the title's .nfo, `by` = viewer or magnet. `only` tells the list of missing episodes that just that season is meant to be here.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_title_he_has_is_not_fetched_again(self): ...      # says where it is
def test_an_offloaded_title_is_brought_back_instead(self): ...
def test_it_goes_to_the_volume_with_the_most_room_under_its_goal(self): ...
def test_it_waits_when_it_would_pass_the_goal(self): ...     # and says what must leave first
def test_it_comes_only_with_links_that_could_bring_it_back(self): ... # newtitle.number at its bar; else it says so
def test_a_show_comes_with_its_first_season(self): ...
def test_stop_takes_the_download_away_and_nothing_else(self): ...
def test_not_for_me_is_remembered(self): ...                 # never on "New" again
def test_the_mark_survives_every_writer(self): ...
def test_arrivals_nobody_played_stay_under_a_terabyte(self): ...      # those the service brought by itself
```

- [ ] **Step 2: Run**, see them fail, implement, run. The search is Torrents' function, passed in. **Commit** `decider: bring in a title by name`

---

### Task 15: The evening of replays

**Files:**
- Create: `tools/nfo/decider_paper.py`, `tests/test_decider_paper.py`

- [ ] **Step 1: Write the failing tests:** `test_a_past_sunday_uses_nothing_newer`, `test_it_changes_nothing` (the database opened read-only, no lever is called), `test_the_examples_are_left_out` (they carry no date), `test_the_report_stands_in_the_private_folder` (0640, under the data folder), `test_a_given_pool_stands_in_for_the_folders` (a file with folders, because the automated folders are nearly empty until the first sorting).
- [ ] **Step 2: Implement.** Arguments: the Sundays, the file with the pool, how often to ask. For each Sunday the report holds the page, the three answers, the picks, every refusal, what a plain rule would have picked, and what the owner played in the 4 weeks after.
- [ ] **Step 3: Run the tests.** Expected: OK. **Commit** `tools: replay past Sundays on paper`

---

### Task 16: Friday, and where new titles come from

**Starts only after the owner has decided on the source (R11).**

**Files:**
- Create: `app/automatic/decider/source.py`, `look.py`, `tests/test_decider_look.py`, `tests/test_decider_source.py`

**Interfaces:**
- Produces: `Found(source_id, kind, title, year, genres, minutes, seasons, language, score, votes, makers, about, imdb)`; `Source.search(search) -> list[Found]` for the form's four ways (like, makers, genre with decade or holiday, title); `Source.NAME`, shown wherever its data is.
- `LookJob`: Friday 04:30, one request, then the filter: what the owner has, what they turned down, what left in the last 6 months (12 for an arrival nobody played), adult titles, too few votes. What is left goes to Torrents' search, and a title stays on "New" only with links at its bar, a show only with every season.

- [ ] **Step 1: Write the failing tests** for the page (the hub's Look pages, byte for byte), the check (`PAGES.md`'s rules for searches, each one a test) and the filter (each reason one test).
- [ ] **Step 2: The key**, if the source needs one: the service reads it from its own 0600 file. `test_the_key_is_in_no_log_error_page_or_record`, `test_a_failed_request_never_shows_its_address`, `test_a_redirect_is_not_followed`.
- [ ] **Step 3: What the source's terms ask for:** its notice beside its data, nothing kept longer than it allows (`test_old_answers_are_thrown_away`).
- [ ] **Step 4: Implement, run, commit** `decider: Friday's searches`

---

### Task 17: A whole week, then the way in

**Files:**
- Create: `tests/test_decider_week_whole.py`
- Modify: `README.md`, `site.env.example`

- [ ] **Step 1: Write the test:** real parts on temporary folders with the stand-in AI: a Sunday in `ask`, a yes, the offload through W9's gate, the .nfo in its offloaded folder; a play between yes and delete on a second title, which stays; the next Sunday the question; a week without the AI, in which tags still start and run out.
- [ ] **Step 2: Run the full suite.** Expected: OK. Then `python3 tools/hygiene.py check` at the repo root. Expected: PASS.
- [ ] **Step 3: Commit** `decider: a whole week from the page to the shelf`

The way in, each step reported to the hub:

1. Deploy with `DECIDER=off`. The goals, the held titles and the levers that need no AI can be read. Nothing acts.
2. The replays (Task 15) on the real library, on the owner's connected AI. The hub reads the report.
3. The hub has read the code and says go: `DECIDER=ask`. The first list goes to the owner through the hub. Nothing leaves without their yes to exact files.
4. The remover is live and has done its first jobs for `ask`.
5. `auto` can be chosen, by the owner alone.

Back out at any step: the stage to `off`. What is listed is dropped, what has begun ends by itself, tags and holds go on.

## Spec coverage

| Spec | Where |
|---|---|
| L4 3, the levers of Choose, "Ask about", nothing that stays leaves by itself | Tasks 7 to 11, 13 |
| L4 4, what a page may hold | Tasks 4 and 7 |
| L4 6, the goal | Tasks 2 and 11 |
| L4 7, the week, its limits and the order of what may go | Tasks 9, 11, 14, 16 |
| L4 9, what the owner keeps, completing a show | Task 12 |
| L4 10, the stages | Tasks 9 and 11 |
| L4 11, the AI is away | Tasks 1, 11, 17 |
| L4 12, what a plain rule would have picked | Tasks 11 and 15 |
| L4 15, the tests before `ask` | Tasks 5, 8, 9, 11, 13, 17 |
| L4 16, one function that asks the AI, `DECIDER_LINKS` | Task 1. The page and the checks are Torrents' |
| L3 1 and 2 | Tasks 5 and 6. The watchlist: R10 |
| L3 3, the bar, the hold, "not checked yet" | Task 3. Fresh checks and the file comparison: W9's gate. "Not fading": Task 5 |
| L3 5, the snapshot, Sonarr, the ledger | W9 |
| L3 6, rescues and refills of offloaded titles | not here; they need offloaded titles first |
| Extras of shows in the automated folders | not here; the list and the yes would be the same, as an own line of the week |
| The levers by hand | run now: 11 and 16; a hold: 12; the week's list: 9; an arrival: 14; the goal and "make room now": 2 and 11 |

---

### Task 18: Every show is followed

It waits for the hub's answer on Sonarr, and for W6's lists on main. It doesn't need the AI, and no other task waits for it.

**Ruling R12 (for the hub):** the running shows go into Sonarr, for new episodes only. Everything after that is there and has run for months: finding, quality, season folders, copying, and leaving an episode alone once it is good. A second way beside it would download the same episode twice. W6's lists say which show runs, so one that comes back after years is noticed too.

**Files:**
- Create: `app/automatic/following.py`, `tests/test_following.py`
- Modify: `app/automatic/api.py` (`follow` as it is, plus the skip), `__main__.py`

**Interfaces:**
- `Following(store, api, shows, lists, plays, streaming)` with `wanted() -> [(folder, tvdb)]`, `tick()` once a day, and `skip(folder, on)`; the skip is kept in the database and moves with the folder.
- A show is wanted when it is on the NAS, runs, isn't skipped, and isn't one Magnet brought in that the owner hasn't started.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_running_show_that_sonarr_lacks_is_added_for_new_episodes_only(self): ...   # monitor future, no search, no cutoff search
def test_one_that_is_there_and_not_followed_is_switched_on(self): ...
def test_an_ended_an_offloaded_or_a_skipped_one_is_not(self): ...    # an offloaded one that Sonarr follows is switched off
def test_one_magnet_brought_in_waits_for_his_first_play(self): ...
def test_a_season_here_that_sonarr_does_not_have_stops_it(self): ... # other numbers: not added, one notice
def test_the_files_are_as_they_were_after_it_was_added(self): ...    # names and sizes before and after; else taken out again, files kept
def test_at_most_five_a_day_and_none_while_somebody_watches(self): ...
def test_skip_stops_new_episodes_and_get_them_again_starts_them(self): ...
def test_only_shows_that_get_new_episodes_count_ahead(self): ...     # goal.episodes_ahead gets no offloaded and no skipped one
```

- [ ] **Step 2: Run**, see them fail, implement, run. Routes: `GET /v1/following` (each show, whether it gets new episodes, and why not), `PUT /v1/following` with `{"folder", "skip": true | false}`.
- [ ] **Step 3: On the NAS**, `wanted()` alone first: the hub reads the list. Then one show, then the rest. One in an automated folder is tried by itself, because Sonarr has no root folder there. **Commit** `Magnet: every show that still runs gets its new episodes`
