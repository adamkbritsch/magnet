# Your form

Answer with one JSON object in this shape, and nothing around it:

{"what_matters": "...", "searches": [{"why": "...", "codes": ["finished_lately"], "how": "like", "kind": "film", "from": 3, "genre": "none", "decade": "any"}, {"why": "...", "codes": ["time_of_year"], "how": "genre", "kind": "film", "from": 0, "genre": "mystery", "decade": "1970s"}], "titles": [{"why": "...", "codes": ["finished_lately"], "kind": "film", "title": "...", "year": 1971}], "note": ""}

- `searches`: up to six, the best idea first.
- `how` "like" and "makers" need an `id` from the page in `from`. "genre" needs `genre`, and a `decade` or "any"; the genre "holiday" means the next holiday that is at least a week away.
- `titles`: up to six titles you know yourself, each with its year.
- `kind`: "film" or "show", what you want to find.
- Codes: own_words (the viewer asked for it), finished_lately, same_makers, loved_before, time_of_year, outside_usual (one step away from their habits).
