"""Daily note assembly. Deterministic: same state in, same note out."""
import re
from datetime import date

_MAX_TOLD = 5  # entries told in full per section; the rest is named in a folded callout
_MAX_NAMED = 10
_MAX_FACTS = 3
_ROLE = {"owner": 2, "decider": 2, "asked": 2, "affected": 1, "informed": 0}
_IMPACT = {"schedule": 3, "fault": 3, "blocking": 2, "direction": 2, "progress": 1, "chore": 0}
_UNJUDGED = 1  # notes from versions that did not ask for role and impact
_ASKS = ("request", "question", "commitment")


def _day(value):
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def due_in(note, today):
    """Days until the deadline, the user's own first; None without one."""
    due = _day(note.get("due")) or _day(note.get("next_due"))
    return (due - today).days if due else None


def due_text(L, days):
    if days is None:
        return ""
    return L["due_today"] if days == 0 else L["due_in" if days > 0 else "due_late"].format(abs(days))


def event(L, e):
    return L[f"e_{e['kind']}"] + (f": {e['why']}" if e["why"] else "")


def weight(role, impact, favored):
    """How much a matter counts for the user's work, 0 to 7."""
    return _ROLE.get(role, _UNJUDGED) + _IMPACT.get(impact, _UNJUDGED) + 2 * bool(favored)


def is_minor(role, impact, favored):
    """Not worth a sentence: a chore, or ordinary progress the user has little to do with."""
    return not favored and (impact == "chore" or weight(role, impact, favored) <= 1)


def judged(note):
    """(role, impact, favored) of an issue. One the user opened by hand is favored whatever the agents say."""
    return note.get("role"), note.get("impact"), note.get("favored") == "true" or note.get("origin") == "manual"


def is_owed(note, today):
    """Whether the user has something to do: the agent counted it, or it is their part, due today or later, with nobody to wait for."""
    if note.get("waiting_on_me") not in ("", "0"):
        return True
    days = due_in(note, today)
    return (note.get("role") in ("owner", "asked", "decider") and note.get("waiting_on_others") in ("", "0")
            and days is not None and days >= 0)


def _pressure(days):
    """A deadline long past counts no more than none, or forgotten issues would hold the top for good."""
    return 0 if days is None or days < -7 or days > 7 else 2 if days <= 3 else 1


def _order(weight, days):
    """Sort key: most important first, then the nearer deadline; none, or one long past, comes last."""
    return -weight - _pressure(days), float("inf") if days is None or days < -7 else days


def _ranked(issues, today, extra=lambda issue: 0):
    """In _order; among equals the one that moved last comes first."""
    recent = sorted(sorted(issues, key=lambda i: i.id), key=lambda i: i.note.get("last_event"), reverse=True)
    return sorted(recent, key=lambda i: _order(weight(*judged(i.note)) + extra(i), due_in(i.note, today)))


def fact_time(line):
    """Sort key of a logged fact, `<date> <timeline line> <ISO time>`. Earlier versions logged no time: such a line opens its day."""
    return line.rpartition("-->")[2].strip() or line[:10]


def _has_news(entry):
    return any(entry.get(k) for k in ("events", "links", "lines"))


def _kinds(entry):
    return {line.rsplit("-->", 1)[0].rsplit(" ", 1)[-1] for line in entry.get("lines", [])}


def headliners(issues, day, today):
    """(told, named): the changed issues that get their own entry, and the ones only named.

    What was at stake before today still counts: the end of something serious is news, though nothing is at stake any more.
    """
    def peak(issue):
        role, impact, favored = judged(issue.note)
        return role, max([impact, *day[issue.id].get("was", [])], key=lambda i: _IMPACT.get(i, _UNJUDGED)), favored

    def extra(issue):
        marked = bool(day[issue.id].get("events") or _kinds(day[issue.id]) & {"decision", "blocker"})
        return weight(*peak(issue)) - weight(*judged(issue.note)) + marked
    changed = _ranked([i for i in issues if _has_news(day.get(i.id, {}))], today, extra)
    told = [i for i in changed if not is_minor(*peak(i))][:_MAX_TOLD]
    return told, [i for i in changed if i not in told]


def _marks(marks):
    marks = ", ".join(m for m in marks if m)
    return f" ({marks})" if marks else ""


def _head(issue, marks):
    return f"[[{issue.stem}]]" + _marks(marks)


def _reasons(L, impact, days):
    """Why an entry stands where it does."""
    return [L["why"].get(impact, ""), due_text(L, days)]


def _events(entry):
    """The last one speaks for the issue, so a promised date that passed comes before all else that happened."""
    return sorted(entry.get("events", []), key=lambda e: e["kind"] != "late")


def _event_mark(L, entry):
    kinds = [e["kind"] for e in _events(entry)]
    return ", ".join(L["e_" + k] for k in dict.fromkeys(k for k in reversed(kinds) if k in (kinds[-1], "late")))


def _change(L, issue, entry, told, unit_md, due):
    """One issue's news: what the summary agent told, or the recorded facts where it told nothing."""
    events, links = _events(entry), entry.get("links", [])
    # Lines are logged in the order they were recorded; the sentence covers the first told["n"].
    lines = entry.get("lines", [])[told["n"] if told else 0:]
    text = told["text"] if told else events[-1]["why"] if events else ""
    if links and (not events or events[-1]["kind"] != "new"):
        text = f"{text} {L['linked'].format(', '.join(map(unit_md, links)))}".strip()
    facts = [l[11:].split(" <!--ref:")[0] for l in sorted(lines, key=fact_time)[-_MAX_FACTS:]]
    return [f"- {_head(issue, [_event_mark(L, entry), due])}" + (f": {text}" if text else "")] + [f"  {f}" for f in facts]


def _folded(title, rows):
    """A callout Obsidian shows closed; other viewers show a quote. Nothing without rows."""
    return [f"> [!note]- {title}"] + [f"> - {r}" for r in rows] if rows else []


def _section(L, title, *blocks):
    """Blocks are kept apart by a blank line - a callout right below a list would join its last item."""
    body = "\n\n".join("\n".join(b) for b in blocks if b)
    return [f"## {title}", body or L["none"], ""]


def _actions(L, issues, day, today, requests, urls):
    """(numbered entries, folded names, folded chores, issues told).

    An issue the summary agent said nothing about speaks by its name.
    """
    acts = day.get("_acts", {})
    owed = _ranked([i for i in issues if i.status == "active" and (i.id in acts or is_owed(i.note, today))], today)
    entries, chores = [], []  # entries: (sort key, date of the last message, text, short text, issue)
    for i in owed:
        days = due_in(i.note, today)
        head = _head(i, _reasons(L, i.note.get("impact"), days))
        text = f"{acts[i.id]} — {head}" if i.id in acts else head
        entries.append((_order(weight(*judged(i.note)), days), i.note.get("last_event"), text, head, i))
    for unit, r in requests.items():
        due = _day(r["due"])
        days = (due - today).days if due else None
        text = r["title"] + _marks(_reasons(L, r["impact"], days)) + (f" ([{L['source']}]({urls[r.get('unit', unit)]}))" if r.get("unit", unit) in urls else "")
        if r["impact"] == "chore":
            chores.append((_order(0, days), text))
        else:
            entries.append((_order(weight("asked", r["impact"], r["favored"]), days), r["ts"][:10], text, text, None))
    entries.sort(key=lambda e: e[1], reverse=True)
    entries.sort(key=lambda e: e[0])
    top, rest = entries[:_MAX_TOLD], [e[3] for e in entries[_MAX_TOLD:]]
    more = rest[:_MAX_NAMED] + ([L["more"].format(len(rest) - _MAX_NAMED)] if rest[_MAX_NAMED:] else [])
    return ([e[2] for e in top], _folded(L["also_do"].format(len(rest)), more),
            _folded(L["chores"].format(len(chores)), [t for _, t in sorted(chores)]), [e[4] for e in top if e[4]])


def _due_now(issues, today, days_covered):
    """Issues whose deadline falls before the next note."""
    return [i for i in _ranked([i for i in issues if i.status == "active"], today)
            if (d := due_in(i.note, today)) is not None and 0 <= d < days_covered]


def build(L, today, issues, state, problems, unit_md, days_covered=1):
    """Body of the daily note: what to do, what changed, and what could not be done if anything.

    unit_md renders a thread; days_covered is how many days pass until the next note.
    """
    day = state.day(today)
    linked = {u for i in issues for u in i.note.get_list("threads")}

    # Only an active issue that cites the message as asked or promised speaks for a request; holding its thread is not enough.
    spoken = {tuple(ref.split(" ")[:2]) for i in issues if i.status == "active" for ref in i.note.refs(L) if ref.endswith(_ASKS)}
    requests = {k: r for k, r in state.data["requests"].items() if not r["done"] and today.isoformat() in r["days"]
                and not spoken & {(r.get("unit", k), m) for m in r.get("messages", [])}}  # earlier versions stored neither for a mail
    acts, more, chores, acted = _actions(L, issues, day, today, requests, state.data["urls"])

    told, named = headliners(issues, day, today)
    due_now = _due_now(issues, today, days_covered)

    def due_mark(issue):
        return due_text(L, due_in(issue.note, today)) if issue in due_now and issue not in acted else ""
    changes = []
    for i in due_now:
        if i not in told and i not in acted and i not in named:
            state_line = re.sub(r"^- ", "", i.note.section(L["state"]).strip().split("\n")[0])
            changes.append(f"- {_head(i, [due_mark(i)])}" + (f": {state_line}" if state_line else ""))
    for i in told:
        changes += _change(L, i, day[i.id], day.get("_changes", {}).get(i.id), unit_md, due_mark(i))
    rest = []
    for i in named:
        links = day[i.id].get("links", [])
        rest.append(_head(i, [_event_mark(L, day[i.id]), due_mark(i)]) + (f": {L['linked'].format(', '.join(map(unit_md, links)))}" if links else ""))
    untracked = [unit_md(r["unit"], r["title"]) for r in day.get("_untracked", []) if r.get("room") or r["unit"] not in linked]
    if untracked:
        rest.append(f"{L['untracked']}: {', '.join(untracked)}")

    out = [f"# {L['daily_title']} {today.isoformat()}", ""]
    out += _section(L, L["actions"], [f"{n}. {t}" for n, t in enumerate(acts, 1)], more, chores)
    out += _section(L, L["changes"], changes, _folded(L["also"].format(len(named) + len(untracked)), rest))
    if problems:
        out += _section(L, L["problems"], [f"- {p}" for p in problems])
    return "\n".join(out)
