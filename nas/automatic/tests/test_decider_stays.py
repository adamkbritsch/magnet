"""Why a title stays: one test for each reason, with the day before and the day after its limit (made-up titles only)."""
import unittest
from datetime import date, datetime, timezone

from automatic.decider.facts import Title, Unit
from automatic.decider.stays import RULES, Around, why
from automatic.nfo.doc import Link
from automatic.nfo.types import Check

NOW, DAY = datetime(2027, 4, 20, 12, tzinfo=timezone.utc).timestamp(), 86400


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
    kw = {"genres": ("Drama",), "collections": (), "tags": (), "finished": (ago(last),) if last else (), **kw}
    return Title(guid="plex://movie/1", kind=kind, title="Example Film", year=2019, minutes=100, folder=folder, pool=pool, bytes=10 ** 9, seasons=None,
                 added=ago(added), stars=None, units={"a.mkv": unit()} if units is None else units, last=ago(last) if last else None, **kw)


class Why(unittest.TestCase):
    def codes(self, t, **around):
        return [r.code for r in why(t, Around(NOW, date(2027, 4, 20), **around))]

    def text(self, t, **around):
        return why(t, Around(NOW, date(2027, 4, 20), **around))[0].text

    def test_a_plain_title_has_no_reason(self):
        self.assertEqual(self.codes(title()), [])
        self.assertEqual(self.codes(title(last=None)), [], "never played is known, and it is no reason")

    def test_played_90_days_ago_stays_and_91_days_ago_does_not(self):
        self.assertEqual((self.codes(title(last=90)), self.codes(title(last=91))), (["played_90"], []))
        self.assertEqual(self.text(title(last=12)), "it was played 12 days ago")

    def test_added_90_days_ago(self):
        self.assertEqual((self.codes(title(added=90)), self.codes(title(added=91))), (["added_90"], []))

    def test_an_arrival_of_magnets_own_stays_4_weeks(self):
        came = lambda days: {"arrivals": {"plex://movie/1": ago(days)}}
        self.assertEqual((self.codes(title(added=28, last=None), **came(28)), self.codes(title(added=29, last=None), **came(29))), (["own_arrival_28"], []))
        self.assertEqual(self.codes(title(added=60, last=40), **came(60)), ["played_90"], "and his 90 days once it was played")

    def test_what_he_brought_back_stays_180_days(self):
        self.assertEqual([self.codes(title(added=100), back={"plex://movie/1": ago(days)}) for days in (180, 181)], [["brought_back_180"], []])

    def test_a_tag_holds_on_its_last_day(self):
        tagged = lambda until: title(tags=(("watching", until),))
        self.assertEqual((self.codes(tagged("2027-04-20")), self.codes(tagged("2027-04-19"))), (["tag"], []))
        self.assertEqual(self.text(tagged("2027-07-01")), "you are watching it, so it stays until 1 July 2027")

    def test_a_tag_without_an_end_never_runs_out(self):
        self.assertEqual(self.codes(title(tags=(("keeping", ""),))), ["kept"])
        self.assertEqual(self.codes(title(tags=(("longer", ""),))), ["tag"])

    def test_a_title_in_his_own_folder_is_kept(self):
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

    def test_somebody_in_the_middle_of_it(self):
        self.assertEqual((self.codes(title(partway=ago(183))), self.codes(title(partway=ago(184)))), (["partway"], []))

    def test_playing_right_now(self):
        self.assertEqual(self.codes(title(), playing={"plex://movie/1"}), ["playing"])

    def test_visionary_has_it(self):
        t = title()
        self.assertEqual(self.codes(t, visionary={t.folder}), ["visionary"])
        self.assertEqual(self.codes(t, visionary=None), ["visionary"], "its list was never read")
        self.assertIn("isn't known", self.text(t, visionary=None))

    def test_a_collection_he_protects(self):
        t = title(collections=("Quiet Ones", "Plain"))
        self.assertEqual((self.codes(t, roles={"Quiet Ones": "protected"}), self.codes(t, roles={"Quiet Ones": "leaning"})), (["protected"], []))

    def test_a_show_whose_season_is_coming_out(self):
        self.assertEqual(self.codes(title("show"), airing={"plex://movie/1"}), ["airing"])

    def test_a_holiday_title_inside_its_season(self):
        t = title(collections=("Christmas Classics",))
        self.assertEqual((self.codes(t, coming=("Christmas",)), self.codes(t, coming=("Easter",))), (["season_of_year"], []))
        self.assertEqual(self.codes(title(genres=("Holiday",)), coming=("Christmas",)), ["season_of_year"])

    def test_played_at_this_time_in_two_years(self):
        may = lambda year: datetime(year, 5, 9, tzinfo=timezone.utc).timestamp()
        for finished, codes in (((may(2026), may(2025)), ["season_of_year"]), ((may(2026), may(2026) - DAY), []), ((may(2026) + 61 * DAY, may(2025)), [])):
            self.assertEqual(self.codes(title(finished=finished)), codes)

    def test_every_reason_is_given_at_once(self):
        t = title(last=3, tags=(("watching", "2027-07-01"),), units={"a.mkv": unit(made=True)})
        self.assertEqual(self.codes(t), ["tag", "played_90", "made_here"])

    def test_only_a_tag_or_a_keep_may_be_asked_about(self):
        found = why(title(last=3, partway=ago(3), added=3, units={"a.mkv": unit(made=True), "b.mkv": unit(number=None)}, collections=("X",),
                          tags=(("watching", "2027-07-01"), ("keeping", ""))),
                    Around(NOW, date(2027, 4, 20), playing={"plex://movie/1"}, visionary=None, roles={"X": "protected"}, airing={"plex://movie/1"}))
        self.assertGreater(len(found), 8)
        self.assertEqual({r.code for r in found if r.asks}, {"tag", "kept"})
        self.assertEqual(len(RULES), len({rule.__name__ for rule in RULES}))


if __name__ == "__main__":
    unittest.main()
