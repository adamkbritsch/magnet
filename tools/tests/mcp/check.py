"""The MCP server starts over stdio, lists every tool with annotations, and says what is
wrong (rather than crashing) when Magnet is not set up. Offline: no service is reached."""
import asyncio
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


asyncio.run(main())
print("\nmcp: all passed" if not failures else f"\nmcp: {failures} FAILED")
sys.exit(1 if failures else 0)
