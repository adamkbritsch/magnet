"""W4 Task 21: a link's detail page, read on the seedbox before its own text is fetched. Made-up names only."""
import datetime
import json
import unittest

from automatic.nfo import check, detail
from automatic.nfo.constants import WORKER_ROOT

from test_nfo_runners import MOVIE, NOW, FakeChecker, FakeCtx, ago, hx, link_obj, movie_doc, row

PAGE = "https://pages.example.invalid/torrent/1/example-film-2017"
NFO_FILES = [["Example.Film.2017/Example.Film.2017.mkv", 2000], ["Example.Film.2017/Example.Film.2017.nfo", 300]]


class DetailRunnerTest(unittest.TestCase):
    def setUp(self):
        self.ctx = FakeCtx()

    def short_link(self, page=PAGE):
        ln = link_obj("L1", 1, "GRP", 3)
        ln.name = "Example.Film.2017.1080p.WEB-DL.x264-GRP"      # says nothing of the audio the NAS copy has
        ln.found.page = page
        return ln

    def setup_movie(self, page=PAGE, files=True):
        self.ctx.docs[MOVIE] = movie_doc([self.short_link(page)])
        self.ctx.store.links = [row(MOVIE, "L1", 1)]
        if files:
            self.ctx.store.put(check.META_FILES_PREFIX + hx(1), {"at": ago(days=1), "verdict": "ok", "files": NFO_FILES})

    def tick(self, checker=None):
        checker = checker or FakeChecker()
        check.tick(self.ctx, checker=checker)
        return checker

    def detail_jobs(self):
        return {p: j for p, j in self.ctx.relay.job_files().items() if j.get("kind") == "detail"}

    def answer(self, error="", text=""):
        [(path, job)] = self.detail_jobs().items()
        items = [{"infohash": it["infohash"], "url": it["url"], "error": error, "text": text} for it in job["items"]]
        body = {"id": job["id"], "items": items, "finished": ago(minutes=1)}
        self.ctx.relay.files[f"{WORKER_ROOT}/results/{job['id']}.json"] = json.dumps(body).encode()
        del self.ctx.relay.files[path]
        self.ctx.now = NOW + datetime.timedelta(minutes=5)

    def test_a_page_is_read_before_the_text_is_fetched(self):
        self.setup_movie()
        checker = self.tick()
        self.assertEqual(checker.texts, [])
        [job] = self.detail_jobs().values()
        self.assertEqual(job["items"], [{"infohash": hx(1), "url": PAGE}])

    def test_what_a_page_says_goes_to_w1_and_no_text_is_fetched_when_nothing_is_left(self):
        self.setup_movie()
        self.tick()
        self.answer(text="AUDIO......: DD+ 5.1\n")
        checker = self.tick()
        [ev] = self.ctx.kinds("evidence")
        self.assertEqual((ev[0], ev[3]["infohash"], ev[3]["name"]), (MOVIE, hx(1), ""))
        self.assertEqual(ev[3]["attrs"], {"audio": {"value": "DDP", "source": "detail-page"},
                                          "channels": {"value": "5.1", "source": "detail-page"}})
        self.assertEqual(checker.texts, [])
        self.assertEqual(detail.tried(self.ctx.store, hx(1))["attrs"], ["audio", "channels"])
        self.assertEqual(self.detail_jobs(), {})
        self.assertNotIn(f"{WORKER_ROOT}/results/", "".join(self.ctx.relay.files))     # its result file is gone

    def test_what_a_page_leaves_unknown_goes_to_the_text(self):
        self.setup_movie()
        self.tick()
        self.answer(text="AUDIO......: DD+\n")
        checker = self.tick()
        self.assertEqual(checker.texts, [hx(1)])

    def test_a_page_that_says_nothing_leaves_it_to_the_text(self):
        self.setup_movie()
        self.tick()
        self.answer(text="Seeding forever. Thanks!")
        checker = self.tick()
        self.assertEqual(self.ctx.kinds("evidence"), [])
        self.assertEqual(checker.texts, [hx(1)])

    def test_a_link_with_no_metadata_yet_waits_for_its_page_then_asks_for_text(self):
        self.setup_movie(files=False)
        first = self.tick()
        self.assertEqual((len(first.queued), first.texts), (1, []))       # the plain check, not the text
        self.answer(text="")
        checker = self.tick()
        self.assertEqual(checker.texts, [hx(1)])

    def test_a_challenged_page_is_tried_again_then_given_up(self):
        self.setup_movie()
        self.tick()
        for n in range(detail.DETAIL_TRIES):
            self.answer(error="challenge")
            checker = self.tick()
            if n < detail.DETAIL_TRIES - 1:
                self.assertEqual(checker.texts, [])
                self.assertEqual(len(self.detail_jobs()), 1)                   # asked again
        self.assertEqual(detail.tried(self.ctx.store, hx(1))["error"], "challenge")
        self.assertEqual(checker.texts, [hx(1)])
        self.assertEqual(self.detail_jobs(), {})

    def test_flaresolverr_sites_and_links_with_no_page_go_straight_to_the_text(self):
        for page in ("https://1337x.to/torrent/1/example/", "https://eztvx.to/ep/1/example/", "https://nyaa.si/view/1", ""):
            with self.subTest(page=page):
                self.ctx = FakeCtx()
                self.setup_movie(page=page)
                checker = self.tick()
                self.assertEqual((self.detail_jobs(), checker.texts), ({}, [hx(1)]))

    def test_one_detail_job_at_a_time(self):
        self.setup_movie()
        self.tick()
        other = "/queue/Vol/Movies/Other Film (2019)"
        ln = self.short_link("https://pages.example.invalid/torrent/2/example-film-2017")
        ln.infohash = hx(2)                                         # a second folder of the same film
        self.ctx.docs[other] = movie_doc([ln])
        self.ctx.store.links.append(row(other, "L1", 2))
        self.tick()
        [job] = self.detail_jobs().values()
        self.assertEqual([it["infohash"] for it in job["items"]], [hx(1)])
        self.answer(text="")
        self.tick()
        [job] = self.detail_jobs().values()
        self.assertEqual([it["infohash"] for it in job["items"]], [hx(2)])

    def test_nothing_is_sent_while_someone_watches(self):
        self.setup_movie()
        self.ctx.watching = True
        self.tick()
        self.assertEqual(self.detail_jobs(), {})


class SkipListTest(unittest.TestCase):
    def test_the_nas_skips_the_same_sites_the_worker_does(self):
        import ast
        import os
        path = os.path.join(os.path.dirname(__file__), "..", "..", "..", "seedbox", "magnet_worker.py")
        with open(path) as f:
            tree = ast.parse(f.read())
        worker = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                      and any(getattr(t, "id", "") == "DETAIL_SKIP_HOSTS" for t in n.targets))
        self.assertEqual(tuple(worker), tuple(detail.SKIP_HOSTS))


if __name__ == "__main__":
    unittest.main()
