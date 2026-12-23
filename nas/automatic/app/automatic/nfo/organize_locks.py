"""The locks around each of the organizer's batches: the NAS's own, which every tool that changes something there
takes in turn, and a library pipeline's, whose renamers must not run while films move."""
import fcntl
import json
import os
import time


class NasLock:
    """nas-lock's state file, changed the way the script on the NAS changes it: the flock beside it is held only
    while the state is read and written, the state is replaced whole, and every change has its line in the log. A
    hold ends by itself when it is not renewed. state: the file's path, "" for a NAS without one."""

    def __init__(self, state, chat="Magnet: Automatic", clock=time.time):
        self.path, self.chat, self.clock = state, chat, clock

    def _change(self, action, change):
        """change(the live hold, {} when free) gives the new state, or None to leave it. Returns whether it did."""
        fd = os.open(self.path + ".flock", os.O_RDWR | os.O_CREAT, 0o666)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            was = self._live()
            new = change(was)
            if new is None:
                return False
            with open(self.path + ".tmp", "w") as f:
                json.dump(new, f)
            os.replace(self.path + ".tmp", self.path)
            line = "\t".join([time.strftime("%Y-%m-%d %H:%M:%S %z", time.localtime(self.clock())), action,
                              f"before={was.get('holder') or 'free'}", f"after={new.get('holder') or 'free'}"])
            with open(os.path.splitext(self.path)[0] + ".log", "a") as f:
                f.write(line + "\n")
            return True
        finally:
            os.close(fd)

    def _live(self):
        try:
            with open(self.path) as f:
                state = json.load(f)
        except FileNotFoundError:
            return {}
        except ValueError:
            return {"holder": "someone (the NAS lock could not be read)"}
        return {} if state.get("expires") and state["expires"] < self.clock() else state

    def _mine(self, state):
        # Not by the chat's name alone: that chat also takes the lock by hand, for its deploys.
        return state.get("holder", "").startswith(f"{self.chat}: organizer ")

    def try_take(self, what, minutes):
        if not self.path:
            return True
        now = int(self.clock())
        return self._change("take", lambda was: None if was and not self._mine(was) else {
            "holder": f"{self.chat}: organizer {what}", "since": now, "chat": self.chat, "expires": now + minutes * 60})

    def renew(self, minutes):
        """False when it was lost: nothing more may be moved."""
        if not self.path:
            return True
        return self._change("renew", lambda was: {**was, "expires": int(self.clock()) + minutes * 60}
                            if self._mine(was) else None)

    def release(self):
        if self.path:
            self._change("release", lambda was: {} if self._mine(was) else None)

    def holder(self):
        return self._live().get("holder", "") if self.path else ""


class PipelineLock:
    """The library pipeline's maintenance lock: an flock held for as long as the batch takes. A run of the pipeline
    that finds it taken leaves a flag beside it, named after it."""

    def __init__(self, path):
        self.path, self._fd = path, None

    @property
    def held(self):
        return self._fd is not None

    def try_take(self):
        if not self.path or self.held:
            return True
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o666)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        self._fd = fd
        return True

    def release(self):
        if self.held:
            os.close(self._fd)
            self._fd = None

    def pending(self):
        if not self.path:
            return []
        folder, name = os.path.split(self.path)
        return sorted(n for n in os.listdir(folder) if n.startswith(name + "."))
