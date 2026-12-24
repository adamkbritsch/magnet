"""Why a title stays: one test for each reason, with the day before and the day after its limit (made-up titles only)."""
import unittest
from datetime import date, datetime, timezone
from types import SimpleNamespace

from automatic.decider.facts import Title, Unit
from automatic.decider.page import GIVES
from automatic.decider.stays import OWNERS, RULES, Around, may_ask, season_ahead, why
from automatic.nfo.doc import Link
from automatic.nfo.types import Check

NOW, DAY = datetime(2027, 4, 20, 12, tzinfo=timezone.utc).timestamp(), 86400
FILM = "plex://movie/1"


def ago(days):
    return NOW - days * DAY


def checks(*seeders):
    """The newest first."""
    return [Check(f"2027-04-{20 - n:02d}T00:00:00Z", s, 0, 0, 3, "scrape", 1) for n, s in enumerate(seeders)]


def link(*seeders, match="exact"):
    return Link(id=f"L{len(seeders)}", match=match, checks=checks(*(seeders or (40,))))


def unit(number=95, links=None, made=False, covered=True):
    return Unit(number, 10 ** 9, tuple([link()] if links is None else links), made, covered)


def title(kind="movie", folder="/queue/Disk1/movies-automated/Example Film (2019)", pool=True, units=None, added=400, last=200, **kw):
    """last: how many days ago the owner finished it."""
    kw = {"genres": ("Drama",), "collections": (), "tags": (), "finished": (ago(last),) if last else (), "times": 1 if last else 0,
          "own_last": ago(last) if last else None, **kw}
    return Title(guid=FILM, kind=kind, title="Example Film", year=2019, minutes=100, folder=folder, pool=pool, bytes=10 ** 9, seasons=None,
                 added=ago(added), stars=None, units={"a.mkv": unit()} if units is None else units, last=ago(last) if last else None, **kw)


class Why(unittest.TestCase):
    def codes(self, t, waits="", **around):
        return [r.code for r in why(t, Around(NOW, date(2027, 4, 20), **around), waits)]

    def text(self, t, **around):
        return why(t, Around(NOW, date(2027, 4, 20), **around))[0].text

    def test_a_plain_title_has_no_reason(self):
        self.assertEqual(self.codes(title()), [])
        self.assertEqual(self.codes(title(last=None)), [], "never played is known, and it is no reason")

    # -- the rules, each with the last day it holds -----------------------------------------------
    def test_the_viewer_played_it(self):
        self.assertEqual((self.codes(title(last=90)), self.codes(title(last=91))), (["played_90"], []))
        self.assertEqual(self.text(title(last=35)), "the viewer played it 5 weeks ago")

    def test_somebody_else_played_it(self):
        theirs = lambda days: title(last=None, others=1, others_last=ago(days))
        self.assertEqual((self.codes(theirs(90)), self.codes(theirs(91))), (["others_90"], []))
        self.assertEqual(self.text(theirs(3)), "someone else in the house played it lately")

    def test_the_viewer_added_it(self):
        unseen = lambda days: title(added=days, last=None)
        self.assertEqual([self.codes(unseen(d)) for d in (30, 31, 183, 184)], [["month"], ["own_183"], ["own_183"], []])
        self.assertEqual(self.codes(title(added=31, last=None, times=1, finished=(ago(400),))), [], "seen before it came here")
        self.assertEqual((self.text(unseen(12)), self.text(unseen(100))),
                         ("the viewer added it 12 days ago", "the viewer added it 3 months ago and hasn't seen it yet"))

    def test_the_viewer_brought_it_back(self):
        self.assertEqual([self.codes(title(), back={FILM: ago(days)}) for days in (30, 31)], [["month"], []])

    def test_an_arrival_of_magnets_own(self):
        came = lambda days, **kw: self.codes(title(added=days, **{"last": None, **kw}), arrivals={FILM: ago(days)})
        self.assertEqual((came(27), came(28)), (["own_arrival_28"], []))
        self.assertEqual(came(20, last=5), ["played_90"], "once it was played, that speaks for it")
        self.assertEqual(self.text(title(added=15, last=None), arrivals={FILM: ago(15)}), "you brought it in 2 weeks ago")
        self.assertEqual(self.codes(title(added=5, last=None), arrivals={FILM: ago(200)}), [], "Plex read it in again: the viewer didn't add it")

    def test_a_comfort_title(self):
        seen = lambda times, days, **kw: title(last=days, times=times, finished=(ago(days),) * times, **kw)
        self.assertEqual([self.codes(seen(*one)) for one in ((3, 365), (3, 366), (2, 200))], [["comfort"], [], []])
        self.assertEqual(self.text(seen(4, 200)), "a comfort title: 4 times")
        self.assertEqual([self.codes(seen(n, 200, kind="show", episodes=(8, 8))) for n in (24, 23)], [["comfort"], []])
        self.assertEqual(self.codes(seen(9, 200, kind="show", episodes=(3, 8))), [], "three episodes, not the show")

    def test_a_season_that_comes(self):
        show = title("show", episodes=(8, 8))
        self.assertEqual([self.codes(show, seasons={FILM: (4, date(2027, 4, 20 + n))}) for n in (-1, 5)], [["new_season"]] * 2)
        self.assertEqual(self.text(show, seasons={FILM: (4, date(2027, 5, 25))}), "season 4 starts in 5 weeks")
        self.assertEqual(self.text(show, seasons={FILM: (4, date(2027, 4, 6))}), "season 4 is still coming out")

    def test_which_season_that_is(self):
        def ep(season, aired, kind="regular"):
            return SimpleNamespace(season=season, aired=aired, kind=kind)
        today = date(2027, 4, 20)
        old = [ep(1, "2025-01-01"), ep(1, "2025-03-01"), ep(0, "2027-05-01", "special")]
        self.assertIsNone(season_ahead(old, today))
        self.assertEqual(season_ahead([*old, ep(2, "2027-07-20"), ep(2, "")], today), (2, date(2027, 7, 20)))
        self.assertIsNone(season_ahead([*old, ep(2, "2027-07-22")], today), "more than 3 months away")
        self.assertEqual(season_ahead([*old, ep(2, "2027-04-01"), ep(2, "2027-04-20")], today), (2, date(2027, 4, 1)), "its last one is out today")
        self.assertIsNone(season_ahead([*old, ep(2, "2027-04-01"), ep(2, "2027-04-19")], today))
        self.assertEqual(season_ahead([*old, ep(2, "2027-04-01"), ep(2, "")], today), (2, date(2027, 4, 1)), "one of its episodes has no day yet")
        self.assertEqual(season_ahead([ep(3, "2027-06-01"), ep(2, "2027-04-19"), ep(2, "2027-05-01")], today), (2, date(2027, 4, 19)), "the one that runs")
        self.assertIsNone(season_ahead([ep(2, "soon")], today))
        self.assertIsNone(season_ahead([ep(2, "2025-04-01"), ep(2, "")], today), "it never came, two years ago")

    def test_a_holiday_title_inside_its_season(self):
        t, on = title(collections=("Christmas Classics",)), lambda *day: {"holidays": {"Easter": date(2028, 4, 16), "Christmas": date(*day)}}
        self.assertEqual([self.codes(t, **on(*day)) for day in ((2027, 6, 1), (2027, 6, 2))], [["season_of_year"], []])
        self.assertEqual(self.text(t, **on(2027, 5, 28)), "a Christmas title, and Christmas is in 5 weeks")

    def test_played_at_this_time_in_two_years(self):
        may = lambda year: datetime(year, 5, 9, tzinfo=timezone.utc).timestamp()
        for finished, codes in (((may(2026), may(2025)), ["season_of_year"]), ((may(2026), may(2026) - DAY), []), ((may(2026) + 61 * DAY, may(2025)), [])):
            self.assertEqual(self.codes(title(finished=finished)), codes)

    def test_the_last_of_its_kind(self):
        west = lambda **kw: title(genres=("Western", "Drama"), **kw)
        self.assertEqual([self.codes(west(), kinds={"western": n, "drama": 40}) for n in (1, 2)], [["last_of_kind"], []])
        self.assertEqual(self.text(west(), kinds={"western": 1}), "the last western here")
        self.assertEqual(self.codes(west(last=None), kinds={"western": 1}), [], "nobody ever played it")

    def test_somebody_in_the_middle_of_it(self):
        self.assertEqual((self.codes(title(partway=ago(183))), self.codes(title(partway=ago(184)))), (["partway"], []))
        self.assertEqual(self.text(title(partway=ago(49))), "someone stopped in the middle of it 7 weeks ago")

    def test_what_the_ai_kept_longer(self):
        longer = lambda until: title(tags=(("longer", until),))
        self.assertEqual((self.codes(longer("2027-04-20")), self.codes(longer("2027-04-19"))), (["kept_longer"], []))
        self.assertEqual(self.text(longer("2027-05-14")), "you kept it longer, until 14 May")

    # -- what they give way to --------------------------------------------------------------------
    def test_a_rule_gives_way_to_what_the_table_says(self):
        held = lambda **kw: {waits: self.codes(title(**kw), waits) for waits in "ABCD"}
        self.assertEqual(held(last=5), dict.fromkeys("ABCD", []))
        self.assertEqual(held(added=5, last=None), {"A": [], "B": [], "C": ["month"], "D": ["month"]})
        self.assertEqual(held(added=5), {"A": [], "B": [], "C": ["month"], "D": ["month"]}, "played long ago, and new here")
        self.assertEqual(held(partway=ago(5)), {"A": [], "B": [], "C": [], "D": ["partway"]})
        self.assertEqual(held(partway=ago(5), last=5)["D"], ["partway"], "all of them must give way")

    def test_what_never_gives_way(self):
        for kw in ({"tags": (("watching", "2027-07-01"),)}, {"units": {"a.mkv": unit(made=True)}}, {"units": {}}, {"units": {"a.mkv": unit(covered=False)}}):
            for waits in "ABCD":
                self.assertEqual(len(self.codes(title(**kw), waits)), 1, kw)

    def test_every_rule_of_the_table_is_here(self):
        made = {rule.__name__: rule for rule in RULES}
        self.assertEqual(set(GIVES) - {"set"}, set(made) & set(GIVES), "a set needs the lists of film series, which aren't here yet")
        self.assertEqual((GIVES["month"], GIVES["comfort"], GIVES["played_90"]), ("AB", "ABC", "ABCD"))

    # -- the plain no -----------------------------------------------------------------------------
    def test_a_tag_holds_on_its_last_day(self):
        tagged = lambda until: title(tags=(("watching", until),))
        self.assertEqual((self.codes(tagged("2027-04-20")), self.codes(tagged("2027-04-19"))), (["tag"], []))
        self.assertEqual(self.text(tagged("2027-07-01")), "you are watching it, so it stays until 1 July 2027")

    def test_a_tag_without_an_end_never_runs_out(self):
        self.assertEqual(self.codes(title(tags=(("keeping", ""),))), ["kept"])
        self.assertEqual(self.codes(title(tags=(("a word of a later version", ""),))), ["tag"], "what isn't known stays")

    def test_the_owners_no_stays_a_no(self):
        said_no = title(tags=(("no", "2027-06-15"),))
        self.assertEqual([self.codes(said_no, waits) for waits in ("", *"ABCD")], [["tag"]] * 5)
        reason = why(said_no, Around(NOW, date(2027, 4, 20)))[0]
        self.assertEqual((reason.text, reason.asks), ("you said that it stays until 15 June 2027", False), "and isn't asked again until then")
        both = title(tags=(("watching", "2027-07-01"), ("no", "2027-06-15")))
        self.assertFalse(why(both, Around(NOW, date(2027, 4, 20)))[0].asks)

    def test_one_the_owner_moved_here_themselves_stays_until_its_last_day(self):
        moved = lambda until, **kw: title(tags=(("moved", until),), **kw)
        self.assertEqual((self.codes(moved("2027-04-20")), self.codes(moved("2027-04-19"))), (["moved"], []))
        reason, = why(moved("2027-05-20"), Around(NOW, date(2027, 4, 20)))
        self.assertEqual((reason.text, reason.told, reason.asks, reason.gives), (*["you moved it here yourself, so it stays until 20 May 2027"] * 2, False, ""))
        self.assertEqual([self.codes(moved("2027-05-20"), waits) for waits in ("", *"ABCD")], [["moved"]] * 5, "no pick of the AI's gets past it")
        self.assertEqual(may_ask(moved("2027-05-20"), Around(NOW, date(2027, 4, 20))), "", "it is no question for the AI")

    def test_only_the_owners_own_yes_gets_past_what_they_moved_here(self):
        moved = lambda *tags, **kw: title(tags=(("moved", "2027-05-20"), *tags), **kw)
        self.assertEqual(self.codes(moved(last=3, partway=ago(3), added=9), OWNERS), [], "it gets past all that gives way to A too")
        self.assertEqual(self.codes(moved(units={"a.mkv": unit(made=True)}), OWNERS), ["made_here"])
        for tag, said in ((("watching", "2027-04-25"), "you are watching it, so it stays until 25 April 2027"), (("no", ""), "you said that it stays")):
            self.assertEqual([r.text for r in why(moved(tag), Around(NOW, date(2027, 4, 20)), OWNERS)], [said], "another tag holds it all the same")
        self.assertEqual(self.codes(moved(("keeping", "")), OWNERS), ["kept"])

    def test_the_same_reason_told_to_the_owner(self):
        told = lambda t: why(t, Around(NOW, date(2027, 4, 20)))[0].told
        self.assertEqual(told(title(added=100, last=None)), "you added it 3 months ago and haven't seen it yet")
        self.assertEqual(told(title(last=5)), "you played it 5 days ago")
        self.assertEqual(told(title(tags=(("longer", "2027-05-14"),))), "the AI kept it longer, until 14 May")
        self.assertEqual(told(title(tags=(("watching", "2027-07-01"),))), "you are watching it, so it stays until 1 July 2027")

    def test_a_title_in_the_owners_own_folder_is_kept(self):
        mine = title(folder="/queue/Disk1/Movies/Example Film (2019)", pool=False, units={})
        self.assertEqual(self.codes(mine), ["kept"])

    def test_a_title_in_several_folders_is_not_known(self):
        self.assertEqual(self.codes(title(folder="", pool=False, units={})), ["not_known"])

    def test_nothing_known_stays(self):
        self.assertEqual(self.codes(title(units={})), ["not_known"], "there is no .nfo that can be read")

    def test_never_checked_says_so_and_not_unhealthy(self):
        for u in (unit(number=None, links=[], covered=False), unit(number=None), unit(links=[Link(id="L1", match="exact")])):
            t = title(units={"a.mkv": unit(), "b.mkv": u})
            self.assertEqual((self.codes(t), self.text(t)), (["unchecked"], "its links were not checked yet"))

    def test_a_file_no_link_describes_and_one_made_here(self):
        self.assertEqual(self.codes(title(units={"S01": unit(), "S02": unit(number=45, covered=False)})), ["no_link"])
        self.assertEqual(self.codes(title(units={"a.mkv": unit(made=True, links=[], covered=False, number=0)})), ["made_here"])

    def test_no_reason_says_that_a_title_comes_back(self):
        weak = link(*range(1, 9), match="source-unverified")
        t = title(units={"a.mkv": unit(made=True), "b.mkv": unit(number=None), "c.mkv": unit(number=45, covered=False), "d.mkv": unit(links=[weak])})
        said = {r.code: r.text for r in why(t, Around(NOW, date(2027, 4, 20)))}
        self.assertEqual(said, {"made_here": "it was made here, so no other copy is like it", "unchecked": "its links were not checked yet",
                                "no_link": "no working link", "unverified": "its links are not verified",
                                "fading": "its links lost more than half of the people who share them"})

    def test_links_nobody_could_verify(self):
        weak = link(40, match="source-unverified")
        self.assertEqual(self.codes(title(units={"a.mkv": unit(links=[weak])})), ["unverified"])
        self.assertEqual(self.codes(title(units={"a.mkv": unit(links=[weak, link(9)])})), [])

    def test_links_that_lose_half_their_seeders_hold_it(self):
        fading = lambda *links: self.codes(title(units={"a.mkv": unit(links=links)}))
        self.assertEqual(fading(link(49, 60, 70, 80, 90, 95, 99, 100)), ["fading"])
        self.assertEqual(fading(link(50, 60, 70, 80, 90, 95, 99, 100)), [], "just half")
        self.assertEqual(fading(link(49, 60, 70, 80, 90, 95, 100)), [], "only once there are 8 checks")
        self.assertEqual(fading(link(49, 60, 70, 80, 90, 95, 99, 100, 20)), ["fading"], "an older check doesn't count")
        self.assertEqual(fading(link(10, 60, 70, 80, 90, 95, 99, 100), link(200, 60, 70, 80, 90, 95, 99, 100)), [], "all of its links together")

    def test_playing_right_now(self):
        self.assertEqual(self.codes(title(), playing={FILM}), ["playing"])

    def test_visionary_has_it(self):
        t = title()
        self.assertEqual(self.codes(t, visionary={t.folder}), ["visionary"])
        self.assertEqual(self.codes(t, visionary=None), ["visionary"], "its list was never read")
        self.assertIn("isn't known", self.text(t, visionary=None))

    def test_a_collection_the_owner_protects(self):
        t = title(collections=("Quiet Ones", "Plain"))
        self.assertEqual((self.codes(t, roles={"Quiet Ones": "protected"}), self.codes(t, roles={"Quiet Ones": "leaning"})), (["protected"], []))

    def test_every_reason_is_given_at_once(self):
        t = title(last=3, tags=(("watching", "2027-07-01"),), units={"a.mkv": unit(made=True)})
        self.assertEqual(self.codes(t), ["tag", "made_here", "played_90"])

    def test_only_a_tag_or_a_keep_may_be_asked_about(self):
        found = why(title(last=3, partway=ago(3), added=3, units={"a.mkv": unit(made=True), "b.mkv": unit(number=None)}, collections=("X",),
                          tags=(("watching", "2027-07-01"), ("keeping", ""))),
                    Around(NOW, date(2027, 4, 20), playing={FILM}, visionary=None, roles={"X": "protected"}))
        self.assertGreater(len(found), 8)
        self.assertEqual({r.code for r in found if r.asks}, {"tag", "kept"})
        self.assertEqual(len(RULES), len({rule.__name__ for rule in RULES}))


if __name__ == "__main__":
    unittest.main()
