"""Daily note assembly. Deterministic: same state in, same note out."""
from datetime import date

from .state import render_proposal

_ISSUE_TYPES = ("link", "unlink", "anchor", "close", "reopen")


def _days(a, b):
    try:
        return str((date.fromisoformat(b[:10]) - date.fromisoformat(a[:10])).days)
    except ValueError:
        return ""


def metrics_rows(issues, today):
    rows = []
    for it in sorted(issues, key=lambda i: i.id):
        n = it.note
        if n.get("status") not in ("active", "candidate"):
            continue
        t = today.isoformat()
        rows.append([
            f"[[{it.stem}]]", n.get("status"), _days(n.get("last_event"), t), _days(n.get("blocked_since"), t),
            n.get("waiting_on_me") or "0", n.get("waiting_on_others") or "0", _days(t, n.get("due")) or _days(t, n.get("next_due")),
        ])
    return rows


def _table(L, rows):
    head = [L[k] for k in ("col_issue", "col_status", "col_quiet", "col_blocked", "col_me", "col_others", "col_due")]
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    return out + ["| " + " | ".join(r) + " |" for r in rows]


def build(L, today, issues, state, ops, summary, preview, ref_md):
    """Body of the daily note. Every open proposal is rendered exactly once. ref_md renders a unit as markdown."""
    day = state.day(today)
    by_id = {i.id: i for i in issues}
    shown = set()

    def proposals(pred):
        out = []
        for p in sorted(state.proposals.values(), key=lambda p: (p["created"], p["id"])):
            pending = p["state"] == "accepted" and not p["applied"]
            orphan = p["issue"] and p["issue"] not in by_id
            if (p["state"] == "open" or pending) and p["id"] not in shown and not orphan and pred(p):
                shown.add(p["id"])
                # Linked at render time - the target's URL may become known after the proposal opened.
                text = p["text"].replace(f"`{p['target']}`", ref_md(p["target"]), 1) if p["target"] else p["text"]
                out += render_proposal({**p, "text": text}, L)
        return out

    out = [f"# {L['daily_title']} {today.isoformat()}", "", f"## {L['summary']}", summary or L["none"], ""]
    out += [f"## {L['metrics']}"] + (_table(L, metrics_rows(issues, today)) or [L["none"]]) + [""]

    out += [f"## {L['changes']}"]
    changed = [i for i in sorted(day) if not i.startswith("_") and i in by_id]
    for iid in changed:
        entry = day[iid]
        out += [f"### [[{by_id[iid].stem}]]"] + entry.get("transitions", [])
        out += [f"{l[11:].split(' <!--ref:')[0]} ({l[:10]})" for l in sorted(entry.get("lines", []))]
        out += [f"- {L['new_link']}: {ref_md(u)}" for u in entry.get("links", [])]
        out += proposals(lambda p: p["issue"] == iid and p["type"] in _ISSUE_TYPES and p["created"] == today.isoformat())
        out += [""]
    if not changed:
        out += [L["none"], ""]

    out += [f"## {L['candidates']}"] + (proposals(lambda p: p["type"] == "candidate") + [f"- {c}" for c in preview] or [L["none"]]) + [""]
    out += [f"## {L['unfiled']}"] + (proposals(lambda p: p["type"] == "file") or [L["none"]]) + [""]
    out += [f"## {L['carried']}"] + (proposals(lambda p: True) or [L["none"]]) + [""]
    out += [f"## {L['ops']}"] + ([f"- {o}" for o in ops] or [L["none"]]) + [""]
    return "\n".join(out)
