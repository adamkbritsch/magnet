"""Which AI is connected, and the key to it.

The key stays in a file of its own that only the service's user can read. It is given out for the one address it was
entered for, so a changed address never gets it."""
import contextlib
import glob
import ipaddress
import json
import os
import secrets
import socket
import threading
import urllib.parse
from dataclasses import asdict, dataclass, fields

CONNECTION = "decider.connection"
KEY_FILE = "decider-key.json"
SHARED = ipaddress.ip_network((0x64400000, 10))         # RFC 6598; a home's private network over the internet uses it
HOME = [SHARED] + [ipaddress.ip_network(n) for n in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
                                                     "::1/128", "fc00::/7", "fe80::/10")]
TAILSCALE = [SHARED] + [ipaddress.ip_network(n) for n in ("fd7a:115c:a1e0::/48", "127.0.0.0/8", "::1/128")]     # and the NAS itself


@dataclass(frozen=True)
class Connection:
    id: str
    style: str                          # openai | claude
    address: str                        # a normal_address
    model: str
    home: bool                          # it runs at the owner's home
    shape: str = "json_schema"          # what the test found the provider takes
    temperature: bool = True
    limit: str = "max_tokens"
    max_tokens: int = 6000
    tokens_month: int = 0               # the owner's own limit; 0 has none
    tested: float | None = None


def load(store):
    saved = store.get(CONNECTION)
    return Connection(**{f.name: saved[f.name] for f in fields(Connection) if f.name in saved}) if saved else None


def save(store, conn):
    store.put(CONNECTION, asdict(conn))


def normal_address(text):
    """The address as it is compared and kept; ValueError for one that is no plain http(s) address."""
    text = text.strip()
    try:
        parts = urllib.parse.urlsplit(text)
        port = f":{parts.port}" if parts.port else ""
    except ValueError:
        raise ValueError("that is no address") from None        # its own words have a piece of the text, and that may be a key
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("an address begins with http:// or https://")
    if "@" in parts.netloc or "?" in text or "#" in text:
        raise ValueError("an address has no user, password, ? or # in it")
    if not text.isascii() or not text.isprintable() or " " in text:
        raise ValueError("an address has no spaces or special characters")
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    return f"{parts.scheme}://{host}{port}{parts.path.rstrip('/')}"


def home_ip(ip, networks=HOME):
    one = ipaddress.ip_address(ip)
    one = getattr(one, "ipv4_mapped", None) or one
    return any(one.version == n.version and one in n for n in networks)


def over_tailnet(host, proto):
    """Whether a request came by a way a key may take: to an address of Tailscale's, a *.ts.net name or the NAS itself, or over https.
    host, proto: its Host and X-Forwarded-Proto headers, or None.
    The service is plain HTTP on every network the NAS is in, and this keeps the owner from sending the key over an open one by mistake.
    It is no defence against anyone who has the token: the headers are the caller's own words. And the key was sent before they are read."""
    if not host:
        return False
    if (proto or "").strip().lower() == "https":
        return True
    try:
        name = urllib.parse.urlsplit(f"//{host}").hostname or ""
        return name == "localhost" or name.rstrip(".").endswith(".ts.net") or home_ip(name, TAILSCALE)
    except ValueError:                  # a name that is no address
        return False


def at_home(address, resolve=socket.getaddrinfo):
    """True when every address the name gives is one at home."""
    parts = urllib.parse.urlsplit(address)
    try:
        ips = [found[4][0] for found in resolve(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80))]
    except OSError:
        return False
    return bool(ips) and all(map(home_ip, ips))


class KeyFile:
    def __init__(self, data_dir):
        self._path, self._lock = os.path.join(data_dir, KEY_FILE), threading.Lock()

    def save(self, address, key):
        key = key.strip()
        if not key or not key.isascii() or not key.isprintable() or " " in key:
            raise ValueError("that is no key: a key is one word of plain letters, numbers and signs")
        tmp = f"{self._path}.{secrets.token_hex(4)}"
        with self._lock:
            self._remove(*self._half_made())
            try:
                with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                    json.dump({"address": normal_address(address), "key": key, "id": secrets.token_hex(8)}, f)
                os.replace(tmp, self._path)
            except BaseException:
                self._remove(tmp)
                raise

    def remove(self):
        """OSError when it can't."""
        with self._lock:
            self._remove(*self._half_made(), self._path)

    def _half_made(self):
        """What a kill in the middle of a save left. The key is in it too."""
        return glob.glob(glob.escape(self._path) + "." + "[0-9a-f]" * 8)

    @staticmethod
    def _remove(*paths):
        for path in paths:
            with contextlib.suppress(FileNotFoundError):
                os.remove(path)

    def _field(self, name, address):
        try:
            with open(self._path) as f:
                saved = json.load(f)
            return saved[name] if saved["address"] == address and saved["key"] else ""
        except (OSError, ValueError, LookupError, TypeError):
            return ""

    def read(self, address):
        return self._field("key", address)

    def id(self, address):
        """Another one each time a key is entered."""
        return self._field("id", address)
