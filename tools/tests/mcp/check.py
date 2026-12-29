"""The MCP server starts over stdio, lists every tool with annotations, and says what is
wrong (rather than crashing) when Magnet is not set up. Offline: no service is reached."""
import asyncio
import contextlib
import http.server
import importlib.util
import io
import os
import sys
import tempfile
import threading
import time
import urllib.parse

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

SERVER = os.path.join(os.path.dirname(__file__), "..", "..", "..", "mcp", "magnet_mcp.py")
failures = 0


def check(name, ok, detail=""):
    global failures
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"   {detail}"))
    failures += 0 if ok else 1


def load(path, home):
    """The server as a module, unable to reach a real service: HOME is the empty test
    folder, and only the test bundle id is set. Without that id, _bundle_id() would read
    the repo's local.env, and `defaults read` (keyed by uid, not HOME) the real NAS address."""
    for k in [k for k in os.environ if k.startswith("MAGNET_")]:
        del os.environ[k]
    os.environ["MAGNET_BUNDLE_ID"] = "example.magnet.test"
    os.environ["HOME"] = home
    spec = importlib.util.spec_from_file_location("magnet_mcp_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MIB = 1 << 20


class SlowRelay(http.server.BaseHTTPRequestHandler):
    """A Files relay on this Mac that sends and takes 1 MiB at a time, `pause` seconds apart. A file
    of the NAS comes with its length, one of the seedbox in chunks without it, as from the real one."""
    protocol_version = "HTTP/1.1"
    size, pause = 0, 0.0
    cut = None                      # a download's connection closes after so many bytes
    moved = 0                       # bytes sent or taken by the last request
    over = threading.Event()        # that request has ended
    whole = False                   # and all of its body went through
    headers_seen, got = {}, b""

    def log_message(self, *args):
        pass

    def start(self):
        SlowRelay.moved, SlowRelay.whole, SlowRelay.headers_seen = 0, False, dict(self.headers)

    def end(self, size):
        SlowRelay.whole = self.moved == size
        self.over.set()

    def do_GET(self):
        self.start()
        chunked = "path=%2Fseedbox%2F" in self.path
        self.send_response(200)
        self.send_header(*(("Transfer-Encoding", "chunked") if chunked else ("Content-Length", str(self.size))))
        self.end_headers()
        size = self.size if self.cut is None else self.cut
        try:
            while self.moved < size:
                n = min(MIB, size - self.moved)
                self.wfile.write((b"%x\r\n" % n + b"m" * n + b"\r\n") if chunked else b"m" * n)
                SlowRelay.moved += n
                time.sleep(self.pause)
            if chunked and self.cut is None:
                self.wfile.write(b"0\r\n\r\n")
        except OSError:
            pass
        self.end(self.size)

    def do_POST(self):
        self.start()
        size, body = int(self.headers["Content-Length"]), []
        try:
            while self.moved < size and (chunk := self.rfile.read(min(MIB, size - self.moved))):
                body.append(chunk)
                SlowRelay.moved += len(chunk)
                time.sleep(self.pause)
        except OSError:
            pass
        SlowRelay.got = b"".join(body)
        if self.moved == size:
            self.send_response(201)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")
        self.end(size)


async def until(true, seconds=5.0):
    """Whether it came true in that time."""
    end = time.monotonic() + seconds
    while not true() and time.monotonic() < end:
        await asyncio.sleep(0.01)
    return bool(true())


async def copies(m, home):
    """A download and an upload, whole and cancelled in the middle."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SlowRelay)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    os.environ["MAGNET_RELAY_URL"] = f"http://127.0.0.1:{server.server_port}"
    os.environ["MAGNET_RELAY_TOKEN"] = "test"
    noted, folder = [], os.path.join(home, "Films")

    async def note_call(service, method, path, params=None, body=None, timeout=60):
        noted.append(path)
        return {}

    m.call = note_call

    async def cancelled(tool, *args):
        """Cancels the call once some of it went through. What it raised, and how soon."""
        SlowRelay.over.clear()
        SlowRelay.moved = 0
        task = asyncio.create_task(tool(*args))
        await until(lambda: SlowRelay.moved >= 3 * MIB)
        task.cancel()
        start = time.monotonic()
        try:
            await task
            how = "returned"
        except asyncio.CancelledError:
            how = "cancelled"
        return how, time.monotonic() - start

    SlowRelay.size, SlowRelay.pause = 3 * MIB + 5, 0
    got = await m.magnet_files_download_to_mac("/queue/Media/Movies/Whole.mkv", folder)
    with open(os.path.join(folder, "Whole.mkv"), "rb") as f:
        check("a download arrives whole", f.read() == b"m" * SlowRelay.size and got["bytes"] == SlowRelay.size
              and os.listdir(folder) == ["Whole.mkv"], f"{got} {os.listdir(folder)}")

    source = os.path.join(home, "Upload.mkv")
    data = os.urandom(3 * MIB + 5)
    with open(source, "wb") as f:
        f.write(data)
    got = await m.magnet_files_upload_from_mac(source, "/queue/Media/Movies")
    await until(lambda: noted)
    check("an upload arrives whole, with its length said before it", got == {"path": "/queue/Media/Movies/Upload.mkv"}
          and SlowRelay.got == data and "Transfer-Encoding" not in SlowRelay.headers_seen, f"{got} {SlowRelay.headers_seen}")
    check("and the NAS service hears of it", noted == ["v1/nfo/notes"], noted)

    got = await m.magnet_files_download_to_mac("/seedbox/downloads/Movies/Chunks.mkv", folder)
    check("one from the seedbox too, which comes without its length",
          got["bytes"] == SlowRelay.size and sorted(os.listdir(folder)) == ["Chunks.mkv", "Whole.mkv"], got)

    def left(name):
        return [f for f in os.listdir(folder) if f.startswith(name)]

    async def cut_off(path):
        """What the tool says of a download whose connection closes after 2 MiB."""
        SlowRelay.cut = 2 * MIB
        try:
            return repr(await m.magnet_files_download_to_mac(path, folder))
        except Exception as e:
            return f"{type(e).__name__}: {e}"
        finally:
            SlowRelay.cut = None

    said = await cut_off("/queue/Media/Movies/Short.mkv")
    check("one the relay cuts off isn't called saved", said == f"MagnetError: the Files relay sent {2 * MIB} of {3 * MIB + 5} bytes", said)
    check("and nothing is left of it", left("Short") == [], left("Short"))
    said = await cut_off("/seedbox/downloads/Movies/Broken.mkv")
    check("nor is one from the seedbox", said.startswith("IncompleteRead") and left("Broken") == [], f"{said} {left('Broken')}")

    # 48 MiB in about two and a half seconds, so a copy that isn't stopped ends while this waits.
    SlowRelay.size, SlowRelay.pause = 48 * MIB, 0.05
    how, took = await cancelled(m.magnet_files_download_to_mac, "/queue/Media/Movies/Stopped.mkv", folder)
    check("a cancelled download returns at once", how == "cancelled" and took < 0.5, f"{how} after {took:.2f} s")
    gone = await until(lambda: not os.path.exists(os.path.join(folder, "Stopped.mkv.part")), 1)
    check("its .part is gone within a second", gone, os.listdir(folder))
    await until(SlowRelay.over.is_set)
    check("the copy stops after a few more MiB", not SlowRelay.whole and SlowRelay.moved <= 12 * MIB, f"{SlowRelay.moved // MIB} of 48 MiB")
    await asyncio.sleep(0.2)
    check("and the file never appears under its name", left("Stopped") == [], left("Stopped"))

    os.truncate(source, 48 * MIB)
    noted.clear()
    how, took = await cancelled(m.magnet_files_upload_from_mac, source, "/queue/Media/Movies")
    check("a cancelled upload returns at once", how == "cancelled" and took < 0.5, f"{how} after {took:.2f} s")
    await until(SlowRelay.over.is_set)
    check("the relay never gets the whole of it", not SlowRelay.whole and SlowRelay.moved <= 12 * MIB, f"{SlowRelay.moved // MIB} of 48 MiB")
    check("and no note says that it arrived", noted == [], noted)
    server.shutdown()


async def main():
    home = tempfile.mkdtemp()      # no Magnet settings here: every call must explain itself
    env = {"HOME": home, "PATH": os.environ.get("PATH", ""), "MAGNET_BUNDLE_ID": "example.magnet.test"}
    params = StdioServerParameters(command=sys.executable, args=[os.path.abspath(SERVER)], env=env)
    async with stdio_client(params, errlog=open(os.devnull, "w")) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = (await s.list_tools()).tools
            names = {t.name for t in tools}
            check("every tool is named magnet_*", all(n.startswith("magnet_") for n in names), names)
            check("the four areas are all there",
                  {"magnet_torrents_search", "magnet_torrents_grab", "magnet_files_copy", "magnet_transfers_list",
                   "magnet_show_follow", "magnet_categories"} <= names)
            check("every tool says whether it reads, writes or destroys",
                  all(t.annotations and t.annotations.read_only_hint is not None for t in tools))
            destructive = {t.name for t in tools if t.annotations.destructive_hint}
            check("deletes are marked destructive",
                  {"magnet_files_delete", "magnet_torrents_action"} <= destructive, destructive)
            res = await s.call_tool("magnet_files_stat", {"path": "/queue/X/y"})
            text = res.content[0].text if res.content else ""
            check("without Magnet set up, a call says so", res.is_error and "Magnet" in text, text)
            check("test_nfo_weak_is_read_only", "magnet_nfo_weak" in names
                  and next(t for t in tools if t.name == "magnet_nfo_weak").annotations.read_only_hint)

    m = load(os.path.abspath(SERVER), home)
    d = "/queue/Media/Movies"
    check("test_bypass_note_shapes",
          m.nfo_notes_for("rename", d + "/A (2020)", is_dir=True,
                          reply={"deferred": False, "path": d + "/B (2020)", "name": "B (2020)"})
          == [{"op": "moved", "from": d + "/A (2020)", "to": d + "/B (2020)", "is_dir": True}]
          and m.nfo_notes_for("rename", d + "/A", reply={"deferred": True, "path": d + "/A", "name": "B"}) == []
          and m.nfo_notes_for("move", d + "/In/f.mkv", dest_dir=d + "/F (2020)", overwrite=True)
          == [{"op": "moved", "from": d + "/In/f.mkv", "to": d + "/F (2020)/f.mkv", "is_dir": False, "replaced": True}]
          and m.nfo_notes_for("delete", "/seedbox/downloads/x") == []
          and m.nfo_notes_for("delete", d + "/x") == [{"op": "removed", "path": d + "/x"}]
          and m.nfo_notes_for("upload", d + "/f.mkv")
          == [{"op": "arrived", "path": d + "/f.mkv", "is_dir": False, "via": "mac"}])
    check("a move without overwrite says nothing of replacing",
          m.nfo_notes_for("move", d + "/In/f.mkv", dest_dir=d + "/F (2020)", new_name="g.mkv")
          == [{"op": "moved", "from": d + "/In/f.mkv", "to": d + "/F (2020)/g.mkv", "is_dir": False}])
    try:
        quiet = await m._send_notes([{"op": "removed", "path": d + "/x"}]) is None
    except Exception:
        quiet = False
    check("test_note_failure_never_fails_the_tool", quiet)

    # The file tools through a fake relay and NAS. A note never delays the tool (the plan's
    # rule): it waits on one folder listing (v1/browse, one level, not the recursive v1/stat),
    # held shut here until the tool has returned.
    sent = []
    gate = asyncio.Event()
    listing = {}
    renamed = {"deferred": False, "path": d + "/B (2020)", "name": "B (2020)"}

    async def fake_call(service, method, path, params=None, body=None, timeout=60):
        sent.append((service, path, params, body))
        if path == "v1/rename":
            return renamed
        if path == "v1/move":
            return {"moved": body["dest_dir"] + "/" + (body.get("new_name") or body["path"].rsplit("/", 1)[-1])}
        if path == "v1/stat":       # walks the whole tree on the real relay: slow
            await gate.wait()
            return {"path": params["path"], "is_dir": True}
        if path == "v1/browse":
            await gate.wait()
            says = listing.get(params["path"])
            if isinstance(says, list):      # one answer per try, then it lists
                says = says.pop(0) if says else None
            if says:
                raise m.MagnetError("the Files relay: " + says)
            return {"path": params["path"], "entries": [], "total": 0}
        if path == "v1/nfo/notes":
            raise m.MagnetError("the NAS service: no such endpoint")
        raise AssertionError(path)

    def notes_sent():
        return [b["notes"] for s_, p_, _, b in sent if p_ == "v1/nfo/notes"]

    async def drained():
        gate.set()
        if m._notes is not None:
            await asyncio.wait_for(m._notes.join(), 5)

    m.call = fake_call
    m.DIR_WAITS = (0, 0)       # no real waiting between tries
    try:
        reply = await asyncio.wait_for(m.magnet_files_rename(d + "/A (2020)", "B (2020)"), 2)
    except Exception as e:
        reply = e
    check("a rename returns before its note is sent", reply == renamed and notes_sent() == [], f"{reply!r} {sent!r}")
    await drained()
    browses = [q for s_, p_, q, _ in sent if p_ == "v1/browse"]
    check("a rename sends its note after, and the NAS refusing it changes nothing",
          notes_sent() == [[{"op": "moved", "from": d + "/A (2020)", "to": d + "/B (2020)", "is_dir": True}]]
          and not any(p_ == "v1/stat" for _, p_, _, _ in sent)
          and browses == [{"path": d + "/B (2020)", "limit": 1, "stat": 0}], f"{sent!r}")

    sent.clear()
    gate.clear()
    listing[d + "/F (2020)/f.mkv"] = "no such folder: " + d + "/F (2020)/f.mkv"
    await m.magnet_files_move(d + "/In/f.mkv", d + "/F (2020)")
    await drained()
    check("a moved file is told apart by the relay's no such folder",
          notes_sent() == [[{"op": "moved", "from": d + "/In/f.mkv", "to": d + "/F (2020)/f.mkv", "is_dir": False}]],
          f"{sent!r}")

    async def move_and_log(name):
        """Move a file, wait for its note, and return what the server logged."""
        sent.clear()
        gate.clear()
        with contextlib.redirect_stderr(io.StringIO()) as log:
            await m.magnet_files_move(d + "/In/" + name, d + "/G (2020)")
            await drained()
        return log.getvalue()

    busy, there = "busy: too many directory listings in flight", "no such folder: "
    listing[d + "/G (2020)/g.mkv"] = [busy, there]
    await move_and_log("g.mkv")
    check("a relay too busy at first is asked again, and the note goes",
          notes_sent() == [[{"op": "moved", "from": d + "/In/g.mkv", "to": d + "/G (2020)/g.mkv", "is_dir": False}]],
          f"{sent!r}")

    listing[d + "/G (2020)/h.mkv"] = busy
    said = await move_and_log("h.mkv")
    check("one that stays busy sends no note, after three tries",
          notes_sent() == [] and sum(p_ == "v1/browse" for _, p_, _, _ in sent) == 3, f"{sent!r}")
    check("and the log names the move whose note was skipped",
          said.count("\n") == 1 and "not sent" in said and d + "/G (2020)/h.mkv" in said, repr(said))

    listing[d + "/G (2020)/i.mkv"] = there
    said = await move_and_log("i.mkv")
    check("a note the NAS refused is logged too, with why",
          said.count("\n") == 1 and "not sent" in said and d + "/G (2020)/i.mkv" in said
          and "no such endpoint" in said, repr(said))

    # What a category is called: shown beside its own name, which is what every request sends.
    cats = {"categories": [{"name": "Movies", "label": "Movies - Staying", "kind": "movies"},
                           {"name": "movies-automated", "label": "Movies - Visiting", "kind": "movies"},
                           {"name": "Books", "kind": "custom"}]}
    asked = []

    async def cat_call(service, method, path, params=None, body=None, timeout=60):
        asked.append((method, path, params, body))
        if path == "v1/categories" and method == "GET":
            if cats is None:
                raise m.MagnetError("cannot reach the NAS service")
            return cats
        if path == "v1/torrents":
            return {"torrents": [{"hash": "a", "category": "movies-automated"}, {"hash": "b", "category": "Books"},
                                 {"hash": "c", "category": ""}]}
        if path == "v1/review":
            return {"items": [{"key": "a", "category": "Movies"}]}
        return {"ok": True}

    def last(key="category"):
        _, _, params, body = next(a for a in reversed(asked) if a[1] != "v1/categories" or a[0] == "POST")
        return (body or params)[key]

    m.call = cat_call
    got = await m.magnet_torrents_list(category="Movies - Visiting")
    check("a torrent's category comes with what it is called",
          [t.get("category_label") for t in got["torrents"]] == ["Movies - Visiting", None, None]
          and [t["category"] for t in got["torrents"]] == ["movies-automated", "Books", ""], got)
    check("and asking by that name asks for the category itself", last() == "movies-automated", asked)
    got = await m.magnet_review()
    check("a held torrent's too", got["items"][0]["category_label"] == "Movies - Staying", got)
    await m.magnet_torrents_add(["magnet:?xt=urn:btih:" + "0" * 40], category="movies -\u00a0staying")
    check("a torrent is never added under the shown name", last() == "Movies", asked)
    await m.magnet_torrents_action(["a"], "set_category", category="Movies - Visiting")
    check("nor given it", last() == "movies-automated", asked)
    await m.magnet_torrents_grab("r1", category="Movies - Staying")
    check("nor grabbed under it", last() == "Movies", asked)
    await m.magnet_category_change("update", "Movies - Staying", remove_after=True)
    check("a change is made to the category itself", last("name") == "Movies", asked)
    await m.magnet_torrents_action(["a"], "set_category", category="")
    check("clearing a category stays that", last() == "", asked)
    await m.magnet_torrents_add(["magnet:?xt=urn:btih:" + "0" * 40], category="Movies")
    check("a category's own name goes as it is", last() == "Movies", asked)
    cats = None
    await m.magnet_torrents_action(["a"], "set_category", category="Books")
    got = await m.magnet_torrents_list()
    check("without the names, everything works by the categories' own",
          last("limit") == 100 and "category_label" not in got["torrents"][0], got)

    await copies(m, home)

asyncio.run(main())
print("\nmcp: all passed" if not failures else f"\nmcp: {failures} FAILED")
sys.exit(1 if failures else 0)
