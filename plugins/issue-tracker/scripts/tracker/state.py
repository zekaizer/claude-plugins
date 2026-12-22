"""Runner state: time windows, per-day change log, answers left from versions that asked."""
import json
import os
import re
from datetime import datetime, timedelta

_BOX_RE = re.compile(r"^\s*- \[([ xX])\] .*\^p-([0-9a-f]{16})-([yn])\s*$", re.M)


def windows(last_ok, now, fresh_until, overlap_hours, chunk_hours, backfill_days):
    """Query windows as (since, until) chunks, oldest first.

    The last window ends at now, not at fresh_until - a query whose end is exclusive leaves out the newest message there.
    Record no more than fresh_until as read - a message the provider ingests late must still fall in a later window.
    """
    until = min(now, fresh_until)
    since = last_ok - timedelta(hours=overlap_hours) if last_ok else until - timedelta(days=backfill_days)
    out = []
    while since < until:
        end = min(since + timedelta(hours=chunk_hours), until)
        out.append((since, end))
        since = end
    if out:
        out[-1] = (out[-1][0], now)
    return out


def parse_decisions(text):
    """Checked boxes by proposal id: 'y', 'n', or 'conflict' when both are checked."""
    out = {}
    for mark, pid, yn in _BOX_RE.findall(text):
        if mark != " ":
            out[pid] = yn if out.get(pid, yn) == yn else "conflict"
    return out


class State:
    def __init__(self, path):
        self.path = path
        self.data = {"format": 1, "issues": {}, "discover": {}, "proposals": {}, "days": {}, "requests": {}, "urls": {}, "titles": {}}
        if path.exists():
            self.data.update(json.loads(path.read_text(encoding="utf-8")))
        # Versions that showed a request once stored only its time.
        self.data["requests"] = {u: r if isinstance(r, dict) else {"ts": r, "title": "", "days": [], "done": True}
                                 for u, r in self.data["requests"].items()}

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def issue(self, issue_id):
        return self.data["issues"].setdefault(issue_id, {"last_ok": {}})

    def last_ok(self, scope, provider):
        table = self.data["discover"] if scope == "discover" else self.issue(scope)["last_ok"]
        return datetime.fromisoformat(table[provider]) if provider in table else None

    def set_last_ok(self, scope, provider, when):
        table = self.data["discover"] if scope == "discover" else self.issue(scope)["last_ok"]
        table[provider] = when.isoformat()

    def day(self, day):
        return self.data["days"].setdefault(day.isoformat(), {})

    def log_change(self, day, issue_id, kind, item):
        """Accumulate what changed today so a same-day rerun rebuilds the daily note without losing content."""
        self.day(day).setdefault(issue_id, {}).setdefault(kind, []).append(item)

    def prune_days(self, keep):
        for k in sorted(self.data["days"])[:-keep]:
            del self.data["days"][k]
