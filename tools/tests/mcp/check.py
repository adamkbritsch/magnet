"""The MCP server starts over stdio, lists every tool with annotations, and says what is
wrong (rather than crashing) when Magnet is not set up. Offline: no service is reached."""
import asyncio
import importlib.util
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

    # A rename through the tool: the relay's reply comes back as it was, the stat names the
    # folder, and the note goes to the NAS, which refuses it as an older NAS would.
    sent = []
    renamed = {"deferred": False, "path": d + "/B (2020)", "name": "B (2020)"}

    async def fake_call(service, method, path, params=None, body=None, timeout=60):
        sent.append((service, path, params, body))
        if path == "v1/rename":
            return renamed
        if path == "v1/stat":
            return {"path": params["path"], "is_dir": True}
        if path == "v1/nfo/notes":
            raise m.MagnetError("the NAS service: no such endpoint")
        raise AssertionError(path)
    m.call = fake_call
    try:
        reply = await m.magnet_files_rename(d + "/A (2020)", "B (2020)")
    except Exception as e:
        reply = e
    check("a rename sends its note, and the NAS refusing it changes nothing", reply == renamed
          and ("automatic", "v1/nfo/notes", None,
               {"notes": [{"op": "moved", "from": d + "/A (2020)", "to": d + "/B (2020)", "is_dir": True}]}) in sent,
          f"{reply!r} {sent!r}")


asyncio.run(main())
print("\nmcp: all passed" if not failures else f"\nmcp: {failures} FAILED")
sys.exit(1 if failures else 0)
