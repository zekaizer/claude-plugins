"""Runner state: time windows, proposals, per-day change log."""
import hashlib
import json
import os
import re
from datetime import date, datetime, timedelta

_BOX_RE = re.compile(r"^\s*- \[([ xX])\] .*\^p-([0-9a-f]{16})-([yn])\s*$", re.M)


def weekdays_between(start, end):
    days = (end - start).days
    return sum(1 for i in range(1, days + 1) if (start + timedelta(days=i)).weekday() < 5)


def windows(last_ok, now, fresh_until, overlap_hours, chunk_hours, backfill_days):
    """Query windows as (since, until) chunks, oldest first.

    until never passes fresh_until - a message the provider ingests late must still fall in a later window.
    """
    until = min(now, fresh_until)
    since = last_ok - timedelta(hours=overlap_hours) if last_ok else until - timedelta(days=backfill_days)
    out = []
    while since < until:
        end = min(since + timedelta(hours=chunk_hours), until)
        out.append((since, end))
        since = end
    return out


def proposal_id(kind, issue, target):
    return hashlib.sha256(f"{kind}\0{issue}\0{target}".encode()).hexdigest()[:16]


def render_proposal(p, labels):
    if p["state"] == "accepted":
        return [f"- {p['text']} ({labels['pending']})"]
    return [
        f"- {p['text']}",
        f"  - [ ] {labels['approve']} ^p-{p['id']}-y",
        f"  - [ ] {labels['reject']} ^p-{p['id']}-n",
    ]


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
        self.data = {"format": 1, "issues": {}, "discover": {}, "proposals": {}, "days": {}, "queue": [], "urls": {}}
        if path.exists():
            self.data.update(json.loads(path.read_text(encoding="utf-8")))
        self.proposals = self.data["proposals"]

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

    def propose(self, kind, issue, target, text, today, payload=None):
        """Open a proposal. Returns its id, or None while the same key is open, awaiting apply, or was rejected."""
        pid = proposal_id(kind, issue, target)
        old = self.proposals.get(pid)
        if old and not (old["state"] == "expired" or old["state"] == "accepted" and old["applied"]):
            return None
        self.proposals[pid] = {
            "id": pid, "type": kind, "issue": issue, "target": target, "text": text,
            "payload": payload or {}, "created": today.isoformat(), "state": "open", "applied": False,
        }
        return pid

    def decide(self, pid, yn):
        p = self.proposals.get(pid)
        if p and p["state"] == "open":
            p["state"] = "accepted" if yn == "y" else "rejected"

    def unapplied(self):
        return [p for p in self.proposals.values() if p["state"] in ("accepted", "rejected") and not p["applied"]]

    def mark_applied(self, pid):
        self.proposals[pid]["applied"] = True

    def open_proposals(self):
        return [p for p in self.proposals.values() if p["state"] == "open"]

    def expire(self, today, ttl_days, skip=()):
        for p in self.open_proposals():
            if p["type"] not in skip and weekdays_between(date.fromisoformat(p["created"]), today) >= ttl_days:
                p["state"] = "expired"

    def day(self, day):
        return self.data["days"].setdefault(day.isoformat(), {})

    def log_change(self, day, issue_id, kind, item):
        """Accumulate what changed today so a same-day rerun rebuilds the daily note without losing content."""
        self.day(day).setdefault(issue_id, {}).setdefault(kind, []).append(item)

    def prune_days(self, keep):
        for k in sorted(self.data["days"])[:-keep]:
            del self.data["days"][k]
