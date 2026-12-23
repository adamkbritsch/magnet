"""Keeps Plex's pictures (posters, backgrounds, logos, themes) through a move or a rename. Plex can change one by
itself while it scans. So a copy of each is made before, as Plex serves it, and afterwards one that shows something
else is chosen again, or uploaded from its copy, and locked: it is only put back once what Plex serves is the copy,
byte for byte."""
import contextlib
import os
import urllib.error

ROUNDS = 3                  # how often one is put back before it is given up
SETTLE_S = 5                # before Plex is asked what it shows now
WORDS = {"posters": "poster", "arts": "background", "clearLogos": "logo", "squareArts": "square background",
         "themes": "theme music", "banners": "banner"}


class Pictures:
    def __init__(self, items, sleep):
        """items: a PlexItems."""
        self.items, self.sleep = items, sleep

    @staticmethod
    def _copy(folder, item, image):
        return os.path.join(folder, f"{item['rk']}-{image}")

    def save(self, items, folder):
        """A copy of every picture of these items (PlexItems' records). One Plex cannot show now gets none."""
        os.makedirs(folder, exist_ok=True)
        for item in items:
            for image, ref in item["images"].items():
                data = self.items.picture(item["rk"], image) if ref else None
                if data is not None:
                    path = self._copy(folder, item, image)
                    with open(os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640), "wb") as f:
                        f.write(data)
                    os.replace(path + ".tmp", path)

    def put_back(self, section, items, now, folder):
        """Every picture of `items`, as recorded before, on the item `now` names for it. Returns (how many were put
        back, [what could not be, in words]). A picture an item did not have before is left to Plex."""
        left, put = [(i, image) for i in items for image, ref in i["images"].items() if ref], 0
        for n in range(ROUNDS + 1):
            rks = sorted({now[i["rk"]] for i, _ in left})
            after = {a["rk"]: a for a in self.items.items(rks)}
            if len(after) < len(rks):
                raise OSError(f"Plex gave the details of {len(after)} of {len(rks)} items")
            left = [(i, image) for i, image in left
                    if self._differs(i, after[now[i["rk"]]], image, self._copy(folder, i, image), n > 0)]
            put = put or len(left)
            if not left or n == ROUNDS:
                break
            for i, image in left:
                self._restore(section, i, now[i["rk"]], image, self._copy(folder, i, image), n > 0)
            self.sleep(SETTLE_S)
        return put - len(left), [f"{i['title']}: its {WORDS[image]} changed and could not be put back"
                                 for i, image in left]

    def _differs(self, before, after, image, copy, touched):
        """Whether the item shows another picture than before. One not touched here is right by its name."""
        same = after["images"].get(image) == before["images"][image]
        if same and not touched:
            return False
        if not os.path.exists(copy):
            return not same
        with open(copy, "rb") as f:
            return self.items.picture(after["rk"], image) != f.read()

    def _restore(self, section, item, rk, image, copy, again):
        # Locked first: a stop in between leaves a difference to find again, never a picture without its lock.
        # A no from Plex is not looked at: what the item shows next says whether it worked.
        with contextlib.suppress(urllib.error.HTTPError):
            self.items.lock(section, item["type"], rk, image)
        with contextlib.suppress(urllib.error.HTTPError):
            if not again and self.items.choose(rk, image, item["images"][image]):
                return
            if os.path.exists(copy):
                with open(copy, "rb") as f:
                    self.items.upload(rk, image, f.read())
