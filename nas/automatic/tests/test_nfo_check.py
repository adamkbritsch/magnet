"""W4 Task 6: reading a scrape (or qB's tracker list) into a Check, and what a Check means."""
import unittest
import datetime
import itertools

from automatic.nfo.check import (SCRAPE_JOB_MAX, abandon, add_check, apply_result, due, interpret, interpret_qb, is_alive,
                                 is_zero, metadata_verdict, needs_metadata_check, revived, scrape_jobs, status,
                                 zero_streak)
from automatic.nfo.constants import CHECKS_KEPT
from automatic.nfo.types import Check

AT = "2026-12-21T12:00:00+00:00"


def pt(seeders, leechers=0, completed=0, tracker="udp://t.example.invalid:1337/announce"):
    """One tracker that answered."""
    return {"tracker": tracker, "ok": True, "seeders": seeders, "leechers": leechers, "completed": completed}


def nok(tracker="udp://quiet.example.invalid:6969/announce"):
    """One tracker that gave no answer: no counts at all, never zeros."""
    return {"tracker": tracker, "ok": False}


def qb(url, status, seeds, leeches=0, downloaded=0):
    return {"url": url, "status": status, "tier": 0, "num_peers": 0, "num_seeds": seeds,
            "num_leeches": leeches, "num_downloaded": downloaded, "msg": ""}


class InterpretTest(unittest.TestCase):
    def test_scrape_interpretation_lone_one_not_alive(self):
        c = interpret([pt(1), pt(0), pt(0)], AT)
        self.assertEqual((c.seeders, c.trackers, c.confirmed, c.method, c.at), (1, 3, 1, "scrape", AT))
        self.assertFalse(is_alive(c))
        self.assertFalse(is_zero(c))
        self.assertEqual(status([c]), "no-seeders")

    def test_one_confirmed_on_second_tracker_is_alive(self):
        c = interpret([pt(1), pt(1), pt(0)], AT)
        self.assertEqual((c.seeders, c.confirmed), (1, 2))
        self.assertTrue(is_alive(c))
        self.assertEqual(status([c]), "alive")
        self.assertTrue(is_alive(interpret([pt(2), pt(0)], AT)))          # ALIVE_MIN_SEEDERS on its own

    def test_dead_only_when_every_answering_tracker_says_zero(self):
        self.assertTrue(is_zero(interpret([pt(0), pt(0), nok()], AT)))
        self.assertFalse(is_zero(interpret([pt(0), pt(3)], AT)))

    def test_no_answer_is_unchecked_not_dead(self):
        c = interpret([nok(), nok("http://other.example.invalid/announce")], AT)
        self.assertEqual((c.seeders, c.trackers, c.confirmed), (0, 0, 0))
        self.assertFalse(is_zero(c))
        self.assertFalse(is_alive(c))
        self.assertEqual(status([c]), "unchecked")
        self.assertEqual(status([]), "unchecked")

    def test_counts_come_from_the_best_tracker(self):
        c = interpret([pt(3, leechers=9, completed=100), pt(7, leechers=2, completed=40), pt(5, leechers=30)], AT)
        self.assertEqual((c.seeders, c.leechers, c.completed), (7, 2, 40))

    def test_qb_rows_skip_disabled_and_minus_one(self):
        rows = [qb("** [DHT] **", 2, 40), qb("** [PeX] **", 2, 12), qb("** [LSD] **", 0, 0),   # swarm, not trackers
                qb("udp://a.example.invalid:1337/announce", 2, 4, leeches=3, downloaded=50),
                qb("udp://b.example.invalid:1337/announce", 2, -1),          # working, but no count: no answer
                qb("udp://c.example.invalid:1337/announce", 4, 0),           # not working
                qb("udp://d.example.invalid:1337/announce", 0, 9),           # disabled
                qb("udp://e.example.invalid:1337/announce", 2, 1)]
        c = interpret_qb(rows, AT)
        self.assertEqual((c.seeders, c.leechers, c.completed, c.trackers, c.confirmed, c.method),
                         (4, 3, 50, 2, 2, "qb"))
        self.assertEqual(interpret_qb([qb("udp://b.example.invalid:1337/announce", 2, -1)], AT).trackers, 0)

    def test_add_check_keeps_newest_eight(self):
        def at(i):
            return "2026-12-%02dT00:00:00+00:00" % (i + 1)
        checks = []
        for i in range(10):
            checks = add_check(checks, Check(at(i), i, 0, 0, 1, "scrape", 1 if i else 0))
        self.assertEqual(len(checks), CHECKS_KEPT)
        self.assertEqual([c.at for c in checks], [at(i) for i in range(9, 1, -1)])     # newest first
        self.assertEqual(status(checks), "alive")                                       # the newest decides


UTC = datetime.timezone.utc
NOW = datetime.datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


def ago(**kw):
    return (NOW - datetime.timedelta(**kw)).isoformat(timespec="seconds")


def ck(seeders, trackers=1, at=AT):
    return Check(at, seeders, 0, 0, trackers, "scrape", 1 if seeders else 0)


NOK = Check(AT, 0, 0, 0, 0, "scrape", 0)     # nobody answered


class ScheduleTest(unittest.TestCase):
    def test_new_link_is_due_at_once(self):
        self.assertTrue(due({"status": "unchecked", "last_check": "", "abandoned": None}, NOW))

    def test_active_link_due_after_seven_days(self):
        self.assertFalse(due({"status": "alive", "last_check": ago(days=6, hours=23), "abandoned": None}, NOW))
        self.assertTrue(due({"status": "alive", "last_check": ago(days=7), "abandoned": None}, NOW))

    def test_dead_link_rechecked_monthly_for_six_months(self):
        gone = {"reason": "dead-a-month", "since": ago(days=40), "recheck_until": (NOW + datetime.timedelta(days=100)).isoformat()}
        self.assertFalse(due({"status": "no-seeders", "last_check": ago(days=29), "abandoned": gone}, NOW))
        self.assertTrue(due({"status": "no-seeders", "last_check": ago(days=30), "abandoned": gone}, NOW))
        over = dict(gone, recheck_until=ago(days=1))
        self.assertFalse(due({"status": "no-seeders", "last_check": ago(days=31), "abandoned": over}, NOW))

    def test_wrong_and_displaced_are_never_due(self):
        for reason in ("wrong", "displaced"):
            with self.subTest(reason=reason):
                gone = {"reason": reason, "since": ago(days=90), "recheck_until": ""}
                self.assertFalse(due({"status": "alive", "last_check": ago(days=90), "abandoned": gone}, NOW))

    def test_zero_streak_skips_no_answer_and_breaks_on_lone_one(self):
        self.assertEqual(zero_streak([ck(0), NOK, ck(0), ck(0), ck(1), ck(0)]), 3)
        self.assertEqual(zero_streak([NOK, NOK]), 0)

    def test_four_zero_weeks_need_metadata_check(self):
        self.assertFalse(needs_metadata_check([ck(0), ck(0), ck(0), NOK]))
        self.assertTrue(needs_metadata_check([ck(0), NOK, ck(0), ck(0), ck(0)]))

    def test_dead_a_month_needs_failed_metadata_too(self):
        zeros = [ck(0)] * 4
        self.assertIsNone(abandon(zeros, "ok", NOW))
        self.assertIsNone(abandon([ck(0)] * 3, "dead", NOW))         # not yet four weeks of zeros
        self.assertEqual(abandon(zeros, "dead", NOW), ("dead-a-month", "2027-06-21T12:00:00+00:00"))

    def test_metadata_wrong_abandons_at_once(self):
        self.assertEqual(abandon([ck(5)], "wrong", NOW), ("wrong", ""))

    def test_recheck_until_is_six_calendar_months(self):
        end_of_august = datetime.datetime(2026, 8, 31, 9, 30, tzinfo=UTC)
        self.assertEqual(abandon([ck(0)] * 4, "dead", end_of_august), ("dead-a-month", "2027-02-28T09:30:00+00:00"))

    def test_revived_after_two_checks_of_two_seeders(self):
        self.assertTrue(revived([ck(2), ck(2)]))
        self.assertFalse(revived([ck(2), ck(1)]))
        self.assertTrue(revived([ck(2), NOK, ck(2)]))
        self.assertFalse(revived([ck(5)]))                            # one check is not REVIVE_CHECKS of them

    def test_scrape_jobs_split_at_2000(self):
        ids = (f"job{i}" for i in itertools.count())
        links = [{"infohash": f"{i:040x}", "trackers": ["udp://t.example.invalid:1337/announce"]} for i in range(4500)]
        links.append({"infohash": f"{7:040x}", "trackers": ["udp://u.example.invalid:80/announce"]})   # one hash, two links
        jobs = scrape_jobs(links, lambda: next(ids))
        self.assertEqual(SCRAPE_JOB_MAX, 2000)
        self.assertEqual([len(j["items"]) for j in jobs], [2000, 2000, 500])
        self.assertEqual([(j["id"], j["kind"]) for j in jobs], [("job0", "scrape"), ("job1", "scrape"), ("job2", "scrape")])
        seven = next(it for it in jobs[0]["items"] if it["infohash"] == f"{7:040x}")
        self.assertEqual(seven["trackers"], ["udp://t.example.invalid:1337/announce", "udp://u.example.invalid:80/announce"])

    def test_pack_missing_a_covered_episode_is_wrong(self):
        files = [("Example.Show.S01E01.1080p.mkv", 900), ("Example.Show.S01E02E03.1080p.mkv", 1800), ("sample.txt", 1)]
        self.assertEqual(metadata_verdict(files, None, ["S01E01", "S01E03"]), "ok")
        self.assertEqual(metadata_verdict(files, None, ["S01E01", "S01E04"]), "wrong")
        self.assertEqual(metadata_verdict(files, None, ["S01E02-E03"]), "ok")          # W1's episode_key spelling
        self.assertEqual(metadata_verdict([("Example.Show.2026.03.14.mkv", 9)], None, ["2026-03-14"]), "ok")
        self.assertEqual(metadata_verdict([("Example.Show.2026.03.14.mkv", 9)], None, ["2026-03-15"]), "wrong")
        self.assertEqual(metadata_verdict(None, 1000, ["S01E01"]), "dead")

    def test_pack_verdict_reads_w1s_covers_grammar(self):
        season_one = [("Example.Show.S01E01.mkv", 9), ("Example.Show.S01E02.mkv", 9)]
        self.assertEqual(metadata_verdict(season_one, None, "S01"), "ok")                # a season pack (W1: kind season-pack, covers S0N)
        self.assertEqual(metadata_verdict(season_one, None, "S01-S02"), "wrong")         # no season 2 in it
        self.assertEqual(metadata_verdict(season_one + [("Example.Show.S02E01.mkv", 9)], None, "S01-S02"), "ok")
        three_five = [("Example.Show.S02E03.mkv", 9), ("Example.Show.S02E05.mkv", 9)]
        self.assertEqual(metadata_verdict(three_five, None, "S02E03-E05"), "wrong")      # E04 is in the range
        self.assertEqual(metadata_verdict(three_five + [("Example.Show.S02E04.mkv", 9)], None, "S02E03-E05"), "ok")
        self.assertEqual(metadata_verdict(season_one, None, "S01E01,S01E02"), "ok")      # the DB keeps covers comma-joined
        self.assertEqual(metadata_verdict(season_one, None, "S01E01, S01E03"), "wrong")
        self.assertEqual(metadata_verdict(season_one, None, "season one"), "ok")         # unreadable covers: can't judge, never "wrong"

    def test_pack_whose_names_cant_be_read_is_not_wrong(self):
        unnamed = [("Example Show - 01.mkv", 900), ("Example Show - 02.mkv", 900)]
        self.assertEqual(metadata_verdict(unnamed, None, "S01"), "ok")
        self.assertEqual(metadata_verdict([("Example.Show.1x01.mkv", 900)], None, "S01E01"), "ok")
        self.assertEqual(metadata_verdict([("Example.Show.S02E01.mkv", 900)], None, "S01"), "wrong")   # readable and missing

    def test_movie_size_within_fifteen_percent(self):
        files = [("Example.Film.2017.mkv", 1_000), ("Example.Film.2017.sample.mkv", 50)]
        self.assertEqual(metadata_verdict(files, 1_150, []), "ok")
        self.assertEqual(metadata_verdict(files, 1_200, []), "wrong")
        self.assertEqual(metadata_verdict(files, None, []), "ok")      # nothing on the NAS to compare with
        self.assertEqual(metadata_verdict([("readme.txt", 5)], 1_000, []), "wrong")


def at_day(d):
    return (NOW - datetime.timedelta(days=100 - d)).isoformat(timespec="seconds")


class ApplyResultTest(unittest.TestCase):
    def link(self, checks, status="no-seeders", abandoned=None):
        return {"checks": checks, "status": status, "last_check": checks[0].at if checks else "", "abandoned": abandoned}

    def test_apply_result_appends_and_restatuses(self):
        out = apply_result(self.link([ck(0, at=at_day(1))]), ck(5, at=at_day(8)), NOW)
        self.assertEqual([c.at for c in out["checks"]], [at_day(8), at_day(1)])
        self.assertEqual((out["status"], out["needs_metadata"], out["revive"]), ("alive", False, False))
        quiet = apply_result(self.link([ck(5, at=at_day(1))], "alive"), Check(at_day(8), 0, 0, 0, 0, "scrape", 0), NOW)
        self.assertEqual(quiet["status"], "alive")                         # nobody answered: the old answer stands

    def test_apply_result_flags_metadata_on_fourth_zero(self):
        three = [ck(0, at=at_day(d)) for d in (15, 8, 1)]
        self.assertFalse(apply_result(self.link(three[1:]), ck(0, at=at_day(22)), NOW)["needs_metadata"])
        fourth = apply_result(self.link(three), ck(0, at=at_day(22)), NOW)
        self.assertEqual((fourth["needs_metadata"], fourth["status"]), (True, "no-seeders"))
        four = [ck(0, at=at_day(d)) for d in (22, 15, 8, 1)]
        nok = Check(at_day(29), 0, 0, 0, 0, "scrape", 0)
        self.assertFalse(apply_result(self.link(four), nok, NOW)["needs_metadata"])      # no fresh zero, no new ask
        gone = {"reason": "dead-a-month", "since": at_day(23), "recheck_until": (NOW + datetime.timedelta(days=60)).isoformat()}
        self.assertFalse(apply_result(self.link(four, "abandoned", gone), ck(0, at=at_day(53)), NOW)["needs_metadata"])

    def test_apply_result_revives_abandoned_dead_link(self):
        gone = {"reason": "dead-a-month", "since": at_day(30), "recheck_until": (NOW + datetime.timedelta(days=60)).isoformat()}
        before = [ck(9, at=at_day(20)), ck(9, at=at_day(10))]             # seeders from before it was abandoned don't count
        first = apply_result(self.link(before, "abandoned", gone), ck(2, at=at_day(60)), NOW)
        self.assertEqual((first["revive"], first["status"]), (False, "abandoned"))
        second = apply_result(self.link(first["checks"], "abandoned", gone), ck(3, at=at_day(90)), NOW)
        self.assertEqual((second["revive"], second["status"]), (True, "alive"))
        wrong = dict(gone, reason="wrong", recheck_until="")
        twice = [ck(5, at=at_day(60)), ck(5, at=at_day(45))]
        self.assertFalse(apply_result(self.link(twice, "abandoned", wrong), ck(5, at=at_day(90)), NOW)["revive"])


if __name__ == "__main__":
    unittest.main()
