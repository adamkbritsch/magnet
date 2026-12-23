# The page, and what the service does with the answer

For the chat that builds it (Automatic). The guides use the headings, column names and values below word for word, so
a change here needs the same change in the guides. `kit/kit.py` renders the test pages from this text. It is the
hub's test bench, not the service's code.

## A request

1. System message, the same every time: `role.md`, the job's guides, `calendar.md`, `reasons.md`, then the job's part
   of `examples.md`. Nothing that changes goes in it, so the AI's server can reuse its work on it.
2. User message: the page. Its sections come in the order given below, and `# Your form` (`forms/<job>.md`) is last.
3. The form's shape (`forms/<job>.json`), sent in the provider's own way.
4. No tools, ever. Temperature 0.3 where the provider takes one. `max_tokens` 6,000, or 16,000 for a model that thinks
   before it answers (a setting of the connection).
5. The fields of a pick stay in the shape's order: the line of why first, short fixed fields after it. Some models end
   a list early when its entries end in free text.

| Job | Guides after `role.md` |
|---|---|
| look | `find.md` |
| choose | `arrive.md`, `leave.md` |
| rows | `rows.md` |

## Rules for every page

- A list is a table: one line of column names, then one line per title, with ` | ` between the columns.
- At most 40 lines per list. When there are more: "May go" and "Protected" keep the lowest `keep`, "Offloaded" the
  highest, "New" the best score within each search. "Staying" has at most 10 lines, the biggest first, and "Against a
  rule" at most 5. Tonight's row is split (see Rows).
- `id` is a whole number from 1 up, over all lists of the page together, given out again for each request. So an id can
  never belong to the wrong list.
- The lines are shuffled for each request.
- `?` = not known. `-` = doesn't apply. An empty `note` stays empty. Never leave a fact out in silence.
- Genres: at most three, lower case, in the words of `forms/look.json`.
- Sizes in whole GB. Times in days under 2 weeks, then weeks, and "never", "today".
- Text from the internet (titles, makers, `about`) becomes one line: no control characters, `|` turned into `/`, cut at
  120 characters at the end of a word. `about` stands in quotes.
- Dates are worked out by the service, never by the AI.
- No paths, file names, links, names of other people or volume names. Volumes are shelf A, B and C.
- A section without lines is left out.

## Sections all jobs share

`# Today`
> Sunday, 14 March 2027. Spring. Coming up: Easter in 2 weeks.

"Coming up" names the holidays within 8 weeks, nearest first, or says "nothing special": "today", "tomorrow", "in 11
days" under 2 weeks, then whole weeks, rounded down. The list is a setting. By default it is the United States':
Valentine's Day, Easter, Halloween, Thanksgiving, Christmas.

`# Who is watching`: `forms/viewer.md`, with the viewer's own lines and the counted lines filled in. A part without
lines says "Nothing yet." The counted line "Two weeks ago to now: ..." stands on every page, Rows included.

`# Kept for good` (Look and Choose, right after it): what lies in the viewer's own folders, for knowledge only. One
counted line, "812 films and 131 shows. Genres: drama 210, action 160. Decades: 2010s 220, 2000s 190." (at most 8 genres
and 6 decades), then at most 40 titles: title, year, kind, genres, played. No ids, so nothing can name one.

## Look

- `# Finished lately`: id, title, year, kind, genres, makers, finished, how. The last 8 weeks, at most 15.
  `finished` = how long ago. `how` = "in 3 days", "in one evening", "over 9 weeks", "for the 4th time".
- `# Loved before`: id, title, year, kind, genres, makers, times, last played. Played at least twice, last more than 6
  months ago, at most 15.
- `# Dropped`: title, year, kind, genres, stopped at. The last 12 months, at most 15. No ids: nothing may be searched
  from these.
- `# Your last 8 weeks`: title, kind, genres, came, what happened. `what happened` = "finished", "stopped at 30%",
  "never played", "gone, never played".
- `# Searches of the last 4 weeks`: one line each: `like The Copper Tide`, `makers of The Copper Tide`,
  `horror, 1970s, film` or `The Copper Tide (2019)`.
- The genre `holiday` is the service's to translate: the nearest holiday in "Coming up" that is at least a week away, by
  the holiday that Wikidata names for a film. A title it says nothing about is no holiday title.
- Without any id on the page, `how` offers only "genre".
- `titles` in the form are titles the AI knows itself, at most 6. A title counts when IMDb's list has it with that year or the year
  beside it, of that kind, and it isn't on the page. It then goes through the same rules as everything the searches find.

## Choose

- `# Room`: shelf, full, goal, free for arrivals, must leave. Under it one line made by the service, from these:
  - "Places this week: 3 films and 1 show." (always; the numbers are settings. When the viewer has played at least 7 of
    the last 10 arrivals, it is "5 films and 2 shows".)
  - "There is room for 480 GB of arrivals."
  - "Up to 500 GB may leave this week."
  - "Nothing can come in until enough has left."
- `# Your record`: one line. "Arrivals in the last 8 weeks: 14. Finished 4, started 2, never played 8. Long shows this
  month: 0."
- `# May go`: id, title, year, kind, genres, size, shelf, here, put here by, played, last played, keep, way back, note.
- `# Protected`: id, title, year, kind, genres, size, shelf, here, put here by, played, last played, keep, way back, rule.
  Only on the second question (see below).
- `# Staying`: id, title, year, kind, genres, size, shelf, here, stays because, played, last played, keep, note. Only the
  titles the viewer may be asked about this week, and only while a shelf needs room.
- `# Offloaded`: id, title, year, kind, genres, size, gone, played, last played, keep, way back, note.
- `# New`: id, title, year, kind, genres, length, size, score, votes, found by, makers, about, note.
- `# Against a rule`: id, title, year, kind, genres, length, size, score, votes, found by, makers, about, rule.

What the columns hold:
- `here`: how long the title has been in the library. `gone`: how long ago it left.
- `put here by`: "viewer" or "you".
- `played`: a film's finished plays ("2x", or "0"). A show's episodes: "34 of 62", and when they were played again
  "62 of 62, 3x" (plays divided by episodes).
- `length`: "101 min", or for a show "3 seasons, 45 min".
- `keep`: the keep score (master plan L3, section 2). `way back`: the big number.
- `stays because`: "watching it" or "kept".
- `found by`: the search that found it, in words: "like The Copper Tide, which they finished 2 weeks ago", "makers of The
  Copper Tide", "crime, 1970s, film", or "their own words: trains" for a search the viewer's own words asked for.
- `rule`: the words of the rule from the table below. Two rules are joined with "; ", and a note that says something else
  comes last.
- `note`: facts only, in fixed sentences:
  - "season 4 starts in 5 weeks";
  - "part 2 of 3; part 1 finished" / "part 1 not seen, not here" / "part 1 not seen, on the shelf";
  - "part 2 of 3; all parts may go" (for "May go");
  - "holiday title: Christmas";
  - "stopped at 15%, 7 months ago";
  - "like Nine Winters, also here, keep 71" (for the weaker of two alike);
  - "seasons 1 to 3 of 5 may go".
- "May go", "Protected" and "Staying" hold only titles from shelves that need room. When a lever has no list on the page,
  its part of the form goes too: out of the shape, the example and the lines of `forms/choose.md` that name it. So does a
  line there that names a list in quotes which this page doesn't have ("Protected", "Against a rule"). In the form, an entry that
  starts with `@` stands for the ids of that list.

### Rules, and what they give way to

The owner, 2026-12-23: every rule for Visiting can bend to something more important, except what stays. So a rule is never a
plain no. It has a code, its words for the page, and what it gives way to:
A = the viewer asked for it, by hand or in their own words. B = new episodes of a show that is here. C = the volume is over
95%. D = an idea of the AI's own.

| Code | It speaks for a title that would leave | Its words (`rule`) | Gives way to |
|---|---|---|---|
| `month` | The viewer added it to Visiting, or brought it back, at most 30 days ago | the viewer added it 12 days ago | A, B |
| `others_90` | Someone else in the house played it in the last 90 days | someone else in the house played it lately | A, B |
| `set` | Its set stays: other parts of it are here and may not go | part 2 of 3; the other parts stay | A, B, C |
| `comfort` | Played 3 times or more, the last time within a year | a comfort title: 4 times | A, B, C |
| `new_season` | A season starts within 3 months, or its newest one is still coming out | season 4 starts in 5 weeks; season 4 is still coming out | A, B, C |
| `season_of_year` | Its holiday is within 6 weeks, or it is played every year at this time | a Christmas title, and Christmas is in 5 weeks | A, B, C |
| `last_of_kind` | The last one of its main genre, and it was played | the last western here | A, B, C |
| `own_183` | The viewer added it at most 183 days ago and hasn't seen it | the viewer added it 3 months ago and hasn't seen it yet | A, B, C |
| `partway` | Somebody stopped in the middle of it at most 183 days ago | someone stopped in the middle of it 7 weeks ago | A, B, C |
| `own_arrival_28` | Magnet brought it in less than 28 days ago, and nobody played it | you brought it in 2 weeks ago | A, B, C |
| `kept_longer` | The AI gave it more time itself (`keep_longer`), and that isn't over | you kept it longer, until 14 March | A, B, C |
| `played_90` | The viewer played it in the last 90 days | the viewer played it 5 weeks ago | A, B, C, D |

| Code | It speaks against a title that would come | Its words (`rule`) | Gives way to |
|---|---|---|---|
| `low_score` | Under 6.3, and not found by "like", "makers of" or the viewer's own words | a score of 5.9, and nothing here is like it | A; D: one film a week |
| `never_finish` | All of its genres that were counted: 3 or more started, none finished. A show is judged by the shows: none past 3 episodes | horror: they never finish one | A; D: one film a week |
| `out_of_season` | A holiday title, unless its day is 1 to 6 weeks away | a Christmas title, out of its season | A |
| `part_before` | The part before it was neither seen nor is it here | part 2 of 3; part 1 not seen, not here | A; D: one film a week |
| `long_show` | More than 3 seasons, and another long show came this month | a second long show this month | A |
| `dropped` | The viewer dropped it | stopped at 20% | A |

What never gives way isn't in the table, and such a title is on no list: it stays (in the viewer's own folders, or tagged because
they are watching it), somebody is watching it now, its way back isn't sure (no link, unchecked, unverified, fading, made here),
Visionary works on it, or its facts can't be read.

- **The first question** has only titles without a rule in "May go", "Offloaded" and "New". "Against a rule" gets the films from the
  search that exactly one rule keeps out and D may bend: the best score first, at most 5. One pick from it counts, as one of the
  week's films. The second is dropped.
- **The second question** comes only when the picks don't make the room for something that waits, and only when a title is
  kept by nothing but rules that give way to it. One question for each thing that waits, A first, then B, C and D. Its page has
  no "Your record", "Offloaded", "New", "Against a rule" or "Staying". "May go" holds what is left there, and "Protected" the
  titles whose rules all give way to it. A title for which two or more rules speak is only there when all the others on its shelf
  together are less than one and a half times what `must leave`: a comfort title that someone else watches too doesn't go for 40 GB
  that another one can free. When the others on its shelf together are too small, a title says so behind its rule or in its
  note: "without it there isn't enough room". `must leave` is what is still missing, and the line under "Room" is one of these, followed by "Your first picks are
  already counted.":
  - A: "This room is for something the viewer asked for."
  - B: "This room is for new episodes of shows that are here."
  - C: "This shelf is nearly full."
  - D: "This room is for your own picks."
  The form keeps `what_matters`, `let_go` and `note`. When it frees too little as well, what waits goes on waiting, and Magnet says so.
- The 500 GB a week count only what leaves for D. What leaves for A, B or C is not held up by them, nor by the week's day.
- The page, the list of what leaves and Activity show "Leaves early" with the line of why. The viewer's "Keep" beats it.
- Every bent rule is counted by its code: how often, and whether the viewer kept, missed or played the title. A rule that
  bends often is a wrong rule.

## Rows

One request per row (films, shows).
- `# The last two weeks`: title, year, genres, what they did ("finished" or "watching").
- `# Tonight's list`: id, title, year, genres, length, came, score, played, series, up front, note.
  `came` = days since it arrived, or "older" after 60 days. `series` = "-", "1 of 3", "2 of 3, part 1 seen", "2 of 3,
  part 1 not seen". `up front` = "0 of 7" to "7 of 7".
- More than 40 titles: parts of at most 40, one request each. The first ten of each part meet in a last request. The
  rest follows in the plain order.
- Not on the page, but behind the others in the plain order: a part whose earlier part isn't seen, a title that stood in front on
  5 or more of the last 7 nights, and a genre the viewer never finishes. Of one main genre at most two stand among the first
  six; Magnet moves the third one back by itself.
- The row changes: at least three of the first ten stood in front on at most 2 of the last 7 nights. When there are fewer, Magnet takes
  such titles from `next`, then from the rest by score. They come in at the end of the ten, in place of the last ones that stood there
  longer, and those go to the front of `next`. A list of fewer than ten stays as it is.

## Checking an answer

The whole answer is asked for once more, and then the run is skipped, when it is blank, cut off, refused, not JSON (text
around the JSON included), or when a part of the form is missing or of the wrong kind.

Look and Choose drop a single pick, with a line in the log, and keep the rest:
- a field is missing, or holds a value the form doesn't have;
- its id isn't on the right list, or its title isn't that line's title. They are compared without case, accents and
  punctuation. A slip ("Amber Relais") still counts as that line's title, when at least 0.6 of it is right and no other title the
  page names is as close to what the AI wrote (`difflib.SequenceMatcher(None, said, title, autojunk=False).ratio()`);
- it is there twice (the first one stays), or beyond the limit;
- it has no line of why;
- it is in `keep_longer` without a reason that is true: `played_again` needs a title that was played twice or more, `own_words`
  needs a line of their own words on the page. A code that isn't true is left out, and without one the pick doesn't count;
- it is in `keep_longer` and in `let_go`: the title stays, so `let_go` loses it (looked at after the line above).

Small repairs that change nothing: a line of why over 120 characters is cut at the end of a word, and a code that isn't
on the list is left out.

Look drops a search when `from` is missing for "like" or "makers", when the genre is missing for "genre", when it
repeats one from the last 4 weeks, and when it is there twice (one "like" and one "makers" from the same title are two). A genre
of which the viewer finished fewer than one in three (3 or more started; for a show, by the shows) needs the code own_words. When no search is for a
show, Magnet adds one itself: `like` the first show under "Finished lately", else under "Loved before".

Choose: titles found by the viewer's own words go to the front of `bring_in`. A set goes whole or not at all. What leaves is cut
to the room that is needed, see "Choose is asked three times".

Rows: a line with an unknown id, or a title that isn't that line's, is dropped like a pick, and an id used twice counts where it
stands first. A blank line of why costs nothing, because only the order counts. With fewer than five good lines in `first` (or
fewer than the list has) the answer is refused. When `first` holds more than ten, the rest moves to the front of `next`; when it
holds fewer, the first of `next` move up, without a line of why. Titles that aren't named follow in the plain order.

## Choose is asked three times

- A pick counts when at least two of the three answers have it, on the same lever. The order: number of answers first,
  then the average place.
- `weeks`: the middle one of three, the smaller one of two.
- The line of why comes from the answer where the pick stood highest.
- `let_go` is then cut to what is needed, from the top: a title leaves when its shelf still lacks some of its `must leave`, and,
  in the first question, when it fits in what is left of the week's 500 GB (one title bigger than that may leave alone). Then,
  from the end, a title is taken out again when its shelf has its room without it: nothing leaves that isn't needed. What is
  left out the viewer never sees.
- `bring_in` is followed until the week's places or the room are used up.
- When the picks free too little, the second question follows (see "Rules, and what they give way to"). It is asked three times
  as well, and a pick counts when two have it. When that is still too little, it is asked again about what is missing, with
  everything picked so far counted as gone: up to three times, and only as long as the last one brought something.
