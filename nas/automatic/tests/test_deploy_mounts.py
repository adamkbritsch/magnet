"""What deploy.sh mounts into the service: its own part on the NAS, run here with a stand-in for docker."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

DEPLOY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "deploy.sh")


class LockFolders(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        os.makedirs(os.path.join(self.tmp, "bin"))
        docker = os.path.join(self.tmp, "bin", "docker")
        with open(docker, "w") as f:
            f.write("#!/bin/sh\nexit 1\n")
        os.chmod(docker, 0o755)

    def mounts(self, **env):
        with open(DEPLOY) as f:
            script = re.search(r"<<'PY'\n(.*?)\nPY\n", f.read(), re.S).group(1)
        with open(os.path.join(self.tmp, ".env"), "w") as f:
            f.writelines(f"{k}={v}\n" for k, v in env.items())
        out = subprocess.run([sys.executable, "-c", script], cwd=self.tmp, capture_output=True, text=True, check=True,
                             env={**os.environ, "PATH": os.path.join(self.tmp, "bin")}).stdout
        path = os.path.join(self.tmp, "docker-compose.override.yml")
        if not os.path.exists(path):
            return [], out
        with open(path) as f:
            return re.findall(r'- "(.*)"', f.read()), out

    def test_the_locks_folders_are_mounted_at_their_own_paths(self):
        a, b = os.path.join(self.tmp, "maintenance"), os.path.join(self.tmp, "state")
        os.mkdir(a)
        os.mkdir(b)
        self.assertEqual(self.mounts(ORGANIZE_LOCK=f"{a}/library.lock", NAS_LOCK_STATE=f"{b}/nas-lock.json")[0],
                         [f"{a}:{a}", f"{b}:{b}"])
        self.assertEqual(self.mounts(ORGANIZE_LOCK=f"{a}/library.lock", NAS_LOCK_STATE=f"{a}/nas-lock.json")[0],
                         [f"{a}:{a}"], "once")

    def test_no_locks_no_mounts(self):
        self.assertEqual(self.mounts(ORGANIZE_LOCK="", NAS_LOCK_STATE="")[0], [])

    def test_a_folder_the_service_uses_or_that_is_not_there_is_refused(self):
        got, said = self.mounts(ORGANIZE_LOCK="/data/library.lock", NAS_LOCK_STATE=f"{self.tmp}/gone/nas-lock.json")
        self.assertEqual(got, [])
        self.assertIn("not mounting /data", said)
        self.assertIn(f"not mounting {self.tmp}/gone", said)


if __name__ == "__main__":
    unittest.main()
