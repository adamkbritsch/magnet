"""The owner's clock. The container runs on UTC, but the night, the calendar and "today" are the owner's."""
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

US_DAYS = "Valentine's Day=02-14|Easter=easter|Halloween=10-31|Thanksgiving=11-thu-4|Christmas=12-25"
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
AHEAD_DAYS = 56


class OwnerClock:
    def __init__(self, zone="", clock=time.time):
        """zone: a name like "Europe/Berlin"; "" is UTC."""
        try:
            self.zone = ZoneInfo(zone) if zone else timezone.utc
        except (ZoneInfoNotFoundError, OSError) as e:
            raise ValueError(f"no such time zone: {zone}") from e
        self.clock = clock

    def now(self) -> datetime:
        return datetime.fromtimestamp(self.clock(), self.zone)

    def month(self) -> str:
        return self.now().strftime("%Y-%m")

    def due(self, start: str, end: str, last: str) -> str:
        """Today's date when the wall clock is in [start, end) and the last run wasn't today, else "". On a day that skips
        that hour (03:00 to 04:00 in Helsinki, in March) there is none."""
        today = self.now().date().isoformat()
        return today if self.coming(start, end, last) <= self.clock() else ""

    def coming(self, start: str, end: str, last: str, sundays: bool = False, rest: float = 0) -> float:
        """When a job with that window runs next, as an epoch: now while it is due, and not before rest."""
        since = max(self.clock(), rest)
        day = datetime.fromtimestamp(since, self.zone).date()
        while True:
            if day.isoformat() != last and (day.weekday() == 6 or not sundays):
                at, closed = max(since, min(self._epochs(day, start))), max(self._epochs(day, end))
                while at < closed:              # its first moment, but for the days when the clocks change
                    if f"{day}T{start}" <= datetime.fromtimestamp(at, self.zone).strftime("%Y-%m-%dT%H:%M") < f"{day}T{end}":      # some zones skipped a day
                        return at
                    at += 60 - at % 60
            day += timedelta(days=1)

    def _epochs(self, day, hhmm):
        """That time on that day. The two differ only where the clocks change: it comes twice, or not at all."""
        return [datetime.fromisoformat(f"{day}T{hhmm}").replace(tzinfo=self.zone, fold=fold).timestamp() for fold in (0, 1)]

    def iso(self, at: float) -> str:
        """An epoch on the owner's clock, with its offset."""
        return datetime.fromtimestamp(at, self.zone).isoformat(timespec="seconds")

    def at(self, hhmm: str) -> float:
        """That time today, as an epoch."""
        h, m = hhmm.split(":")
        return self.now().replace(hour=int(h), minute=int(m), second=0, microsecond=0, fold=0).timestamp()


def _easter(year):
    """The anonymous Gregorian algorithm."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = divmod(b, 4)
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return date(year, month, day + 1)


def _day(rule, year):
    """A rule of the list in one year: "easter", "12-25", or "11-thu-4" (the fourth Thursday of November)."""
    if rule == "easter":
        return _easter(year)
    parts = rule.split("-")
    if len(parts) == 3 and parts[1] in WEEKDAYS:
        first = date(year, int(parts[0]), 1)
        return first + timedelta(days=(WEEKDAYS.index(parts[1]) - first.weekday()) % 7 + 7 * (int(parts[2]) - 1))
    month, day = parts
    return date(year, int(month), int(day))


def next_days(day: date, days: str = US_DAYS) -> dict:
    """{a holiday: its next date, today included}, the nearest first. days: "Name=rule|Name=rule"."""
    found = {}
    for entry in days.split("|"):
        name, _, rule = entry.partition("=")
        found[name.strip()] = next(d for d in (_day(rule.strip(), year) for year in (day.year, day.year + 1)) if d >= day)
    return dict(sorted(found.items(), key=lambda one: (one[1], one[0])))


def when(days):
    """How far ahead, in the page's words."""
    if days < 2:
        return ("today", "tomorrow")[days]
    return f"in {days} days" if days < 14 else f"in {days // 7} weeks"


def today_line(day: date, days: str = US_DAYS) -> str:
    """The page's line about today, as PAGES.md has it."""
    coming = [(left, name) for name, on in next_days(day, days).items() if (left := (on - day).days) <= AHEAD_DAYS]
    season = ("Winter", "Spring", "Summer", "Autumn")[day.month % 12 // 3]
    ahead = ", ".join(f"{name} {when(left)}" for left, name in coming) or "nothing special"
    return f"{day:%A}, {day.day} {day:%B} {day.year}. {season}. Coming up: {ahead}."
