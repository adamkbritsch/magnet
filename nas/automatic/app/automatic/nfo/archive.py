"""A copy of every .nfo in the index, once a night, in the service's own data folder."""
import io
import os
import re
import tarfile
import time

from .constants import NFO_MOVIE, NFO_SHOW

KEEP = 14
FROM_HOUR = 3                   # by the service's own clock; a stream puts it off
NAME = re.compile(r"nfo-\d{4}-\d\d-\d\d\.tar\.gz")


class Archive:
    def __init__(self, store, paths, streaming, folder, log, clock=time.time):
        self.store, self.paths, self.streaming, self.folder = store, paths, streaming, folder
        self.log, self.clock = log, clock

    def _all(self):
        return sorted(n for n in os.listdir(self.folder) if NAME.fullmatch(n))

    @staticmethod
    def _read(path):
        with open(path, "rb") as f:
            return f.read(), os.fstat(f.fileno()).st_mtime

    def tick(self):
        now = time.localtime(self.clock())
        path = os.path.join(self.folder, time.strftime("nfo-%Y-%m-%d.tar.gz", now))
        if now.tm_hour < FROM_HOUR or os.path.exists(path) or self.streaming():
            return
        os.makedirs(self.folder, exist_ok=True)
        os.chmod(self.folder, 0o755)            # the NAS's own nightly copy skips what only its owner can read
        tmp, n = path + ".tmp", 0
        try:
            with tarfile.open(tmp, "w:gz") as tar:
                for item in self.store.nfo_items():
                    nfo = f"{item['path']}/{NFO_SHOW if item['kind'] == 'show' else NFO_MOVIE}"
                    try:
                        data, mtime = self._read(self.paths.to_disk(nfo) or nfo)
                    except OSError:
                        continue                # gone, or its drive is away
                    info = tarfile.TarInfo(nfo.lstrip("/"))
                    info.size, info.mtime = len(data), int(mtime)
                    tar.addfile(info, io.BytesIO(data))
                    n += 1
            if not n:
                return
            os.chmod(tmp, 0o644)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        self.log(f"nfo: {n} .nfo files copied to {os.path.basename(path)}")
        self._prune(n)

    def _prune(self, n):
        """Keep the newest KEEP. An old one with clearly more files than tonight's stays: a drive may be away."""
        for name in self._all()[:-KEEP]:
            old = os.path.join(self.folder, name)
            with tarfile.open(old) as tar:
                had = len(tar.getnames())
            if n >= 0.9 * had:
                os.remove(old)
