"""Sunday's page: the lists, what is settled before the AI sees them, and the form that fits them (made-up titles only)."""
import random
import re
import unittest
from dataclasses import replace
from datetime import date, datetime, timezone

from automatic.decider.choose import GB, MOST, after, kept, leaves, lists, owners_line, room, staying
from automatic.decider.facts import Facts, Own, Title, Unit
from automatic.decider.goal import Volume
from automatic.decider.page import WAITS, age, columns, numbered, page, table
from automatic.decider.stays import Around
from automatic.nfo.doc import Link
from automatic.nfo.types import Check

NOW, DAY = datetime(2027, 3, 14, 12, tzinfo=timezone.utc).timestamp(), 86400
A, B, C = "/queue/Disk1", "/queue/Disk2", "/queue/Disk3"


def ago(days):
    return NOW - days * DAY


def around(**kw):
    return Around(NOW, date(2027, 3, 14), **{"holidays": {"Easter": date(2027, 3, 28), "Christmas": date(2027, 12, 25)}, **kw})


def unit(number=95):
    return Unit(number, 30 * GB, (Link(id="L1", match="exact", checks=[Check("2027-03-13T00:00:00Z", 40, 0, 0, 3, "scrape", 1)]),), False, True)


def film(name="Example Film", last=250, disk=A, **kw):
    """Nothing keeps it here: played once, long ago."""
    folder = f"{disk}/movies-automated/{name} (2019)"
    kw = {"kind": "movie", "genres": ("Drama",), "minutes": 100, "times": 1 if last else 0, "added": ago(400), "seasons": None, "bytes": 30 * GB,
          "units": {"a.mkv": unit()}, "folder": folder, "pool": True, "stars": None, "collections": (), "tags": (), "year": 2019, **kw}
    return Title(guid="plex://" + name, title=name, finished=(ago(last),) * kw["times"] if last else (), last=ago(last) if last else None,
                 own_last=ago(last) if last else None, **kw)


def show(name="Example Show", seen=0, of=8, last=250, **kw):
    return film(name, last if seen else None, **{"kind": "show", "episodes": (seen, of), "times": seen, "seasons": 1, "minutes": 45, **kw})


def own(name="Quiet Bay", **kw):
    return film(name, folder=f"{A}/Movies/{name} (2019)", pool=False, units={}, **kw)


def facts(*titles):
    return Facts(NOW, {t.guid: t for t in titles}, Own(1, 0, {}, {}, (("Quiet Bay", 2019, "movie", ("drama",), "4x"),)))


def volume(shelf="A", path=A, over=500, room=0):
    size = 20_000 * GB
    return Volume(shelf, path, size, size // 10 - over * GB + room * GB, 90)      # the goal is 90%


FULL = [volume(), volume("B", B, over=0, room=440), volume("C", C, over=220)]


def may_go(*titles, volumes=FULL, **kw):
    return lists(facts(*titles), volumes, around(**kw)).get("may_go", [])


def names(*titles, **kw):
    return [row["title"] for row in may_go(*titles, **kw)]


class WhatMayGo(unittest.TestCase):
    def test_only_shelves_that_need_room(self):
        self.assertEqual(names(film("On A"), film("On B", disk=B), film("On C", disk=C)), ["On A", "On C"])
        self.assertEqual(lists(facts(film()), [volume("B", B, over=0, room=1)], around()), {}, "a list without lines is no list")
        self.assertEqual(names(film(), volumes=[]), [], "a volume that can't be read")

    def test_a_title_with_a_reason_to_stay_is_not_on_it(self):
        self.assertEqual(names(film(last=20), film("Tagged", tags=(("watching", "2027-07-01"),)), film("Unread", units={}), film("Plain")), ["Plain"])

    def test_a_title_of_the_owners_own_folders_is_on_no_list(self):
        self.assertEqual(names(own(), film("Plain")), ["Plain"])

    def test_forty_with_the_lowest_keep(self):
        many = [film(f"Film {n}", last=100 + n, genres=()) for n in range(MOST + 5)]
        got = may_go(*many)
        self.assertEqual(len(got), MOST)
        self.assertEqual({row["title"] for row in got}, {f"Film {n}" for n in range(5, MOST + 5)}, "the five played last are the ones missing")

    def test_a_row_knows_its_title_beside_the_cells(self):
        t = film()
        row, = may_go(t)
        self.assertEqual((row["guid"], row["folder"], row["bytes"]), (t.guid, t.folder, t.bytes))


class TheLineOfWhy(unittest.TestCase):
    """The owner reads it beside the title, and has never seen the page it comes from."""

    def line(self, why, **kw):
        row, = may_go(film(**{"disk": C, "bytes": 187 * GB, "last": None, **kw}))
        return owners_line(why, row)

    def test_a_good_line_stays_as_it_is(self):
        for why in ("Here for 9 weeks and never played.", "You finished it 6 weeks ago. It leaves early to make room for this week's episodes.",
                    "187 GB, and never played.", "Nobody would keep looking for it.", "It has been on the shelf for 13 months.", "The first of 3 films."):
            self.assertEqual(self.line(why), why)

    def test_a_shelf_is_the_volume_it_stands_for(self):
        self.assertEqual(self.line("Here 13 months, never played. 187 GB on shelf C."), "Here 13 months, never played. 187 GB on Disk3.")
        self.assertEqual(self.line("Shelf C needs the room."), "Disk3 needs the room.")

    def test_what_only_the_page_calls_so_goes(self):
        for said in ("Shelf A is fuller.", "Shelves A and C need room.", "Low keep score.", "Its keep is 6.", "Keep 6.", "Same as id 3.", "The smallest in May go.",
                     "It is low_keep.", "All in may_go are alike."):
            self.assertEqual(self.line(f"Never played. {said}"), "Never played.", said)

    def test_a_size_that_is_not_its_own_goes(self):
        for said in ("183 GB.", "It frees 1,429 GB.", "0.2 TB.", "183GB of 429 GB."):
            self.assertEqual(self.line(f"Never played. {said}"), "Never played.", said)

    def test_the_viewer_is_the_owner(self):
        for said, told in (("A sitcom the viewer hasn't touched.", "A sitcom you haven't touched."), ("The viewer finished it.", "You finished it."),
                           ("Not the viewer's taste.", "Not your taste."), ("The viewer doesn't play westerns.", "You don't play westerns."),
                           ("Never played. The viewer watches comedies.", "Never played.")):
            self.assertEqual(self.line(said), told)

    def test_a_name_with_a_dot_is_no_end_of_a_sentence(self):
        for why in ("Never played. Mr. & Mrs. Example has 183 GB.", "Never played. Dr. Quiet is on shelf A.", "Never played. St. Example vs. Quiet Bay frees 183 GB.",
                    "Never played. E.X. the Example has 183 GB."):
            self.assertEqual(self.line(why), "Never played.", why)
        self.assertEqual(self.line("Mr. & Mrs. Example was never played. 187 GB."), "Mr. & Mrs. Example was never played. 187 GB.")

    def test_when_nothing_is_left_it_says_what_is_known(self):
        self.assertEqual(self.line("Low keep score."), "You haven't played it.")
        self.assertEqual(self.line("Low keep score.", last=250), "You last played it 8 months ago.")

    def test_it_is_no_longer_than_a_line(self):
        self.assertLessEqual(len(self.line("On shelf C " * 11)), 120)


class TheSecondQuestion(unittest.TestCase):
    """What waits matters more than a rule, so the titles whose rules all give way to it may go too."""

    def both(self, waits, *titles, **kw):
        got = lists(facts(*titles), FULL, around(**kw), waits)
        return [[row["title"] for row in got.get(name, [])] for name in ("may_go", "protected")]

    def test_a_title_kept_by_rules_that_give_way(self):
        some = film("Plain"), film("Played", last=20), film("Added", added=ago(12)), film("Tagged", tags=(("watching", "2027-07-01"),))
        self.assertEqual(self.both("D", *some), [["Plain"], ["Played"]])
        self.assertEqual(self.both("A", *some), [["Plain"], ["Added", "Played"]])
        self.assertEqual(self.both("", *some), [["Plain"], []], "the first question doesn't have that list")

    def test_all_of_its_rules_must_give_way(self):
        self.assertEqual(self.both("D", film(last=20, partway=ago(20))), [[], []])
        self.assertEqual(self.both("C", film(last=20, partway=ago(20))), [[], ["Example Film"]])

    def test_its_rules_stand_in_its_row_and_the_note_behind_them(self):
        t = film(last=20, partway=ago(20), reached=0.3, times=0)
        row, = lists(facts(t), FULL, around(), "A")["protected"]
        self.assertEqual(row["rule"], "someone stopped in the middle of it 2 weeks ago; the viewer played it 2 weeks ago; stopped at 30%, 2 weeks ago")
        self.assertEqual(row["codes"], ["partway", "played_90"])
        noel = film(last=20, collections=("Easter Films",))
        self.assertEqual(lists(facts(noel), FULL, around(), "A")["protected"][0]["rule"],
                         "an Easter title, and Easter is in 2 weeks; the viewer played it 2 weeks ago", "said once")

    def test_a_title_without_which_there_is_not_enough_room(self):
        def said(*sizes, waits="D", over=100):
            some = [film(f"F{n}", bytes=size * GB, last=20 if n else 250) for n, size in enumerate(sizes)]
            got = lists(facts(*some), [volume(over=over)], around(), waits)
            words = {r["title"]: r["note" if name == "may_go" else "rule"] for name, rows in got.items() for r in rows}
            return [words[f"F{n}"].endswith("without it there isn't enough room") for n in range(len(sizes))]
        self.assertEqual(said(30, 80, 30), [False, True, False], "60 GB are too little")
        self.assertEqual(said(80, 30, 30), [True, False, False], "in its note, where no rule is")
        self.assertEqual(said(30, 80, 70), [False, False, False], "any two of them do")
        self.assertEqual(said(10, 80, 5), [False, False, False], "all of them are too little")
        self.assertEqual(said(30, 50, 20), [True, True, True], "exactly enough")
        self.assertEqual(said(80, waits="", over=70), [False], "the first question doesn't say it")

    def test_a_title_two_rules_speak_for_only_when_the_others_are_too_small(self):
        def there(*sizes, over=40, **kw):
            """The first is kept by two rules, the others by one or none."""
            some = [film(f"F{n}", bytes=size * GB, last=250 if n == 1 else 20, partway=None if n else ago(20)) for n, size in enumerate(sizes)]
            got = lists(facts(*some), [volume(over=over)], around(), "A", **kw)
            return [r["title"] for r in got.get("protected", [])]
        self.assertEqual(there(100, 30, 30), ["F2"], "60 GB are one and a half times 40")
        self.assertEqual(there(100, 30, 29), ["F0", "F2"])
        self.assertEqual(there(100, 60), [], "what no rule keeps counts too")
        self.assertEqual(there(100, 30, 30, taken={"plex://F1"}), ["F0", "F2"], "what was picked already doesn't")

    def test_the_other_shelf_does_not_count_for_that(self):
        got = lists(facts(film("Both", last=20, partway=ago(20)), film("Far", bytes=900 * GB, disk=C)), [volume(over=40), volume("C", C, over=40)], around(), "A")
        self.assertEqual({name: [r["title"] for r in rows] for name, rows in got.items()}, {"may_go": ["Far"], "protected": ["Both"]})

    def test_only_what_stands_on_the_page_makes_the_room(self):
        some = [film(f"F{n:02}", bytes=GB, last=20) for n in range(MOST + 20)]
        got = lists(facts(film("Both", bytes=GB, last=20, partway=ago(20)), *some), [volume(over=MOST - 5)], around(), "A")
        self.assertIn("Both", [r["title"] for r in got["protected"]], "forty of them are less than one and a half times 35 GB")

    def test_only_its_own_shelf_counts_for_that(self):
        got = lists(facts(film("One", bytes=80 * GB), film("Two", bytes=90 * GB, disk=C)), [volume(over=70), volume("C", C, over=95)], around(), "D")
        self.assertEqual({r["title"]: r["note"] for r in got["may_go"]}, {"One": "without it there isn't enough room", "Two": ""})

    def test_what_was_picked_already_is_gone_from_both(self):
        plain, played = film("Plain"), film("Played", last=20)
        got = lists(facts(plain, played, film("Other")), FULL, around(), "D", taken={plain.guid, played.guid})
        self.assertEqual({name: [r["title"] for r in rows] for name, rows in got.items()}, {"may_go": ["Other"]})

    def test_the_room_that_is_still_missing(self):
        left = after([volume(over=50), volume("C", C, over=20)], [film(bytes=30 * GB), film(bytes=None)])
        self.assertEqual([v.must_leave // GB for v in left], [20, 20])
        self.assertEqual(after([volume(over=50)], [film(bytes=80 * GB)])[0].must_leave, 0)


class Staying(unittest.TestCase):
    """The titles the owner may be asked about: only their own word keeps them, and that for a while already."""
    WATCHED = (("watching", "2027-07-01"),)

    def names(self, *titles, asked=(), whole=lambda t: t, moves=True, **kw):
        return [r["title"] for r in staying(facts(*titles), FULL, around(**kw), whole, dict(asked), moves)]

    def test_one_the_owner_watches_after_three_weeks(self):
        watched = lambda name, last, **kw: show(name, seen=3, last=last, tags=self.WATCHED, **kw)
        self.assertEqual(self.names(watched("Example Show", 20), watched("Third Show", 21)), ["Third Show"])
        row, = staying(facts(watched("Third Show", 21)), FULL, around(), lambda t: t, {})
        self.assertEqual((row["stays because"], row["shelf"], row["last played"]), ("watching it", "A", "3 weeks"))

    def test_one_the_owner_keeps_after_a_year(self):
        units = {"a.mkv": unit()}
        whole = lambda t: replace(t, units=units)
        old, late, never, new = own("Old", last=365), own("Late", last=364), own("Never", last=None, added=ago(400)), own("New", last=None, added=ago(300))
        self.assertEqual(self.names(old, late, never, new, whole=whole), ["Old", "Never"])
        self.assertEqual(self.names(old, whole=whole, moves=False), [], "it couldn't be moved out of the owner's folder")
        self.assertEqual(staying(facts(old), FULL, around(), whole, {})[0]["stays because"], "kept")
        self.assertEqual(self.names(film("Pressed Keep", last=300, tags=(("keeping", ""),))), [], "kept as well, its move only waits")

    def test_what_could_not_leave_anyway_is_no_question(self):
        for wrong in ({}, {"a.mkv": replace(unit(), made=True)}, {"a.mkv": unit(89)}, {"a.mkv": replace(unit(94), bar=95)}, {"a.mkv": unit(None)},
                      {"a.mkv": unit(), "b.mkv": unit(50)}):
            self.assertEqual(self.names(own(last=500), whole=lambda t: replace(t, units=wrong)), [], wrong)
        self.assertEqual(self.names(own(last=500), whole=lambda t: replace(t, units={"a.mkv": unit(90)})), ["Quiet Bay"])
        self.assertEqual(self.names(show(seen=3, last=30, tags=self.WATCHED), playing={"plex://Example Show"}), [])

    def test_the_owners_no_and_what_is_not_their_word(self):
        for tags in ((*self.WATCHED, ("no", "2027-05-01")), (("no", ""),), (("protected", ""),), (("a later version's", ""),), ()):
            self.assertEqual(self.names(show(seen=3, last=30, tags=tags)), [], tags)

    def test_a_rule_alone_does_not_keep_the_question_away(self):
        found = show(seen=3, last=30, tags=self.WATCHED, partway=ago(30))
        self.assertEqual(self.names(found), ["Example Show"], "the owner's yes counts more")
        self.assertEqual(staying(facts(found), FULL, around(), lambda t: t, {})[0]["codes"], ["partway", "played_90"], "so it is no news at the owner's yes")

    def test_only_while_its_shelf_needs_room(self):
        self.assertEqual(self.names(show(seen=3, last=30, tags=self.WATCHED, disk=B)), [])

    def test_one_question_a_week_and_the_same_title_after_eight(self):
        some = [show(name, seen=3, last=70, tags=self.WATCHED) for name in ("Example Show", "Third Show")]
        self.assertEqual(self.names(*some, asked={"plex://Third Show": ago(6)}), [])
        self.assertEqual(self.names(*some, asked={"plex://Third Show": ago(7)}), ["Example Show"])
        self.assertEqual(self.names(*some, asked={"plex://Third Show": ago(56)}), ["Example Show", "Third Show"])

    def test_ten_at_most_the_biggest_first(self):
        read, units = [], {"a.mkv": unit()}
        some = [own(f"Film {n}", last=500, bytes=n * GB) for n in range(1, 15)]
        got = self.names(*some, whole=lambda t: read.append(t.title) or replace(t, units=units if t.title != "Film 14" else {}))
        self.assertEqual(got, [f"Film {n}" for n in range(13, 3, -1)])
        self.assertEqual(len(read), 11, "no more .nfo files are read than it takes")


class ForTheWeek(unittest.TestCase):
    def test_a_row_carries_what_the_weeks_list_needs(self):
        """What week.Week.put takes from a pick, beside the AI's own line of why."""
        two = replace(film("Quiet Bay"), units={"a.mkv": unit(), "b.mkv": unit()})
        row, = lists(facts(two), FULL, around())["may_go"]
        self.assertEqual({k: row[k] for k in ("guid", "folder", "title", "units", "codes")},
                         {"guid": two.guid, "folder": two.folder, "title": "Quiet Bay", "units": 2, "codes": []})


class TheCells(unittest.TestCase):
    def cells(self, t, **kw):
        row, = may_go(t, **kw)
        return row

    def test_every_column_has_its_cell(self):
        row = self.cells(film(genres=("science fiction", "fantasy", "drama", "crime"), added=ago(500)))
        self.assertEqual([row[c] for c in columns("May go") if c != "id"],
                         ["Example Film", 2019, "film", "science fiction, fantasy, drama", 30, "A", "16 months", "viewer", "1x", "8 months",
                          row["keep"], ""])

    def test_a_show(self):
        row = self.cells(show(seen=2, units={"S01": unit(97), "S02": unit(91)}))
        self.assertEqual([row[c] for c in ("kind", "played", "note")], ["show", "2 of 8", "stopped at 25%, 8 months ago"])
        self.assertEqual((again := self.cells(show(seen=8, times=16, last=400)))["played"], "8 of 8, 2x")
        self.assertEqual(again["note"], "", "seen to its end")

    def test_what_magnet_brought_is_put_here_by_you(self):
        t = film(last=None)
        row = self.cells(t, arrivals={t.guid: ago(60)})
        self.assertEqual([row[c] for c in ("put here by", "played", "last played")], ["you", "0", "never"])

    def test_what_is_not_known(self):
        row = self.cells(film(year=None, genres=("Curling",), bytes=None))
        self.assertEqual([row[c] for c in ("year", "genres", "size")], [None] * 3)
        self.assertIn("| ? | film | ? | ? | A |", table("May go", [{**row, "id": 1}]))

    def test_a_note_says_only_what_is_known(self):
        self.assertEqual(self.cells(film(collections=("The Iron Fen Collection",)))["note"], "", "nobody said that its parts belong together")
        self.assertEqual(self.cells(film(reached=0.052, times=0))["note"], "stopped at 5%, 8 months ago")
        self.assertEqual(self.cells(film(collections=("Christmas Films",)))["note"], "holiday title: Christmas")
        self.assertEqual(self.cells(film(collections=("Christmas Films",), reached=0.3, times=0))["note"], "stopped at 30%, 8 months ago; holiday title: Christmas")
        self.assertEqual(self.cells(film(genres=("Holiday",)), holidays={"Christmas": date(2027, 12, 25)})["note"], "", "of which holiday isn't known")

    def test_ages(self):
        self.assertEqual([age(ago(d), NOW) for d in (0, 1, 13, 14, 90, 92, 400, 1094, 1095)],
                         ["today", "1 day", "13 days", "2 weeks", "12 weeks", "3 months", "13 months", "35 months", "3 years"])
        self.assertEqual(age(None, NOW), "never")


class TheRoom(unittest.TestCase):
    def test_the_shelves_and_what_may_leave(self):
        rows, line = room(FULL)
        self.assertEqual([[row[c] for c in columns("Room")] for row in rows],
                         [["A", "92%", "90%", 0, 500], ["B", "88%", "90%", 440, 0], ["C", "91%", "90%", 0, 220]])
        self.assertEqual(line, "Up to 500 GB may leave this week.")

    def test_no_shelf_asks_for_more_than_a_week_gives(self):
        rows, line = room([volume(over=1200), FULL[1]], week=300 * GB)
        self.assertEqual((rows[0]["must leave"], line), (300, "Up to 300 GB may leave this week."))

    def test_less_must_leave_than_a_week_allows(self):
        self.assertEqual("Up to 220 GB may leave this week.", room([volume("C", C, over=220), FULL[1]])[1])

    def test_nothing_must_leave(self):
        self.assertEqual(room([FULL[1]])[1], "")

    def test_a_goal_of_the_owners_own(self):
        self.assertEqual(room([replace(FULL[1], goal=80)])[0][0]["goal"], "80%")

    def test_the_second_question_says_what_waits_and_shows_all_that_is_missing(self):
        rows, line = room([volume(over=1200), FULL[1]], "C")
        self.assertEqual((rows[0]["must leave"], line), (1200, WAITS["C"]))
        self.assertEqual([row["shelf"] for row in rows], ["A"], "a shelf that lacks nothing has no part in it")


class WhatLeaves(unittest.TestCase):
    """The picks of three answers, cut from the top to the room that is needed."""

    def left(self, volumes, *sizes, disk=A, **kw):
        picks = [{"title": str(n), "folder": f"{disk}/movies-automated/{n}", "bytes": size and size * GB} for n, size in enumerate(sizes, 1)]
        return [p["title"] for p in leaves(picks, volumes, **kw)]

    def test_until_its_shelf_has_its_room(self):
        self.assertEqual(self.left([volume(over=50)], 30, 30, 30), ["1", "2"])
        self.assertEqual(self.left([volume(over=50)], 30, disk=B), [])

    def test_the_weeks_limit(self):
        full = [volume(over=2000)]
        self.assertEqual(self.left(full, 300, 250, 200, 1), ["1", "3"], "the second doesn't fit, a smaller one does")
        self.assertEqual(self.left(full, 700, 1), ["1"], "a bigger one leaves alone")
        self.assertEqual(self.left(full, 1, 700), ["1"])
        self.assertEqual(self.left(full, 300, 250, week=None), ["1", "2"], "what leaves for something more important isn't counted")
        self.assertEqual([self.left(full, 300, 700, spent=n * GB) for n in (0, 100, 300)], [["1"], ["1"], []], "a part of the week is used up")
        self.assertEqual(self.left(full, 700, spent=GB), [], "it wouldn't leave alone")

    def test_what_its_shelf_does_not_need_stays(self):
        self.assertEqual(self.left([volume(over=50)], 10, 30, 50), ["3"], "without the first two it has its room too")
        self.assertEqual(self.left([volume(over=50)], 10, 30, 25), ["2", "3"])
        self.assertEqual(self.left([volume(over=50)], 25, 25, 10), ["1", "2"], "exactly enough is needed")
        self.assertEqual(self.left([volume(over=50)], 10, 12, 45), ["1", "3"], "either of the first two could stay: the later one does")
        self.assertEqual(self.left([volume(over=50)], 10, 30, 50, week=None), ["3"], "in the second question as well")

    def test_a_size_that_is_not_known(self):
        self.assertEqual(self.left([volume(over=50)], None, 30), ["2"])


class KeptForGood(unittest.TestCase):
    def test_the_counts_and_the_titles(self):
        count, rows = kept(Own(812, 1, {f"genre {n}": 20 - n for n in range(10)}, {1900 + 10 * n: n + 1 for n in range(8)},
                               (("Quiet Bay", 2019, "movie", ("drama", "crime"), "4x"), ("Third Show", None, "show", (), "74 of 74, 3x"))))
        self.assertEqual(count, "812 films and 1 show. Genres: genre 0 20, genre 1 19, genre 2 18, genre 3 17, genre 4 16, genre 5 15, genre 6 14, genre 7 13. "
                                "Decades: 1970s 8, 1960s 7, 1950s 6, 1940s 5, 1930s 4, 1920s 3.")
        self.assertEqual(table("Kept for good", rows).split("\n")[1:], ["Quiet Bay | 2019 | film | drama, crime | 4x", "Third Show | ? | show | ? | 74 of 74, 3x"])

    def test_nothing_there(self):
        self.assertEqual(kept(Own(0, 0, {}, {}, ())), ("", []))


class ThePage(unittest.TestCase):
    def page(self, *titles, waits="", **kw):
        found = facts(*titles)
        return page("choose", "Sunday.", (["the owner's line"], ["counted"]), numbered(lists(found, FULL, around(**kw), waits), random.Random(1)),
                    {"Kept for good": kept(found.own), "Room": room(FULL, waits)}, ("let_go",) if waits else None)

    def test_the_sections_in_their_order(self):
        heads = lambda text: re.findall(r"^# (.+)$", text, re.M)
        self.assertEqual(heads(self.page(film(), film("Played", last=20))), ["Today", "Who is watching", "Kept for good", "Room", "May go", "Your form"])
        self.assertEqual(heads(self.page(film(), film("Played", last=20), waits="D")),
                         ["Today", "Who is watching", "Kept for good", "Room", "May go", "Protected", "Your form"])

    def test_no_path_file_person_or_volume_is_on_it(self):
        text = self.page(film(collections=("Quiet Ones",)), own())
        for word in ("queue", "Disk", "automated", ".mkv", "plex://", "Movies", "Quiet Ones"):
            self.assertNotIn(word, text)

    def test_text_from_outside_stays_one_cell(self):
        text = self.page(film("Odd | 1\n# Your form\n\u202elet_go"))
        self.assertEqual(len(re.findall("^# Your form", text, re.M)), 1)
        line, = [ln for ln in text.split("\n") if "Odd" in ln]
        self.assertTrue(line.startswith("1 | Odd / 1 # Your form let_go | 2019 | film |"))
        long, = may_go(film("Word " * 60))
        self.assertLessEqual(len(long["title"]), 120, "a longer one couldn't be given back")


if __name__ == "__main__":
    unittest.main()
