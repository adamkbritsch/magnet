"""W4 Task 16 (store part): the live queue's lease and result functions behind /v1/nfo/live/*. Made-up names."""
import datetime
import unittest

from automatic.nfo import search
from automatic.nfo.search import LIVE_LEASE_S, LIVE_MAX_LEASES, add_live, live_next, live_result, take_live_results

UTC = datetime.timezone.utc
T0 = datetime.datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


class DictStore:
    def __init__(self):
        self.kv = {}

    def get(self, key, default=None):
        return self.kv.get(key, default)

    def put(self, key, value):
        self.kv[key] = value


def later(**kw):
    return T0 + datetime.timedelta(**kw)


RESULT = {"outcome": "results", "results": [{"name": "Example.Film.2017.1080p.WEB-DL.x264.DDP5.1-GRP",
                                             "magnet": "magnet:?xt=urn:btih:" + "ab" * 20, "seeders": 9,
                                             "leechers": 1, "size": 2000, "page": "https://example.invalid/t/1"}]}


class LiveQueueTest(unittest.TestCase):
    def setUp(self):
        self.store = DictStore()
        for n in range(5):
            add_live(self.store, f"Example Film {n} 2017 1080p", "movie", [[f"/queue/Vol/Movies/F{n}/movie.nfo", ""]], later(seconds=n))

    def test_live_items_carry_their_nfo_folder(self):
        out = live_next(self.store, "1337x", 25, now=later(minutes=2))
        self.assertEqual([i["nfo_target"] for i in out["items"]], [f"/queue/Vol/Movies/F{n}" for n in range(5)])

    def test_live_items_dedupe_by_query_and_join_units(self):
        add_live(self.store, "Example Film 0 2017 1080p", "movie", [["/queue/Vol/Movies/Other/movie.nfo", ""]], later(minutes=1))
        out = live_next(self.store, "1337x", 25, now=later(minutes=2))
        self.assertEqual(len(out["items"]), 5)
        units = search._live_items(self.store)
        first = next(v for v in units.values() if v["query"] == "Example Film 0 2017 1080p")
        self.assertEqual(len(first["units"]), 2)

    def test_live_next_leases_and_counts_remaining(self):
        out = live_next(self.store, "1337x", 2, now=later(minutes=1))
        self.assertEqual([i["query"] for i in out["items"]], ["Example Film 0 2017 1080p", "Example Film 1 2017 1080p"])
        self.assertEqual(out["items"][0]["target"], "movie")
        self.assertEqual(out["items"][0]["min_seeders"], 2)
        self.assertNotIn("page", out["items"][0])
        self.assertEqual(out["remaining"], 3)
        again = live_next(self.store, "1337x", 10, now=later(minutes=2))     # within the lease: the other three
        self.assertEqual(len(again["items"]), 3)
        self.assertEqual(again["remaining"], 0)
        self.assertEqual(live_next(self.store, "1337x", 10, now=later(minutes=3))["items"], [])
        self.assertEqual(live_next(self.store, "nyaa", 10, now=later(minutes=3)), {"items": [], "remaining": 0})
        back = live_next(self.store, "1337x", 100, now=later(minutes=1, seconds=LIVE_LEASE_S + 1))
        self.assertEqual(len(back["items"]), 2)                               # the first two leases ran out
        self.assertNotEqual(back["items"][0]["id"], out["items"][0]["id"])   # a new lease, a new id

    def test_live_next_limit_is_kept_between_1_and_100(self):
        self.assertEqual(len(live_next(self.store, "1337x", 0, now=later(minutes=1))["items"]), 1)
        for n in range(150):
            add_live(self.store, f"Example Show S01E{n:02d}", "episode", [["/queue/Vol/TV/S/tvshow.nfo", f"S01E{n:02d}"]], later(minutes=2))
        self.assertEqual(len(live_next(self.store, "1337x", 500, now=later(minutes=3))["items"]), 100)

    def test_item_leased_three_times_without_a_result_is_dropped(self):
        self.assertEqual(LIVE_MAX_LEASES, 3)
        t = later(minutes=1)
        for n in range(LIVE_MAX_LEASES):
            got = live_next(self.store, "1337x", 1, now=t)["items"]
            self.assertEqual(got[0]["query"], "Example Film 0 2017 1080p")
            t += datetime.timedelta(seconds=LIVE_LEASE_S + 1)
        nxt = live_next(self.store, "1337x", 1, now=t)
        self.assertEqual(nxt["items"][0]["query"], "Example Film 1 2017 1080p")
        self.assertNotIn("Example Film 0 2017 1080p", [v["query"] for v in search._live_items(self.store).values()])
        self.assertEqual(nxt["remaining"], 3)

    def test_live_result_is_queued_for_the_next_tick(self):
        [item] = live_next(self.store, "1337x", 1, now=later(minutes=1))["items"]
        self.assertEqual(live_result(self.store, dict(RESULT, id=item["id"]), now=later(minutes=5)), {"queued": 1})
        [got] = take_live_results(self.store)
        self.assertEqual((got["query"], got["site"], got["outcome"], got["units"]),
                         ("Example Film 0 2017 1080p", "1337x", "results", [["/queue/Vol/Movies/F0/movie.nfo", ""]]))
        self.assertEqual(got["results"][0]["seeders"], 9)
        self.assertEqual(take_live_results(self.store), [])
        self.assertEqual(live_next(self.store, "1337x", 10, now=later(hours=2))["remaining"], 0)   # never leased again
        self.assertEqual(len(search._live_items(self.store)), 4)

    def test_live_result_after_its_lease_ran_out_is_accepted(self):
        [item] = live_next(self.store, "1337x", 1, now=later(minutes=1))["items"]
        late = later(minutes=1, seconds=LIVE_LEASE_S + 600)
        self.assertEqual(live_result(self.store, dict(RESULT, id=item["id"]), now=late), {"queued": 1})
        self.assertEqual(len(take_live_results(self.store)), 1)

    def test_live_result_for_an_item_leased_to_another_batch_is_unknown(self):
        [item] = live_next(self.store, "1337x", 1, now=later(minutes=1))["items"]
        [again] = live_next(self.store, "1337x", 1, now=later(minutes=1, seconds=LIVE_LEASE_S + 1))["items"]
        self.assertEqual(again["query"], item["query"])
        self.assertEqual(live_result(self.store, dict(RESULT, id=item["id"]), now=later(hours=1)), {"error": "unknown id"})
        self.assertEqual(live_result(self.store, dict(RESULT, id=again["id"]), now=later(hours=1)), {"queued": 1})

    def test_live_result_with_unknown_id_is_refused(self):
        [item] = live_next(self.store, "1337x", 1, now=later(minutes=1))["items"]
        self.assertEqual(live_result(self.store, dict(RESULT, id="L999.1"), now=later(minutes=2)), {"error": "unknown id"})
        self.assertEqual(live_result(self.store, dict(RESULT, id=item["id"]), now=later(minutes=2)), {"queued": 1})
        self.assertEqual(live_result(self.store, dict(RESULT, id=item["id"]), now=later(minutes=3)), {"error": "unknown id"})
        self.assertEqual(len(take_live_results(self.store)), 1)

    def test_malformed_live_result_is_refused(self):
        [item] = live_next(self.store, "1337x", 1, now=later(minutes=1))["items"]
        for body in ({"id": item["id"], "outcome": "maybe", "results": []},
                     {"id": item["id"], "outcome": "results", "results": "x"},
                     {"id": 5, "outcome": "no-results", "results": []}, "nope"):
            self.assertEqual(live_result(self.store, body, now=later(minutes=2)), {"error": "bad result"})
        self.assertEqual(live_result(self.store, {"id": item["id"], "outcome": "no-results", "results": []},
                                     now=later(minutes=2)), {"queued": 1})


if __name__ == "__main__":
    unittest.main()
