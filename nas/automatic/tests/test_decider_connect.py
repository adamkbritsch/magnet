"""Which AI is connected, and its key (made-up addresses and keys only)."""
import concurrent.futures
import contextlib
import io
import json
import os
import shutil
import stat
import tempfile
import threading
import traceback
import unittest
from unittest import mock

from automatic.decider import key as key_command
from automatic.decider.connect import SHARED, Connection, KeyFile, at_home, home_ip, load, normal_address, over_tailnet, save
from automatic.store import Store


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = Store(os.path.join(self.tmp, "automatic.db"))
        self.addCleanup(self.store.close)
        self.keys, self.path = KeyFile(self.tmp), os.path.join(self.tmp, "decider-key.json")


class Settings(Base):
    def test_a_connection_is_kept(self):
        self.assertIsNone(load(self.store))
        conn = Connection("c1", "openai", "https://ai.example.com", "made-up-1", False)
        self.assertEqual((conn.shape, conn.temperature, conn.limit, conn.max_tokens, conn.tokens_month, conn.tested),
                         ("json_schema", True, "max_tokens", 6000, 0, None))
        save(self.store, conn)
        self.assertEqual(load(self.store), conn)

    def test_a_field_of_a_later_version_is_no_trouble(self):
        self.store.put("decider.connection", {"id": "c1", "style": "claude", "address": "https://ai.example.com", "model": "m", "home": False, "later": 1})
        self.assertEqual(load(self.store).style, "claude")

    def test_addresses(self):
        for text, address in ((" HTTPS://AI.Example.com/v1/ ", "https://ai.example.com/v1"), ("http://192.168.1.5:8080", "http://192.168.1.5:8080"),
                              ("http://[FD00::1]:8080/", "http://[fd00::1]:8080"), ("https://ai.example.com/API/v1", "https://ai.example.com/API/v1")):
            self.assertEqual(normal_address(text), address)
        for bad in ("ftp://x.example", "https://me:pw@x.example", "https://x.example/?key=1", "https://x.example/#a", "x.example", "", "https://",
                    "https://x.example:port", "https://x.example/a b", "https://x.example/\r\nX: 1", "file:///etc/hosts"):
            with self.assertRaises(ValueError, msg=bad):
                normal_address(bad)

    def test_what_is_wrong_with_an_address_is_said_without_it(self):
        """The owner may have typed the key there."""
        for bad in ("https://x.example:sk-made-up", "https://[sk-made-up", "https://sk-made\u2100up", "sk-made-up", "https://sk-made-up@x.example"):
            with self.assertRaises(ValueError, msg=bad) as got:
                normal_address(bad)
            self.assertNotIn("sk-", "".join(traceback.format_exception(got.exception)).split("ValueError: ", 1)[1], bad)


class Way(unittest.TestCase):
    """How a request with the key came, by its Host and X-Forwarded-Proto."""
    NAME = ".".join(("nas", "tailnet-example", "ts", "net"))

    def test_over_tailscale_or_from_the_nas_itself(self):
        for host in ("127.0.0.1:8790", "localhost:8790", "[::1]:8790", f"{SHARED[5]}:8790", str(SHARED[-2]), "[fd7a:115c:a1e0::1]:8790", self.NAME,
                     self.NAME.upper() + ":8790", self.NAME + "."):
            self.assertTrue(over_tailnet(host, None), host)

    def test_over_https_under_any_name(self):
        for host, proto, came in (("nas.example.com", "https", True), ("nas.example.com", " HTTPS ", True), ("nas.example.com", "http", False), (None, "https", False)):
            self.assertEqual(over_tailnet(host, proto), came, (host, proto))

    def test_any_other_way_or_no_host(self):
        for host in (None, "", "192.168.1.5:8790", "10.0.0.2", "nas.local:8790", "nas", f"{SHARED[0] - 1}:8790", str(SHARED[-1] + 1), "[fd00::1]:8790", "8.8.8.8",
                     self.NAME + ".example.com", "sts.net", "[::1", "nas:port"):
            self.assertFalse(over_tailnet(host, None), host)


class Home(unittest.TestCase):
    def resolves(self, *ips):
        def resolve(host, port, *a, **kw):
            self.assertEqual((host, port), ("both.example.com", 80))
            return [(None, None, None, "", (ip, port)) for ip in ips]
        return resolve

    def test_what_counts_as_home(self):
        for ip in ("127.0.0.1", "10.1.2.3", "172.16.0.9", "192.168.1.5", "169.254.3.4", str(SHARED[1]), str(SHARED[-2]), "::1", "fd00::1", "fe80::1%en0",
                   "::ffff:192.168.1.5"):
            self.assertTrue(home_ip(ip), ip)
        for ip in ("8.8.8.8", str(SHARED[0] - 1), str(SHARED[-1] + 1), "172.32.0.1", "2001:4860::1", "::ffff:8.8.8.8", "0.0.0.0", "192.0.2.1", "240.0.0.1"):
            self.assertFalse(home_ip(ip), ip)

    def test_a_name_is_at_home_when_all_it_gives_is(self):
        self.assertTrue(at_home("http://both.example.com", self.resolves("192.168.1.5", "fd00::1")))
        self.assertFalse(at_home("http://both.example.com", self.resolves("192.168.1.5", "8.8.8.8")))
        self.assertFalse(at_home("http://both.example.com", self.resolves()))
        self.assertFalse(at_home("http://both.example.com", mock.Mock(side_effect=OSError("no such name"))))


class Key(Base):
    def test_the_key_file_is_the_owners_alone_even_with_the_services_umask(self):
        old = os.umask(0o002)
        self.addCleanup(os.umask, old)
        for key in ("sk-made-up", "sk-made-up-2"):
            self.keys.save("https://ai.example.com", key)
            self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
            self.assertEqual(self.keys.read("https://ai.example.com"), key)
        self.assertEqual([f for f in os.listdir(self.tmp) if "key" in f], ["decider-key.json"], "nothing half made is left")

    def test_a_key_is_for_one_address(self):
        self.keys.save("https://ai.example.com", "sk-made-up")
        self.assertEqual(self.keys.read("https://ai.example.com"), "sk-made-up")
        for other in ("https://ai.example.com:8443", "http://ai.example.com", "https://ai.example.com/v1", "https://example.com"):
            self.assertEqual((self.keys.read(other), self.keys.id(other)), ("", ""), other)

    def test_the_id_says_only_that_the_key_changed(self):
        self.keys.save("https://ai.example.com", "sk-made-up")
        first = self.keys.id("https://ai.example.com")
        self.assertEqual(self.keys.id("https://ai.example.com"), first)
        self.keys.save("https://ai.example.com", "sk-made-up")
        self.assertNotEqual(self.keys.id("https://ai.example.com"), first)
        self.assertNotIn("made", first)

    def test_a_removed_key_is_gone_and_none_to_remove_is_fine(self):
        self.keys.save("https://ai.example.com", "sk-made-up")
        self.keys.remove()
        self.assertEqual((os.path.exists(self.path), self.keys.read("https://ai.example.com")), (False, ""))
        self.keys.remove()

    def files(self):
        return [f for f in sorted(os.listdir(self.tmp)) if "key" in f]

    def test_a_save_that_fails_leaves_the_key_before_it_and_nothing_else(self):
        self.keys.save("https://ai.example.com", "sk-made-up")
        for broken in ("os.replace", "json.dump"):
            with mock.patch(broken, side_effect=OSError("no space")), self.assertRaises(OSError):
                self.keys.save("https://ai.example.com", "sk-made-up-2")
            self.assertEqual((self.files(), self.keys.read("https://ai.example.com")), (["decider-key.json"], "sk-made-up"), broken)

    def test_what_a_kill_left_goes_with_the_next_save_and_with_the_key(self):
        def killed():
            with mock.patch("os.replace"):          # it is never put in place, and nobody tidies up
                self.keys.save("https://ai.example.com", "sk-made-up")
        killed()
        self.assertRegex(" ".join(self.files()), r"^decider-key\.json\.\w+$")
        with open(self.path + ".mine", "w") as f:
            f.write("a file of the owner's")
        self.keys.save("https://ai.example.com", "sk-made-up-2")
        self.assertEqual((self.files(), self.keys.read("https://ai.example.com")), (["decider-key.json", "decider-key.json.mine"], "sk-made-up-2"))
        for there in (True, False):
            killed()
            self.keys.remove()
            self.assertEqual(self.files(), ["decider-key.json.mine"], there)

    def test_two_saves_at_once_both_end_well(self):
        """What the first one has half made isn't what a kill left."""
        half, both, real = threading.Event(), threading.Barrier(2), os.replace

        def replace(*paths):
            half.set()
            with contextlib.suppress(threading.BrokenBarrierError):
                both.wait(0.2)                      # for the other one, which must not get here
            real(*paths)
        with mock.patch("os.replace", replace), concurrent.futures.ThreadPoolExecutor(2) as pool:
            first = pool.submit(self.keys.save, "https://ai.example.com", "sk-made-up")
            half.wait(5)
            second = pool.submit(self.keys.save, "https://ai.example.com", "sk-made-up-2")
            first.result(), second.result()
        self.assertEqual((self.files(), self.keys.read("https://ai.example.com")), (["decider-key.json"], "sk-made-up-2"))

    def test_no_file_or_a_broken_one_is_no_key(self):
        self.assertEqual((self.keys.read("https://ai.example.com"), self.keys.id("https://ai.example.com")), ("", ""))
        for text in ("", "{", "[]", '{"address": "https://ai.example.com"}'):
            with open(self.path, "w") as f:
                f.write(text)
            self.assertEqual((self.keys.read("https://ai.example.com"), self.keys.id("https://ai.example.com")), ("", ""), text)

    def test_a_key_that_is_no_header_value_is_refused(self):
        for bad in ("", "  ", "sk made up", "sk-made\r\nX-Other: 1", "sk-m\u00e4de"):
            with self.assertRaises(ValueError):
                self.keys.save("https://ai.example.com", bad)
        self.assertFalse(os.path.exists(self.path))


class Command(Base):
    def run_key(self, *args, stdin="", code=0):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"DATA_DIR": self.tmp}), mock.patch("sys.stdin", io.StringIO(stdin)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(key_command.main(list(args)), code)
        self.assertNotIn("made-up", out.getvalue())
        return out.getvalue()

    def test_the_command_takes_the_key_from_a_pipe_and_never_prints_it(self):
        out = self.run_key("https://ai.example.com/", stdin="sk-made-up\n")
        self.assertEqual(out, "Saved. This key goes to https://ai.example.com and nowhere else.\n")
        self.assertEqual(self.keys.read("https://ai.example.com"), "sk-made-up")

    def test_on_a_terminal_it_asks_without_showing_what_is_typed(self):
        with mock.patch("sys.stdin") as stdin, mock.patch("getpass.getpass", return_value="sk-made-up") as ask, \
                mock.patch.dict(os.environ, {"DATA_DIR": self.tmp}), contextlib.redirect_stdout(io.StringIO()):
            stdin.isatty.return_value = True
            self.assertEqual(key_command.main(["https://ai.example.com"]), 0)
            stdin.readline.assert_not_called()
        self.assertEqual(ask.call_count, 1)

    def test_what_it_refuses(self):
        self.run_key("https://ai.example.com", stdin="\n", code=1)
        self.run_key("https://ai.example.com", stdin="sk made-up x\n", code=1)
        self.run_key("ftp://ai.example.com", stdin="sk-made-up\n", code=1)
        self.run_key(code=2)
        self.run_key("https://ai.example.com", "sk-made-up", code=2)       # a key in the command stays in the shell's history
        self.assertFalse(os.path.exists(self.path))

    def test_a_key_the_service_could_not_read_is_not_saved(self):
        with mock.patch("os.geteuid", return_value=os.geteuid() + 1):
            self.assertIn("Run this without -u", self.run_key("https://ai.example.com", stdin="sk-made-up\n", code=1))
        os.remove(os.path.join(self.tmp, "automatic.db"))
        self.run_key("https://ai.example.com", stdin="sk-made-up\n", code=1)
        self.assertFalse(os.path.exists(self.path))

    def test_the_key_is_nowhere_but_in_its_file(self):
        self.run_key("https://ai.example.com", stdin="sk-made-up\n")
        save(self.store, Connection("c1", "openai", "https://ai.example.com", "m", False))
        self.assertNotIn("sk-", json.dumps(self.store.get("decider.connection")))
        self.assertNotIn("sk-", repr(self.keys))


if __name__ == "__main__":
    unittest.main()
