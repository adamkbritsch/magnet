#!/usr/bin/env python3
"""Keeps one person's setup and library out of this public repository.

  tools/hygiene.py install [--private]   put the pre-push check in the shared git directory
  tools/hygiene.py check [range]         the same check by hand (default origin/main..HEAD)
  tools/hygiene.py patterns [--generic]  what tools/tests/run.sh scans the files for

The pre-push hook is a copy of this file, so one install covers every worktree, whatever
branch each has checked out. It reads exactly the commits a push would publish: the lines
each one adds, the names of the files it adds, and its message. A later commit that takes
a leak out does not help, because the earlier one is published with it. On a hit it says
what and where, here only, and refuses the push.

The generic patterns below are wrong for anyone. The ones that name a real setup cannot
be in this file, which is published. They live in <shared git directory>/hygiene, which
git can never commit:
  patterns   one extended regex per line, case ignored; for files and messages
  titles     one library title per line, or a word that gives one away; for messages only,
             as whole words in their exact capitals (in files, common one-word titles would
             block real code)
A worktree's own tools/hygiene.local (ignored by git) is read as more patterns.

`install --private` marks a clone as one that must have those lists. There a missing list
is a failure; in anyone else's clone it is a note. It fails closed: a git or grep error,
or a pattern that does not compile, refuses the push."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

START = r"(^|[^A-Za-z0-9._-])"      # where a path or address can start
END = r"([^A-Za-z0-9._-]|$)"        # and end
GENERIC = [                         # a home directory, a NAS volume path, a tailnet address or name
    START + r"\\?/(Users|home)\\?/[A-Za-z0-9._-]+",
    START + r"/volume[0-9]+" + END,
    r"(^|[^0-9.])100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.[0-9]{1,3}\.[0-9]{1,3}([^0-9]|$)",
    r"[A-Za-z0-9-]\.ts\.net" + END,
]
MAIN = "refs/heads/main"
MARK = "tools/hygiene.py"           # how install knows a hook is this one
STALE_DAYS = 30
WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)*")
ARTICLES = {"The", "A", "An"}
# One-word titles that are also words any sentence can start with; they name nothing alone.
PLAIN = set("""a about after again all also am an and any are as at away back be because been before both but by
    can come could did do does down each even every few first for from get go gone good had has have he her here home
    him his how i if in inside into is it its just last let like more most much my never new next no not nothing
    now of off old on once one only or other our out over own same see she should so some soon still such than
    that the their them then there these they this those three to too two under until up us very was we were
    what when where which while who why will with without would yes yet you your""".split())


class Broken(Exception):
    """The check could not be done, so nothing is known: refuse."""


def git(*args: str) -> str:
    got = subprocess.run(["git", "-c", "core.quotePath=false", *args], capture_output=True)
    if got.returncode:
        raise Broken(f"git {args[0]}: {got.stderr.decode('utf-8', 'replace').strip()}")
    return got.stdout.decode("utf-8", "replace")


def grep(patterns: list[str], lines: list[str]) -> list[int]:
    """The indexes of the lines that match, by the same grep run.sh trusts with these patterns."""
    if not patterns or not lines:
        return []
    text = "\n".join(l.replace("\0", " ").replace("\n", " ") for l in lines) + "\n"
    got = subprocess.run(["grep", "-aniE", "--", "|".join(patterns)], input=text.encode(), capture_output=True)
    if got.returncode > 1:
        raise Broken(f"grep: {got.stderr.decode('utf-8', 'replace').strip()}")
    return [int(l.split(b":", 1)[0]) - 1 for l in got.stdout.split(b"\n") if l]


# -- the lists ------------------------------------------------------------------------
def shared() -> Path:
    return Path(git("rev-parse", "--path-format=absolute", "--git-common-dir").strip()) / "hygiene"


def is_private() -> bool:
    got = subprocess.run(["git", "config", "--type=bool", "--get", "hygiene.private"], capture_output=True, text=True)
    return got.stdout.strip() == "true"


def rows(path: Path, comments: bool = True) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except (OSError, UnicodeDecodeError) as e:
        raise Broken(f"cannot read {path}: {e}") from None
    return [l.rstrip() for l in text.split("\n") if l.strip() and not (comments and l.startswith("#"))]


def load(problems: list[str], notes: list[str]) -> tuple[list[str], list[str]]:
    """The private patterns and titles. What is wrong with them goes in problems or notes."""
    where = shared()
    missing = problems if is_private() else notes
    patterns, titles = rows(where / "patterns"), rows(where / "titles", comments=False)
    if not patterns:
        missing.append(f"no private patterns ({where / 'patterns'}), so only the generic ones are checked")
    if not titles:
        missing.append(f"no private titles ({where / 'titles'}), so messages are not checked for them")
    elif time.time() - (where / "titles").stat().st_mtime > STALE_DAYS * 86400:
        notes.append(f"the title list is over {STALE_DAYS} days old; newer titles are not checked")
    try:
        patterns += rows(Path(git("rev-parse", "--show-toplevel").strip()) / "tools/hygiene.local")
    except Broken:
        pass                                    # no work tree, so no list of its own
    good = []
    for p in dict.fromkeys(patterns):
        try:
            grep([p], ["x"])
            good.append(p)
        except Broken:
            problems.append(f"a private pattern does not compile: {p}")
    return good, titles


# -- titles in a message --------------------------------------------------------------
def words(text: str) -> list[tuple[str, int]]:
    """Every word and the line it is on, so a title wrapped over two lines is still one. A
    possessive counts as the word itself."""
    return [(re.sub(r"'s$", "", w), n) for n, line in enumerate(text.replace("\u2019", "'").split("\n"), 1)
            for w in WORD.findall(line)]


def title_index(titles: list[str]) -> dict[tuple[str, ...], str]:
    index = {}
    for t in titles:
        key = tuple(w for w, _ in words(t))
        if not key or (len(key) == 1 and (key[0].isdigit() or key[0].lower() in PLAIN)):
            continue
        index[key] = t
        if len(key) > 1 and key[0] in ARTICLES:
            index[(key[0].lower(),) + key[1:]] = t
    return index


def titles_in(message: str, index: dict[tuple[str, ...], str]) -> list[tuple[int, str]]:
    # Not a co-author's name: every message here ends with one.
    message = "\n".join("" if re.match(r"co-authored-by:", l, re.I) else l for l in message.split("\n"))
    found, longest = [], max(map(len, index), default=0)
    seen = words(message)
    for i, (_, line) in enumerate(seen):
        for n in range(min(longest, len(seen) - i), 0, -1):
            t = index.get(tuple(w for w, _ in seen[i:i + n]))
            if t:
                found.append((line, t))
                break
    return found


# -- one commit -----------------------------------------------------------------------
def added(sha: str) -> tuple[list[tuple[str, str]], list[str]]:
    """(where, text) for every line and file name the commit adds, and the binary files it
    touches. For a merge (--cc) that is only what differs from every parent."""
    show = ("show", "--format=", "--cc", "-M", "--no-color", "--no-ext-diff", "--no-textconv")
    out = [(f"{name} (its name)", name)
           for name in git(*show, "--name-only", "--diff-filter=AR", "-z", sha).split("\0") if name.strip()]
    binary, path, number, parents, hunk = [], "", 0, 1, False
    for line in git(*show, "-U0", "--src-prefix=a/", "--dst-prefix=b/", sha).split("\n"):
        if line.startswith("diff --"):
            hunk = False
        elif line.startswith("@@"):
            hunk, parents = True, len(line) - len(line.lstrip("@")) - 1
            number = int(re.search(r"\+(\d+)", line).group(1))
        elif hunk:
            mark, text = line[:parents], line[parents:].rstrip("\r")
            if "-" in mark or mark.startswith("\\"):
                continue
            if "+" in mark and path != "LICENSE":       # it names its author
                out.append((f"{path}:{number}", text))
            number += 1
        elif line.startswith("+++ "):
            path = line[4:].rstrip("\t").strip('"')
            path = path[2:] if path.startswith("b/") else path
        elif line.startswith("Binary files "):
            binary.append(line[len("Binary files "):])
    return out, binary


def scan(what: str, lines: list[tuple[str, str]], message: str, patterns: list[str],
         index: dict[tuple[str, ...], str]) -> list[str]:
    lines = [(f"message line {n}", l) for n, l in enumerate(message.split("\n"), 1)] + lines
    hits = [f"{what} {lines[i][0]}: {lines[i][1].strip()[:200]}" for i in grep(patterns, [t for _, t in lines])]
    return hits + [f"{what} message line {n}: on the title list: \"{t}\"" for n, t in titles_in(message, index)]


# -- the commands ---------------------------------------------------------------------
def report(hits: list[str], problems: list[str], notes: list[str]) -> int:
    def say(text: str) -> None:
        print(text, file=sys.stderr)
    for n in notes:
        say(f"  note  hygiene: {n}")
    for p in problems:
        say(f"  FAIL  hygiene: {p}")
    if hits:
        say("  FAIL  hygiene: private names or values in what would be published:")
        for h in hits:
            say(f"        {h}")
        say("        Change the commit itself (amend it, or git reset --soft and commit again):")
        say("        a later commit would publish this one too.")
    if hits or problems:
        say("hygiene: refused, nothing was pushed")
    return 1 if hits or problems else 0


def exists(sha: str) -> bool:
    return subprocess.run(["git", "cat-file", "-e", sha], capture_output=True).returncode == 0


def outgoing(local: str, remote_ref: str, remote_sha: str, remote: str) -> list[str]:
    """The commits this ref update publishes. For main that is all main does not have yet, so
    a commit already sitting on some other branch is still refused on its way there."""
    known = [remote_sha] if set(remote_sha) != {"0"} and exists(remote_sha) else []
    if remote_ref != MAIN or not known:
        known.append(f"--remotes={remote}")
    return git("rev-list", "--reverse", local, "--not", *known).split()


def pre_push(remote: str, updates: str) -> int:
    problems, notes, hits, done = [], [], [], set()
    patterns, titles = load(problems, notes)
    patterns, index = GENERIC + patterns, title_index(titles)
    for update in updates.splitlines():
        _, local, remote_ref, remote_sha = update.split()
        if set(local) == {"0"}:
            continue                            # deleting a ref publishes nothing
        hits += scan(remote_ref, [("the ref's name", remote_ref)], "", patterns, index)
        if git("cat-file", "-t", local).strip() == "tag":
            hits += scan(remote_ref, [], git("cat-file", "tag", local).partition("\n\n")[2], patterns, index)
        for sha in outgoing(local, remote_ref, remote_sha, remote):
            if sha not in done:
                done.add(sha)
                hits += one(sha, patterns, index, notes)
    return report(hits, problems, notes)


def one(sha: str, patterns: list[str], index: dict[tuple[str, ...], str], notes: list[str]) -> list[str]:
    lines, binary = added(sha)
    notes += [f"{sha[:9]}: not read, it is binary: {b}" for b in binary]
    return scan(sha[:9], lines, git("log", "-1", "--format=%B", sha).rstrip("\n"), patterns, index)


def check(span: str) -> int:
    problems, notes = [], []
    patterns, titles = load(problems, notes)
    index, shas = title_index(titles), git("rev-list", "--reverse", span).split()
    hits = [h for sha in shas for h in one(sha, GENERIC + patterns, index, notes)]
    bad = report(hits, problems, notes)
    if not bad:
        print(f"  PASS  hygiene: {len(shas)} commits, nothing private in their lines or messages")
    return bad


def hook_path() -> Path:
    return Path(git("rev-parse", "--path-format=absolute", "--git-path", "hooks").strip()) / "pre-push"


def install(private: bool) -> int:
    hook = hook_path()
    if hook.exists() and MARK not in hook.read_text(errors="replace"):
        print(f"  FAIL  {hook} is another hook; add this check to it by hand", file=sys.stderr)
        return 1
    hook.parent.mkdir(parents=True, exist_ok=True)
    new = hook.with_name("pre-push.new")
    shutil.copyfile(Path(__file__).resolve(), new)
    new.chmod(0o755)
    os.replace(new, hook)
    if private:
        git("config", "hygiene.private", "true")
    print(f"installed {hook}")
    return 0


def patterns_for_run(generic: bool) -> int:
    if generic:
        print("|".join(GENERIC))
        return 0
    problems, notes = [], []
    patterns, _ = load(problems, notes)
    hook = hook_path()
    if not hook.exists() or not os.access(hook, os.X_OK):
        (problems if is_private() else notes).append(
            "the pre-push check is not installed: python3 tools/hygiene.py install")
    elif hook.read_bytes() != Path(__file__).read_bytes():
        notes.append("the installed pre-push check differs from this checkout's tools/hygiene.py")
    print("|".join(GENERIC + patterns))
    for n in notes:
        print(f"  note  {n}", file=sys.stderr)
    for p in problems:
        print(f"  FAIL  {p}", file=sys.stderr)
    return 1 if problems else 0


def main(argv: list[str]) -> int:
    try:
        if Path(argv[0]).name == "pre-push":
            return pre_push(argv[1], sys.stdin.read())
        command, rest = (argv[1:2] or [""])[0], argv[2:]
        if command == "install" and rest in ([], ["--private"]):
            return install(bool(rest))
        if command == "check" and len(rest) < 2:
            return check((rest or ["origin/main..HEAD"])[0])
        if command == "patterns" and rest in ([], ["--generic"]):
            return patterns_for_run(bool(rest))
    except Broken as e:
        print(f"  FAIL  hygiene could not be checked, so nothing is known: {e}", file=sys.stderr)
        return 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
