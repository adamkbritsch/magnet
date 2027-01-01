import json
import unittest
import urllib.request

from automatic.qbit import UpstreamError
from automatic.torrents import Torrents


class FakeQB:
    def __init__(self):
        self.rows = [
            {"hash": "a" * 40, "name": "Show.S01E01.1080p", "state": "uploading", "progress": 1.0,
             "category": "TV", "added_on": 10},
            {"hash": "b" * 40, "name": "Film.2020.2160p", "state": "downloading", "progress": 0.5,
             "category": "Movies", "added_on": 20},
        ]
        self.cats = {"TV": {}, "Movies": {}}
        self.posts = []
        self.started, self.stopped = [], []
        self.added_files = []

    def get_json(self, path, params=None):
        params = params or {}
        if path == "/api/v2/torrents/info":
            rows = self.rows
            if "category" in params:
                rows = [r for r in rows if r["category"] == params["category"]]
            return rows
        if path == "/api/v2/torrents/categories":
            return self.cats
        if path == "/api/v2/search/status":
            return [{"id": 7, "status": "Stopped"}]
        if path == "/api/v2/search/results":
            return {"results": [
                {"fileName": "Show.S01E02.1080p", "nbSeeders": 3, "fileSize": 900, "siteUrl": "x",
                 "descrLink": "page", "fileUrl": "magnet:?xt=urn:btih:" + "c" * 40},
                {"fileName": "Show.S01E02.720p", "nbSeeders": 40, "fileSize": 400, "siteUrl": "y",
                 "descrLink": "page2", "fileUrl": "https://site/t.torrent"},
                {"fileName": "[Show S01E02][Error]: Request to https://site failed", "nbSeeders": 100,
                 "fileSize": 1099511627776, "siteUrl": "z", "descrLink": "z", "fileUrl": "https://site/error"},
                {"fileName": "Jackett: malformed configuration file!", "nbSeeders": -1,
                 "fileSize": -1, "siteUrl": "j", "descrLink": "j", "fileUrl": "https://site/jackett"},
            ]}
        raise AssertionError(path)

    def post(self, path, fields):
        self.posts.append((path, dict(fields)))
        if path == "/api/v2/torrents/createCategory":
            self.cats[fields["category"]] = {}
        if path == "/api/v2/search/start":
            return json.dumps({"id": 7}).encode()
        return b"Ok."

    def files(self, h):
        return [{"name": "Show.S01E01.1080p.mkv", "size": 900, "progress": 1, "priority": 1}]

    def start(self, hashes):
        self.started += hashes

    def stop(self, hashes):
        self.stopped += hashes

    def add_file(self, data, filename, fields):
        self.added_files.append((data, fields))


class TorrentsTest(unittest.TestCase):
    def setUp(self):
        self.qb = FakeQB()
        self.t = Torrents(self.qb, log=lambda m: None)

    def test_listing_is_newest_first_and_filtered(self):
        got = self.t.list()
        self.assertEqual([r["name"] for r in got["torrents"]], ["Film.2020.2160p", "Show.S01E01.1080p"])
        self.assertEqual(self.t.list(category="TV")["total"], 1)
        self.assertEqual([r["name"] for r in self.t.list(search="show 1080p")["torrents"]], ["Show.S01E01.1080p"])

    def test_adding_with_a_category_makes_it_and_keeps_it_in_its_folder(self):
        self.t.add(["magnet:?xt=urn:btih:" + "d" * 40], category="Audiobooks")
        self.assertIn(("/api/v2/torrents/createCategory", {"category": "Audiobooks", "savePath": ""}), self.qb.posts)
        path, fields = self.qb.posts[-1]
        self.assertEqual(path, "/api/v2/torrents/add")
        self.assertEqual((fields["category"], fields["autoTMM"]), ("Audiobooks", "true"))

    def test_only_magnets_and_web_urls_are_added(self):
        with self.assertRaisesRegex(ValueError, "not a magnet"):
            self.t.add(["/etc/passwd"])
        with self.assertRaisesRegex(ValueError, "at least one"):
            self.t.add([])

    def test_actions(self):
        self.t.act(["a" * 40], "stop")
        self.assertEqual(self.qb.stopped, ["a" * 40])
        self.t.act(["a" * 40], "set_category", "Movies")
        self.assertIn(("/api/v2/torrents/setAutoManagement", {"hashes": "a" * 40, "enable": "true"}), self.qb.posts)
        self.t.act(["a" * 40], "delete")
        self.assertEqual(self.qb.posts[-1], ("/api/v2/torrents/delete", {"hashes": "a" * 40, "deleteFiles": "false"}))
        self.t.act(["a" * 40], "delete_with_files")
        self.assertEqual(self.qb.posts[-1][1]["deleteFiles"], "true")
        with self.assertRaisesRegex(ValueError, "action must be"):
            self.t.act(["a" * 40], "explode")
        with self.assertRaisesRegex(ValueError, "needs a category"):
            self.t.act(["a" * 40], "set_category")

    def test_search_is_best_seeded_first_and_grabbed_by_id(self):
        got = self.t.search("Show S01E02", wait=5)
        self.assertEqual([r["title"] for r in got["results"]], ["Show.S01E02.720p", "Show.S01E02.1080p"])
        self.assertNotIn("_url", got["results"][0], "links stay on the NAS")
        self.t.grab(got["results"][1]["id"], category="TV")
        path, fields = self.qb.posts[-1]
        self.assertEqual((path, fields["urls"], fields["category"]),
                         ("/api/v2/torrents/add", "magnet:?xt=urn:btih:" + "c" * 40, "TV"))
        self.assertIn(("/api/v2/search/delete", {"id": 7}), self.qb.posts, "the search is cleaned up")
        with self.assertRaisesRegex(ValueError, "no search result"):
            self.t.grab("nope")

    def test_files_have_indexes_and_can_be_skipped(self):
        self.assertEqual(self.t.files("a" * 40)[0]["index"], 0)
        self.t.file_priority("a" * 40, [0, 2], 0)
        self.assertEqual(self.qb.posts[-1], ("/api/v2/torrents/filePrio", {"hash": "a" * 40, "id": "0|2", "priority": "0"}))
        with self.assertRaisesRegex(ValueError, "priority must be"):
            self.t.file_priority("a" * 40, [0], 3)

    def test_metadata_only_stops_once_the_file_list_is_known(self):
        self.t.add(["magnet:?xt=urn:btih:" + "e" * 40], metadata_only=True)
        self.assertEqual(self.qb.posts[-1][1]["stopCondition"], "MetadataReceived")

    def test_prowlarr_needs_prowlarr(self):
        with self.assertRaisesRegex(ValueError, "Prowlarr is not configured"):
            self.t.search("x", source="prowlarr")

    def test_a_prowlarr_torrent_file_is_uploaded(self):
        class P:
            def call(self, method, path, timeout=None, **params):
                return [{"title": "Film.2020", "seeders": 5, "protocol": "torrent", "downloadUrl": "http://p/dl"}]
        t = Torrents(self.qb, P(), log=lambda m: None)
        t._fetch = lambda url: b"d8:announce...e"
        rid = t.search("Film", source="prowlarr", wait=5)["results"][0]["id"]
        t.grab(rid, category="Movies")
        data, fields = self.qb.added_files[0]
        self.assertEqual((data, fields["category"]), (b"d8:announce...e", "Movies"))

    def _page(self, body):
        """Run _resolve against canned bytes: no network, whatever the link said."""
        class Resp:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return body
        real = urllib.request.build_opener
        urllib.request.build_opener = lambda *a, **k: type(
            "Opener", (), {"open": lambda self, req, timeout=None: Resp()})()
        try:
            return self.t._resolve("https://site/page")
        finally:
            urllib.request.build_opener = real

    def test_a_page_stands_by_its_first_magnet(self):
        page = (b'<html><a href="magnet:?xt=urn:btih:' + b"a" * 40
                + b'&amp;dn=Show&amp;tr=udp%3A%2F%2Fx">link</a></html>')
        self.assertEqual(self._page(page), "magnet:?xt=urn:btih:" + "a" * 40 + "&dn=Show&tr=udp%3A%2F%2Fx")

    def test_torrent_bytes_come_back_as_they_are(self):
        data = b"d8:announce8:http://x4:infod6:lengthi1e4:name1:xee"
        self.assertEqual(self._page(data), data)

    def test_a_page_with_no_magnet_is_an_error_not_a_silence(self):
        with self.assertRaisesRegex(UpstreamError, "neither a torrent nor a magnet"):
            self._page(b"<html>nothing usable</html>")

    def _page_torrents(self, resolve):
        class PageQB(FakeQB):
            def get_json(self, path, params=None):
                if path == "/api/v2/search/results":
                    return {"results": [
                        {"fileName": "Show.S01E02.Page", "nbSeeders": 9, "fileSize": 700, "siteUrl": "p",
                         "descrLink": "page", "fileUrl": "https://site/page.html"}]}
                return super().get_json(path, params)
        qb = PageQB()
        t = Torrents(qb, log=lambda m: None)
        t._resolve = resolve
        rid = t.search("Show", wait=5)["results"][0]["id"]
        t.grab(rid, category="TV")
        return qb

    def test_a_page_link_is_grabbed_by_its_magnet(self):
        qb = self._page_torrents(lambda url: "magnet:?xt=urn:btih:" + "f" * 40)
        path, fields = qb.posts[-1]
        self.assertEqual((path, fields["urls"], fields["category"]),
                         ("/api/v2/torrents/add", "magnet:?xt=urn:btih:" + "f" * 40, "TV"))

    def test_a_page_link_that_carries_a_torrent_is_uploaded(self):
        qb = self._page_torrents(lambda url: b"d8:announce...e")
        data, fields = qb.added_files[0]
        self.assertEqual((data, fields["category"], fields["autoTMM"]), (b"d8:announce...e", "TV", "true"))

    def test_a_torrent_link_goes_straight_to_the_seedbox(self):
        t = Torrents(self.qb, log=lambda m: None)
        t._resolve = lambda url: self.fail("a .torrent link must not be fetched here")
        rid = t.search("Show", wait=5)["results"][0]["id"]  # the best-seeded row: a .torrent link
        t.grab(rid)
        path, fields = self.qb.posts[-1]
        self.assertEqual((path, fields["urls"]), ("/api/v2/torrents/add", "https://site/t.torrent"))


if __name__ == "__main__":
    unittest.main()
