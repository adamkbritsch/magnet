"""The AI's own message: what stands out, the page, and what of an answer is taken (made-up titles)."""
import glob
import json
import os
import re
import unittest
from datetime import datetime, timezone

from automatic.decider.message import form, front_rows, kinds, message_check, message_page, named, record, stands_out, standing, with_ids

HERE = os.path.join(os.path.dirname(__file__), "decider_messages")
DAY = 86400
NOW = datetime(2027, 3, 14, 10, 5, tzinfo=timezone.utc).timestamp()


def pages():
    for path in sorted(glob.glob(os.path.join(HERE, "*.json"))):
        with open(path, encoding="utf-8") as f:
            yield os.path.basename(path)[:-5], json.load(f)


def counted(doc):
    """The kinds of a test page's record, and what was finished in its two weeks, by main genre."""
    text = (doc["record"] + ["", ""])[1].partition("put in front: ")[2]
    some = {g: (int(p), int(n)) for g, p, n in re.findall(r"([a-z][a-z ]*?) (\d+) of (\d+)", text)}
    done = {}
    for row in doc["lists"].get("lately", []):
        if row["what they did"] == "finished":
            main = row["genres"].split(", ")[0]
            done[main] = done.get(main, 0) + 1
    return some, done


class TheTestPages(unittest.TestCase):
    def test_what_stands_out(self):
        for name, doc in pages():
            some, done = counted(doc)
            had = [m["title"] for m in doc["lists"].get("messages", [])]
            self.assertEqual([list(one) for one in stands_out(some, doc["viewer"]["words"], had, done)], doc["out"], name)

    def test_which_titles_are_on_it(self):
        for name, doc in pages():
            given = [line.split(" | ") for line in doc["given"]]
            rows = [{"title": title, "year": None, "kind": "movie" if kind == "film" else "show", "genres": tuple(genres.split(", ")), "nights": int(nights), "happened": happened}
                    for title, kind, genres, nights, happened in given]
            got = [{k: str(row[k]) for k in ("title", "kind", "genres", "nights in front", "what happened")} for row in front_rows(rows, doc["out"])]
            want = [{k: row[k] for k in got[0]} for row in doc["lists"].get("front", [])] if got else doc["lists"].get("front", [])
            self.assertEqual(sorted(got, key=str), sorted(want, key=str), name)

    def test_ten_films_and_ten_shows_at_most_the_most_nights_first(self):
        rows = [{"title": f"{kind} {n}", "year": 2001, "kind": kind, "genres": ("drama",), "nights": n, "happened": "never played"} for kind in ("movie", "show") for n in range(12)]
        self.assertEqual([row["title"] for row in front_rows(rows, [("drama", "")])], [f"{kind} {n}" for kind in ("movie", "show") for n in range(11, 1, -1)])

    def test_the_page_and_its_form(self):
        seen = 0
        for name, doc in pages():
            if doc["out"]:
                seen += 1
                lists = doc["lists"]
                got = message_page(doc["today"], (doc["viewer"]["words"], doc["viewer"]["counted"]), doc["out"], lists.get("front", []), doc["record"],
                                   lists.get("lately", []), lists.get("messages", []))
                with open(os.path.join(HERE, name + ".txt"), encoding="utf-8") as f:
                    self.assertEqual(got, f.read(), name)
                self.assertEqual(form([row["id"] for some in ("front", "lately") for row in lists.get(some, [])]), doc["form"], name)
        self.assertEqual(seen, 5)


class StandsOut(unittest.TestCase):
    KINDS = {"drama": (0, 40), "crime": (6, 50), "comedy": (4, 30)}

    def out(self, some=None, words=(), had=(), done=None):
        return [genre for genre, _ in stands_out(some or self.KINDS, list(words), list(had), done or {})]

    def test_a_kind_left_alone_needs_three_expected(self):
        self.assertEqual(self.out(), ["drama"], "40 x 10 / 80 = 5")
        self.assertEqual(self.out({"drama": (0, 24), "crime": (10, 80)}), ["drama"], "exactly 3")
        self.assertEqual(self.out({"drama": (0, 23), "crime": (10, 80)}), [])
        self.assertEqual(self.out({"drama": (1, 40), "crime": (10, 80)}), [])
        self.assertEqual(self.out({"drama": (0, 40)}), [], "there is nothing to compare it with")

    def test_a_kind_they_asked_for_needs_five_titles(self):
        for n, there in ((5, ["western"]), (4, [])):
            self.assertEqual(self.out({"western": (0, n), "crime": (1, 90)}, ['2027-02-01: "more westerns"']), there)
        self.assertEqual(self.out({"western": (1, 9), "crime": (1, 90)}, ['2027-02-01: "more westerns"']), [])

    def test_a_kind_they_turned_down_stands_out_only_when_they_watch_it(self):
        words = ['2027-02-01: "fewer dramas"']
        self.assertEqual((self.out(words=words), self.out(words=words, done={"drama": 1}), self.out(words=words, done={"drama": 2})), ([], [], ["drama"]))
        self.assertEqual(self.out(words=['2027-02-01: "I don\u2019t want comedies"'], some={"comedy": (0, 40), "crime": (9, 50)}), [])

    def test_the_newest_line_that_names_it_counts(self):
        some = {"western": (0, 9), "crime": (1, 90)}
        old, new = '2026-05-01: "no westerns"', '2027-02-01: "a western now and then"'
        self.assertEqual((self.out(some, [new, old]), self.out(some, [old.replace("2026", "2028"), new])), (["western"], []))

    def test_they_have_had_that_message(self):
        self.assertEqual(self.out(had=["Fewer dramas for a while?"]), [])
        self.assertEqual(self.out(words=['2026-03-21: asked "Fewer dramas for a while?", they chose "Keep Trying"']), [])
        self.assertEqual(self.out(had=["Fewer comedies?"]), ["drama"])

    def test_a_line_without_a_day(self):
        [(_, line)] = stands_out({"western": (0, 9), "crime": (1, 90)}, ["more westerns"], [], {})
        self.assertEqual(line, "western: they asked for it. You put 9 titles in front in the last 8 weeks, and none was played.")

    def test_a_genre_is_a_whole_word(self):
        for genre, text, there in (("war", "a warm film", False), ("war", "no wars", True), ("comedy", "More Comedies!", True), ("mystery", "mysteries", True),
                                   ("science fiction", "some science fiction", True), ("drama", "melodrama", False)):
            self.assertEqual(named(genre, text), there, text)


class Zone:
    zone = timezone.utc

    def clock(self):
        return NOW


def play(guid, days_ago, reached=1.0, episode=""):
    at = NOW - days_ago * DAY
    return {"guid": guid, "kind": "episode" if episode else "movie", "at": at, "last": at + 600, "episode_guid": episode, "rating_key": "9", "season": 1,
            "duration_s": 6000, "reached_s": 6000 * reached, "watched_s": 6000 * reached, "account_id": "1", "section": "1"}


def title(name, imdb="", kind="movie", year=2001, words=("drama",)):
    return {"title": name, "year": year, "imdb": imdb, "kind": kind, "genres": words}


class Standing(unittest.TestCase):
    def rows(self, stood, plays=(), titles=None, known=None):
        some = {"tt1": ("crime", "drama"), "tt2": ("comedy",)} if known is None else known
        return standing(stood, list(plays), titles or {}, some, Zone())

    def test_a_title_is_one_with_all_its_nights(self):
        stood = {"2027-03-01": {"films": [[7, "tt1", "Quiet Bay", 2001]], "shows": [[8, "tt2", "Kestrel", 2019]]},
                 "2027-03-02": {"films": [[70, "tt1", "Quiet Bay", 2001], [9, "", "Old Harbour", 1990]]}, "2027-03-03": {"films": [[9, "", "Old Harbour", 1990]]}}
        got = self.rows(stood)
        self.assertEqual([(r["title"], r["id"], r["kind"], r["genres"], r["nights"], r["happened"]) for r in got],
                         [("Quiet Bay", 70, "movie", ("crime", "drama"), 2, "never played"), ("Kestrel", 8, "show", ("comedy",), 1, "never played"),
                          ("Old Harbour", 9, "movie", (), 2, "never played")])

    def test_one_whose_name_is_gone_is_left_out(self):
        self.assertEqual(self.rows({"2027-03-01": {"films": [[7, "", "", None]]}}), [])

    def test_what_happened(self):
        stood = {"2027-02-01": {"films": [[7, "tt1", "Quiet Bay", 2001]]}, "2027-02-20": {"films": [[7, "tt1", "Quiet Bay", 2001]]}}
        titles = {"g1": title("Quiet Bay", "tt1")}
        happened = lambda *plays: self.rows(stood, plays, titles)[0]["happened"]
        self.assertEqual(happened(play("g1", 60)), "never played", "before it stood in front")
        self.assertEqual(happened(play("g1", 30, 0.4), play("g1", 29)), "finished")
        self.assertEqual((happened(play("g1", 5, 0.4)), happened(play("g1", 20, 0.4))), ("watching", "stopped"))

    def test_a_show_is_never_called_finished(self):
        stood = {"2027-02-01": {"shows": [[8, "tt2", "Kestrel", 2019]]}}
        titles = {"g2": title("Kestrel", "tt2", "show", 2019)}
        happened = lambda *plays: self.rows(stood, plays, titles)[0]["happened"]
        self.assertEqual((happened(play("g2", 20, episode="e1")), happened(play("g2", 2, episode="e1"))), ("stopped", "watching"))
        self.assertEqual(happened(*(play("g2", 20, episode=f"e{n}") for n in range(4))), "watching", "more than a try")

    def test_the_first_night_begins_when_the_row_goes_up(self):
        stood = {"2027-03-13": {"films": [[7, "tt1", "Quiet Bay", 2001]]}}
        up = (NOW - datetime(2027, 3, 13, 4, tzinfo=timezone.utc).timestamp()) / DAY
        got = [self.rows(stood, [play("g1", up + late)], {"g1": title("Quiet Bay", "tt1")})[0]["happened"] for late in (0.01, -0.01)]
        self.assertEqual(got, ["never played", "finished"])

    def test_a_title_plex_gives_no_imdb_id_is_known_by_its_name_and_year(self):
        stood = {"2027-02-01": {"films": [[9, "", "Old Harbour", 1990]]}}
        for year, what in ((1990, "finished"), (2020, "never played")):
            self.assertEqual(self.rows(stood, [play("g3", 5)], {"g3": title("Old Harbour", "tt3", year=year)})[0]["happened"], what)

    def test_the_kinds_and_the_record(self):
        row = lambda main, happened, n: [{"genres": (main, "family") if main else (), "happened": happened}] * n
        rows = row("drama", "never played", 7) + row("crime", "finished", 2) + row("crime", "stopped", 1) + row("crime", "never played", 6) \
            + row("war", "watching", 1) + row("", "never played", 3)
        self.assertEqual(kinds(rows), {"crime": (3, 9), "drama": (0, 7), "war": (1, 1)})
        self.assertEqual(record(rows), ["In front in the last 8 weeks: 20 titles. Finished 2, started 2, never played 16.",
                                        "By main genre, played of put in front: crime 3 of 9, drama 0 of 7."])
        self.assertEqual(record(row("war", "watching", 1)), ["In front in the last 8 weeks: 1 title. Finished 0, started 1, never played 0."])


class Ids(unittest.TestCase):
    def test_a_title_in_both_lists_has_one_id(self):
        import random
        front = [{"key": n, "title": f"T{n}"} for n in range(4)]
        lately = [{"key": n, "title": f"T{n}"} for n in (3, 9)]
        front, lately = with_ids([front, lately], random.Random(3))
        ids = {row["key"]: row["id"] for row in front + lately}
        self.assertEqual((sorted(ids.values()), ids[3]), ([1, 2, 3, 4, 5], next(r["id"] for r in lately if r["key"] == 3)))


PAGE = """# What stands out

- drama: you put 43 titles in front in the last 8 weeks, and none was played. Of the other kinds they played 14.
- horror: they said no to it on 11 April. In the last two weeks they finished 3.

id | title
3 | Winter at Corvane
4 | Cold Ledger"""
GOOD = {"what_matters": "x", "send": "a question", "title": "Fewer dramas for a while?",
        "text": ["I put 43 dramas in front of you in the last 8 weeks, and you played none of them. Shall I leave them out?"],
        "titles": [], "answers": ["Leave Them Out", "Keep Trying"]}


class Checked(unittest.TestCase):
    def check(self, answer=None, before=(), **changes):
        answer = {**GOOD, **changes} if answer is None else answer
        return message_check(PAGE, {3: "Winter at Corvane", 4: "Cold Ledger"}, ["drama", "horror"], list(before), "Queen's Day=04-27")(
            answer if isinstance(answer, str) else json.dumps(answer))

    def refused(self, why, **changes):
        self.assertEqual(self.check(**changes), (None, [why]), changes)

    def test_a_good_one(self):
        self.assertEqual(self.check(), ({k: GOOD[k] for k in ("send", "title", "text", "titles", "answers")}, []))

    def test_nothing_is_an_answer_whatever_the_rest_says(self):
        self.assertEqual(self.check(send="nothing", title="x" * 99), ({"send": "nothing"}, []))
        self.refused("a value the form doesn't have", send="an order")

    def test_no_form_no_message(self):
        for answer, why in (("", "not JSON"), ("{", "not JSON"), ("[]", "wrong shape"), ({**GOOD, "text": "one line"}, "wrong shape"),
                            ({k: v for k, v in GOOD.items() if k != "titles"}, "wrong shape")):
            self.assertEqual(self.check(answer), (None, [why]))

    def test_its_sizes(self):
        drama = "A drama is one."
        self.refused("no title, or a long one", title=" ")
        self.refused("no title, or a long one", title="Drama " + "x" * 55)
        for text in ([], [""], [drama] * 4, [drama + " " + "x" * 280 + "."], [7]):
            self.refused("no text, or too much of it", text=text)
        for answers in (["Yes"], ["Yes", "yes!"], ["Yes", ""], ["Yes", "x" * 25], ["Yes", "No", "Maybe"], ["Yes", 7]):
            self.refused("not two different answers", answers=answers)
        self.assertTrue(self.check(text=[drama] * 3, answers=["Yes", "x" * 24])[0])

    def test_a_piece_of_a_sentence(self):
        self.refused("a paragraph that begins in the middle", text=["and none of the dramas was played."])
        self.refused("no full sentence", text=["You played no drama"])
        kept, _ = self.check(text=["You played no drama. Shall I leave them out? I would then", "Is it \u201cdrama\u201d you mean?"])
        self.assertEqual(kept["text"], ["You played no drama. Shall I leave them out?", "Is it \u201cdrama\u201d you mean?"])

    def test_nothing_that_leads_outside(self):
        for bad in ("See https://example.com.", "See www.example.", "Mail me@example.", "It is in /queue/Disk1.", "It is in a/b/c now.", "Open Drama.mkv now.",
                    "Open C:\\films."):
            self.refused("a link, an address or a path", text=["No drama was played. " + bad])
        self.refused("a link, an address or a path", answers=["example.com", "No"])
        self.assertTrue(self.check(text=["No drama and/or family title was played."])[0])

    def test_a_number_the_page_does_not_have(self):
        for bad in ("I put 44 dramas in front.", "I put five dramas in front.", "I put 4.3 dramas in front."):
            self.refused("a number the page doesn't have", text=[bad])
        self.refused("a number the page doesn't have", answers=["12 Fewer", "No"])
        for good in ("You played 14 others, and no drama.", "In two weeks you played no drama.", "In eight weeks you played no drama.", "No one played a drama."):
            self.assertTrue(self.check(text=[good])[0], good)

    def test_a_name_the_page_does_not_have(self):
        for bad in ("You played no drama by Kestrel.", "No drama since you saw Quiet Bay."):
            self.refused("a name the page doesn't have", text=[bad])
        for good in ("Is drama for Sundays, or for March?", "You left the drama Winter at Corvane alone.", "Shall I wait with drama until Queen\u2019s Day or Christmas?",
                     "So far I\u2019ve seen no drama played, and Magnet counts. I ask: Shall I stop?", "\u201cNo drama?\u201d Then I stop."):
            self.assertTrue(self.check(text=[good])[0], good)

    def test_one_subject_that_stands_out(self):
        self.refused("two subjects", text=["You played no drama, but some horror."])
        self.refused("about something that doesn't stand out", title="Fewer westerns?", text=["You played none of them."])
        self.assertTrue(self.check(title="Fewer of them for a while?", text=["You played no drama."])[0])

    def test_not_in_the_same_words_again(self):
        self.refused("asked before", before=["Fewer dramas, for a while"])

    def test_its_titles(self):
        text = ["You left the dramas Winter at Corvane and the others alone."]
        self.assertEqual(self.check(text=text, titles=[4, 3, 3, 99, "3", True])[0]["titles"], [3])
        self.assertEqual(self.check(titles=[3])[0]["titles"], [], "it isn't named")


if __name__ == "__main__":
    unittest.main()
