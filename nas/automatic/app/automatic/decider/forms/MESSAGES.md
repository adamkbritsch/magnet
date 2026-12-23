# The AI's own message, and what Magnet does with it

It belongs to `guides/message.md` and `forms/message.*`: a change in a column, a value or a word here needs the same change there.
It is about the two rows and nothing else: what stood in front, and what the viewer did with it.

**Magnet finds the occasion, the AI writes the message.** Asked freely, an AI wants to write in most weeks where silence is right, whatever
the guide says. So the counting decides whether there is anything to say, and the AI is asked only then.

## What stands out

Counted over the titles that stood among the first ten of a row in the last 8 weeks, on nights when Plex showed the AI's own order (what
`up front` is counted from, kept for 8 weeks). Films and shows together, by main genre, the first one a title names: in the counting, in rule 3 and in
"What you put in front". Played = finished or started. Three things stand out:

1. **A kind they leave alone.** None of its titles was played, though at the rate of the other kinds at least 3 would have been: (titles of
   this kind) x (played of the others) / (titles of the others) >= 3. So a small kind doesn't count, and neither does a time in which they
   watch little.
2. **A kind they asked for and leave alone.** The newest line in "In their own words" that names the kind doesn't turn it down, at least 5
   of its titles stood in front, and none was played.
3. **A kind they turned down and watch anyway.** The newest line that names the kind turns it down (no, not, never, less, fewer, stop,
   enough, without, skip, leave, don't), and in the last two weeks they finished 2 or more of it.

A kind doesn't stand out when they have had that message: the title of a message of the past half year names it (a closed one was an answer
too), or a line `asked "...", they chose "..."` in their own words does, for as long as it stands there. A kind that their own words turned down stands out only by rule 3. The genres are the ones the AI can search by
in the rows' pages; the words are matched whole, with their plurals.

## When it is asked

- Once a week, on Sunday, after the night's two rows and Choose are done, and only when something stands out.
- Not while the last message hasn't been opened yet, and not while another question waits for the viewer.
- After two messages in a row that were closed without an answer: every fourth week only, until one is answered.
- Not at all when "Write to me" is off (Settings, AI). It is on by default.
- By hand at any time ("now"): through the same checks, only not tied to Sunday.
- While the catalogue is off, all genres are "?", so nothing stands out by itself.

## The request

As in PAGES.md ("A request", "Rules for every page"), with these differences:
- The system message is `guides/message.md` alone.
- The user message is `# Today` and `# Who is watching` as in PAGES.md, the page below, then `forms/message.md`. The shape is
  `forms/message.json`; `"@titles"` stands for every id on the page, and without any id `titles` is left out of the form.
- Asked once. Again only when the answer is of no use (see below), three times at most.

## The page

- `# What stands out`: one line for each, the kind with the most titles first, in these words:
  - "drama: you put 43 titles in front in the last 8 weeks, and none was played. Of the other kinds they played 14."
  - "western: they asked for it on 18 April. You put 16 titles in front in the last 8 weeks, and none was played."
  - "horror: they said no to it on 11 April. In the last two weeks they finished 3."
- `# What you put in front`: id, title, kind, genres, nights in front, what happened. Only titles whose main genre stands out: the ten films and
  the ten shows with the most nights. `what happened` = "finished", "watching", "stopped", "never played", counted from the first night in front.
  A film is finished when seen to the end. Otherwise, and for every show, "watching" while the last play is at most two weeks old or more than
  three episodes were seen, else "stopped": a show is never finished, as in "The last two weeks".
- `# Your record`: "In front in the last 8 weeks: 171 titles. Finished 10, started 5, never played 156." Under it "By main genre, played of
  put in front: drama 0 of 43, crime 5 of 32, horror 0 of 6.", the most titles first, only genres with five or more.
- `# The last two weeks`: id, title, year, genres, what they did. As in PAGES.md (Rows), with ids.
- `# Your last messages`: when, title, their answer. The last ten. `their answer` = the words on the button, or "closed it".

A title that is in two lists has one id. A section without lines is left out. No descriptions: nothing on this page is an advert.

## Checking an answer

`send` "nothing": done for this week, whatever the rest says. Blank, cut off, refused, not JSON or a part missing: of no use. A message is of
no use either, with a line in the log and nothing else, when:
- the title is empty or over 60 characters, there is no paragraph, there are more than three, or one is over 280 characters;
- a paragraph begins with a small letter: a piece of a sentence;
- it doesn't have two different answers of 1 to 24 characters;
- the title, a paragraph or an answer holds a link, an address, a path or a file name;
- it holds a number that isn't on the page, in digits or as a word from two to twelve;
- a paragraph holds a name that isn't on the page: a word with a capital letter that doesn't begin a sentence, other than "I", a day, a
  month, a holiday or Magnet;
- its title and text name none of the kinds that stand out, or two of them;
- its title is the title of one of the last messages.

Small repairs that change nothing: every text becomes one line; a paragraph that ends in the middle of a sentence is cut back to its
last full one; an id that isn't on the page, is there twice, or whose title the paragraphs don't name is left out.

## What happens with it

- A box opens the next time the viewer opens Magnet, never while another one is open. Its frame is Magnet's: "Your AI writes", the
  title, the paragraphs, up to three posters, the two answers, and an X. It can't look like a message from Magnet.
- It changes nothing by itself.
- An answer becomes a line in "In their own words" on every later page, with its day:
  `2027-03-14: asked "Fewer dramas for a while?", they chose "Leave Them Out"`. The viewer will see that line in Settings, AI, and remove
  it like any other, once a screen for their own words exists; until then it stays on every page.
- Closing it with the X means "closed it". It isn't their own words, and nothing is made of it but the rules above.
- Counted for each model: messages, answered, closed. Settings shows it next to the switch.
