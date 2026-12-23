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
- At most 40 lines per list. When there are more: "May go" keeps the lowest `keep`, "Offloaded" the highest, "New" the
  best score within each search, "Tagged" the soonest end. Tonight's row is split (see Rows).
- `id` is a whole number from 1 up, over all lists of the page together, given out again for each request. So an id can
  never belong to the wrong list.
- The lines are shuffled for each request.
- `?` = not known. `-` = doesn't apply. An empty `note` stays empty. Never leave a fact out in silence.
- Genres: at most three, lower case, in the words of `forms/look.json`.
- Sizes in whole GB. Times in days under 2 weeks, then weeks, and "never", "today".
- Text from the internet (titles, makers, `about`) becomes one line: no control characters, `|` turned into `/`, cut at
  140 characters at the end of a word. `about` stands in quotes.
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
lines says "Nothing yet."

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
  the film database's keywords.
- Without any id on the page, `how` offers only "genre" and "title".

## Choose

- `# Room`: shelf, full, goal, free for arrivals, must leave. Under it one line made by the service, from these:
  - "Places this week: 3 films and 1 show." (always; the numbers are settings)
  - "There is room for 480 GB of arrivals."
  - "Up to 500 GB may leave this week."
  - "Nothing can come in until enough has left."
- `# Your record`: one line. "Arrivals in the last 8 weeks: 14. Finished 4, started 2, never played 8. Long shows this
  month: 0."
- `# May go`: id, title, year, kind, genres, size, shelf, here, put here by, played, last played, others, keep, way
  back, note.
- `# Tagged`: id, title, year, kind, genres, tag ends, tagged because, played, last played, note.
- `# Offloaded`: id, title, year, kind, genres, size, gone, played, last played, keep, way back, note.
- `# New`: id, title, year, kind, genres, length, size, score, votes, found by, makers, about, note.

What the columns hold:
- `here`: how long the title has been in the library. `gone`: how long ago it left.
- `put here by`: "viewer" or "you".
- `played`: a film's finished plays ("2x", or "0"). A show's episodes: "34 of 62", and when they were played again
  "62 of 62, 3x" (plays divided by episodes).
- `length`: "101 min", or for a show "3 seasons, 45 min".
- `others`: how many other people played it in the last year.
- `keep`: the keep score (master plan L3, section 2). `way back`: the big number.
- `found by`: the search that found it, in words: "like The Copper Tide, which they finished 2 weeks ago".
- `note`: facts only, in fixed sentences:
  - "season 4 starts in 5 weeks";
  - "part 2 of 3; part 1 finished" / "part 1 not seen, not here" / "part 1 not seen, on the shelf";
  - "part 2 of 3; the other parts stay" / "part 2 of 3; all parts may go" (for "May go");
  - "the last western here";
  - "holiday title: Christmas";
  - "stopped at 15%, 7 months ago";
  - "like Nine Winters, also here, keep 71" (for the weaker of two alike);
  - "seasons 1 to 3 of 5 may go".
- "May go" holds only titles from shelves that need room. When a lever has no list on the page, its part of the form goes
  too: out of the shape, the example and the lines of `forms/choose.md` that name it. In the form, an entry that starts with `@` stands for the ids of that list.

## Rows

One request per row (films, shows).
- `# The last two weeks`: title, year, genres, what they did ("finished" or "watching").
- `# Tonight's list`: id, title, year, genres, length, came, score, played, series, up front, note.
  `came` = days since it arrived, or "older" after 60 days. `series` = "-", "1 of 3", "2 of 3, part 1 seen", "2 of 3,
  part 1 not seen". `up front` = "0 of 7" to "7 of 7".
- More than 40 titles: parts of at most 40, one request each. The first ten of each part meet in a last request. The
  rest follows in the plain order.

## Checking an answer

The whole answer is asked for once more, and then the run is skipped, when it is blank, cut off, refused, not JSON (text
around the JSON included), or when a part of the form is missing or of the wrong kind.

Look and Choose drop a single pick, with a line in the log, and keep the rest:
- a field is missing, or holds a value the form doesn't have;
- its id isn't on the right list, or its title isn't that line's title (compared without case, accents and
  punctuation);
- it is there twice (the first one stays), or beyond the limit;
- it has no line of why;
- it is in `let_go` and in `keep_longer`: the title stays, so `let_go` loses it.

Small repairs that change nothing: a line of why over 120 characters is cut at the end of a word, and a code that isn't
on the list is left out.

Look drops a search when `from` is missing for "like" or "makers", when the genre is missing for "genre", when it
repeats one from the last 4 weeks, when two start from the same title (the first one stays), and the third "title".

Rows is stricter about ids and easier about words. An unknown id, a title that doesn't fit its id, or an id used twice
refuses the whole answer. A blank line of why costs nothing, because only the order counts. When `first` holds more than
ten, the rest moves to the front of `next`. Titles that aren't named follow in the plain order.

## Choose is asked three times

- A pick counts when at least two of the three answers have it, on the same lever. The order: number of answers first,
  then the average place.
- `weeks`: the middle one of three, the smaller one of two.
- The line of why comes from the answer where the pick stood highest.
- The service then goes down each list until the week's places, the week's 500 GB or the room are used up.
- When the picks free too little, it asks once more for `let_go` alone, with a line under "Room": "Your picks free 320 of
  500 GB. Name more, or stop here."
