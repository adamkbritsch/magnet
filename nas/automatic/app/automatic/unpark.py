"""Rollback for the Seeding category: every torrent the sorter moved into Seeding goes
back to the category it came from (qBittorrent moves its files back with it), and the
Seeding category is removed once it is empty. Nothing is deleted.

  docker exec magnet-automatic python -m automatic.unpark

Run it before going back to a version without Seeding: that version would not know
where these torrents belong. A torrent put in Seeding by hand is left where it is.
"""

import os

from .qbit import QBit
from .sorter import SEEDING
from .store import Store


def main():
    data = os.environ.get("DATA_DIR") or "/data"
    store = Store(os.path.join(data, "automatic.db"))
    qbit = QBit(os.environ["QB_URL"], os.path.join(data, "secrets.json"))
    seeds = store.get("sorter.superseed", {})
    left = 0
    for t in qbit.torrents(SEEDING) or []:
        h = t["hash"].lower()
        home = (seeds.get(h) or {}).get("home")
        if not home:
            left += 1
            print(f"left in {SEEDING} (not put there by the sorter): {t.get('name')}")
            continue
        qbit.post("/api/v2/torrents/setCategory", {"hashes": h, "category": home})
        qbit.post("/api/v2/torrents/setAutoManagement", {"hashes": h, "enable": "true"})
        # Still marked as moved once, so the sorter does not move it again.
        seeds[h]["back"] = seeds[h].get("back") or 1
        print(f"back in {home}: {t.get('name')}")
    store.put("sorter.superseed", seeds)
    if not left:
        qbit.post("/api/v2/torrents/removeCategories", {"categories": SEEDING})
        print(f"{SEEDING} removed")


if __name__ == "__main__":
    main()
