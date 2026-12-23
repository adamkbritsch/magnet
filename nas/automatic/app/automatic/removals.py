"""The service's side of the remover (remover/remover.py), the container that deletes a title in the Trash for good: hands
it one job at a time through a shared folder and waits for the answer. Whether somebody is watching is the caller's to look
up, right before."""
import json
import os
import re
import secrets
import threading
import time

EVERY_S = 1
AWAY_S = 600                    # a job nobody began by then is taken back; the remover refuses one after 15 minutes
STUCK_S = 3600                  # one that was begun and has no answer by then is taken back too


class Removals:
    def __init__(self, folder, clock=time.time, sleep=time.sleep, log=print):
        """folder: the jobs folder both containers have."""
        self.folder, self.clock, self.sleep, self.log = folder, clock, sleep, log
        self._one = threading.Lock()
        # Whoever made these is gone, and nobody knows whether somebody is watching by now.
        for name in os.listdir(folder) if os.path.isdir(folder) else ():
            if re.fullmatch(r"[^.]+(\.json(\.tmp)?|\.(taken|done)\.json)", name):
                self._take_back(os.path.join(folder, name))

    def __call__(self, folder, files):
        """files: [{"path", "size", "mtime"}] of everything in the folder, as it was when the owner put it in the Trash ->
        {"state": "removed" | "refused" | "part" | "waiting", "removed": [path], "why": [text]}. "waiting": the
        remover didn't answer, and the job was taken back; ask again later, for what is still there."""
        with self._one:
            made = int(self.clock())
            id = f"{made}-{secrets.token_hex(4)}"
            path = os.path.join(self.folder, f"{id}.json")
            try:
                with open(path + ".tmp", "w", encoding="utf-8") as f:
                    json.dump({"version": 1, "id": id, "folder": folder, "files": files, "made": made}, f)
                os.replace(path + ".tmp", path)
            except OSError as e:
                return _said("waiting", f"the remover can't be asked: {e.strerror}")
            return self._wait(id, path)

    def _wait(self, id, path):
        begun, done = self.clock(), os.path.join(self.folder, f"{id}.done.json")
        while True:
            self.sleep(EVERY_S)
            try:
                with open(done, encoding="utf-8") as f:
                    got = json.load(f)
                os.unlink(done)
                return {k: got[k] for k in ("state", "removed", "why")}
            except (FileNotFoundError, ValueError):
                pass
            waited = self.clock() - begun
            if waited > AWAY_S and self._take_back(path):
                self.log(f"nfo: the remover did not begin {id}, so it was taken back")
                return _said("waiting", "the remover does not answer, so nothing was deleted")
            # Nobody may go on with it once the owner can put the title back. Gone already: its answer is there now.
            if waited > STUCK_S and (self._take_back(path[:-5] + ".taken.json") or waited > 2 * STUCK_S):
                return _said("waiting", "the remover has begun and does not say that it is done")

    @staticmethod
    def _take_back(path):
        """True: it was still there, so the remover never begins it."""
        try:
            os.unlink(path)
            return True
        except FileNotFoundError:
            return False


def _said(state, *why):
    return {"state": state, "removed": [], "why": list(why)}
