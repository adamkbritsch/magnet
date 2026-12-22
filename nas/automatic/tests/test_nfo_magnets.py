"""Magnets in the .nfo files: the hash, the name and public trackers, never a private tracker's key
(made-up names and keys only)."""
import os
import re
import unittest
import urllib.parse

from automatic.nfo.magnets import PUBLIC_TRACKERS, public_magnet
from automatic.nfo.search import DEFAULT_TRACKERS

H = "a1" * 20
KEY = "0123456789abcdef0123456789abcdef"
PRIVATE = (f"https://tracker.example/{KEY}/announce", f"http://tracker.example/announce.php?passkey={KEY}",
           f"http://tracker.example/announce?authkey={KEY}&torrent_pass={KEY}", f"https://{KEY}.tracker.example/announce",
           f"https://user:{KEY}@tracker.example/announce", f"http://tracker.example:2710/a/{KEY[:16]}/announce")


def trackers(magnet):
    return urllib.parse.parse_qs(urllib.parse.urlsplit(magnet).query).get("tr", [])


class Magnets(unittest.TestCase):
    def test_a_magnet_is_the_hash_the_name_and_public_trackers(self):
        m = public_magnet(H.upper(), "Quiet Bay (2015) & more")
        self.assertTrue(m.startswith(f"magnet:?xt=urn:btih:{H}&dn=Quiet%20Bay%20%282015%29%20%26%20more&tr="), m)
        self.assertEqual(trackers(m), list(PUBLIC_TRACKERS))
        self.assertEqual(public_magnet("", "x"), "")

    def test_a_private_trackers_key_never_comes_along(self):
        for tr in PRIVATE:
            given = f"magnet:?xt=urn:btih:{H}&dn=x&tr={urllib.parse.quote(tr, safe='')}"
            for m in (public_magnet(H, "x", given), public_magnet(H, "x", "", [tr])):
                self.assertNotIn(KEY[:16], m, tr)
                self.assertEqual(trackers(m), list(PUBLIC_TRACKERS))

    def test_a_sites_own_public_trackers_are_kept_first_and_once(self):
        site = "udp://tracker.site.example:6969/announce"
        given = "magnet:?xt=urn:btih:" + H + "".join("&tr=" + urllib.parse.quote(t, safe="")
                                                     for t in (site, PUBLIC_TRACKERS[0], site, "not a url"))
        self.assertEqual(trackers(public_magnet(H, "x", given)), [site, *PUBLIC_TRACKERS])

    def test_the_list_is_the_searchs_own(self):
        self.assertEqual(PUBLIC_TRACKERS, DEFAULT_TRACKERS)


if __name__ == "__main__":
    unittest.main()
