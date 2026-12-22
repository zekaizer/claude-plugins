"""Daily note assembly. Deterministic: same state in, same note out."""
from datetime import date

_QUIET_SHOWN = 3  # quiet days are printed next to an issue from here on - a day or two of silence is the norm


def _days(a, b):
    try:
        return str((date.fromisoformat(b[:10]) - date.fromisoformat(a[:10])).days)
    except ValueError:
        return ""


def counts(note, today):
    """One issue's metrics as strings, in table column order; "" where a count does not apply."""
    t = today.isoformat()
    return {
        "status": note.get("status"), "quiet_days": _days(note.get("last_event"), t), "blocked_days": _days(note.get("blocked_since"), t),
        "waiting_on_me": note.get("waiting_on_me") or "0", "waiting_on_others": note.get("waiting_on_others") or "0",
        "due_in_days": _days(t, note.get("due")) or _days(t, note.get("next_due")),
    }


def facts(L, c):
    """The counts printed next to an issue name in the summary - the agent is told not to write numbers itself."""
    quiet = c["quiet_days"]
    shown = [
        ("f_due", c["due_in_days"]), ("f_blocked", c["blocked_days"]),
        ("f_me", "" if c["waiting_on_me"] == "0" else c["waiting_on_me"]),
        ("f_others", "" if c["waiting_on_others"] == "0" else c["waiting_on_others"]),
        ("f_quiet", quiet if quiet.isdigit() and int(quiet) >= _QUIET_SHOWN else ""),
    ]
    return " · ".join(L[k].format(v) for k, v in shown if v)


def metrics_rows(issues, today):
    return [[f"[[{it.stem}]]", *counts(it.note, today).values()]
            for it in sorted(issues, key=lambda i: i.id) if it.note.get("status") == "active"]


def _table(L, rows):
    head = [L[k] for k in ("col_issue", "col_status", "col_quiet", "col_blocked", "col_me", "col_others", "col_due")]
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    return out + ["| " + " | ".join(r) + " |" for r in rows]


def event(L, e):
    return L[f"e_{e['kind']}"] + (f": {e['why']}" if e["why"] else "")


def _top(L, top, requests, incomplete):
    """What to do and what to watch. Requests the user got outside any issue continue the numbered list."""
    acts = top.get("actions", []) + requests
    blocks = [L["incomplete"]] if incomplete else []
    if top.get("failed"):
        blocks.append(L["summary_failed"])
    if acts:
        blocks.append("\n".join([f"### {L['actions']}"] + [f"{n}. {t}" for n, t in enumerate(acts, 1)]))
    if top.get("watch"):
        blocks.append("\n".join([f"### {L['watch']}"] + [f"- {t}" for t in top["watch"]]))
    if not acts and not top.get("watch") and not top.get("failed"):
        blocks.append(L["none"])
    return "\n\n".join(blocks)


def build(L, today, issues, state, ops, incomplete, ref_md):
    """Body of the daily note. ref_md renders a unit as markdown."""
    day = state.day(today)
    by_id = {i.id: i for i in issues}
    linked = {u for i in issues for u in i.note.get_list("threads")}

    def rows(key):
        return [f"{r['title']} ({ref_md(r['unit'])})" for r in day.get(key, []) if r["unit"] not in linked]

    out = [f"# {L['daily_title']} {today.isoformat()}", "", f"## {L['summary']}", _top(L, day.get("_top", {}), rows("_requests"), incomplete), ""]
    out += [f"## {L['metrics']}"] + (_table(L, metrics_rows(issues, today)) or [L["none"]]) + [""]

    out += [f"## {L['changes']}"]
    changed = [i for i in sorted(day) if not i.startswith("_") and i in by_id]
    for iid in changed:
        entry = day[iid]
        out += [f"### [[{by_id[iid].stem}]]"] + [f"- {event(L, e)}" for e in entry.get("events", [])]
        out += [f"{l[11:].split(' <!--ref:')[0]} ({l[:10]})" for l in sorted(entry.get("lines", []))]
        out += [f"- {L['new_link']}: {ref_md(u)}" for u in entry.get("links", [])]
        out += [""]
    untracked = rows("_untracked")
    if untracked:
        out += [f"{L['untracked']}: {', '.join(untracked)}", ""]
    if not changed and not untracked:
        out += [L["none"], ""]

    out += [f"## {L['ops']}"] + ([f"- {o}" for o in ops] or [L["none"]]) + [""]
    return "\n".join(out)
