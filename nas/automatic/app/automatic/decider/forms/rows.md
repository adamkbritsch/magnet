# Your form

Answer with one JSON object in this shape, and nothing around it:

{"what_matters": "...", "first": [{"title": "...", "id": 7, "why": "...", "codes": ["just_arrived"]}, {"title": "...", "id": 22, "why": "...", "codes": ["like_lately"]}], "next": [15, 3, 9], "note": ""}

- `first`: the ten titles at the front, in order. Fewer when the list is shorter.
- `next`: up to 20 more ids, in order. No id from `first`, and no id twice.
- Codes: own_words, just_arrived, like_lately (fits the last two weeks), like_played_again, same_makers, next_in_set, time_of_year, good_scores, something_else (different from the titles around it).
