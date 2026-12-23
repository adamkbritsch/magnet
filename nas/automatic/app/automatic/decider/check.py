"""What of an answer is taken. A provider's promise to keep the form is worth nothing here: every answer is checked."""
import json
import re
from difflib import SequenceMatcher

from .page import cut, form_for, one_line, plain

LEAST, AGREE = 5, 2             # good lines a row needs; answers that must have the same pick
OWN_WORDS = "their own words"
SLIP = 0.6                      # so much of a title an answer has to get right
KINDS = {"string": str, "array": list, "boolean": bool, "integer": int, "object": dict}


def _no_constant(name):
    raise ValueError(name)              # NaN and Infinity are not JSON


def fits(text, form):
    """(the answer, "") when it is one JSON object with every part of the form in the right kind, else (None, why)."""
    try:
        answer = json.loads(text, parse_constant=_no_constant)
    except (ValueError, RecursionError):
        return None, "not JSON"
    if isinstance(answer, dict) and all(type(answer.get(k)) is KINDS[form["properties"][k]["type"]] for k in form["required"]):
        return answer, ""
    return None, "wrong shape"


def _meant(said, title, named):
    """Whether the AI meant this title: it is that one, or a slip of it, with no other title the page names as close."""
    said, title = plain(said), plain(title)
    like = lambda other: SequenceMatcher(None, said, other, autojunk=False).ratio()
    return said == title or like(title) >= SLIP and all(like(t) < like(title) for t in map(plain, named) if t != title)


def _pick(p, titles, form, named, reason=True):
    """(a pick as it counts, "") or (None, why it doesn't). titles: {id: title} of the lists it may be from. named: every title the page
    names. reason: it needs a line of why."""
    if not isinstance(p, dict):
        return None, "not a pick"
    i, why, codes, more = p.get("id"), p.get("why"), p.get("codes"), {}
    if type(i) is not int or i not in titles:
        return None, "an id that isn't on its list"
    if not _meant(p.get("title"), titles[i], named):
        return None, "a title that isn't that line's"
    if "weeks" in form:
        if type(p.get("weeks")) is not int or p["weeks"] not in form["weeks"]["enum"]:
            return None, "weeks the form doesn't have"
        more["weeks"] = p["weeks"]
    if type(codes) is not list:
        return None, "no codes"
    if type(why) is not str or reason and not one_line(why):
        return None, "no line of why"
    known = [c for c in codes if c in form["codes"]["items"]["enum"]]
    return {"title": titles[i], "id": i, **more, "why": cut(one_line(why, len(why) + 3), form["why"]["maxLength"]),
            "codes": known[:form["codes"]["maxItems"]]}, "" if len(known) == len(codes) else "a code the form doesn't have"


def check_rows(answer, tonight):
    """(what counts of an answer that fits, [what was left out]) or (None, [why]). tonight: the page's rows."""
    form = form_for("rows", {"tonight": tonight})["properties"]
    titles, most, first, after, out = {row["id"]: row["title"] for row in tonight}, form["first"]["maxItems"], [], [], []
    used = set()
    for p in answer["first"]:
        pick, why = _pick(p, titles, form["first"]["items"]["properties"], titles.values(), reason=False)
        if pick and pick["id"] in used:
            pick, why = None, "there twice"
        if why:
            out.append(f"left out: first: {why}")
        if pick:
            used.add(pick["id"])
            first.append(pick) if len(first) < most else after.append(pick["id"])
    if len(first) < min(LEAST, len(titles)):
        return None, ["too few good lines"]
    for i in answer["next"]:
        if type(i) is int and i in titles and i not in used:
            used.add(i)
            after.append(i)
        else:
            out.append("left out: next: there twice, or not on the list")
    up = most - len(first)
    first += [{"title": titles[i], "id": i, "why": "", "codes": []} for i in after[:up]]
    return {**{k: answer[k] for k in form}, "first": first, "next": after[up:][:form["next"]["maxItems"]]}, out


def rows_check(tonight):
    """The check an Asker takes, for one page."""
    form = form_for("rows", {"tonight": tonight})

    def check(text):
        answer, why = fits(text, form)
        return check_rows(answer, tonight) if answer is not None else (None, [why])
    return check


def _true(code, row, words):
    """Whether the page bears this reason for keeping a title longer."""
    if code == "played_again":
        times = re.search(r"(\d+)x", str(row.get("played")))
        return bool(times) and int(times[1]) > 1
    return words if code == "own_words" else True


def picks_check(job, lists, only, words, others=()):
    """The check an Asker takes, for a page with these lists. A bad pick costs only itself. Each that counts has its title's guid.
    words: the page has a line of the owner's own words. others: the titles it names without an id."""
    form, rows = form_for(job, lists, only), {row["id"]: row for some in lists.values() for row in some}
    against, named = {row["id"] for row in lists.get("against", ())}, [*(row["title"] for row in rows.values()), *others]

    def refused(lever, i, got, kept):
        if i in got:
            return "there twice"
        if lever == "let_go" and any(p["id"] == i for p in kept.get("keep_longer", ())):
            return "it is in keep_longer, so it stays"
        if i in against and against & set(got):
            return "a second one against a rule"
        return "over the limit" if len(got) == form["properties"][lever]["maxItems"] else ""

    def check(text):
        answer, why = fits(text, form)
        if answer is None:
            return None, [why]
        kept, out = {k: answer[k] for k in form["properties"]}, []
        for lever, part in form["properties"].items():
            if part["type"] != "array":
                continue
            fields, got = part["items"]["properties"], {}
            titles = {i: rows[i]["title"] for i in fields["id"]["enum"]}
            for p in answer[lever]:
                pick, why = _pick(p, titles, fields, named)
                if pick and lever == "keep_longer":
                    pick["codes"] = [c for c in pick["codes"] if _true(c, rows[pick["id"]], words)]
                    if not pick["codes"]:
                        pick, why = None, "no reason that is true"
                if pick and (no := refused(lever, pick["id"], got, kept)):
                    pick, why = None, no
                if why:
                    out.append(f"left out: {lever}: {why}")
                if pick:
                    got[pick["id"]] = {**pick, "guid": rows[pick["id"]].get("guid")}
            kept[lever] = sorted(got.values(), key=lambda p: not str(rows[p["id"]].get("found by")).startswith(OWN_WORDS))
        return kept, out
    return check


def vote(answers):
    """{lever: the picks that at least two of the answers have}: by the number of answers, then by the average place. The ids are other
    ones in each answer, so a title is known by its guid."""
    levers, out = dict.fromkeys(k for a in answers for k, v in a.items() if isinstance(v, list)), {}
    for lever in levers:
        seen = {}
        for a in answers:
            for place, pick in enumerate(a.get(lever) or ()):
                seen.setdefault(pick["guid"], []).append((place, pick))
        chosen = []
        for those in seen.values():
            if len(those) >= AGREE:
                best = dict(min(those, key=lambda one: one[0])[1])
                if "weeks" in best:
                    weeks = sorted(pick["weeks"] for _, pick in those)
                    best["weeks"] = weeks[(len(weeks) - 1) // 2]
                chosen.append((-len(those), sum(place for place, _ in those) / len(those), best["title"], best))
        out[lever] = [best for *_, best in sorted(chosen, key=lambda one: one[:3])]
    return out
