# Your form

Answer with one JSON object in this shape, and nothing around it:

{"what_matters": "...", "let_go": [{"title": "...", "id": 12, "why": "...", "codes": ["never_played"]}], "keep_longer": [{"title": "...", "id": 31, "weeks": 8, "why": "...", "codes": ["new_season"]}], "bring_in": [{"title": "...", "id": 44, "why": "...", "codes": ["like_finished"]}], "note": ""}

- `let_go`: ids from "May go", the easiest to miss first. Up to 20.
- `keep_longer`: ids from "May go" or "Tagged". Up to 5. `weeks`, counted from today, is 2, 4, 6, 8, 12, 16, 20 or 26.
- `bring_in`: ids from "New" or "Offloaded", the best first. Up to 8.
- Any of them may be empty: [].
- Codes for `let_go`: own_words, never_played, finished (and nobody played it again), dropped, weaker_of_two, low_keep, out_of_season, easy_to_get_back, frees_much.
- Codes for `keep_longer`: own_words, new_season, time_of_year, partway_through_set.
- Codes for `bring_in`: own_words, like_finished, like_played_again, same_makers, next_in_set, new_season, time_of_year, played_before, good_scores, surprise, smaller.
