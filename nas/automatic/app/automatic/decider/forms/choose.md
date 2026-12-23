# Your form

Answer with one JSON object in this shape, and nothing around it:

{"what_matters": "...", "keep_longer": [{"title": "...", "id": 31, "weeks": 8, "why": "...", "codes": ["own_words"]}], "let_go": [{"title": "...", "id": 12, "why": "...", "codes": ["never_played"]}], "ask_about": [{"title": "...", "id": 35, "why": "...", "codes": ["long_unplayed"]}], "bring_in": [{"title": "...", "id": 44, "why": "...", "codes": ["like_finished"]}], "note": ""}

- `keep_longer`: ids from "May go", only when something they said or did speaks for it. Up to 5. `weeks`, counted from today, is 2, 4, 6, 8, 12, 16, 20 or 26.
- `let_go`: ids from "May go", the easiest to miss first. Up to 20. Everything on it may leave this week, so a title you would rather keep isn't on it.
- `let_go` may also hold ids from "Protected": as few as the room needs.
- `ask_about`: one id from "Staying", or none. The viewer decides.
- `bring_in`: ids from "New" or "Offloaded", the best first. Up to 8.
- `bring_in` may hold one id from "Against a rule", when something in its row outweighs that rule.
- Any of them may be empty: [].
- Codes for `keep_longer`: own_words, time_of_year, played_again.
- Codes for `let_go`: own_words, never_played, finished (and nobody played it again), dropped, weaker_of_two, low_keep, out_of_season, easy_to_get_back, frees_much.
- Codes for `ask_about`: own_words, long_unplayed, finished, stopped_watching, frees_much.
- Codes for `bring_in`: own_words, like_finished, like_played_again, same_makers, next_in_set, new_season, time_of_year, played_before, good_scores, surprise, smaller.
