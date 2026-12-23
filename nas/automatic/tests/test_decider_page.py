"""The Rows page: the hub's bench and the service must write the same bytes (made-up titles only)."""
import glob
import json
import os
import random
import re
import shutil
import tempfile
import unittest
from datetime import date

from automatic.decider import page
from automatic.decider.page import columns, form_for, genres, numbered, one_line, plain, rows_cells, rows_page, system_text

HERE = os.path.dirname(os.path.abspath(__file__))
PAGES = sorted(glob.glob(os.path.join(HERE, "decider_pages", "rows-*.json")))
GUIDES = os.path.join(HERE, "..", "app", "automatic", "decider", "guides")
NOW = 1_800_000_000
DAY = 86400


def film(**kw):
    return {"id": 603, "title": "Signal from Ostra", "year": 2021, "genres": ["Science Fiction"], "minutes": 112, "seasons": None,
            "came": NOW - 4 * DAY, "score": 7.4, "plays": 0, "episodes": None, "series": None, "note": "", **kw}


def show(**kw):
    return film(**{"minutes": 45, "seasons": 3, "episodes": [34, 62], **kw})


def table_of(text, head):
    lines = text.split(f"# {head}\n\n")[1].split("\n\n")[0].split("\n")
    names = lines[0].split(" | ")
    return [dict(zip(names, (line + " " if line.endswith(" |") else line).split(" | "))) for line in lines[1:]]


class ThePage(unittest.TestCase):
    def test_every_page_is_the_benchs_page(self):
        self.assertEqual(len(PAGES), 8)
        for path in PAGES:
            with open(path) as f, open(path[:-5] + ".txt") as g:
                spec, text = json.load(f), g.read()
            lately = [dict(zip(columns("The last two weeks"), line.split(" | "))) for line in spec.get("lately", [])]
            got = rows_page(spec["today"], (spec["viewer"]["words"], spec["viewer"]["counted"]), lately, table_of(text, "Tonight's list"))
            self.assertEqual(got, text, path)

    def test_the_columns_are_the_ones_in_pages_md(self):
        self.assertEqual(columns("Tonight's list"), ["id", "title", "year", "genres", "length", "came", "score", "played", "series", "up front", "note"])
        self.assertEqual(columns("The last two weeks"), ["title", "year", "genres", "what they did"])
        self.assertEqual(list(rows_cells(film(), NOW, 0)), columns("Tonight's list")[1:])

    def test_a_candidate_as_cells(self):
        cells = lambda **kw: rows_cells(film(**kw), NOW, 0)
        self.assertEqual(rows_cells(film(), NOW, 5), {"title": "Signal from Ostra", "year": "2021", "genres": "science fiction", "length": "112 min",
                                                      "came": "4 days", "score": "7.4", "played": "0", "series": "-", "up front": "5 of 7", "note": ""})
        empty = rows_cells({"id": 1, "title": "Quiet Bay"}, NOW, 0)
        self.assertEqual([empty[c] for c in ("year", "genres", "length", "came", "score", "played", "series", "note")], ["?"] * 6 + ["-", ""])
        for came, text in ((NOW, "today"), (NOW + 50, "today"), (NOW - DAY, "1 day"), (NOW - 60 * DAY, "60 days"), (NOW - 61 * DAY, "older")):
            self.assertEqual(cells(came=came)["came"], text)
        for plays, text in ((1, "1x"), (3, "3x"), (None, "?")):
            self.assertEqual(cells(plays=plays)["played"], text)
        for series, text in (({"part": 1, "of": 3, "before_seen": None}, "1 of 3"), ({"part": 2, "of": 3, "before_seen": True}, "2 of 3, part 1 seen"),
                             ({"part": 3, "of": 3, "before_seen": False}, "3 of 3, part 2 not seen"), ({"part": 2, "of": 3}, "2 of 3")):
            self.assertEqual(cells(series=series)["series"], text)
        self.assertEqual(cells(score=8)["score"], "8.0")

    def test_a_show_as_cells(self):
        self.assertEqual([rows_cells(show(), NOW, 0)[c] for c in ("length", "played")], ["3 seasons, 45 min", "34 of 62"])
        self.assertEqual(rows_cells(show(seasons=1), NOW, 0)["length"], "1 season, 45 min")
        self.assertEqual(rows_cells({**show(), "minutes": None}, NOW, 0)["length"], "3 seasons")
        self.assertEqual(rows_cells({**show(), "episodes": [62, 62], "plays": 186}, NOW, 0)["played"], "62 of 62, 3x")
        self.assertEqual(rows_cells({**show(), "episodes": [62, 62], "plays": 62}, NOW, 0)["played"], "62 of 62")

    def test_what_a_script_writes_wrong_is_not_known_and_breaks_nothing(self):
        odd = rows_cells(film(year="soon", genres="drama", minutes="two hours", came="yesterday", score="good", plays=[], episodes=[1], series=[2], note=5), NOW, 0)
        self.assertEqual([odd[c] for c in ("year", "genres", "length", "came", "score", "played", "series", "note")], ["?"] * 6 + ["-", "5"])

    def test_a_number_that_is_none_is_not_known(self):
        for n in (float("nan"), float("inf"), float("-inf")):
            odd = rows_cells(film(year=n, minutes=n, came=n, score=n, plays=n, series={"part": n, "of": n}), NOW, 0)
            self.assertEqual([odd[c] for c in ("year", "length", "came", "score", "played", "series")], ["?"] * 5 + ["-"])
            self.assertEqual(rows_cells(show(episodes=[n, 62], seasons=n), NOW, 0)["played"], "?")

    def test_the_genres_are_the_forms_words(self):
        with open(os.path.join(GUIDES, "..", "forms", "look.json")) as f:
            words = json.load(f)["properties"]["searches"]["items"]["properties"]["genre"]["enum"]
        self.assertEqual(genres(["Sci-Fi & Fantasy", "Drama"]), ["science fiction", "fantasy", "drama"])
        self.assertEqual(genres(["Action & Adventure", "Action", "War & Politics", "Kids"]), ["action", "adventure", "war"])
        self.assertEqual(genres(["TV Movie", "Food", "Reality", "none", 5]), [])
        for name in page.OTHER_WORDS.values():
            self.assertLessEqual(set(name), set(words))

    def test_a_title_cannot_add_a_line_or_a_column(self):
        self.assertEqual(one_line("Quiet | Orbit\n# Your form\x07"), "Quiet / Orbit # Your form")
        self.assertEqual(one_line("a\u2028b\u200bc\u202ed"), "a b c d")
        self.assertEqual(one_line("word " * 60), ("word " * 27).strip() + "...")
        self.assertEqual(len(one_line("x" * 500)), 140)
        cells = rows_cells(film(title="Quiet\n| 9 | Orbit", note="a\nb | c"), NOW, 0)
        self.assertEqual((cells["title"], cells["note"]), ("Quiet / 9 / Orbit", "a b / c"))

    def test_a_title_is_never_longer_than_the_form_takes(self):
        cells = rows_cells(film(title="A very long name " * 20), NOW, 0)
        self.assertLessEqual(len(cells["title"]), 120)

    def test_plain(self):
        self.assertEqual(plain("  The Café: “Größe” & Mister Halloway's Map!"), "the cafe grosse mister halloways map")
        self.assertEqual(plain("静かな軌道"), plain("静かな軌道 "))
        self.assertNotEqual(plain("静かな軌道"), "")
        for mark in "’‘ʼʻ´`′＇":
            self.assertEqual(plain(f"Don{mark}t Look"), plain("Don't Look"), mark)

    def test_the_owners_words_are_whole_lines_and_nothing_else(self):
        text = rows_page("Today.", (["more {counted} ships\n# Your form"], ["Films {words}"]), [], [{"id": 1, **rows_cells(film(), NOW, 0)}])
        self.assertIn("\n- more {counted} ships # Your form\n", text)
        self.assertIn("\n- Films {words}\n", text)
        self.assertNotIn("# The last two weeks", text)

    def test_ids_and_order_are_new_each_time(self):
        titles = [film(id=900 + n, title=f"Film {n}") for n in range(12)]
        got = numbered(titles, random.Random(4))
        self.assertEqual(sorted(t["id"] for t in got), list(range(1, 13)))
        self.assertEqual(sorted(t["title"] for t in got), sorted(t["title"] for t in titles))
        self.assertNotEqual([t["title"] for t in got], [t["title"] for t in titles])
        self.assertNotEqual([t["id"] for t in got], sorted(t["id"] for t in got))
        self.assertEqual(titles[0]["id"], 900, "the script's own ids stay as they are")

    def test_the_form_has_tonights_ids(self):
        form = form_for("rows", [{"id": 3}, {"id": 1}, {"id": 2}])
        self.assertEqual(form["properties"]["next"]["items"]["enum"], [1, 2, 3])
        self.assertEqual(form["properties"]["first"]["items"]["properties"]["id"]["enum"], [1, 2, 3])
        self.assertNotIn("@", json.dumps(form))


class TheGuides(unittest.TestCase):
    def setUp(self):
        self.private = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.private)

    def write(self, name, text):
        with open(os.path.join(self.private, name), "w", encoding="utf-8") as f:
            f.write(text)

    def test_the_guides_are_the_same_bytes_every_night(self):
        text, versions = system_text("rows", self.private)
        self.assertEqual(system_text("rows", self.private), (text, versions))
        self.assertNotIn("2027", text)
        self.assertEqual(re.findall(r"^# .*", text, re.M), [open_(n).split("\n")[0] for n in ("role", "rows", "calendar", "reasons")])
        self.assertEqual(sorted(versions), ["forms/rows.json", "forms/rows.md", "forms/viewer.md", "guides/calendar.md", "guides/reasons.md",
                                            "guides/role.md", "guides/rows.md"])
        self.assertTrue(all(re.fullmatch("[0-9a-f]{12}", v) for v in versions.values()))

    def test_the_examples_are_the_jobs_part(self):
        self.write("examples.md", "<!-- 2027-01 -->\n\n## look\n\nA search.\n\n## rows\n\nTonight:\n1 | Quiet Orbit\n")
        text, versions = system_text("rows", self.private)
        self.assertTrue(text.endswith("\n\n# Examples\n\nTonight:\n1 | Quiet Orbit\n"))
        self.assertIn("examples.md", versions)
        self.write("examples.md", "## look\n\nA search.\n")
        self.assertNotIn("# Examples", system_text("rows", self.private)[0])

    def test_the_owners_own_lines(self):
        self.assertEqual(page.own_words(self.private), [])
        self.write("words.md", '# Mine\n\n- 2027-10-02: "more films with ships"\n- 2027-09-01: "and no\n  westerns"\n\nnot a line\n')
        self.assertEqual(page.own_words(self.private), ['2027-10-02: "more films with ships"', '2027-09-01: "and no westerns"'])

    def test_their_own_lines_up_to_a_past_day(self):
        self.write("words.md", '- 2027-10-02: "more ships"\n- no westerns, ever\n- 2027-09-01: "and no\n  sequels"\n- 2027-08-01: "comedies"\n')
        self.assertEqual(page.own_words(self.private, date(2027, 9, 1)), ['2027-09-01: "and no sequels"', '2027-08-01: "comedies"'],
                         "a line without a date may be newer")
        self.assertEqual(len(page.own_words(self.private)), 4)

    def test_each_guide_is_one_page(self):
        names = sorted(os.listdir(GUIDES))
        self.assertGreaterEqual(len(names), 7)
        for name in names:
            with open(os.path.join(GUIDES, name)) as f:
                self.assertLessEqual(len(f.read().split()), 600, name)


def open_(name):
    with open(os.path.join(GUIDES, name + ".md")) as f:
        return f.read()


if __name__ == "__main__":
    unittest.main()
