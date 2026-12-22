"""The magnets the .nfo files hold: the hash, the name and public trackers. A private tracker's address
carries its owner's key, so an address that could hold one is left out."""
import re
import urllib.parse

PUBLIC_TRACKERS = (             # the seedbox worker's own list (a test keeps them the same)
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://open.demonii.com:1337/announce",
)
_KEY = re.compile(r"(?=[a-z-]*\d)[a-z0-9-]{16,}", re.I)     # a host label long and mixed enough to be a key


def _keyless(tracker):
    """Whether an announce address holds nothing but a host, a port and /announce."""
    try:
        u = urllib.parse.urlsplit(tracker)
        u.port
    except ValueError:
        return False
    return bool(u.scheme in ("udp", "http", "https", "ws", "wss") and u.hostname and "@" not in u.netloc
                and u.path in ("", "/", "/announce") and not u.query and not u.fragment
                and not any(_KEY.fullmatch(label) for label in u.hostname.split(".")))


def public_magnet(infohash, name, given="", trackers=()):
    """The magnet for this hash. `given` (a magnet) and `trackers` add their keyless trackers, first and once."""
    infohash = (infohash or "").lower()
    if not infohash:
        return ""
    found = urllib.parse.parse_qs(urllib.parse.urlsplit(str(given or "")).query).get("tr", [])
    found += [t for t in trackers or () if isinstance(t, str)]
    all_ = dict.fromkeys([t for t in found if _keyless(t)] + list(PUBLIC_TRACKERS))
    return (f"magnet:?xt=urn:btih:{infohash}&dn={urllib.parse.quote(name or '', safe='')}"
            + "".join("&tr=" + urllib.parse.quote(t, safe="") for t in all_))
