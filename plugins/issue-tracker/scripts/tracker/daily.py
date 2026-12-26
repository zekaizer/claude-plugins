"""Daily note assembly. Deterministic: same state in, same note out."""
import re
from datetime import date

_MAX_DO = 5  # to-dos told in full; the rest gets one line each in a folded callout
_MAX_CHANGES = 3  # changes told in full besides those of the to-dos
_MAX_TOLD = 10  # issues whose news the summary agent puts into a sentence
_MAX_NAMED = 10
_MAX_FACTS = 3
_ROLE = {"owner": 2, "decider": 2, "asked": 2, "affected": 1, "informed": 0}
_IMPACT = {"schedule": 3, "fault": 3, "blocking": 2, "direction": 2, "progress": 1, "chore": 0}
_UNJUDGED = 1  # notes from versions that did not ask for role and impact
_ASKS = ("request", "question", "commitment")


def _day(value):
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def due_in(note, today):
    """Days until the deadline, the user's own first; None without one."""
    due = _day(note.get("due")) or _day(note.get("next_due"))
    return (due - today).days if due else None


def by_urgency(items, today):
    """Open items with the one whose date counts first: the nearest ahead, then the last one passed, then those without a date. Of equals the newest."""
    day, items = today.isoformat(), items[::-1]
    ahead = sorted((i for i in items if i["due"][:10] >= day), key=lambda i: f"{i['due']} 24:00"[:16])  # on one day a stated hour comes first
    return ahead + sorted((i for i in items if i["due"][:10] < day), key=lambda i: i["due"], reverse=True)


def next_due(items, today):
    """The day of the deadline the issue goes by: the user's own while it is ahead, else anybody's; empty without one.

    While the user owes something, a date others let pass does not count - it would make the user late.
    """
    day, own = today.isoformat(), by_urgency([i for i in items if i["who"] == "user"], today)
    first = own if own and own[0]["due"][:10] >= day else by_urgency([i for i in items if i["who"] == "user" or not own or i["due"][:10] >= day], today)
    return first[0]["due"][:10] if first else ""


def to_do(issue, state, today):
    """What the user themself still has to do in an issue, in by_urgency order."""
    return by_urgency([i for i in state.issue(issue.id).get("open", []) if i["who"] == "user"], today)


def quiet_days(note, resumed, today):
    """Days since the last event, or since the issue was opened or resumed when that is later; None without any date."""
    dates = [d for d in map(_day, (note.get("last_event"), note.get("opened"), resumed)) if d]
    return (today - max(dates)).days if dates else None


def due_text(L, days):
    if days is None:
        return ""
    return L["due_today"] if days == 0 else L["due_in" if days > 0 else "due_late"].format(abs(days))


def _due_mark(L, issue, state, today):
    """The deadline of an issue in words; on its last day with the hour, when an item of the user states one."""
    days = due_in(issue.note, today)
    hour = days == 0 and next((i["due"][11:] for i in to_do(issue, state, today) if i["due"][:10] == today.isoformat()), "")
    return L["due_hour"].format(hour) if hour else due_text(L, days)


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


def _no_deadline(days):
    """One long past counts as none, or forgotten issues would hold the top for good."""
    return days is None or days < -7


def _pressure(days):
    return 0 if _no_deadline(days) or days > 7 else 2 if days <= 3 else 1


def _order(weight, days):
    """Sort key: most important first, then the nearer deadline; none, or one long past, comes last."""
    return -weight - _pressure(days), float("inf") if _no_deadline(days) else days


def _ranked(issues, today, extra=lambda issue: 0):
    """In _order; among equals the one that moved last comes first."""
    recent = sorted(sorted(issues, key=lambda i: i.id), key=lambda i: i.note.get("last_event"), reverse=True)
    return sorted(recent, key=lambda i: _order(weight(*judged(i.note)) + extra(i), due_in(i.note, today)))


def fact_time(line):
    """Sort key of a logged fact, `<date> <timeline line> <ISO time>`. Earlier versions logged no time: such a line opens its day."""
    return line.rpartition("-->")[2].strip() or line[:10]


def _kinds(entry):
    return {line.rsplit("-->", 1)[0].rsplit(" ", 1)[-1] for line in entry.get("lines", [])}


def _happened(entry):
    return entry.get("events") or entry.get("lines")


def _changed(issues, day, today):
    """(all issues with news, those of them worth telling), most important first. A linked thread alone is only named.

    What was at stake before today still counts: the end of something serious is news, though nothing is at stake any more.
    """
    def peak(issue):
        role, impact, favored = judged(issue.note)
        return role, max([impact, *day[issue.id].get("was", [])], key=lambda i: _IMPACT.get(i, _UNJUDGED)), favored

    def extra(issue):
        marked = bool(day[issue.id].get("events") or _kinds(day[issue.id]) & {"decision", "blocker"})
        return weight(*peak(issue)) - weight(*judged(issue.note)) + marked
    changed = _ranked([i for i in issues if _happened(day.get(i.id, {})) or day.get(i.id, {}).get("links")], today, extra)
    return changed, [i for i in changed if _happened(day[i.id]) and not is_minor(*peak(i))]


def _marks(marks):
    marks = ", ".join(m for m in marks if m)
    return f" ({marks})" if marks else ""


def _head(issue, marks):
    return f"[[{issue.stem}]]" + _marks(marks)


def _entry(issue, marks, text):
    return _head(issue, marks) + (f": {text}" if text else "")


def _reasons(L, impact, due):
    """Why an entry stands where it does."""
    return [L["why"].get(impact, ""), due]


def _events(entry):
    """The last one speaks for the issue, so a promised date that passed comes before all else that happened."""
    return sorted(entry.get("events", []), key=lambda e: e["kind"] != "late")


def _event_mark(L, entry):
    kinds = [e["kind"] for e in _events(entry)]
    return ", ".join(L["e_" + k] for k in dict.fromkeys(k for k in reversed(kinds) if k in (kinds[-1], "late")))


def _news(entry, told):
    """(sentence, facts) of an issue's news: what the summary agent told, else the reason of the last event, and the facts it leaves open."""
    events = _events(entry)
    text = told["text"] if told else events[-1]["why"] if events else ""
    # Lines are logged in the order they were recorded; the sentence covers the first told["n"].
    lines = entry.get("lines", [])[told["n"] if told else 0:]
    return text, [l[13:].split(" <!--ref:")[0] for l in sorted(lines, key=fact_time)[-_MAX_FACTS:]]


def _standing(L, issue):
    """The first line of the current state."""
    return re.sub(r"^- ", "", issue.note.section(L["state"]).strip().split("\n")[0])


def _below(L, issue, entry, told):
    """The lines below a to-do: what is new about it, else where it stands. Facts recorded after the sentence follow it."""
    text, facts = _news(entry, told)
    return [text, *facts] if told else facts[-1:] or list(filter(None, [text or _standing(L, issue)]))


def _change(L, issue, entry, told, due):
    """One issue's news as an entry of its own."""
    text, facts = _news(entry, told)
    return ["- " + _entry(issue, [_event_mark(L, entry), due], text)] + [f"  - {f}" for f in facts]


def _folded(title, rows):
    """A callout Obsidian shows closed; other viewers show a quote. Nothing without rows."""
    return [f"> [!note]- {title}"] + [f"> - {r}" for r in rows] if rows else []


def _section(L, title, *blocks):
    """Blocks are kept apart by a blank line - a callout right below a list would join its last item."""
    body = "\n\n".join("\n".join(b) for b in blocks if b)
    return [f"## {title}", body or L["none"], ""]


def spoken_for(L, issues, requests):
    """Keys of the requests these issues tell of: a timeline cites the message as asked or promised. Holding its thread is not enough."""
    cited = {tuple(ref.split(" ")[:2]) for i in issues for ref in i.note.refs(L) if ref.endswith(_ASKS)}
    told = {r.get("same", k) for k, r in requests.items() if not r["done"] and cited & {(r.get("unit", k), m) for m in r.get("messages", [])}}  # earlier versions stored neither for a mail
    return {k for k, r in requests.items() if r.get("same", k) in told}


def last_asked(requests):
    """The requests without those asked again in another place, for which the later one speaks."""
    last = {r.get("same", k): k for k, r in sorted(requests.items(), key=lambda i: i[1]["ts"])}
    return {k: r for k, r in requests.items() if last[r.get("same", k)] == k}


def _requests(L, issues, state, today):
    """Requests of today's note that no active issue speaks for."""
    spoken = spoken_for(L, [i for i in issues if i.status == "active"], state.data["requests"])
    return last_asked({k: r for k, r in state.data["requests"].items() if not r["done"] and today.isoformat() in r["days"] and k not in spoken})


def _actions(L, issues, state, today, idle_days, days_covered=1):
    """(blocks of the section, issues told): the numbered entries, then what is folded - the other to-dos, the long unanswered, the chores.

    An issue the summary agent said nothing about speaks by its first open item, or by its name when that has no words.
    """
    day, urls = state.day(today), state.data["urls"]
    acts, changes = day.get("_acts", {}), day.get("_changes", {})
    owed = _ranked([i for i in issues if i.status == "active" and (i.id in acts or is_owed(i.note, today))], today)
    entries, unanswered, chores = [], [], []  # entries: (sort key, date of the last message, text and the lines below it, one-line text, issue)
    for i in owed:
        days = due_in(i.note, today)
        entry, reasons = day.get(i.id, {}), _reasons(L, i.note.get("impact"), _due_mark(L, i, state, today))
        act = acts.get(i.id) or next((item["what"] for item in to_do(i, state, today)), "")
        line = _entry(i, reasons, act or _standing(L, i))
        quiet = quiet_days(i.note, state.issue(i.id).get("resumed", ""), today)
        if quiet is not None and quiet >= idle_days and _no_deadline(days):
            unanswered.append(line)
            continue
        text = (f"{act} — " if act else "") + _head(i, [_event_mark(L, entry), *reasons])
        told = "\n   - ".join([text, *_below(L, i, entry, changes.get(i.id))])
        entries.append((_order(weight(*judged(i.note)), days), i.note.get("last_event"), told, line, i))
    for unit, r in _requests(L, issues, state, today).items():
        due = _day(r["due"])
        days = (due - today).days if due else None
        text = r["title"] + _marks(_reasons(L, r["impact"], due_text(L, days))) + (f" ([{L['source']}]({urls[r.get('unit', unit)]}))" if r.get("unit", unit) in urls else "")
        if r["impact"] == "chore":
            chores.append((days is None or not 0 <= days < days_covered, _order(0, days), text, due))
        else:
            entries.append((_order(weight("asked", r["impact"], r["favored"]), days), r["ts"][:10], text, text, None))
    entries.sort(key=lambda e: e[1], reverse=True)
    entries.sort(key=lambda e: e[0])
    top, rest = entries[:_MAX_DO], [e[3] for e in entries[_MAX_DO:]]

    def capped(label, rows):
        return _folded(L[label].format(len(rows)), rows[:_MAX_NAMED] + ([L["more"].format(len(rows) - _MAX_NAMED)] if rows[_MAX_NAMED:] else []))
    title, soon = L["chores"].format(len(chores)), [due for later, _, _, due in chores if not later]
    if soon:
        title = L["chores_due"].format(len(chores), L["due_today"] if max(soon) == today else L["due_by"].format(f"{max(soon):%m/%d}"), len(soon))
    blocks = [[f"{n}. {e[2]}" for n, e in enumerate(top, 1)], capped("also_do", rest), capped("unanswered", unanswered),
              _folded(title, [c[2] for c in sorted(chores)])]
    return blocks, [e[4] for e in top if e[4]]


def headliners(L, issues, state, today, idle_days):
    """Issues whose news the summary agent tells: those of the to-dos, as far as they are known before it answers, then what is worth telling."""
    day = state.day(today)
    acted = [i for i in _actions(L, issues, state, today, idle_days)[1] if _happened(day.get(i.id, {}))]
    return (acted + [i for i in _changed(issues, day, today)[1] if i not in acted])[:_MAX_TOLD]


def _due_now(issues, today, days_covered):
    """Issues whose deadline falls before the next note."""
    return [i for i in _ranked([i for i in issues if i.status == "active"], today)
            if (d := due_in(i.note, today)) is not None and 0 <= d < days_covered]


def build(L, today, issues, state, problems, unit_md, idle_days, days_covered=1):
    """Body of the daily note: what to do, what changed, and what could not be done if anything.

    unit_md renders a thread; an issue without an event for idle_days counts as unanswered for long; days_covered is how many days pass until the next note.
    """
    day = state.day(today)
    linked = {u for i in issues for u in i.note.get_list("threads")}
    actions, acted = _actions(L, issues, state, today, idle_days, days_covered)

    changed, worth = _changed(issues, day, today)
    told = [i for i in worth if i not in acted][:_MAX_CHANGES]
    due_now = _due_now(issues, today, days_covered)

    def due_mark(issue):
        return _due_mark(L, issue, state, today) if issue in due_now else ""
    changes = []
    for i in due_now:
        if i not in changed and i not in acted:
            changes.append("- " + _entry(i, [due_mark(i)], _standing(L, i)))
    for i in told:
        changes += _change(L, i, day[i.id], day.get("_changes", {}).get(i.id), due_mark(i))
    rest, grouped = [], []  # grouped: issues told above that got a thread today
    for i in changed:
        links = day[i.id].get("links", [])
        linked_text = L["linked"].format(", ".join(map(unit_md, links))) if links else ""
        if i not in told and i not in acted:
            reason, facts = _news(day[i.id], None)
            rest.append(_entry(i, [_event_mark(L, day[i.id]), due_mark(i)], f"{facts[-1] if facts else reason} {linked_text}".strip()))
        elif links:
            grouped.append(_entry(i, [], linked_text))
    rest += grouped
    count = len(rest)
    # What was named before and has become an issue since is told by that issue. A room holds many matters, so there the title tells which.
    opened = {(u, i.note.get("title")) for i in issues if any(e["kind"] == "new" for e in day.get(i.id, {}).get("events", []))
              for u in i.note.get_list("threads")}
    untracked = [unit_md(r["unit"], r["title"]) for r in day.get("_untracked", [])
                 if ((r["unit"], r["title"]) not in opened if r.get("room") else r["unit"] not in linked)]
    if untracked:
        rest.append(f"{L['untracked']}: {', '.join(untracked)}")
    if changed and not changes and not rest:
        changes = [L["told_above"]]

    out = [f"# {L['daily_title']} {today.isoformat()}", ""]
    out += _section(L, L["actions"], *actions)
    out += _section(L, L["changes"], changes, _folded(L["also"].format(count + len(untracked)), rest))
    if problems:
        out += _section(L, L["problems"], [f"- {p}" for p in problems])
    return "\n".join(out)
