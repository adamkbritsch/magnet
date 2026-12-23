"""W4 Task 21: a link's detail page, read on the seedbox before its own text is fetched. Made-up names only."""
import datetime
import json
import unittest

from automatic.nfo import check, detail
from automatic.nfo.doc import Version
from automatic.nfo.constants import WORKER_ROOT

from test_nfo_runners import MOVIE, NOW, FakeChecker, FakeCtx, ago, hx, link_obj, movie_doc, row

PAGE = "https://pages.example.invalid/torrent/1/example-film-2017"
NFO_FILES = [["Example.Film.2017/Example.Film.2017.mkv", 2000], ["Example.Film.2017/Example.Film.2017.nfo", 300]]


def dump(name="Example.Film.2017.mkv", size="2 000 Bytes", audio="Format : E-AC-3\nChannel(s) : 6 channels\n"):
    """A MediaInfo dump as a page shows it."""
    return f"General\nComplete name : {name}\nFile size : {size}\n\nAudio\n{audio}"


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
        self.answer(text=dump())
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
        self.answer(text=dump(audio="Format : E-AC-3\n"))
        checker = self.tick()
        self.assertEqual(self.ctx.kinds("evidence")[0][3]["attrs"], {"audio": {"value": "DDP", "source": "detail-page"}})
        self.assertEqual(checker.texts, [hx(1)])

    def test_a_page_that_says_nothing_leaves_it_to_the_text(self):
        self.setup_movie()
        self.tick()
        self.answer(text="Seeding forever. Thanks!")
        checker = self.tick()
        self.assertEqual(self.ctx.kinds("evidence"), [])
        self.assertEqual(checker.texts, [hx(1)])

    FULL = "Example.Film.2017.1080p.WEB-DL.DDP5.1.x264-GRP"      # states every floor attribute the NAS copy has

    def setup_full(self, gating):
        self.setup_movie()
        self.ctx.docs[MOVIE].links[0].name = self.FULL
        if gating:
            self.ctx.store.put(check.META_FIRST_KEY, [MOVIE])

    def test_a_link_whose_name_states_the_floor_is_not_read_further_unless_a_delete_waits_on_it(self):
        self.setup_full(gating=False)
        self.assertEqual(check.link_unknowns(self.ctx.docs[MOVIE], self.ctx.docs[MOVIE].links[0]), [])
        checker = self.tick()
        self.assertEqual((checker.texts, self.detail_jobs()), ([], {}))

    def test_a_gating_link_still_has_its_page_then_its_text_read_for_frame_rate_and_language(self):
        # the hub: a remux's name states every floor attribute, but the delete gate needs fps and language
        self.setup_full(gating=True)
        ln = self.ctx.docs[MOVIE].links[0]
        self.assertEqual(check.link_unknowns(self.ctx.docs[MOVIE], ln, gating=True), ["fps", "language"])
        self.assertEqual(self.tick().texts, [])
        self.answer(text="Seeding forever. Thanks!")
        self.assertEqual(self.tick().texts, [hx(1)])

    def test_a_gating_link_whose_page_gave_frame_rate_and_language_fetches_no_text(self):
        self.setup_full(gating=True)
        self.tick()
        self.answer(text=dump(audio="Format : E-AC-3\nChannel(s) : 6 channels\nLanguage : English\n")
                    + "\nVideo\nFrame rate : 23.976 (24000/1001) FPS\nScan type : Progressive\n")
        checker = self.tick()
        [ev] = self.ctx.kinds("evidence")
        self.assertEqual({a: v["value"] for a, v in ev[3]["attrs"].items() if a in ("fps", "language", "scan")},
                         {"fps": "23.976", "language": "en", "scan": "progressive"})
        self.assertEqual(checker.texts, [])

    def test_a_gating_link_with_frame_rate_and_language_already_known_reads_nothing(self):
        self.setup_full(gating=True)
        ln = self.ctx.docs[MOVIE].links[0]
        ln.quality.fps, ln.states = "23.976", "language:evidenced"
        self.assertEqual(check.link_unknowns(self.ctx.docs[MOVIE], ln, gating=True), [])
        ln.quality.fps, ln.states = "", "fps:evidenced, language:stated"     # the states say so (A38's fps state)
        self.assertEqual(check.link_unknowns(self.ctx.docs[MOVIE], ln, gating=True), [])
        ln.states = "fps:inferred"                                  # a regular rate by name alone isn't enough
        self.assertEqual(check.link_unknowns(self.ctx.docs[MOVIE], ln, gating=True), ["fps", "language"])
        ln.states = ""
        ln.name = self.FULL.replace("1080p", "1080p.60fps")         # a frame rate the name states, and no match for it
        self.assertEqual(check.link_unknowns(self.ctx.docs[MOVIE], ln, gating=True), ["language", "match"])

    def test_a_link_for_one_of_a_films_two_copies_needs_no_match_with_the_other(self):
        self.setup_full(gating=True)
        doc = self.ctx.docs[MOVIE]
        doc.versions.append(Version(file="Example Film (2017) [2160p UHD BluRay HEVC HDR10 TrueHD 7.1]-GRP.mkv", size=9 * 10 ** 9))
        ln = doc.links[0]
        ln.quality.fps, ln.states = "23.976", "language:evidenced"
        self.assertEqual(check.link_unknowns(doc, ln, gating=True), [])
        ln.name = self.FULL.replace("1080p", "720p")
        self.assertEqual(check.link_unknowns(doc, ln, gating=True), ["match"])

    def test_a_pages_summary_or_free_text_is_never_evidence(self):
        # the hub's rule A33: an uploader's claim can't pass a delete gate
        for text in ("AUDIO......: DD+ 5.1 Atmos\nVIDEO......: HEVC 2160p HDR10\n",
                     "Video\nFormat : HEVC\nHDR format : HDR10\n\nAudio\nFormat : E-AC-3\nChannel(s) : 6 channels\n"):
            with self.subTest(text=text):
                self.ctx = FakeCtx()
                self.setup_movie()
                self.tick()
                self.answer(text=text)
                checker = self.tick()
                self.assertEqual(self.ctx.kinds("evidence"), [])
                self.assertEqual(checker.texts, [hx(1)])

    def test_a_dump_of_another_file_is_never_evidence(self):
        self.setup_movie()
        self.tick()
        self.answer(text=dump(name="Other.Film.2019.mkv", size="1.00 GiB"))
        checker = self.tick()
        self.assertEqual(self.ctx.kinds("evidence"), [])
        self.assertEqual(checker.texts, [hx(1)])

    def test_a_dump_read_before_the_file_list_counts_once_the_list_is_known(self):
        self.setup_movie(files=False)
        self.tick()
        self.answer(text=dump())
        waiting = self.tick()
        self.assertEqual((self.ctx.kinds("evidence"), waiting.texts), ([], []))      # no file list to match yet
        self.ctx.now += datetime.timedelta(minutes=5)
        check.tick(self.ctx, checker=FakeChecker([{"infohash": hx(1), "verdict": "ok", "files": NFO_FILES}]))
        [ev] = self.ctx.kinds("evidence")
        self.assertEqual(sorted(ev[3]["attrs"]), ["audio", "channels"])
        self.ctx.now += datetime.timedelta(minutes=5)
        self.assertEqual(self.tick().texts, [])                                   # the page said what was unknown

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
