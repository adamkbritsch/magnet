"""What deploy.sh mounts into the service: its own part on the NAS, run here with a stand-in for docker."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

DEPLOY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "deploy.sh")


class Deploy(unittest.TestCase):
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
        return self.of("automatic"), out

    def of(self, service):
        """What the override mounts into this container."""
        path = os.path.join(self.tmp, "docker-compose.override.yml")
        if not os.path.exists(path):
            return []
        with open(path) as f:
            part = re.search(rf"^  {service}:\n    volumes:\n((?:      - .*\n)+)", f.read(), re.M)
        return re.findall(r'- "(.*)"', part[1]) if part else []


class LockFolders(Deploy):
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


class TheRemover(Deploy):
    """It sees each volume's trash folder, and nothing else."""

    def setUp(self):
        super().setUp()
        self.vol = os.path.join(self.tmp, "vol")
        for d in ("Movies", "TV Shows", "tv-automated"):
            os.makedirs(os.path.join(self.vol, d))
        relay = [{"Config": {"Env": []}, "Mounts": [{"Source": self.vol, "Destination": "/srv/tree/queue/Disk2"}]}]
        with open(os.path.join(self.tmp, "relay.json"), "w") as f:
            json.dump(relay, f)
        with open(os.path.join(self.tmp, "bin", "docker"), "w") as f:
            f.write(f'#!/bin/sh\n[ "$2" = seedbox-ftp-relay ] && exec /bin/cat "{self.tmp}/relay.json"\nexit 1\n')

    def test_it_sees_only_the_trash_folders(self):
        self.mounts(TRASH="true")
        self.assertEqual(self.of("remover"), [f"{self.vol}/magnet-trash:/queue/Disk2/magnet-trash"])
        self.assertEqual(self.of("automatic"), [f"{self.vol}:/queue/Disk2"])

    def test_the_trash_folder_is_made_where_there_is_none(self):
        self.mounts(TRASH="false")
        self.assertFalse(os.path.exists(os.path.join(self.vol, "magnet-trash")))
        self.mounts(TRASH="true")
        self.assertTrue(os.path.isdir(os.path.join(self.vol, "magnet-trash")))

    def test_one_that_is_a_link_is_left_out(self):
        os.symlink("Movies", os.path.join(self.vol, "magnet-trash"))
        _, said = self.mounts(TRASH="true")
        self.assertEqual(self.of("remover"), [])
        self.assertIn("not mounting /queue/Disk2/magnet-trash", said)

    def test_it_starts_only_where_it_is_switched_on(self):
        for on in ("", "false", "true"):
            self.mounts(TRASH=on)
            with open(os.path.join(self.tmp, ".env")) as f:
                self.assertEqual("COMPOSE_PROFILES=remover\n" in f.read(), on == "true")
            self.assertEqual(bool(self.of("remover")), on == "true")

    def test_without_moves_between_volumes_it_has_its_folders_too(self):
        self.mounts(TRASH="true", MOVE_ACROSS_VOLUMES="false")
        self.assertEqual((self.of("automatic"), len(self.of("remover"))), ([], 1))

    def test_its_container_has_no_network_and_nothing_else(self):
        with open(os.path.join(os.path.dirname(DEPLOY), "docker-compose.yml")) as f:
            part = re.search(r"^  remover:\n((?:    .*\n|\n)+)", f.read(), re.M)[1]
        for line in ('profiles: ["remover"]', "network_mode: none", "read_only: true", "mem_limit: 32m",
                     'cap_drop: ["ALL"]', '"no-new-privileges:true"'):
            self.assertIn(line, part)
        for never in ("env_file", "ports:", "docker.sock", "/data", "/keys"):
            self.assertNotIn(never, part)
        self.assertEqual(re.findall(r"- (\./\S+)", part), ["./remover:/remover:ro", "./remover-jobs:/jobs",
                                                          "./remover-state:/state"])


if __name__ == "__main__":
    unittest.main()
