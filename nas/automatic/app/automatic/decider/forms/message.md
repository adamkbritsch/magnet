# Your form

Answer with one JSON object in this shape, and nothing around it:

{"what_matters": "...", "send": "a question", "title": "...", "text": ["..."], "titles": [], "answers": ["...", "..."]}

- `send`: "nothing" or "a question".
- `title`: at most 60 characters.
- `text`: 1 to 3 paragraphs of at most 280 characters each, in full sentences.
- `titles`: ids from the page, up to 3, only of titles your text names.
- `answers`: two, at most 24 characters each.
- To send nothing: {"what_matters": "...", "send": "nothing", "title": "", "text": [], "titles": [], "answers": []}
