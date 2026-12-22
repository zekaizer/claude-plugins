"""Daily note assembly. Deterministic: same state in, same note out."""
from datetime import date

_MAX_CHANGED = 10  # issues told in full; the rest is named on one line
_MAX_FACTS = 3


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


def _change(L, issue, entry, told, unit_md):
    """One issue's news: what the summary agent told, or the recorded facts where it told nothing."""
    events, links = entry.get("events", []), entry.get("links", [])
    # Lines are logged in the order they were recorded; the sentence covers the first told["n"].
    lines = entry.get("lines", [])[told["n"] if told else 0:]
    if not (events or links or lines or told):
        return []
    head = f"- [[{issue.stem}]]" + (f" ({L['e_' + events[-1]['kind']]})" if events else "")
    text = told["text"] if told else events[-1]["why"] if events else ""
    if links and (not events or events[-1]["kind"] != "new"):
        text = f"{text} {L['linked'].format(', '.join(map(unit_md, links)))}".strip()
    facts = [l[11:].split(" <!--ref:")[0] for l in sorted(lines)[-_MAX_FACTS:]]
    return [head + (f": {text}" if text else "")] + [f"  {f}" for f in facts]


def build(L, today, issues, state, problems, unit_md):
    """Body of the daily note: what to do, what changed, and what could not be done if anything. unit_md renders a thread."""
    day = state.day(today)
    linked = {u for i in issues for u in i.note.get_list("threads")}
    urls = state.data["urls"]

    acts = list(day.get("_actions", []))
    for r in day.get("_requests", []):
        if r["unit"] not in linked:
            acts.append(r["title"] + (f" ([{L['source']}]({urls[r['unit']]}))" if r["unit"] in urls else ""))

    def urgency(issue):
        due = due_in(issue.note, today)
        return issue.note.get("waiting_on_me") in ("", "0"), due is None, due or 0, issue.id

    told = day.get("_changes", {})
    news = [(i, _change(L, i, day[i.id], told.get(i.id), unit_md)) for i in sorted(issues, key=urgency) if i.id in day]
    news = [(i, rows) for i, rows in news if rows]
    changes = [r for _, rows in news[:_MAX_CHANGED] for r in rows]
    if news[_MAX_CHANGED:]:
        changes.append(f"- {L['also']}: " + ", ".join(f"[[{i.stem}]]" for i, _ in news[_MAX_CHANGED:]))
    untracked = [unit_md(r["unit"], r["title"]) for r in day.get("_untracked", []) if r["unit"] not in linked]
    if untracked:
        changes.append(f"- {L['untracked']}: {', '.join(untracked)}")

    out = [f"# {L['daily_title']} {today.isoformat()}", ""]
    out += [f"## {L['actions']}"] + ([f"{n}. {t}" for n, t in enumerate(acts, 1)] or [L["none"]]) + [""]
    out += [f"## {L['changes']}"] + (changes or [L["none"]]) + [""]
    if problems:
        out += [f"## {L['problems']}"] + [f"- {p}" for p in problems] + [""]
    return "\n".join(out)
