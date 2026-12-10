"""One tracker run: read the vault, ask the agents, write notes."""
import hashlib
import json
import re
import traceback
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from . import __version__, daily, schemas
from .agent import AgentError
from .config import STATUSES
from .notes import Note, sanitize_block, sanitize_line
from .state import State, parse_decisions, weekdays_between, windows
from .vault import VaultError

_ID_RE = re.compile(r"iss-\d{8}-\d{2}")
_TOKEN_RE = re.compile(r"[A-Za-z0-9가-힣_.@:+=,;~$%&/-]+")
# No quotes, brackets, parentheses, spaces, `|` or `^`: the URL must stay inert inside a markdown link.
_URL_RE = re.compile(r"https?://[A-Za-z0-9._~:/?#@!$&*+,;=%-]+")
_EDIT_KEYS = ("memo_add", "set", "threads_add", "threads_remove", "anchors_add", "anchors_remove")
_USER_STATUSES = ("active", "paused", "closed")
_SOURCE_LINK_RE = re.compile(r" \(\[[^\]]*\]\([^)]*\)\)$")
_MAX_ACTIONS, _MAX_WATCH = 5, 4  # the caps prompts/summary.md states
_FRONT_KEYS = (
    "id", "title", "status", "origin", "opened", "closed", "exit_criteria", "last_event",
    "blocked_since", "waiting_on_me", "waiting_on_others", "due", "next_due",
)


@dataclass
class Issue:
    path: str
    note: Note
    original: str

    @property
    def id(self):
        return self.note.get("id")

    @property
    def stem(self):
        return PurePosixPath(self.path).stem

    @property
    def status(self):
        return self.note.get("status")


class EditError(ValueError):
    """A patch from the update skill was refused; nothing was written."""


def _user_line(text):
    """The user's own text as one line. Links stay; only what could break the note's structure goes."""
    s = re.sub(r"<!--.*?-->", " ", re.sub(r"[\x00-\x1f\x7f]", " ", str(text)), flags=re.S)
    return " ".join(s.replace("<!--", " ").replace("-->", " ").split())


def _struck(note, labels):
    """Timeline lines the user struck through. Only the text before the source link and ref counts - ids live there."""
    return [l for l in note.section(labels["timeline"]).split("\n") if "~~" in l.split(" <!--ref:")[0].split(" ([")[0]]


def _is_anchor(ref):
    return isinstance(ref, str) and 0 < len(ref) <= 40 and sanitize_line(ref) == ref


def parse_date(value):
    """A date from user-editable frontmatter, or None - a hand-edited value must not abort the run."""
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def file_stem(title):
    stem = re.sub(r'[\\/:*?"<>|#^\[\]]', " ", title)
    return " ".join(stem.split())[:80].strip(" .") or "issue"


class Runner:
    def __init__(self, cfg, home, vault, claude, state, now, log, dry_run=False):
        self.cfg, self.home, self.vault, self.claude, self.state = cfg, home, vault, claude, state
        self.now, self.today, self.log, self.dry_run = now, now.date(), log, dry_run
        self.L, self.lim = cfg["labels"], cfg["limits"]
        self.providers = {p["name"]: p for p in cfg["providers"]}
        self.issues = {}
        self.dailies = {}
        self.instructions = ""
        self.ops = []
        self.fresh = {}
        self.targets = set()
        self.track_all = False
        self.incomplete = False
        self.preview = []
        self.plan = []
        self.registered = set()
        self.migrating = []

    # ---- vault helpers

    def put(self, path, text):
        self.plan.append(path)
        if not self.dry_run:
            self.vault.write(path, text)

    def front(self):
        stamp = self.now.strftime(self.cfg["vault"]["modified_format"])
        return self.cfg["vault"].get("note_frontmatter", "").strip("\n").replace("{now}", stamp)

    def save(self, issue):
        """Write the issue note if the runner changed it. Returns False when the vault refused the write."""
        if issue.note.render() == issue.original:
            return True
        key = self.cfg["vault"]["modified_key"]
        if key:
            issue.note.set(key, self.now.strftime(self.cfg["vault"]["modified_format"]))
        text = issue.note.render()
        try:
            self.put(issue.path, text)
        except VaultError as e:
            self.ops.append(f"{issue.stem}: {e}")
            return False
        issue.original = text
        return True

    def set_status(self, issue, status):
        if issue.status != status:
            self.state.log_change(self.today, issue.id, "transitions", f"- {issue.status} → {status}")
        issue.note.set("status", status)
        self.state.issue(issue.id)["status"] = status

    def guide(self, rel):
        path = self.home / rel
        return path.read_text(encoding="utf-8") if path.is_file() else ""

    # ---- step 1: read the vault, apply what the user did

    def load(self):
        paths = self.vault.list()
        issue_paths = [p for p in paths if p.startswith("Issues/")]
        daily_paths = sorted(p for p in paths if p.startswith("Daily/"))[-14:]
        extra = [p for p in (self.L["instructions"], self.L["guide_note"]) if p in paths]
        texts = self.vault.read(issue_paths + daily_paths + extra)
        self.guide_note = texts.get(self.L["guide_note"]) if self.L["guide_note"] in paths else None
        cap = self.lim["instructions_max_chars"]
        self.instructions = texts.get(self.L["instructions"], "")
        if len(self.instructions) > cap:
            self.instructions = self.instructions[:cap]
            self.ops.append(f"{self.L['instructions']}: truncated to {cap} chars")
        self.dailies = {p: texts[p] for p in daily_paths if p in texts}
        self.taken_stems = {PurePosixPath(p).stem for p in issue_paths}
        self.taken_ids = {m for t in texts.values() for m in re.findall(r"^id:\s*[\"']?(iss-\d{8}-\d{2})", t, re.M)}
        for path in issue_paths:
            if path in texts:
                self._index(path, texts[path])
        for issue in list(self.issues.values()):
            self._user_status_change(issue)
            self._user_edits(issue)

    def _index(self, path, text):
        try:
            issue = Issue(path, Note(text), text)
        except ValueError as e:
            self.ops.append(f"{path}: skipped, {e}")
            return
        note = issue.note
        if not note.get("status"):
            note.set("status", "active")
        if note.get("status").lower() not in STATUSES:
            self.ops.append(f"{path}: skipped, unknown status {note.get('status')!r}")
            return
        if not note.get("id"):
            self._register(issue)
        if issue.id in self.issues:
            self.ops.append(f"{path}: skipped, duplicate id {issue.id}")
            return
        self.issues[issue.id] = issue

    def _next_id(self):
        prefix = f"iss-{self.today:%Y%m%d}-"
        new = next(f"{prefix}{n:02d}" for n in range(1, 100) if f"{prefix}{n:02d}" not in self.taken_ids)
        self.taken_ids.add(new)
        return new

    def _register(self, issue):
        """A note the user dropped into Issues/ with no id: fill in the runner keys and backfill it."""
        note = issue.note
        note.set("id", self._next_id())
        if not note.get("title"):
            note.set("title", issue.stem)
        note.set("origin", "manual")
        note.set("opened", self.today.isoformat())
        self._fill(note)
        self.state.issue(note.get("id"))["force"] = True
        self.registered.add(note.get("id"))

    def _fill(self, note):
        for key in _FRONT_KEYS:
            if not note.has(key):
                note.set(key, "0" if key.startswith("waiting") else "")
        for key in ("anchors", "threads", "rejected"):
            if not note.has(key):
                note.set_list(key, [])
        for name in ("state", "timeline", "memo"):
            if not note.has_section(self.L[name]):
                note.set_section(self.L[name], "", before=self.L["memo"])

    def _user_status_change(self, issue):
        note, rec = issue.note, self.state.issue(issue.id)
        status = note.get("status").lower()
        if status != note.get("status"):
            note.set("status", status)
        prev = rec.get("status")
        if prev and prev != status:
            self.state.log_change(self.today, issue.id, "transitions", f"- {prev} → {status}")
            self._retire(issue.id, "candidate", "close", "reopen")
            if status == "closed":
                rec["close_pending"] = True
                if not note.get("closed"):
                    note.set("closed", self.today.isoformat())
            elif prev == "closed":
                note.set("closed", "")
                self.targets.add(issue.id)
        rec["status"] = status

    def _fingerprint(self, note):
        """What the user may change that the tracking agent must see: memo, struck lines, exit criteria, anchors, threads."""
        struck = _struck(note, self.L)
        parts = [note.section(self.L["memo"]).strip(), struck, note.get("exit_criteria"), note.get_list("anchors"), note.get_list("threads")]
        return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:16]

    def _user_edits(self, issue):
        """Flag an issue changed since the runner last left it, and backfill threads the user added.

        With no baseline yet (first run of this version) a tracked issue holding a memo or struck lines goes to _migrate -
        those edits predate the baseline and were never applied; flagging every issue would retrack them all.
        A note registered in this run is new, not upgraded: its first tracking already reads everything.
        """
        rec, note = self.state.issue(issue.id), issue.note
        seen = rec.get("seen")
        if not seen:
            touched = note.section(self.L["memo"]).strip() or _struck(note, self.L)
            if issue.id not in self.registered and touched and issue.status in ("active", "candidate"):
                self.migrating.append(issue)
            return
        if seen["fp"] != self._fingerprint(note):
            rec["edited"] = True
            self._retire(issue.id, "migrate")
        added = [u for u in note.get_list("threads") if u not in seen["threads"] and self.valid_unit(u)]
        if added:
            rec["backfill"] = sorted(set(rec.get("backfill", [])) | set(added))

    def _migrate(self):
        """Apply pre-baseline edits at once when few; past limits.migrate_cap let the user pick through proposals.

        setup normally settles this first through `migrate`; this covers an update that skipped that step.
        """
        if len(self.migrating) <= self.lim["migrate_cap"]:
            for issue in self.migrating:
                self.state.issue(issue.id)["edited"] = True
            return
        for issue in self.migrating:
            self.state.propose("migrate", issue.id, "", f"{self.L['p_migrate']}: [[{issue.stem}]]", self.today)
        self.ops.append(f"{len(self.migrating)} issues hold notes written before the update; tick the ones to apply")

    def _apply_migrate(self, issue, _target, yes):
        if yes:
            self.state.issue(issue.id)["edited"] = True
            self.targets.add(issue.id)

    def _baseline(self, issue):
        """From what is on disk, so a change the runner failed to save never reads as the user's."""
        saved = Note(issue.original) if issue.original else issue.note
        return {"fp": self._fingerprint(saved), "threads": saved.get_list("threads")}

    def remember(self):
        for issue in self.issues.values():
            self.state.issue(issue.id)["seen"] = self._baseline(issue)

    def pending_migration(self):
        """Issues waiting for the user's migration choice, as load() found them."""
        return [{"id": i.id, "title": i.note.get("title"), "status": i.status,
                 "memo": i.note.section(self.L["memo"]).strip()[:300],
                 "struck_lines": len(_struck(i.note, self.L))}
                for i in self.migrating]

    def migrate(self, chosen):
        """Flag the chosen pending issues for re-tracking and baseline every pending one. Returns (chosen, pending) counts.

        Writes these keys into the state on disk and nothing else: what load() did besides is left for the next run to do.
        """
        pending = {i.id: i for i in self.migrating}
        unknown = sorted(set(chosen) - set(pending))
        if unknown:
            raise EditError(f"not waiting for migration: {', '.join(unknown)}")
        state = State(self.state.path)
        for iid, issue in pending.items():
            rec = state.issue(iid)
            rec["seen"] = self._baseline(issue)
            if iid in chosen:
                rec["edited"] = True
        state.save()
        return len(set(chosen)), len(pending)

    def _retire(self, issue_id, *kinds):
        """The user settled it by editing the note - a proposal still asking would act on a stale question."""
        for p in self.state.open_proposals():
            if p["issue"] == issue_id and p["type"] in kinds:
                p["state"] = "expired"

    def read_decisions(self):
        for path, text in self.dailies.items():
            for pid, yn in parse_decisions(text).items():
                # A tick older than the proposal belongs to an earlier round of the same question.
                if PurePosixPath(path).stem < self.state.proposals.get(pid, {}).get("created", ""):
                    continue
                if yn == "conflict":
                    if self.state.proposals.get(pid, {}).get("state") == "open":
                        self.ops.append(f"{path}: both boxes checked for ^p-{pid}, ignored")
                else:
                    self.state.decide(pid, yn)

    def apply_decisions(self):
        for p in self.state.unapplied():
            issue = self.issues.get(p["issue"])
            yes = p["state"] == "accepted"
            if p["type"] == "file":
                if yes and not any(i.note.get("proposal") == p["id"] for i in self.issues.values()):
                    new = self.create_issue(p["payload"]["title"], "active", [p["target"]], [], "", p["id"])
                    if not new:
                        continue
                    self.targets.add(new.id)
            elif not issue:
                self.ops.append(f"proposal ^p-{p['id']}: issue {p['issue']} not found")
            else:
                getattr(self, f"_apply_{p['type']}")(issue, p["target"], yes)
                if not self.save(issue):
                    continue
            self.state.mark_applied(p["id"])

    def _apply_candidate(self, issue, _target, yes):
        if issue.status == "candidate":
            self.set_status(issue, "active" if yes else "dropped")

    def _apply_link(self, issue, unit, yes):
        if yes:
            self.link(issue, unit)
        else:
            issue.note.set_list("rejected", sorted(set(issue.note.get_list("rejected")) | {unit}))

    def _apply_unlink(self, issue, unit, yes):
        if not yes:
            return
        note = issue.note
        note.remove_unit_lines(self.L, unit)
        note.set_list("threads", [u for u in note.get_list("threads") if u != unit])
        note.set_list("rejected", sorted(set(note.get_list("rejected")) | {unit}))
        entry = self.state.day(self.today).get(issue.id, {})
        entry["lines"] = [l for l in entry.get("lines", []) if f"<!--ref:{unit} " not in l]
        entry["links"] = [u for u in entry.get("links", []) if u != unit]
        rec = self.state.issue(issue.id)
        rec["backfill"] = [u for u in rec.get("backfill", []) if u != unit]
        rec["force"] = True
        self.targets.add(issue.id)

    def _apply_anchor(self, issue, anchor, yes):
        if yes:
            issue.note.set_list("anchors", sorted(set(issue.note.get_list("anchors")) | {anchor}))

    def _apply_close(self, issue, _target, yes):
        if yes and issue.status != "closed":
            self.set_status(issue, "closed")
            issue.note.set("closed", self.today.isoformat())
            self.state.issue(issue.id)["close_pending"] = True

    def _apply_reopen(self, issue, _target, yes):
        if yes and issue.status == "closed":
            self.set_status(issue, "active")
            issue.note.set("closed", "")
            self.targets.add(issue.id)

    def link(self, issue, unit):
        note = issue.note
        if unit not in note.get_list("threads"):
            note.set_list("threads", note.get_list("threads") + [unit])
            rec = self.state.issue(issue.id)
            rec["backfill"] = sorted(set(rec.get("backfill", [])) | {unit})
            self.state.log_change(self.today, issue.id, "links", unit)
        self.targets.add(issue.id)

    def create_issue(self, title, status, units, anchors, summary, proposal=""):
        title = sanitize_line(title)[:120] or "issue"
        stem = file_stem(title)
        iid = self._next_id()
        if stem in self.taken_stems:
            stem = f"{stem} {iid}"
        self.taken_stems.add(stem)
        front = self.front()
        note = Note("---\n" + (front + "\n" if front else "") + f"---\n# {title}\n")
        note.set("id", iid)
        note.set("title", title)
        note.set("status", status)
        note.set("origin", "auto")
        note.set("opened", self.today.isoformat())
        if proposal:
            note.set("proposal", proposal)
        self._fill(note)
        note.set_list("anchors", anchors)
        note.set_list("threads", units)
        if summary:
            note.set_section(self.L["state"], sanitize_block(summary))
        issue = Issue(f"Issues/{stem}.md", note, "")
        if not self.save(issue):
            return None
        self.issues[iid] = issue
        rec = self.state.issue(iid)
        rec["status"] = status
        rec["backfill"] = list(units)
        return issue

    # ---- the user's own edits (update skill)

    def describe(self, issue_id=None):
        """Issue rows for the update skill, or one issue in full. Reads only; no agent besides a vault agent is called."""
        paths = [p for p in self.vault.list() if p.startswith("Issues/")]
        rows = []
        for path, text in sorted(self.vault.read(paths).items()):
            try:
                note = Note(text)
            except ValueError:
                continue
            row = {"id": note.get("id"), "title": note.get("title"), "status": note.get("status"), "path": path}
            if issue_id is None:
                rows.append(row)
            elif row["id"] == issue_id:
                return {**row, "exit_criteria": note.get("exit_criteria"), "due": note.get("due"), "next_due": note.get("next_due"),
                        "anchors": note.get_list("anchors"), "threads": note.get_list("threads"),
                        "current_state": note.section(self.L["state"]).strip(), "memo": note.section(self.L["memo"]).strip()}
        if issue_id is not None:
            raise EditError(f"no issue with id {issue_id}")
        return rows

    def preview_edit(self, issue_id, patch):
        """(path, before, after) of the note the patch would change. Writes nothing."""
        self.load()
        issue = self.issues.get(issue_id)
        before = issue.note.render() if issue else ""
        self.apply_edit(issue_id, patch)
        return issue.path, before, issue.note.render()

    def apply_edit(self, issue_id, patch):
        """Apply the user's patch to one issue note. The whole patch is checked before anything changes; raises EditError."""
        issue = self.issues.get(issue_id)
        if not issue:
            raise EditError(f"no issue with id {issue_id}")
        if not isinstance(patch, dict) or not patch or set(patch) - set(_EDIT_KEYS):
            raise EditError(f"the patch must be an object with keys among {', '.join(_EDIT_KEYS)}")
        note = issue.note
        lists = {}
        for key in ("memo_add", "threads_add", "threads_remove", "anchors_add", "anchors_remove"):
            value = patch.get(key, [])
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise EditError(f"{key} must be a list of strings")
            lists[key] = value
        memo = [_user_line(m) for m in lists["memo_add"]]
        if not all(memo):
            raise EditError("memo_add has an empty line")
        fields = patch.get("set", {})
        if not isinstance(fields, dict) or set(fields) - {"title", "status", "exit_criteria", "due"}:
            raise EditError("set may change only title, status, exit_criteria and due")
        fields = {k: _user_line(v) if isinstance(v, str) else None for k, v in fields.items()}
        if None in fields.values():
            raise EditError("set values must be strings")
        if "title" in fields and not fields["title"]:
            raise EditError("title cannot be empty")
        if "status" in fields and fields["status"] not in _USER_STATUSES:
            raise EditError(f"status must be one of {', '.join(_USER_STATUSES)}")
        if fields.get("due") and not (re.fullmatch(r"\d{4}-\d{2}-\d{2}", fields["due"]) and parse_date(fields["due"])):
            raise EditError("due must be YYYY-MM-DD or empty")
        threads, anchors = note.get_list("threads"), note.get_list("anchors")
        if set(lists["threads_add"]) & set(lists["threads_remove"]) or set(lists["anchors_add"]) & set(lists["anchors_remove"]):
            raise EditError("the same thread or anchor is both added and removed")
        for unit in lists["threads_add"]:
            if not self.valid_unit(unit) or unit in threads:
                raise EditError(f"threads_add: {unit!r} is not a '<provider>:<unit id>' of a configured provider, or is already linked")
            owner = next((i for i in self.issues.values() if i is not issue and unit in i.note.get_list("threads")), None)
            if owner:
                raise EditError(f"threads_add: {unit!r} is linked to {owner.id} ({owner.note.get('title')}); remove it there first")
        for unit in lists["threads_remove"]:
            if unit not in threads:
                raise EditError(f"threads_remove: {unit!r} is not linked to this issue")
        for anchor in lists["anchors_add"]:
            if not _is_anchor(anchor) or anchor in anchors:
                raise EditError(f"anchors_add: {anchor!r} must be plain text up to 40 characters and not already an anchor")
        for anchor in lists["anchors_remove"]:
            if anchor not in anchors:
                raise EditError(f"anchors_remove: {anchor!r} is not an anchor of this issue")

        if memo:
            old = note.section(self.L["memo"]).strip("\n")
            new = "\n".join(f"- {self.today.isoformat()}: {m}" for m in memo)
            note.set_section(self.L["memo"], f"{old}\n{new}" if old else new)
        for key, value in fields.items():
            note.set(key, value)
        if "status" in fields:
            self._user_status_change(issue)
        for unit in lists["threads_add"]:
            note.set_list("rejected", [u for u in note.get_list("rejected") if u != unit])
            self.link(issue, unit)
            for p in self.state.open_proposals():
                if p["target"] == unit and p["type"] in ("link", "file"):
                    p["state"] = "expired"
        for unit in lists["threads_remove"]:
            self._apply_unlink(issue, unit, True)
        if lists["anchors_add"] or lists["anchors_remove"]:
            note.set_list("anchors", sorted((set(anchors) | set(lists["anchors_add"])) - set(lists["anchors_remove"])))
        # The baseline taken after this run includes the edit, so the flag must outlive a pause until tracking resumes.
        self.state.issue(issue.id)["edited"] = True
        self._retire(issue.id, "migrate")
        if issue.status in ("active", "candidate"):
            self.targets.add(issue.id)

    # ---- step 2: providers

    def provider_tools(self, names):
        return [t for n in names for t in self.providers[n]["tools"]]

    def parse_ts(self, value):
        try:
            ts = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            return (ts if ts.tzinfo else ts.replace(tzinfo=self.now.tzinfo)).astimezone(self.now.tzinfo)
        except OverflowError:
            raise ValueError("time out of range") from None

    def check_providers(self):
        if not self.providers:
            self.ops.append("no providers configured")
            return
        args = {"now": self.now.isoformat(), "providers": [
            {"name": p["name"], "guide": self.guide(p["guide"]), "freshness": "freshness" in p["capabilities"]}
            for p in self.providers.values()]}
        try:
            out = self.claude.call("check", args, schemas.CHECK, self.provider_tools(self.providers))
        except AgentError as e:
            self.ops.append(f"provider check failed: {e}")
            self.incomplete = True
            return
        seen = {r["name"]: r for r in out["providers"]}
        for name, p in self.providers.items():
            r = seen.get(name)
            if not r or not r["reachable"]:
                self.ops.append(f"{name}: unreachable, skipped")
                self.incomplete = True
                continue
            fresh = self.now
            if "freshness" in p["capabilities"]:
                try:
                    fresh = min(self.parse_ts(r.get("fresh_until", "")), self.now)
                    fresh = max(fresh, self.now - timedelta(days=3650))
                except ValueError:
                    self.ops.append(f"{name}: no usable fresh_until, assuming now")
            if self.now - fresh > timedelta(hours=self.lim["stale_hours"]):
                self.ops.append(f"{name}: data is stale, last ingested {fresh:%Y-%m-%d %H:%M}")
                self.incomplete = True
            self.fresh[name] = fresh

    def valid_unit(self, unit):
        return (
            bool(_TOKEN_RE.fullmatch(unit)) and unit.split(":", 1)[0] in self.providers
            and ":" in unit and "~~" not in unit and unit not in self.cfg["exclude"]["units"]
        )

    def common_args(self):
        return {
            "language": self.L["language_name"], "today": self.today.isoformat(),
            "exclude": self.cfg["exclude"], "user_instructions": self.instructions,
        }

    # ---- step 3: discovery

    def discover(self, create=True):
        listing = [n for n in self.fresh if "list_active" in self.providers[n]["capabilities"]]
        if len(listing) < len(self.fresh):
            self.track_all = True
        spans = {}
        for name in listing:
            w = windows(self.state.last_ok("discover", name), self.now, self.fresh[name],
                        self.lim["overlap_hours"], 10 ** 6, self.lim["backfill_days"])
            if w:
                spans[name] = w[0]
        if not spans:
            return
        args = {
            **self.common_args(), "max_unfiled": 10,
            "providers": [self._provider_arg(n, *spans[n]) for n in spans],
            "issues": [{
                "id": i.id, "title": i.note.get("title"), "status": i.status,
                "anchors": i.note.get_list("anchors"), "threads": i.note.get_list("threads"),
                "rejected": i.note.get_list("rejected"),
            } for i in self.issues.values()],
        }
        try:
            out = self.claude.call("discover", args, schemas.DISCOVER, self.provider_tools(spans))
        except AgentError as e:
            self.ops.append(f"discovery failed: {e}")
            self.track_all = True
            return
        self.record_urls(out.get("urls", []))
        owner = {u: i for i in self.issues.values() for u in i.note.get_list("threads")}
        saved = True
        for row in out["active_units"]:
            issue = owner.get(row["unit"])
            if not issue:
                continue
            if issue.status in ("active", "candidate"):
                self.targets.add(issue.id)
            elif issue.status == "closed":
                title = sanitize_line(row.get("title", ""))
                self.state.propose("reopen", issue.id, "", f"{self.L['p_reopen']}: [[{issue.stem}]] ({title})", self.today)
            elif issue.status == "expired":
                self.set_status(issue, "candidate")
                issue.note.set("opened", self.today.isoformat())
                self._propose_candidate(issue)
                self.targets.add(issue.id)
                saved &= self.save(issue)
        for hint in out.get("link_hints", []):
            issue = self.issues.get(hint["issue"])
            if issue and self._linkable(issue, hint["unit"]) and hint["unit"] not in owner:
                self.offer_link(issue, hint["unit"], hint["via"], hint.get("reason", ""))
                saved &= self.save(issue)
        taken = set(owner) | {p["target"] for p in self.state.proposals.values() if p["type"] == "file"}
        for row in out.get("unfiled", [])[:10]:
            if self.valid_unit(row["unit"]) and row["unit"] not in taken:
                title = sanitize_line(row["title"])
                self.state.propose("file", "", row["unit"], f"{self.L['p_file']}: {title} (`{row['unit']}`)",
                                   self.today, {"title": title})
        saved &= self._candidates(out["candidates"], taken, create)
        for name in out["covered"]:
            if name in spans and saved:
                self.state.set_last_ok("discover", name, spans[name][1])

    def _provider_arg(self, name, since, until):
        p = self.providers[name]
        return {"name": name, "guide": self.guide(p["guide"]), "capabilities": p["capabilities"],
                "self_ids": p["self_ids"], "since": since.isoformat(), "until": until.isoformat()}

    def _linkable(self, issue, unit):
        note = issue.note
        return self.valid_unit(unit) and unit not in note.get_list("threads") and unit not in note.get_list("rejected")

    def offer_link(self, issue, unit, via, reason):
        """Anchor matches link at once with an undo checkbox; judgment calls only become a proposal."""
        reason = sanitize_line(reason)
        if via == "anchor":
            self.link(issue, unit)
            self.state.propose("unlink", issue.id, unit, f"{self.L['p_unlink']}: `{unit}` ({reason})", self.today)
        else:
            self.state.propose("link", issue.id, unit, f"{self.L['p_link']}: `{unit}` → [[{issue.stem}]] ({reason})", self.today)

    def _propose_candidate(self, issue):
        self.state.propose("candidate", issue.id, "", f"{self.L['p_candidate']}: [[{issue.stem}]]", self.today)

    def _candidates(self, found, taken, create):
        queue = self.state.data["queue"]
        keywords = [k.lower() for k in self.cfg["exclude"]["keywords"]]
        for c in found:
            units = [u for u in c["units"] if self.valid_unit(u)]
            title = sanitize_line(c["title"])
            if not units or set(units) & taken or any(k in title.lower() for k in keywords):
                continue
            if not any(q["units"][0] == units[0] for q in queue):
                queue.append({"title": title, "summary": c.get("summary", ""), "units": units,
                              "anchors": [sanitize_line(a) for a in c.get("anchors", []) if sanitize_line(a)]})
        if not create:
            self.preview = [f"{q['title']} ({self.ref_md(q['units'][0])})" for q in queue]
            return True
        day = self.state.day(self.today)
        room = self.lim["candidate_cap"] - day.get("_created", 0)
        while queue and room > 0:
            q = queue.pop(0)
            if set(q["units"]) & {u for i in self.issues.values() for u in i.note.get_list("threads")}:
                continue
            issue = self.create_issue(q["title"], "candidate", q["units"], q["anchors"], q["summary"])
            if not issue:
                queue.insert(0, q)
                return False
            self._propose_candidate(issue)
            self.targets.add(issue.id)
            day["_created"] = day.get("_created", 0) + 1
            room -= 1
        return True

    # ---- step 4: tracking

    def track_targets(self, only=None, exclusive=False):
        """exclusive (an edit) tracks only the named issues; what else this run touched is forced to the next full run."""
        ids = set(self.targets)
        if only is not None:
            ids |= set(only)
        for i in self.issues.values():
            rec = self.state.issue(i.id)
            # Named issues bound a refresh; the user's other edits wait for a bare refresh or the next run.
            if rec.get("edited") and not only or only is None and (self.track_all or rec.get("backfill") or rec.get("force")):
                ids.add(i.id)
        if exclusive:
            for iid in (ids - set(only)) & set(self.issues):
                self.state.issue(iid)["force"] = True
            ids = set(only)
        return [self.issues[i] for i in sorted(ids) if i in self.issues and self.issues[i].status in ("active", "candidate")]

    def track(self, issue):
        rec = self.state.issue(issue.id)
        spans = {n: windows(self.state.last_ok(issue.id, n), self.now, f, self.lim["overlap_hours"],
                            self.lim["window_chunk_hours"], self.lim["backfill_days"]) for n, f in self.fresh.items()}
        rounds = max((len(w) for w in spans.values()), default=0)
        if not rounds and (rec.get("backfill") or rec.get("force") or rec.get("edited")):
            spans = {n: [(f - timedelta(hours=self.lim["overlap_hours"]), f)] for n, f in self.fresh.items()}
            rounds = 1 if spans else 0
        for i in range(rounds):
            part = {n: w[i] for n, w in spans.items() if len(w) > i}
            sent = [u for u in rec.get("backfill", []) if u.split(":", 1)[0] in part]
            note = issue.note
            args = {
                **self.common_args(),
                "issue": {
                    "id": issue.id, "title": note.get("title"), "exit_criteria": note.get("exit_criteria"), "due": note.get("due"),
                    "anchors": note.get_list("anchors"), "threads": note.get_list("threads"),
                    "rejected": note.get_list("rejected"), "current_state": note.section(self.L["state"]).strip(),
                    "timeline": note.section(self.L["timeline"]).strip()[-8000:],
                    "user_memo": note.section(self.L["memo"]).strip(),
                    "user_edited": bool(rec.get("edited")),
                },
                "providers": [self._provider_arg(n, *part[n]) for n in part],
                "backfill_units": sent,
                "backfill_since": (self.now - timedelta(days=self.lim["backfill_days"])).isoformat(),
            }
            try:
                out = self.claude.call("track", args, schemas.TRACK, self.provider_tools(part))
            except AgentError as e:
                self.ops.append(f"{issue.stem}: tracking failed: {e}")
                rec["force"] = True
                return
            self.apply_track(issue, out)
            if not self.save(issue):
                rec["force"] = True
                return
            for name in out["covered"]:
                if name in part:
                    self.state.set_last_ok(issue.id, name, part[name][1])
            if not set(out["covered"]) >= set(part):
                rec["force"] = True
                return
            rec["backfill"] = [u for u in rec.get("backfill", []) if u not in sent]
        if rounds:
            rec.pop("force", None)
            rec.pop("edited", None)

    def apply_track(self, issue, out):
        note = issue.note
        self.record_urls(out.get("urls", []))
        for l in out.get("links", []):
            if self._linkable(issue, l["unit"]):
                self.offer_link(issue, l["unit"], l["via"], l.get("reason", ""))
        threads = set(note.get_list("threads"))
        items, dates = [], []
        for f in out["facts"]:
            mid = f["message_id"]
            if f["unit"] not in threads or not _TOKEN_RE.fullmatch(mid) or "--" in mid or "~~" in mid or f["kind"] not in schemas.KINDS:
                self.ops.append(f"{issue.stem}: dropped a fact from an unlinked unit or with a malformed id")
                continue
            try:
                day = self.parse_ts(f["ts"]).date().isoformat()
            except ValueError:
                self.ops.append(f"{issue.stem}: dropped a fact with an unreadable time")
                continue
            text = sanitize_line(f["text"])
            if not text:
                continue
            ref = f"{f['unit']} {mid} {f['kind']}"
            shown = f"- [{f['kind']}] {text}{self._link(f['unit'], mid)}"
            items.append((day, f"{shown} <!--ref:{ref}-->", ref))
            dates.append(day)
        before = note.refs(self.L)
        if note.add_timeline(self.L, items):
            for day, line, ref in items:
                if ref not in before:
                    self.state.log_change(self.today, issue.id, "lines", f"{day} {line}")
            note.set("last_event", max([d.isoformat() for d in [parse_date(note.get("last_event"))] if d] + dates))
        state_text = sanitize_block(out["current_state"])
        if state_text:
            note.set_section(self.L["state"], state_text)
        for key in ("waiting_on_me", "waiting_on_others"):
            value = out.get(key, 0)
            note.set(key, max(0, value) if isinstance(value, int) else 0)
        if out.get("blocked"):
            if not note.get("blocked_since"):
                note.set("blocked_since", self.today.isoformat())
        else:
            note.set("blocked_since", "")
        due = parse_date(out.get("next_due", ""))
        note.set("next_due", due.isoformat() if due else "")
        for a in out.get("anchors", []):
            anchor = sanitize_line(a["anchor"])[:40]
            if anchor and anchor not in note.get_list("anchors"):
                self.state.propose("anchor", issue.id, anchor,
                                   f"{self.L['p_anchor']}: `{anchor}` → [[{issue.stem}]] ({sanitize_line(a.get('reason', ''))})", self.today)
        close = out.get("close") or {}
        if close.get("met") and issue.status == "active":
            self.state.propose("close", issue.id, "", f"{self.L['p_close']}: [[{issue.stem}]] ({sanitize_line(close.get('reason', ''))})", self.today)

    def _link(self, unit, message_id):
        """Source link for a timeline line: the message when the provider can address it, else the unit's known URL."""
        provider, unit_id = unit.split(":", 1)
        template = self.providers[provider]["link_template"]
        if template:
            url = template.replace("{unit_id}", quote(unit_id, safe="")).replace("{message_id}", quote(message_id, safe=""))
        else:
            url = self.state.data["urls"].get(unit)
        return f" ([{self.L['source']}]({url}))" if url else ""

    def record_urls(self, rows):
        """Keep the URL an agent saw for a unit or an anchor. It comes from tool output, so only an inert http(s) URL is kept."""
        for r in rows:
            ref, url = r.get("ref", ""), r.get("url", "")
            if not (self.valid_unit(ref) or _is_anchor(ref)):
                continue
            if len(url) <= 500 and _URL_RE.fullmatch(url) and "%%" not in url and "~~" not in url:
                self.state.data["urls"][ref] = url

    def ref_md(self, ref):
        url = self.state.data["urls"].get(ref)
        return f"[`{ref}`]({url})" if url else f"`{ref}`"

    def linkable(self):
        """Units and anchors of known issues that have a URL - the only refs the summary may turn into links."""
        refs = {r for i in self.issues.values() for r in i.note.get_list("threads") + i.note.get_list("anchors")}
        return sorted(refs & set(self.state.data["urls"]))

    def close_pending(self):
        for issue in self.issues.values():
            rec = self.state.issue(issue.id)
            if not rec.get("close_pending") or issue.status != "closed":
                rec.pop("close_pending", None)
                continue
            args = {**self.common_args(), "note": issue.note.render()[-12000:]}
            try:
                out = self.claude.call("close", args, schemas.CLOSE)
            except AgentError as e:
                self.ops.append(f"{issue.stem}: closing summary failed, will retry: {e}")
                continue
            old = issue.note.section(self.L["closing"]).strip()
            block = f"### {self.today.isoformat()}\n{sanitize_block(out['summary'])}"
            if f"### {self.today.isoformat()}" not in old:
                issue.note.set_section(self.L["closing"], f"{old}\n\n{block}" if old else block, before=self.L["memo"])
            if self.save(issue):
                rec.pop("close_pending")
                self._checkpoint()

    # ---- step 5: runner judgments, summary, daily note

    def judge(self):
        for issue in self.issues.values():
            note = issue.note
            last, opened = parse_date(note.get("last_event")), parse_date(note.get("opened"))
            if issue.status == "active" and last:
                quiet = (self.today - last).days
                if quiet >= self.lim["close_idle_days"]:
                    text = f"{self.L['p_close']}: [[{issue.stem}]] ({self.L['idle'].format(days=quiet)})"
                    self.state.propose("close", issue.id, "", text, self.today)
            if issue.status == "candidate" and opened:
                age = weekdays_between(opened, self.today)
                if age >= self.lim["candidate_ttl_days"]:
                    self.set_status(issue, "expired")
                    self.save(issue)
                    for p in self.state.open_proposals():
                        if p["type"] == "candidate" and p["issue"] == issue.id:
                            p["state"] = "expired"
        self.state.expire(self.today, self.lim["proposal_ttl_days"], skip=("candidate",))

    def summarize(self):
        """Ask for today's actions and cross-issue risks and store them rendered, with counts the runner prints itself."""
        day = self.state.day(self.today)
        counts, issues = {}, []
        for i in sorted(self.issues.values(), key=lambda i: i.id):
            if i.status not in ("active", "candidate"):
                continue
            entry = day.get(i.id, {})
            counts[i.id] = daily.counts(i.note, self.today)
            issues.append({
                "id": i.id, "title": i.note.get("title"), **counts[i.id], "exit_criteria": i.note.get("exit_criteria"),
                "current_state": i.note.section(self.L["state"]).strip(),
                "changes_today": [t[2:] for t in entry.get("transitions", [])]
                + [_SOURCE_LINK_RE.sub("", l[13:].split(" <!--ref:")[0]) for l in sorted(entry.get("lines", []))]
                + [f"new link: {u}" for u in entry.get("links", [])],
            })
        args = {**self.common_args(), "issues": issues, "linkable": self.linkable()}
        try:
            out = self.claude.call("summary", args, schemas.SUMMARY)
        except AgentError as e:
            self.ops.append(f"summary failed: {e}")
            day["_summary"] = ""
            return
        refs = "|".join(map(re.escape, sorted(args["linkable"], key=len, reverse=True)))
        # One pass, so nothing written is scanned again: a ref must not match inside a wikilink, nor an id inside a URL.
        pattern = rf"(?P<id>{_ID_RE.pattern})" + (rf"|(?<![\w:/.-])(?P<ref>{refs})(?![\w:/-]|\.\w)" if refs else "")

        def link(m):
            if m.lastgroup == "ref":
                return self.ref_md(m.group())
            return f"[[{self.issues[m.group()].stem}]]" if m.group() in self.issues else m.group()

        def clean(text):
            return re.sub(pattern, link, sanitize_block(" ".join(str(text).split())))

        acts = [(a["issue"], clean(a["do"])) for a in out["actions"]]
        notes = [([i for i in dict.fromkeys(w["issues"]) if i in counts], clean(w["note"])) for w in out["watch"]]
        kept_acts = [(i, t) for i, t in acts if i in counts and t]
        kept_notes = [(ids, t) for ids, t in notes if ids and t]
        dropped = len(acts) - len(kept_acts) + len(notes) - len(kept_notes)
        if dropped:
            self.ops.append(f"summary: entries dropped for naming no known issue or saying nothing: {dropped}")
        seen = set()

        def name(issue_id):
            shown = "" if issue_id in seen else daily.facts(self.L, counts[issue_id])
            seen.add(issue_id)
            return f"[[{self.issues[issue_id].stem}]]" + (f" ({shown})" if shown else "")

        blocks = [self.L["incomplete"]] if self.incomplete else []
        if kept_acts:
            blocks.append("\n".join([f"### {self.L['actions']}"] + [f"{n}. {t} — {name(i)}" for n, (i, t) in enumerate(kept_acts[:_MAX_ACTIONS], 1)]))
        if kept_notes:
            blocks.append("\n".join([f"### {self.L['watch']}"] + [f"- {t} — {', '.join(name(i) for i in ids)}" for ids, t in kept_notes[:_MAX_WATCH]]))
        if not (kept_acts or kept_notes):
            blocks.append(self.L["none"])
        day["_summary"] = "\n\n".join(blocks)

    def write_guide_note(self):
        """The usage guide in the vault, rewritten whenever its version is not this plugin's.

        Only a note carrying guide_version is the runner's; any other note by that name is the user's and stays.
        """
        if self.guide_note is not None:
            try:
                note = Note(self.guide_note)
            except ValueError:
                note = None
            if not note or not note.has("guide_version"):
                if self.state.data.get("guide_skipped") != __version__:
                    self.state.data["guide_skipped"] = __version__
                    self.ops.append(f"{self.L['guide_note']}: a note of yours has this name, so the usage guide was not written; rename it to get the guide")
                return
            if note.get("guide_version") == __version__:
                return
        body = (Path(__file__).parent / "templates" / f"guide.{self.cfg['language']}.md").read_text(encoding="utf-8")
        front = self.front()
        note = Note(f"---\n{front}\n---\n{body}" if front else f"---\n---\n{body}")
        note.set("guide_version", __version__)
        if self.cfg["vault"]["modified_key"]:
            note.set(self.cfg["vault"]["modified_key"], self.now.strftime(self.cfg["vault"]["modified_format"]))
        try:
            self.put(self.L["guide_note"], note.render())
        except VaultError as e:
            self.ops.append(f"{self.L['guide_note']}: {e}")
            return
        self.ops.append(f"{self.L['guide_note']}: written for version {__version__}")

    def write_daily(self):
        path = f"Daily/{self.today.isoformat()}.md"
        summary = self.state.day(self.today).get("_summary") or (self.L["summary_failed"] if "_summary" in self.state.day(self.today) else "")
        slow = sorted(self.claude.calls, key=lambda c: -c[1])[:3]
        ops = [sanitize_line(o) for o in self.ops] + [f"model {s} for the rest of this run" for s in self.claude.switched] + [f"{len(self.claude.calls)} agent calls, {sum(c[1] for c in self.claude.calls):.0f}s total"
                          + "".join(f"; {t} {s:.0f}s" for t, s, _ in slow)]
        body = daily.build(self.L, self.today, list(self.issues.values()), self.state, ops, summary, self.preview, self.ref_md)
        old = self.dailies.get(path, "")
        key = self.cfg["vault"]["modified_key"]
        new_front = self.front() or (key and f"{key}:")
        front = old.split("\n---\n", 1)[0] + "\n---\n" if old.startswith("---\n") and "\n---\n" in old else (
            f"---\n{new_front}\n---\n" if new_front else "")
        text = front + body
        if front and key:
            note = Note(text)
            note.set(key, self.now.strftime(self.cfg["vault"]["modified_format"]))
            text = note.render()
        self.put(path, text)

    # ---- entry points

    def run(self, refresh=None, create=True, edit=None):
        """Full run, or with refresh (a list of issue ids, possibly empty) a quick pass without discovery or summary.

        edit is (issue id, patch) from the update skill, applied right after loading so a refused patch writes nothing.
        """
        self.load()
        if edit:
            self.apply_edit(*edit)
            if not self.save(self.issues[edit[0]]):
                raise VaultError(self.ops[-1])
        self._migrate()
        self.read_decisions()
        self.apply_decisions()
        for issue in self.issues.values():
            self.save(issue)
        self._checkpoint()
        self.check_providers()
        if self.fresh and refresh is None:
            self.discover(create)
            self._checkpoint()
        if self.fresh:
            for issue in self.track_targets(refresh, exclusive=edit is not None):
                try:
                    self.track(issue)
                except Exception as e:  # one issue's failure must not cost the user the daily note
                    self.log(f"{issue.id} crashed:\n{traceback.format_exc()}")
                    self.ops.append(f"{issue.stem}: tracking crashed ({type(e).__name__}), see the log")
                    self.state.issue(issue.id)["force"] = True
                self._checkpoint()
        self.close_pending()
        self.judge()
        if refresh is None:
            self.summarize()
        self.remember()
        self._checkpoint()
        self.write_guide_note()
        self.write_daily()
        self.state.prune_days(30)
        self._checkpoint()

    def _checkpoint(self):
        if not self.dry_run:
            self.state.save()
