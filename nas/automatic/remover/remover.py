"""The remover: the only part of Magnet that deletes a title for good, once its time in the Trash is over or the owner
says "now". It runs in a container of its own that has no network and only the volumes' trash folders. It reads one job
at a time, looks at everything again by itself, deletes, and answers. It uses nothing of the service's code on purpose:
what it checks, it checks with its own eyes.

A job is /jobs/<id>.json, written under another name and renamed:
  {"version": 1, "id", "folder", "files": [{"path", "size", "mtime"}], "made"}
  folder: /queue/<Volume>/magnet-trash/<title>. files: every file in it, the .nfo and what is hidden too, as they were
  when the owner put it in the Trash. mtime is in nanoseconds, made in seconds.
The answer is /jobs/<id>.done.json: {"id", "state": "removed" | "refused" | "part", "removed": [path], "why": [text]}
A job is renamed to <id>.taken.json before anything else happens. Whoever made it can take it back by deleting it, under
either name: the remover looks before every file whether its job is still there, and goes on with none that isn't."""
import hashlib
import json
import os
import re
import stat
import time

TRASH = "magnet-trash"
KEYS = {"version", "id", "folder", "files", "made"}
DAY = 86400
FRESH_S = 900                           # the service looks whether somebody is watching right before it makes a job
KEPT_S = 8 * DAY                        # how long an answer and the record of a job are kept
JOB = re.compile(r"([A-Za-z0-9_-]{1,80})(\.taken)?\.json")
FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def junk(name, mode):
    """What the NAS or a Mac leaves in a folder by itself: a folder @eaDir, a file .DS_Store or ._something. The same name
    on anything else is somebody's own."""
    if stat.S_ISDIR(mode):
        return name.lower() == "@eadir"
    return stat.S_ISREG(mode) and (name.startswith("._") or name.lower() == ".ds_store")


def shape(job, id):
    """Why this is not a job, or ""."""
    whole = lambda n: type(n) is int and n >= 0                                                 # noqa: E731
    if not isinstance(job, dict) or set(job) != KEYS or job["version"] != 1 or job["id"] != id:
        return "it is not a job of version 1 with its own id"
    if not isinstance(job["folder"], str) or not whole(job["made"]):
        return "its folder or made is not what it has to be"
    if not isinstance(job["files"], list) or not all(
            isinstance(f, dict) and set(f) == {"path", "size", "mtime"} and isinstance(f["path"], str)
            and whole(f["size"]) and whole(f["mtime"]) for f in job["files"]):
        return "its files are not a list of {path, size, mtime}"
    return ""


def parts(path):
    """A path's names, or None when it is not a plain one from the top."""
    top, *names = path.split("/")
    return None if top or not names or {"", ".", ".."} & set(names) or "\0" in path else names


class Remover:
    def __init__(self, jobs="/jobs", state="/state", queue="/queue", clock=time.time, log=print):
        self.jobs, self.record, self.queue = jobs, os.path.join(state, "state.json"), queue
        self.clock, self.log, self.said = clock, log, set()

    # -- the jobs --------------------------------------------------------------------------
    def tick(self):
        """Every job that is there, one after the other, those begun first."""
        found = [m for m in map(JOB.fullmatch, sorted(os.listdir(self.jobs))) if m]
        for m in sorted(found, key=lambda m: not m[2]):
            try:
                self._one(m[1], bool(m[2]))
            except Exception as e:                      # one bad job must not keep the others waiting
                if (said := f"{m[1]}: {type(e).__name__}: {e}") not in self.said:
                    self.said.add(said)
                    self.log(said)
        self._clear_away()

    def _one(self, id, taken):
        at = os.path.join(self.jobs, f"{id}.taken.json")
        if not taken:
            if self._read(os.path.join(self.jobs, f"{id}.json"))[0] is None:
                return                                  # not all there yet
            try:
                os.rename(os.path.join(self.jobs, f"{id}.json"), at)
            except FileNotFoundError:
                return                                  # taken back
        job, sum = self._read(at)
        out = self._do(id, job, sum)
        if os.path.exists(at):                          # else it was taken back, and nobody waits for an answer
            self._answer(out)
            os.unlink(at)

    @staticmethod
    def _read(path):
        """(the job, its checksum); (None, "") when there is no whole one."""
        try:
            with open(path, "rb") as f:
                raw = f.read()
            return json.loads(raw), hashlib.sha256(raw).hexdigest()
        except (FileNotFoundError, ValueError):
            return None, ""

    def _do(self, id, job, sum):
        no = lambda *why: {"id": id, "state": "refused", "removed": [], "why": list(why)}       # noqa: E731
        if why := shape(job, id):
            return no(why)
        try:
            done = self._records()
        except (OSError, ValueError, TypeError, KeyError) as e:
            return no(f"its own record can't be read: {e}")
        was = done.get(id)
        if was and was["sum"] != sum:
            return no("another job had this id")
        if was and was["answer"]:
            return was["answer"]
        why = self.look(job, was is not None)
        if not was and not why:
            # Written down before anything goes, so that what was begun outlives a restart.
            was = {"sum": sum, "at": self.clock(), "answer": None}
            self._save({**done, id: was})
        if not why:
            why = self._delete(job)
        gone = [f["path"] for f in job["files"] if self._gone(f["path"])] if was else []
        out = {"id": id, "state": "refused" if not was else "part" if why else "removed",
               "removed": gone, "why": why}
        self._save({**done, id: {"sum": sum, "at": was["at"] if was else self.clock(), "answer": out}})
        self.log(f"{id}: {job['folder']}: {out['state']}, {len(gone)} files" + "".join(f"; {w}" for w in why))
        return out

    # -- the look --------------------------------------------------------------------------
    def look(self, job, begun):
        """Everything against this job, as sentences; nothing is changed. begun: some of its files may be gone already."""
        why, age = [], self.clock() - job["made"]
        if age > (DAY if begun else FRESH_S):
            why.append("the job is too old: ask again")
        elif age < -60:
            why.append("the job is from the future")
        names = parts(job["folder"])
        if not names or len(names) != 4 or names[0] != "queue" or names[2] != TRASH:
            return [*why, f"{job['folder']} is not a title's folder in the trash"]
        try:
            fd = self._open(names[1:])
        except OSError as e:
            if begun and isinstance(e, FileNotFoundError):
                return why                              # it had got to the very end
            return [*why, f"the folder {job['folder']} can't be opened: {e.strerror}"]
        try:
            here, odd = self._walk(fd, "")
        except OSError as e:
            return [*why, f"the folder {job['folder']} can't be read: {e.strerror}"]
        finally:
            os.close(fd)
        return why + [f"{p} is a link or no plain file" for p in odd] + self._compare(job, here, begun)

    @staticmethod
    def _compare(job, here, begun):
        """The list and the folder say the same, name by name."""
        why, listed = [], set()
        for f in job["files"]:
            path, inside = f["path"], f["path"][len(job["folder"]) + 1:]
            if not path.startswith(job["folder"] + "/") or parts(path) is None:
                why.append(f"{path!r} is not a file in this folder")
            elif inside in listed:
                why.append(f"{path} is on the list twice")
            elif inside not in here:
                if not begun:
                    why.append(f"{path} is not there")
            elif here[inside] != (f["size"], f["mtime"]):
                why.append(f"{path} has changed")
            listed.add(inside)
        return why + [f"{job['folder']}/{p} is in the folder and not on the list" for p in sorted(set(here) - listed)]

    # -- the disk --------------------------------------------------------------------------
    def _open(self, names):
        """A folder's descriptor, reached name by name, so that no link on the way is ever followed."""
        fd = os.open(self.queue, os.O_RDONLY | os.O_DIRECTORY)
        for name in names:
            try:
                fd, up = os.open(name, FOLDER, dir_fd=fd), fd
            except OSError:
                os.close(fd)
                raise
            os.close(up)
        return fd

    def _walk(self, fd, inside):
        """({path: (size, mtime)}, [what is neither a file nor a folder]), without what the NAS or a Mac left there."""
        files, odd = {}, []
        for name in sorted(os.listdir(fd)):
            st, path = os.stat(name, dir_fd=fd, follow_symlinks=False), inside + name
            if junk(name, st.st_mode):
                continue
            if stat.S_ISDIR(st.st_mode):
                sub = os.open(name, FOLDER, dir_fd=fd)
                try:
                    more, strange = self._walk(sub, f"{path}/")
                finally:
                    os.close(sub)
                files.update(more)
                odd += strange
            elif stat.S_ISREG(st.st_mode):
                files[path] = (st.st_size, st.st_mtime_ns)
            else:
                odd.append(path)
        return files, odd

    def _stat(self, path, unlink=None):
        """(size, mtime) of a plain file, or None when nothing is there. unlink: deletes it, if it is still like this."""
        *folder, name = parts(path)[1:]
        try:
            fd = self._open(folder)
        except FileNotFoundError:
            return None
        try:
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
            now = (st.st_size, st.st_mtime_ns) if stat.S_ISREG(st.st_mode) else (-1, -1)
            if now == unlink:
                os.unlink(name, dir_fd=fd)
            return now
        except FileNotFoundError:
            return None
        finally:
            os.close(fd)

    def _gone(self, path):
        try:
            return self._stat(path) is None
        except OSError:
            return False                                # nobody knows

    def _delete(self, job):
        """Deletes the files on the list, and then the folder. Why it stopped, or []."""
        for f in job["files"]:
            if not os.path.exists(os.path.join(self.jobs, f"{job['id']}.taken.json")):
                return ["it was taken back"]
            like = (f["size"], f["mtime"])
            try:
                if self._stat(f["path"], unlink=like) not in (None, like):
                    return [f"{f['path']} has changed"]
            except OSError as e:
                return [f"{f['path']} can't be deleted: {e.strerror}"]
        *up, name = parts(job["folder"])[1:]
        try:
            fd = self._open(up)
            try:
                self._sweep(fd, name)
            finally:
                os.close(fd)
        except FileNotFoundError:
            pass                                        # an earlier run's
        except OSError as e:
            return [f"its files are gone, and the folder {job['folder']} is not: {e.strerror}"]
        return []

    def _sweep(self, up, name, all=False):
        """Removes a folder with nothing in it but empty folders and junk. all: it is junk itself, so what is in it goes."""
        fd = os.open(name, FOLDER, dir_fd=up)
        try:
            for n in os.listdir(fd):
                mode = os.stat(n, dir_fd=fd, follow_symlinks=False).st_mode
                if stat.S_ISDIR(mode):
                    self._sweep(fd, n, all or junk(n, mode))
                elif all or junk(n, mode):
                    os.unlink(n, dir_fd=fd)
        finally:
            os.close(fd)
        os.rmdir(name, dir_fd=up)

    # -- what it writes --------------------------------------------------------------------
    def _records(self):
        """{job: {"sum", "at", "answer"}} of the last days."""
        try:
            with open(self.record, encoding="utf-8") as f:
                have = json.load(f)["jobs"]
        except FileNotFoundError:
            return {}
        return {k: r for k, r in have.items() if self.clock() - r["at"] < KEPT_S}

    def _save(self, jobs):
        write(self.record, {"jobs": jobs})

    def _answer(self, answer):
        path = os.path.join(self.jobs, f"{answer['id']}.done.json")
        write(path, answer)
        os.utime(path, (self.clock(),) * 2)             # _clear_away goes by this clock

    def _clear_away(self):
        """Answers nobody took."""
        for name in os.listdir(self.jobs):
            path = os.path.join(self.jobs, name)
            if name.endswith(".done.json") and self.clock() - os.stat(path).st_mtime > KEPT_S:
                os.unlink(path)


def write(path, what):
    """Whole or not at all, also when the power goes."""
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(what, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".tmp", path)


def main():
    remover = Remover(log=lambda s: print(s, flush=True))
    try:
        sees = sorted(f"{v}/{s}" for v in os.listdir(remover.queue) for s in os.listdir(os.path.join(remover.queue, v)))
    except OSError:                                     # no trash folder is mounted
        sees = []
    remover.log("the remover is up: " + (", ".join(sees) or "no folders"))
    while True:
        try:
            remover.tick()
        except OSError as e:
            remover.log(f"the jobs can't be read: {e}")
        time.sleep(2)


if __name__ == "__main__":
    main()
