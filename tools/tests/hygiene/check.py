"""The pre-push check (tools/hygiene.py) in throwaway repos: what it refuses, what it lets
through, and what it says when the private list is missing. Offline; every title, host and
path here is made up, and anything shaped like a leak is put together at run time."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "hygiene.py"
ZERO = "0" * 40
HOME_PATH = "/Us" + "ers/someone/notes"
failures = 0
TOP = Path(tempfile.mkdtemp())
ENV = {"HOME": str(TOP), "PATH": os.environ.get("PATH", ""), "GIT_CONFIG_NOSYSTEM": "1",
       "GIT_CONFIG_GLOBAL": os.devnull, "LC_ALL": "en_US.UTF-8", "PYTHONDONTWRITEBYTECODE": "1",
       **{f"GIT_{w}_{k}": v for w in ("AUTHOR", "COMMITTER") for k, v in (("NAME", "T"), ("EMAIL", "t@example.com"))}}


def check(name, ok, detail=""):
    global failures
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"   {detail}"))
    failures += 0 if ok else 1


class Repo:
    """A clone with a bare remote, the hook installed, and (when private) a made-up list."""
    count = 0

    def __init__(self, private=True, lists=True):
        Repo.count += 1
        self.base = TOP / str(Repo.count)
        self.remote, self.dir = self.base / "remote.git", self.base / "work"
        self.base.mkdir()
        self.run("git", "init", "-q", "--bare", "-b", "main", str(self.remote), cwd=self.base)
        self.run("git", "init", "-q", "-b", "main", str(self.dir), cwd=self.base)
        self.git("remote", "add", "origin", str(self.remote))
        self.commit("first", {"a.txt": "one\n"})
        self.git("push", "-q", "origin", "main")
        got = self.hygiene("install", *(["--private"] if private else []))
        assert got.returncode == 0, got.stderr
        self.lists = self.dir / ".git/hygiene"
        if lists:
            self.lists.mkdir(exist_ok=True)
            (self.lists / "patterns").write_text("# made up\n\nzz-private-host\n")
            (self.lists / "titles").write_text("Quillfeather Down\nThe Zorbly\nIt\n300\nMarrowby\n")

    def run(self, *cmd, cwd=None):
        return subprocess.run(cmd, cwd=cwd or self.dir, env=ENV, capture_output=True, text=True)

    def git(self, *args, cwd=None):
        got = self.run("git", *args, cwd=cwd)
        assert got.returncode == 0, f"git {args}: {got.stderr}"
        return got.stdout.strip()

    def hygiene(self, *args, cwd=None):
        return self.run(sys.executable, str(SCRIPT), *args, cwd=cwd)

    def commit(self, message, files=None, cwd=None):
        for name, text in (files or {}).items():
            p = (cwd or self.dir) / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        self.git("add", "-A", cwd=cwd)
        self.git("commit", "-q", "--allow-empty", "-m", message, cwd=cwd)
        return self.git("rev-parse", "HEAD", cwd=cwd)

    def push(self, *args, cwd=None):
        got = self.run("git", "push", "-q", "origin", *(args or ["main"]), cwd=cwd)
        self.said = got.stdout + got.stderr
        return got.returncode == 0

    def published(self, ref="main"):
        return self.run("git", "rev-parse", "-q", "--verify", f"refs/heads/{ref}", cwd=self.remote).stdout.strip()

    def refuses(self, *wanted, push=(), ref="main", cwd=None):
        before = self.published(ref)
        went = self.push(*push, cwd=cwd)
        return not went and self.published(ref) == before and all(w in self.said for w in wanted)


def main():
    check("the script is there", SCRIPT.exists(), str(SCRIPT))
    if not SCRIPT.exists():
        return

    # -- commit messages
    r = Repo()
    sha = r.commit("fix the queue\n\nSeen on Quillfeather Down today.", {"a.txt": "two\n"})
    check("a title in a message is refused, with the commit, the line and the title",
          r.refuses(sha[:7], "message line 3", "Quillfeather Down"), r.said)
    r = Repo()
    r.commit("fix the queue\n\nThe rows stayed put (Quillfeather\nDown and others).")
    check("a title broken over two lines is refused", r.refuses("Quillfeather Down"), r.said)
    r = Repo()
    r.commit("moved the Zorbly folder")
    check("a title is found after a lower-case the", r.refuses("The Zorbly"), r.said)
    r = Repo()
    r.commit("moved Quillfeather: Down")
    check("punctuation inside a title does not hide it", r.refuses("Quillfeather Down"), r.said)
    r = Repo()
    r.commit("keep Marrowby's rows")
    check("a possessive does not hide a title", r.refuses("Marrowby"), r.said)
    r = Repo()
    r.commit("the rule for Quillfeather\u2019s Down")
    check("nor does one inside it, with a curly apostrophe", r.refuses("Quillfeather Down"), r.said)
    r = Repo()
    sha = r.commit("It works: quillfeather down, Marrowbyish, 300 rows, It holds")
    check("other capitals, part of a word, a bare number and a plain It all pass",
          r.push() and r.published() == sha, r.said)
    r = Repo()
    r.commit("fix\n\nwrote to " + HOME_PATH)
    check("a home directory in a message is refused", r.refuses("message line 3"), r.said)
    r = Repo()
    r.commit("fix\n\nsee ZZ-Private-Host")
    check("a private pattern in a message is refused, case ignored", r.refuses("message line 3"), r.said)

    # -- added lines
    r = Repo()
    sha = r.commit("tidy", {"a.txt": "two\n", "docs/b c.txt": "x\n"})
    check("a clean commit goes through", r.push() and r.published() == sha, r.said)
    r = Repo()
    sha = r.commit("add", {"docs/b c.txt": "x\ny\nhost zz-private-host\n"})
    r.commit("tidy", {"docs/b c.txt": "x\ny\n"})
    check("a line added and removed again in the same push is refused, with its file and line",
          r.refuses(sha[:7], "docs/b c.txt:3"), r.said)
    r = Repo()
    r.commit("add", {"docs/zz-private-host.txt": "x\n"})
    check("a private pattern in a file's name is refused", r.refuses("docs/zz-private-host.txt"), r.said)
    r = Repo()
    sha = r.commit("add", {"names.txt": "Marrowby\nQuillfeather Down\n"})
    check("a title in a file is not this check's business", r.push() and r.published() == sha, r.said)
    r = Repo()
    r.commit("add", {"a.txt": "++ zz-private-host\n"})
    check("an added line that looks like a diff header is still read", r.refuses("a.txt:1"), r.said)
    r = Repo()
    sha = r.commit("add", {"LICENSE": "zz-private-host\n"})
    check("LICENSE is exempt", r.push() and r.published() == sha, r.said)

    # -- which commits
    r = Repo()
    r.commit("old", {"a.txt": "zz-private-host\n"})
    r.git("push", "-q", "--no-verify", "origin", "main")
    sha = r.commit("take it out", {"a.txt": "clean\n"})
    check("what is already published is not read again, and taking a leak out passes",
          r.push() and r.published() == sha, r.said)
    r.git("switch", "-q", "-c", "side", "HEAD~2")
    r.commit("side", {"s.txt": "s\n"})
    r.git("merge", "-q", "--no-edit", "main")
    check("a branch that merges main is not blamed for main's old commits", r.push("side"), r.said)
    r = Repo()
    r.git("push", "-q", "origin", "main:side")
    r.commit("old", {"a.txt": "zz-private-host\n"})
    r.git("push", "-q", "--no-verify", "origin", "main")
    r.git("switch", "-q", "-c", "side", "HEAD~1")
    r.commit("side", {"s.txt": "s\n"})
    r.git("merge", "-q", "--no-edit", "main")
    check("nor is one that was already published before the merge", r.push("side"), r.said)
    r = Repo()
    r.git("switch", "-q", "-c", "side")
    sha = r.commit("work on Marrowby", {"s.txt": "s\n"})
    r.git("push", "-q", "--no-verify", "origin", "side")
    r.git("switch", "-q", "main")
    r.git("merge", "-q", "--no-ff", "-m", "merge side", "side")
    check("a commit published on a branch is still refused on its way to main", r.refuses(sha[:7]), r.said)
    r = Repo()
    r.git("switch", "-q", "-c", "side")
    r.commit("side", {"a.txt": "side\n"})
    r.git("switch", "-q", "main")
    r.commit("main", {"a.txt": "main\n"})
    r.run("git", "merge", "-q", "side")
    r.commit("merge side", {"a.txt": "zz-private-host\n"})
    check("a line written while resolving a merge is refused", r.refuses("a.txt:1"), r.said)
    r = Repo()
    r.git("push", "-q", "origin", "main:gone")
    check("deleting a branch passes", r.push(":gone") and not r.published("gone"), r.said)
    r = Repo()
    r.git("tag", "-a", "v9", "-m", "for Marrowby")
    check("a tag's message is read too", not r.push("v9") and "Marrowby" in r.said, r.said)

    # -- every worktree
    r = Repo()
    other = r.base / "other"
    r.git("worktree", "add", "-q", "-b", "side", str(other))
    r.commit("work on Marrowby", {"s.txt": "s\n"}, cwd=other)
    check("a linked worktree uses the same hook and list", r.refuses("Marrowby", push=["side"], ref="side", cwd=other), r.said)
    r = Repo()
    (r.dir / ".git/info/exclude").write_text("tools/hygiene.local\n")
    r.commit("add", {"tools/hygiene.local": "yy-own-pattern\n", "a.txt": "yy-own-pattern\n"})
    check("the worktree's own tools/hygiene.local is still read", r.refuses("a.txt:1"), r.said)

    # -- a missing or broken list
    for lost in ("patterns", "titles"):
        r = Repo()
        (r.lists / lost).unlink()
        r.commit("clean", {"a.txt": "two\n"})
        check(f"no private {lost}: refused in a private clone", r.refuses("FAIL", lost), r.said)
    r = Repo()
    (r.lists / "patterns").write_text("# nothing but a comment\n")
    r.commit("clean", {"a.txt": "two\n"})
    check("an empty private list is refused like a missing one", r.refuses("FAIL", "patterns"), r.said)
    r = Repo()
    (r.lists / "patterns").write_text("fine\nbroken(\n")
    r.commit("clean", {"a.txt": "two\n"})
    check("a pattern that does not compile is refused", r.refuses("FAIL", "broken("), r.said)
    r = Repo(private=False, lists=False)
    sha = r.commit("clean", {"a.txt": "two\n"})
    check("no list in a stranger's clone: a note, and the push goes through",
          r.push() and r.published() == sha and "note" in r.said and "FAIL" not in r.said, r.said)
    r.commit("fix", {"a.txt": HOME_PATH + "\n"})
    check("the generic patterns still hold there", r.refuses("a.txt:1"), r.said)

    # -- what run.sh asks for
    r = Repo()
    got = r.hygiene("patterns")
    check("patterns: the generic and private ones as one regex",
          got.returncode == 0 and "zz-private-host" in got.stdout and "ts\\.net" in got.stdout
          and "\n" not in got.stdout.strip(), got.stdout + got.stderr)
    got = r.hygiene("patterns", "--generic")
    check("patterns --generic leaves the private ones out",
          got.returncode == 0 and "zz-private-host" not in got.stdout and "ts\\.net" in got.stdout, got.stderr)
    (r.lists / "patterns").unlink()
    got = r.hygiene("patterns")
    check("patterns: a missing private list is a FAIL in a private clone",
          got.returncode != 0 and "FAIL" in got.stderr, got.stderr)
    r = Repo()
    (r.dir / ".git/hooks/pre-push").unlink()
    got = r.hygiene("patterns")
    check("patterns: so is a missing hook", got.returncode != 0 and "FAIL" in got.stderr and "install" in got.stderr, got.stderr)
    r = Repo(private=False, lists=False)
    (r.dir / ".git/hooks/pre-push").unlink()
    got = r.hygiene("patterns")
    check("patterns: in a stranger's clone both are at most a note",
          got.returncode == 0 and "FAIL" not in got.stderr and "note" in got.stderr, got.stderr)

    # -- installing
    r = Repo()
    hook = r.dir / ".git/hooks/pre-push"
    hook.write_text("#!/bin/sh\nexit 0\n")
    got = r.hygiene("install")
    check("install leaves somebody else's pre-push hook alone",
          got.returncode != 0 and hook.read_text() == "#!/bin/sh\nexit 0\n", got.stderr)


try:
    main()
finally:
    shutil.rmtree(TOP, ignore_errors=True)
print("\nhygiene: all passed" if not failures else f"\nhygiene: {failures} FAILED")
sys.exit(1 if failures else 0)
