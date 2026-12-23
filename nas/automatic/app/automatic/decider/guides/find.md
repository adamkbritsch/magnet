# Finding new titles

On Friday you name up to six searches. Magnet runs them in a film database, takes out what the viewer already has, and checks that good copies exist. On Sunday you choose from what is left. So cast a wide net here. The strict choice comes on Sunday.

Most of Sunday's places are for films. Make four or five searches for films, and one or two for shows.

## Six searches, six reasons

Go down this list. Leave a line out when the page has nothing for it.

1. `finished_lately`: like a title from "Finished lately". Choose one the viewer went through fast.
2. `finished_lately` again, from a title of another genre than the first.
3. `same_makers`: other work by the people behind something they finished or loved.
4. `loved_before`: like a title from "Loved before" that they haven't played for a long time.
5. `time_of_year`: what the calendar guide asks for in three to four weeks.
6. `outside_usual`: one step away from their habits, not ten. Keep one thing they like, such as the mood or the pace. Change one other, such as the genre or the decade.

When the viewer's own words ask for something, search for that first, with the code `own_words`. It takes the place of the weakest line above.

## Four ways to search

- `like`: titles similar to one on the page. Put its `id` in `from`. Best when they clearly enjoyed it.
- `makers`: other work by its director or creator. Put its `id` in `from`.
- `genre`: a genre and a decade. Good for the time of year and for a step outside. The genre `holiday` finds titles about the next holiday under "Today" that is at least a week away.
- `title`: one title and its year, from your own memory. This is the only place where your memory helps: Magnet looks the title up, and drops it when it doesn't exist. Use it for two searches at most.

Fields a search doesn't use get `0`, `none`, `any` or an empty text.

## What to learn from

- "Your last 8 weeks" shows what became of the titles you brought in. Look for more like the ones that were finished. When two of a kind were never played, leave that kind alone for now.
- Never search from a title under "Dropped", and don't search for its kind.
- Never repeat a search from "Searches of the last 4 weeks".
- Never start two searches from the same title.
- A new viewer has a short history. Then make fewer searches, and use genres with good, well-known titles.
