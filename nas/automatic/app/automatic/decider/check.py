"""What of an answer is taken. A provider's promise to keep the form is worth nothing here: every answer is checked."""
import json

from .page import cut, form_for, one_line, plain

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


def check_rows(answer, tonight):
    """(what counts of an answer that fits, [what was left out]) or (None, [why]). tonight: the page's rows."""
    form = form_for("rows", {"tonight": tonight})["properties"]
    pick, names, used = form["first"]["items"], {row["id"]: row["title"] for row in tonight}, set()

    def bad_id(i):
        if type(i) is not int or i not in names:
            return "an id that isn't on the list"
        if i in used:
            return "an id twice"
        used.add(i)
        return ""
    first, left_out = [], []
    for p in answer["first"]:
        if not isinstance(p, dict) or set(pick["required"]) - set(p) or type(p["codes"]) is not list or type(p["why"]) is not str:
            return None, ["a field is missing"]
        if why := bad_id(p["id"]):
            return None, [why]
        if plain(p["title"]) != plain(names[p["id"]]):
            return None, ["a title that isn't that line's"]
        fields = pick["properties"]
        codes = [c for c in p["codes"] if c in fields["codes"]["items"]["enum"]]
        if len(codes) < len(p["codes"]):
            left_out.append("left out: a code the form doesn't have")
        first.append({"title": names[p["id"]], "id": p["id"], "why": cut(one_line(p["why"], len(p["why"]) + 3), fields["why"]["maxLength"]),
                      "codes": codes[:fields["codes"]["maxItems"]]})
    for i in answer["next"]:
        if why := bad_id(i):
            return None, [why]
    if not used:
        return None, ["no title at all"]
    most = form["first"]["maxItems"]
    after = [p["id"] for p in first[most:]] + answer["next"]
    return {**{k: answer[k] for k in form}, "first": first[:most], "next": after[:form["next"]["maxItems"]]}, left_out


def rows_check(tonight):
    """The check an Asker takes, for one page."""
    form = form_for("rows", {"tonight": tonight})

    def check(text):
        answer, why = fits(text, form)
        return check_rows(answer, tonight) if answer is not None else (None, [why])
    return check
