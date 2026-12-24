"""The owner's clock: when the night's job is due, and what the page says about today."""
import unittest
from datetime import date, datetime, timedelta, timezone

from automatic.decider.clock import OwnerClock, today_line


class Clock(unittest.TestCase):
    def at(self, iso):
        self.now = datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()

    def clock(self):
        return self.now

    def days_run(self, zone, day, start, end):
        """The dates a job ran on, asked every 30 seconds from the day before to the day after."""
        c, last, ran = OwnerClock(zone, self.clock), "", []
        first = datetime.fromisoformat(day).replace(tzinfo=timezone.utc) - timedelta(hours=14)
        for i in range(52 * 120):
            self.now = first.timestamp() + 30 * i
            due = c.due(start, end, last)
            if due:
                last = due
                ran.append(due)
        return ran

    def test_the_window_opens_on_the_owners_clock(self):
        self.at("2027-01-14T18:30:00Z")
        tokyo, utc = OwnerClock("Asia/Tokyo", self.clock), OwnerClock("", self.clock)
        self.assertEqual(tokyo.due("03:30", "03:57", ""), "2027-01-15")
        self.assertEqual(tokyo.due("03:30", "03:57", "2027-01-14"), "2027-01-15")
        self.assertEqual(tokyo.due("03:30", "03:57", "2027-01-15"), "")
        self.assertEqual(utc.due("03:30", "03:57", ""), "")
        self.at("2027-01-14T18:29:59Z")
        self.assertEqual(tokyo.due("03:30", "03:57", ""), "")
        self.at("2027-01-14T18:57:00Z")
        self.assertEqual(tokyo.due("03:30", "03:57", ""), "")

    def test_once_a_day_also_when_the_clocks_change(self):
        # Berlin: 02:00 to 03:00 is skipped on 2027-03-28 and comes twice on 2027-10-31.
        for day in ("2027-03-28", "2027-10-31"):
            before = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
            after = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
            ran = self.days_run("Europe/Berlin", day, "02:30", "03:30")
            self.assertEqual([d for d in ran if d == day], [day])
            self.assertEqual(ran, sorted(set(ran)), "no date twice")
            self.assertLessEqual(set(ran), {before, day, after})

    def test_once_a_day_also_when_the_calendar_skips_one(self):
        # Apia went from the 29th straight to the 31st of December 2011.
        self.assertEqual(self.days_run("Pacific/Apia", "2011-12-30", "03:30", "03:57"), ["2011-12-29", "2011-12-31", "2012-01-01"])
        self.assertEqual(self.coming("Pacific/Apia", "2011-12-29T14:00:00Z", "03:30", "03:57", "2011-12-29"), "2011-12-31T03:30:00+14:00")

    def coming(self, zone, at, start, end, last="", **kw):
        self.at(at)
        c = OwnerClock(zone, self.clock)
        return c.iso(c.coming(start, end, last, **kw))

    def test_when_a_window_comes_next(self):
        night = ("03:30", "03:57")
        for at, last, comes in (("2027-01-15T10:00:00Z", "2027-01-14", "2027-01-15T03:30:00-07:00"), ("2027-01-15T10:45:20Z", "2027-01-14", "2027-01-15T03:45:20-07:00"),
                                ("2027-01-15T10:45:20Z", "2027-01-15", "2027-01-16T03:30:00-07:00"), ("2027-01-15T10:57:00Z", "2027-01-14", "2027-01-16T03:30:00-07:00"),
                                ("2027-01-15T10:00:00Z", "", "2027-01-15T03:30:00-07:00")):
            self.assertEqual(self.coming("America/Denver", at, *night, last), comes, (at, last))

    def test_it_comes_no_sooner_than_the_rest_is_over(self):
        self.at("2027-01-15T10:40:00Z")
        rest = self.now
        self.assertEqual(self.coming("America/Denver", "2027-01-15T10:31:00Z", "03:30", "03:57", rest=rest), "2027-01-15T03:40:00-07:00")
        self.assertEqual(self.coming("America/Denver", "2027-01-15T10:31:00Z", "03:30", "03:35", rest=rest), "2027-01-16T03:30:00-07:00")

    def test_on_a_sunday_only(self):
        for at, last, comes in (("2027-01-15T10:00:00Z", "", "2027-01-17"), ("2027-01-17T18:00:00Z", "", "2027-01-24"), ("2027-01-17T12:00:00Z", "2027-01-17", "2027-01-24"),
                                ("2027-03-10T12:00:00Z", "", "2027-03-14")):       # that one is an hour shorter
            self.assertEqual(self.coming("America/Denver", at, "04:05", "10:00", last, sundays=True)[:16], comes + "T04:05", at)

    def test_the_offset_is_the_one_of_that_day_when_the_clocks_change(self):
        for zone, at, start, end, comes in (
                ("America/Denver", "2027-03-13T19:00:00Z", "03:30", "03:57", "2027-03-14T03:30:00-06:00"),
                ("America/Denver", "2027-11-06T19:00:00Z", "03:30", "03:57", "2027-11-07T03:30:00-07:00"),
                ("Europe/Helsinki", "2027-03-27T19:00:00Z", "03:30", "03:57", "2027-03-29T03:30:00+03:00"),       # the 28th has no such time
                ("Europe/Berlin", "2027-03-27T19:00:00Z", "02:30", "04:00", "2027-03-28T03:00:00+02:00"),         # its first half is skipped
                ("Europe/Berlin", "2027-10-30T19:00:00Z", "02:30", "02:50", "2027-10-31T02:30:00+02:00"),
                ("Europe/Berlin", "2027-10-31T00:55:00Z", "02:30", "02:50", "2027-10-31T02:30:00+01:00")):        # it comes twice
            self.assertEqual(self.coming(zone, at, start, end), comes)

    def test_an_unknown_zone_is_an_error(self):
        for bad in ("Nowhere/Town", "../etc/passwd"):
            with self.assertRaises(ValueError, msg=bad):
                OwnerClock(bad)

    def test_the_month_and_a_time_today(self):
        self.at("2027-04-30T22:30:00Z")
        c = OwnerClock("Europe/Berlin", self.clock)
        self.assertEqual((c.month(), c.now().date().isoformat()), ("2027-05", "2027-05-01"))
        self.assertEqual(datetime.fromtimestamp(c.at("03:57"), timezone.utc).isoformat(), "2027-05-01T01:57:00+00:00")


class Today(unittest.TestCase):
    def test_today(self):
        for day, line in (
                (date(2027, 3, 14), "Sunday, 14 March 2027. Spring. Coming up: Easter in 2 weeks."),
                (date(2027, 12, 22), "Wednesday, 22 December 2027. Winter. Coming up: Christmas in 3 days, Valentine's Day in 7 weeks."),
                (date(2027, 5, 20), "Thursday, 20 May 2027. Spring. Coming up: nothing special."),
                (date(2027, 12, 25), "Saturday, 25 December 2027. Winter. Coming up: Christmas today, Valentine's Day in 7 weeks."),
                (date(2027, 10, 30), "Saturday, 30 October 2027. Autumn. Coming up: Halloween tomorrow, Thanksgiving in 3 weeks, Christmas in 8 weeks."),
                (date(2027, 2, 6), "Saturday, 6 February 2027. Winter. Coming up: Valentine's Day in 8 days, Easter in 7 weeks.")):
            self.assertEqual(today_line(day), line)

    def test_a_holiday_drops_out_beyond_eight_weeks(self):
        self.assertIn("Christmas in 8 weeks", today_line(date(2027, 10, 30)))
        self.assertNotIn("Christmas", today_line(date(2027, 10, 29)))

    def test_another_list_of_days(self):
        self.assertEqual(today_line(date(2027, 6, 1), "Midsummer=06-24|May Day=05-01"),
                         "Tuesday, 1 June 2027. Summer. Coming up: Midsummer in 3 weeks.")
        self.assertEqual(today_line(date(2027, 11, 1), "Fourth Thursday=11-thu-4"),
                         "Monday, 1 November 2027. Autumn. Coming up: Fourth Thursday in 3 weeks.")

    def test_a_list_that_cannot_be_read_is_an_error(self):
        for bad in ("Midsummer", "Midsummer=24-06", "X=11-day-4"):
            with self.assertRaises(ValueError, msg=bad):
                today_line(date(2027, 6, 1), bad)


if __name__ == "__main__":
    unittest.main()
