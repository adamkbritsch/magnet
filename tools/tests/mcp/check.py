"""The MCP server starts over stdio, lists every tool with annotations, and says what is
wrong (rather than crashing) when Magnet is not set up. Offline: no service is reached."""
import asyncio
import contextlib
import importlib.util
import io
import os
import sys
import tempfile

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

asyncio.run(main())
print("\nmcp: all passed" if not failures else f"\nmcp: {failures} FAILED")
sys.exit(1 if failures else 0)
