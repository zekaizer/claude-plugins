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
from .config import DAYS, RETRIES, RETRY_MIN, STATUSES
from .notes import REF_RE, Note, salvage, sanitize_block, sanitize_line
from .state import State, parse_decisions, windows
from .vault import DirVault, VaultError

_ID_RE = re.compile(r"iss-\d{8}-\d{2}")
_TOKEN_RE = re.compile(r"[A-Za-z0-9가-힣_.@:+=,;~$%&/-]+")
# No quotes, brackets, parentheses, spaces, `|` or `^`: the URL must stay inert inside a markdown link.
_URL_RE = re.compile(r"https?://[A-Za-z0-9._~:/?#@!$&*+,;=%-]+")
_YEAR_FIRST_RE = re.compile(r"(\d{4})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})\s*[.일]?")
_STEM_BYTES = 230  # a file name holds 255 bytes, and an issue id, ".md" and ".tmp" may follow the stem
_EDIT_KEYS = ("memo_add", "set", "threads_add", "threads_remove", "anchors_add", "anchors_remove")
_USER_STATUSES = ("active", "paused", "closed", "dropped")
_UNREAD_RUNS = 3  # runs in a row an issue may stay partly unread before the daily note says so
_LATE_DAYS = 7  # a promised date that passed longer ago is old news, as on the first run of this version
_MORNING = 6  # hour the day begins for a deadline
_UNREAD_AGAIN = 5  # runs until it says so again: a week of working days
_REMIND_DAYS = 7  # until the daily note says again what the user has not put right
_MISSED = ("n_check", "n_unreachable", "n_discover", "n_partial", "n_summary", "n_track")
_RESTING = ("closed", "expired")  # new messages may bring these back; paused and dropped are the user's word
_UNREADABLE = "it cannot be read as UTF-8 text"
_UNSTRUCK_RE = re.compile(r"^- (?!~~)(.*?)(?= <!--ref:)")
_SOURCE_LINK_RE = re.compile(r" \(\[[^\]]*\]\([^)]*\)\)$")
_DISCOVER_HOURS = 120  # the longest window of one discovery call: a long weekend with its overlap is still one
_GIVE_UP = 3  # calls lost in a row after which a run reads no further: a model that hangs costs the call timeout each time
_REQUEST_NOTES = 3  # how many daily notes repeat a request that is not done, besides the last one before its deadline
_FRONT_KEYS = (  # in the order of the note: what the reader opens it for, the lists, the runner's own
    "title", "status", "closed", "due", "next_due", "role", "impact", "favored", "waiting_on_me", "waiting_on_others", "blocked_since",
    "exit_criteria", "anchors", "threads", "rejected", "last_event", "opened", "id", "origin",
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


def _shown(value):
    """What the user wrote as a value, fit to stand between backticks in the daily note."""
    s = _user_line(value).replace("`", "'")
    return s if len(s) <= 60 else s[:59] + "…"


def _alike(*titles, named=False):
    """Whether two titles tell of one request: they share three words that are over half of the shorter one, or any five when the agent named the one by the id of the other.

    A Korean word may end differently.
    """
    a, b = ({w if w.isascii() else w[:2] for w in re.findall(r"[^\W_]{2,}", t.lower()) if not w.isdigit()} for t in titles)
    return len(a & b) >= 3 and 2 * len(a & b) > min(len(a), len(b)) or named and len(a & b) >= 5


def _struck(note, labels):
    """Timeline lines the user struck through. Only the text before the source link and ref counts - ids live there."""
    return [l for l in note.section(labels["timeline"]).split("\n") if "~~" in l.split(" <!--ref:")[0].split(" ([")[0]]


def _is_anchor(ref):
    return isinstance(ref, str) and 0 < len(ref) <= 40 and sanitize_line(ref) == ref


def _bare_id(message_id, units):
    """The provider's own id of a message in one of these units: agents may put the unit in front (`mail:43#131`), even twice, or the provider (`mail:131`)."""
    while front := next((f"{u}#" for u in units if message_id.startswith(f"{u}#")), ""):
        message_id = message_id[len(front):]
    provider, _, rest = message_id.partition(":")
    return rest if "#" not in rest and any(u.startswith(f"{provider}:") for u in units) else message_id


def parse_date(value):
    """A date from user-editable frontmatter, or None - a hand-edited value must not abort the run.

    A date in another form is one only with a four-digit year in front: month and day then follow in one order everywhere, and no year is guessed.
    """
    text = str(value).strip()
    named = _YEAR_FIRST_RE.fullmatch(text)
    try:
        return date(*map(int, named.groups())) if named else date.fromisoformat(text[:10])
    except ValueError:
        return None


def _daily_path(day):
    return f"Daily/{day:%Y/%m}/{day.isoformat()}.md"


def file_stem(title):
    """The title as a file name legal on every system; `<` and `>` become their full-width forms, so a comparison stays one."""
    stem = re.sub(r'[\\/:*?"|#^\[\]]', " ", title.translate(str.maketrans("<>", "＜＞")))
    stem = " ".join(stem.split())[:80].encode()[:_STEM_BYTES].decode(errors="ignore")
    return stem.strip(" .") or "issue"


class Runner:
    def __init__(self, cfg, home, vault, claude, state, now, log, dry_run=False):
        self.cfg, self.home, self.vault, self.claude, self.state = cfg, home, vault, claude, state
        self.now, self.today, self.log, self.dry_run = now, now.date(), log, dry_run
        self.L, self.lim = cfg["labels"], cfg["limits"]
        self.providers = {p["name"]: p for p in cfg["providers"]}
        self.issues = {}
        self.drafts = {}  # id -> (issue discovery found, requests it speaks for): no notes yet, for the daily cap picks from all pieces of a window
        self.skipped = []  # notes this run cannot use, as far as they can be read; never written. One without an id is no issue of its own
        self.dailies = {}
        self.daily_path = _daily_path(self.today)
        self.instructions = ""
        self.ops = []  # everything worth a line in the log
        self.problems = []  # the part of it the daily note tells the user, in their language
        self.missed = {}  # {line of it: issue it is about, if any} of what a refresh does not make up for
        self.undone = []  # the same part in the words of the log, with the cause
        self.reminded = {}  # {line: day it was told last} of what this run would remind the user of
        self.fresh = {}
        self.targets = set()
        self.moved = set()  # units that brought news in this run, rooms left out: there only the agent knows which matter moved
        self.track_all = False
        self.unsearched = set()  # sources discovery did not read to the end: nobody knows which of their threads moved
        self.plan = []
        self.registered = set()
        self.migrating = []
        self.unsettled = set()  # issues whose old baseline stays, so the next run still sees the user's edit
        self.settled = []
        self.edited = None  # (path, before, after) of the user's patch

    def problem(self, detail, key, *args):
        self.ops.append(detail)
        if key != "n_settled":  # tells what was done
            self.undone.append(detail)
        line = self.L[key].format(*args)
        if key in _MISSED:
            self.missed[line] = args[0] if key == "n_track" else ""
        if line not in self.problems:
            self.problems.append(line)

    def remind(self, detail, key, *args):
        """A problem that lasts until the user puts it right: told on the day it is found, then once a week. One that keeps an issue unread is told daily."""
        line, today = self.L[key].format(*args), self.today.isoformat()
        last = self.state.data.get("reminded", {}).get(line, "")
        again = last == today or last <= (self.today - timedelta(days=_REMIND_DAYS)).isoformat()
        self.reminded[line] = today if again else last
        self.ops.append(detail)
        if again and line not in self.problems:
            self.problems.append(line)

    # ---- vault helpers

    def put(self, path, text):
        self.plan.append(path)
        if not self.dry_run:
            self.vault.write(path, text)

    def front(self):
        """The properties of a new note: the user's own and `created`, unless theirs have that key or a time of their own."""
        own = self.cfg["vault"].get("note_frontmatter", "").strip("\n")
        if "{now}" not in own and not Note(f"---\n{own}\n---\n").has("created"):
            own = f"{own}\ncreated: {{now}}".lstrip("\n")
        return own.replace("{now}", self.now.strftime(self.cfg["vault"]["modified_format"]))

    def save(self, issue):
        """Write the issue note if the runner changed it. Returns False when the vault refused the write or the note is no longer the one read."""
        if issue.id in self.drafts:
            return True
        if issue.note.render() == issue.original:
            self._remember(issue)
            return True
        if not self._take_memo(issue):
            self.ops.append(f"{issue.stem}: changed, moved or deleted during the run, so it was not written; the next run reads it again")
            return False
        key = self.cfg["vault"]["modified_key"]
        if key:
            issue.note.set(key, self.now.strftime(self.cfg["vault"]["modified_format"]))
        issue.note.tidy(_FRONT_KEYS)
        text = issue.note.render()
        try:
            self.put(issue.path, text)
        except VaultError as e:
            self.problem(f"{issue.stem}: {e}", "n_write", f"[[{issue.stem}]]")
            return False
        issue.original = text
        self._remember(issue)
        return True

    def _take_memo(self, issue):
        """Take over a memo the user wrote since the note was read. Returns False when anything else changed.

        A vault agent is not asked - a read there costs a model call.
        """
        if self.dry_run or not isinstance(self.vault, DirVault):
            return True
        text = self.vault.read([issue.path]).get(issue.path, "")
        if text == issue.original:
            return True
        try:
            now, read = Note(text), Note(issue.original)
        except ValueError:
            return False
        memo = now.section(self.L["memo"])
        if issue.note.section(self.L["memo"]) != read.section(self.L["memo"]):
            return False
        for note in (now, read):
            note.set_section(self.L["memo"], "")
            if self.cfg["vault"]["modified_key"]:  # an editor may stamp it along with the memo
                note.set(self.cfg["vault"]["modified_key"], "")
        if now.render() != read.render():
            return False
        issue.note.set_section(self.L["memo"], memo)
        self.unsettled.add(issue.id)
        return True

    def set_status(self, issue, status, why=""):
        if issue.status != status:
            self.log_event(issue, "reopened" if status == "active" else status, why)
        issue.note.set("status", status)
        self.state.issue(issue.id)["status"] = status

    def log_event(self, issue, kind, why=""):
        self.state.log_change(self.today, issue.id, "events", {"kind": kind, "why": sanitize_line(why)})

    def close(self, issue, why):
        self.set_status(issue, "closed", why)
        issue.note.set("closed", self.today.isoformat())
        rec = self.state.issue(issue.id)
        rec["close_pending"] = True
        rec.pop("quiet", None)

    def reopen(self, issue, why=""):
        self.set_status(issue, "active", why)
        issue.note.set("closed", "")
        rec = self.state.issue(issue.id)
        rec["resumed"] = self.today.isoformat()
        if rec.pop("finished", False):
            rec["open"] = [i for i in rec.get("open", []) if i["who"] != "user"]
            self._count(issue)
        self.targets.add(issue.id)

    def _count(self, issue):
        """Write into the note what follows from its open items."""
        items = self.state.issue(issue.id)["open"]
        for key, who in (("waiting_on_me", "user"), ("waiting_on_others", "other")):
            issue.note.set(key, sum(i["who"] == who for i in items))
        issue.note.set("next_due", daily.next_due(items, self.today))

    def guide(self, rel):
        path = self.home / rel
        return path.read_text(encoding="utf-8") if path.is_file() else ""

    # ---- step 1: read the vault, apply what the user did

    def note_paths(self):
        """Every note in the tracker folder. Raises VaultError when there is none though issues are known: an unmounted vault leaves an empty folder."""
        paths = self.vault.list()
        if self.state.data["issues"] and not paths:
            raise VaultError("the tracker folder holds no note, though earlier runs left issues there. Is the vault mounted, or its server available? "
                             f"If the notes are gone for good, remove {self.state.path} to start over")
        return paths

    def _file_dailies(self, paths):
        """Move the notes an earlier version left directly in Daily/ into the folders of their months. Returns the paths as they are now."""
        moves = {p: _daily_path(d) for p in paths if (d := parse_date(PurePosixPath(p).stem)) and p == f"Daily/{d.isoformat()}.md"}
        moved = {old: new for old, new in moves.items() if self.vault.move(old, new)}
        if moved:
            self.ops.append(f"{len(moved)} daily notes moved into the folders of their months")
        return [moved.get(p, p) for p in paths]

    def load(self):
        paths = self.note_paths()
        if not self.dry_run:
            paths = self._file_dailies(paths)
        issue_paths = [p for p in paths if p.startswith("Issues/")]
        daily_paths = sorted((p for p in paths if p.startswith("Daily/")), key=lambda p: PurePosixPath(p).name)
        if self.daily_path not in paths:  # an earlier version filed them all in one folder
            self.daily_path = next((p for p in daily_paths if PurePosixPath(p).stem == self.today.isoformat()), self.daily_path)
        daily_paths = daily_paths[-14:]
        extra = [p for p in (self.L["instructions"], self.L["guide_note"]) if p in paths]
        texts = self.vault.read(issue_paths + daily_paths + extra)
        for path in daily_paths + extra:
            if path not in texts:
                self.remind(f"{path}: skipped, {_UNREADABLE}", "n_unreadable", path)
        self.guide_note = texts.get(self.L["guide_note"], "") if self.L["guide_note"] in paths else None
        cap = self.lim["instructions_max_chars"]
        self.instructions = texts.get(self.L["instructions"], "")
        if len(self.instructions) > cap:
            self.instructions = self.instructions[:cap]
            self.remind(f"{self.L['instructions']}: truncated to {cap} chars", "n_instructions", cap, self.L["instructions"])
        self.dailies = {p: texts[p] for p in daily_paths if p in texts}
        self.taken_stems = {PurePosixPath(p).stem for p in issue_paths}
        # The news of an issue whose note is gone is still on record under its id.
        self.taken_ids = set(self.state.data["issues"]) | {m for t in texts.values() for m in re.findall(r"^id:\s*[\"']?(iss-\d{8}-\d{2})", t, re.M)}
        unknown = False
        originals = self._originals(issue_paths, texts)
        for path in issue_paths:
            if path in texts:
                self._index(path, texts[path], originals)
            else:
                scraps = self.vault.read_garbled(path)
                unknown |= not scraps
                issue = Issue(path, salvage(scraps), "")
                if "\ufffd" in issue.note.get("title"):
                    issue.note.set("title", issue.stem)
                self._skip(issue, self.problem, _UNREADABLE, "n_unreadable")
        self._hold(unknown)
        for issue in list(self.issues.values()):
            if issue.status.lower() == "candidate":
                self._settle_candidate(issue)
            before = self.state.issue(issue.id).get("status")
            self._user_status_change(issue)
            self._user_edits(issue)
            self._catch_up(issue, before)
            self._itemize(issue)

    def _originals(self, paths, texts):
        """{id: path} of the note that stands for each issue. Of several with one id it is the one the runner has been writing, whatever its name.

        That note keeps its place while it cannot be read. Where the state does not name it: the one with the latest event, then the shorter name.
        """
        found, originals = {}, {}
        for path in (p for p in paths if p in texts):
            note = salvage(texts[path])
            if note.get("id"):
                found.setdefault(note.get("id"), {})[path] = note.get("last_event")
        for iid, events in found.items():
            written = self.state.data["issues"].get(iid, {}).get("path")
            kept = written in events or written in paths and written not in texts
            originals[iid] = written if kept else max(events, key=lambda p: (events[p], -len(p)))
        return originals

    def _index(self, path, text, originals):
        try:
            note, broken = Note(text), None
        except ValueError as e:
            note, broken = salvage(text), e
        issue = Issue(path, note, text)
        original = originals.get(issue.id, path)
        if original != path:
            self._skip(issue, self.remind, f"duplicate id {issue.id}", "n_copy", f"[[{PurePosixPath(original).stem}]]")
            return
        if broken and not any(note.get(k) for k in ("id", "title", "status")):
            self._skip(issue, self.remind, broken, "n_no_issue")
            return
        if broken:
            self._skip(issue, self.problem, broken, "n_broken")
            return
        if not note.get("status"):
            note.set("status", "active")
        if note.get("status").lower() not in STATUSES:
            self._skip(issue, self.problem, f"unknown status {note.get('status')!r}", "n_status", _shown(note.get("status")))
            return
        if not note.get("id"):
            self._register(issue)
        self.issues[issue.id] = issue

    def _skip(self, issue, tell, why, key, *args):
        tell(f"{issue.path}: skipped, {why}", key, f"[[{issue.stem}]]", *args)
        self.skipped.append(issue)

    def _itemize(self, issue):
        """Bring the open items up to this version and to this day.

        Earlier versions kept numbers only: one item stands for them until an answer tells more, and the numbers stay as they are.
        """
        note, rec = issue.note, self.state.issue(issue.id)
        due = parse_date(note.get("next_due"))
        if "open" not in rec and (due or any(note.get(k) not in ("", "0") for k in ("waiting_on_me", "waiting_on_others"))):
            mine = daily.is_owed(note, self.today)
            acts = [d["_acts"][issue.id] for _, d in sorted(self.state.data["days"].items()) if mine and issue.id in d.get("_acts", {})]
            rec["open"] = [{"id": "1", "who": "user" if mine else "other", "what": sanitize_line(acts[-1]) if acts else "", "due": due.isoformat() if due else ""}]
        if due and due < self.today and issue.status == "active":
            note.set("next_due", daily.next_due(rec["open"], self.today))

    def _hold(self, unknown):
        """Let skipped notes keep what they hold, so that the same matter gets no second issue, and have each read again once it is mended.

        unknown: one of them could not even be opened, so it may be any issue the state knows and no note stands for.
        """
        if unknown:
            ids = {i.id for i in self._all()}
            self.skipped += [Issue("", Note(f"---\nid: {iid}\n---\n"), "") for iid in self.state.data["issues"] if iid not in ids]
        for issue in self.skipped:
            note = issue.note
            if issue.id in self.issues:
                note.set("id", "")
            if not issue.id:
                continue
            rec = self.state.issue(issue.id)
            seen, left = rec.get("seen", {}), rec.get("put_off", {})
            note.set("status", rec.get("status", "active"))
            for key in ("threads", "anchors"):
                note.set_list(key, list(dict.fromkeys(note.get_list(key) + seen.get(key, []) + left.get(key, []))))
            rec["force"] = True

    def _all(self):
        return [*self.issues.values(), *(i for i, _ in self.drafts.values()), *self.skipped]

    def _put_off(self, issue_id, why, threads=()):
        """Keep what discovery found about an issue whose note is skipped: _catch_up applies it, _remember forgets it."""
        left = self.state.issue(issue_id).setdefault("put_off", {"why": "", "threads": []})
        left["why"] = sanitize_line(why) or left["why"]
        left["threads"] = list(dict.fromkeys([*left["threads"], *threads]))

    def _catch_up(self, issue, before):
        """Apply what was put off while the note was skipped. before: its status then - an issue the user closed since stays closed."""
        left = self.state.issue(issue.id).get("put_off")
        if not left or issue.status not in ("active", *_RESTING):
            return
        if issue.status in _RESTING and issue.status == before:
            self.reopen(issue, left["why"])
        for unit in left["threads"]:
            if self._free(unit) and self._linkable(issue, unit):
                self.link(issue, unit)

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
        for name in ("state", "timeline", "memo"):
            if not note.has_section(self.L[name]):
                note.set_section(self.L[name], "", before=self.L["memo"])

    def _settle_candidate(self, issue):
        """Candidates come from versions that asked before tracking. One the user owes something on stays, the rest is set aside."""
        note = issue.note
        keep = note.get("waiting_on_me") not in ("", "0") or note.get("blocked_since") or self._due_ahead(note)
        note.set("status", "active" if keep else "expired")
        self.state.issue(issue.id)["status"] = note.get("status")
        self.settled.append(issue)

    def _due_ahead(self, note):
        due = parse_date(note.get("due")) or parse_date(note.get("next_due"))
        return bool(due and due >= self.today)

    def _user_status_change(self, issue):
        note, rec = issue.note, self.state.issue(issue.id)
        status = note.get("status").lower()
        if status != note.get("status"):
            note.set("status", status)
        prev = rec.get("status")
        if prev and prev != status:
            self.log_event(issue, "reopened" if status == "active" else status)
            rec.pop("quiet", None)
            rec["finished"] = status == "closed"
            if status == "active":
                rec["resumed"] = self.today.isoformat()
                rec["keep_open"] = prev == "closed" or rec.get("keep_open", False)
                self.targets.add(issue.id)
            if status == "closed":
                rec["close_pending"] = True
                rec["keep_open"] = False
                for key in daily.spoken_for(self.L, [issue], self.state.data["requests"]):
                    self._settle(key)
                if not note.get("closed"):
                    note.set("closed", self.today.isoformat())
            elif prev == "closed":
                note.set("closed", "")
        rec["status"] = status

    def _fingerprint(self, note):
        """What the user may change that the tracking agent must see: memo, struck lines, exit criteria, anchors, threads."""
        struck = _struck(note, self.L)
        parts = [note.section(self.L["memo"]).strip(), struck, note.get("exit_criteria"), note.get_list("anchors"), note.get_list("threads")]
        return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:16]

    def _user_edits(self, issue):
        """Flag an issue changed since the runner last left it, backfill threads the user added, keep removed ones away and write `due` the way every reader takes it.

        With no baseline yet (first run of this version) a tracked issue holding a memo or struck lines goes to _migrate -
        those edits predate the baseline and were never applied; flagging every issue would retrack them all.
        A note registered in this run is new, not upgraded: its first tracking already reads everything.
        """
        rec, note = self.state.issue(issue.id), issue.note
        due = parse_date(note.get("due"))
        if due and not note.get("due").startswith(due.isoformat()):
            note.set("due", due.isoformat())
        seen = rec.get("seen")
        if not seen:
            touched = note.section(self.L["memo"]).strip() or _struck(note, self.L)
            if issue.id not in self.registered and touched and issue.status == "active":
                self.migrating.append(issue)
            return
        if seen["fp"] != self._fingerprint(note):
            rec["edited"] = True
        for unit in set(seen["threads"]) - set(note.get_list("threads")):
            self.unlink(issue, unit)
        for anchor in set(seen.get("anchors", [])) - set(note.get_list("anchors")):
            self.reject(issue, anchor)
        added = [u for u in note.get_list("threads") if u not in seen["threads"] and self.valid_unit(u)]
        if added:
            rec["backfill"] = sorted(set(rec.get("backfill", [])) | set(added))

    def name_unusable(self):
        """Remind the user of what they wrote in `due` or `threads` of an active issue and the runner cannot use. Call after an edit, which may put it right."""
        for issue in self.issues.values():
            if issue.status != "active":
                continue
            due, junk = issue.note.get("due"), [u for u in issue.note.get_list("threads") if u and self._is_junk(issue, u)]
            if due and not parse_date(due):
                self.remind(f"{issue.stem}: due {due!r} is no date", "n_due", f"[[{issue.stem}]]", _shown(due))
            if junk:
                self.remind(f"{issue.stem}: no threads: {', '.join(junk)}", "n_threads", f"[[{issue.stem}]]", ", ".join(f"`{_shown(u)}`" for u in junk))

    def _is_junk(self, issue, unit):
        """Whether an entry of `threads` names no thread, like a pasted link. One of a source that was read once and has left the config does name one."""
        sources = {*self.providers, *self.state.data["discover"], *self.state.issue(issue.id)["last_ok"]}
        return not _TOKEN_RE.fullmatch(unit) or "~~" in unit or ":" not in unit or unit.split(":", 1)[0] not in sources

    def _migrate(self):
        """Apply edits made before the baseline existed, limits.migrate_cap issues per run - each one costs a tracking call."""
        cap = self.lim["migrate_cap"]
        for issue in self.migrating[:cap]:
            self.state.issue(issue.id)["edited"] = True
        self.unsettled |= {i.id for i in self.migrating[cap:]}

    def _remember(self, issue):
        """Take what is on disk as the baseline for spotting the user's next edit. Call only when disk and note agree."""
        if issue.status != "closed":
            self.state.issue(issue.id).pop("quiet", None)  # not before the reopened note is on disk, or a refused write would lose it
        self.state.issue(issue.id).pop("put_off", None)
        self.state.issue(issue.id)["path"] = issue.path
        if issue.id not in self.unsettled:
            note = issue.note
            self.state.issue(issue.id)["seen"] = {
                "fp": self._fingerprint(note), "threads": note.get_list("threads"), "anchors": note.get_list("anchors")}

    def remember(self):
        """A note that was not written keeps its last baseline and status, so neither side's change is lost or misread.

        A status or link it does not have is no news yet: the run that writes it tells it.
        """
        for issue in self.issues.values():
            if issue.note.render() == issue.original:
                self._remember(issue)
            elif issue.original:
                kept = Note(issue.original)
                status = kept.get("status").lower() or issue.status
                self.state.issue(issue.id)["status"] = status
                undone = self.state.day(self.today).get(issue.id, {}).get("events", [])[-1:] if status != issue.status else []
                self.state.forget(self.today, issue.id, lambda kind, item: kind == "links" and item not in kept.get_list("threads")
                                  or kind == "events" and item in undone)

    def apply_old_answers(self):
        """Apply what the user ticked or refused while the tracker still asked, then forget the proposals."""
        ticks = {}
        for path, text in self.dailies.items():
            for pid, yn in parse_decisions(text).items():
                # A tick older than the proposal belongs to an earlier round of the same question.
                if PurePosixPath(path).stem >= self.state.data["proposals"].get(pid, {}).get("created", "9"):
                    ticks[pid] = yn
        unsaved = {}
        for pid, p in self.state.data["proposals"].items():
            answer = {"open": ticks.get(pid), "accepted": None if p["applied"] else "y", "rejected": "n"}.get(p["state"])
            issue, target = self.issues.get(p["issue"]), p["target"]
            if answer not in ("y", "n"):
                continue
            if p["type"] == "file":
                if answer == "y" and not any(target in i.note.get_list("threads") for i in self.issues.values()):
                    if not self.create_issue(p["payload"]["title"], [target], [], ""):
                        unsaved[pid] = p
            elif issue:
                self._apply_old_answer(issue, p["type"], target, answer == "y", p["applied"])
                if not self.save(issue):
                    unsaved[pid] = p
        self.state.data["proposals"] = unsaved
        self.state.data.pop("queue", None)

    def _apply_old_answer(self, issue, kind, target, yes, applied):
        if kind == "candidate" and not applied and issue.status in ("active", "expired"):
            if yes:
                issue.note.set("status", "active")
                self.state.issue(issue.id)["status"] = "active"
                self.log_event(issue, "new")
            else:
                self.set_status(issue, "dropped")
        elif kind in ("link", "anchor") and not yes:
            if target not in issue.note.get_list("threads") + issue.note.get_list("anchors"):
                self.reject(issue, target)
        elif kind == "link":
            self.link(issue, target)
        elif kind == "anchor":
            self.add_anchor(issue, target)
        elif kind == "unlink" and yes:
            self.unlink(issue, target)
        elif kind == "close" and yes and issue.status == "active":
            self.close(issue, "")
        elif kind == "close" and not yes:
            self.state.issue(issue.id)["keep_open"] = True
        elif kind == "reopen" and yes and issue.status == "closed":
            self.reopen(issue)
        elif kind == "migrate" and yes:
            self.state.issue(issue.id)["edited"] = True

    def reject(self, issue, ref):
        """Keep a thread or anchor off this issue for good."""
        issue.note.set_list("rejected", sorted(set(issue.note.get_list("rejected")) | {ref}))

    def add_anchor(self, issue, anchor):
        note = issue.note
        if _is_anchor(anchor) and anchor not in note.get_list("rejected"):
            note.set_list("anchors", sorted(set(note.get_list("anchors")) | {anchor}))

    def unlink(self, issue, unit):
        """Take a thread off an issue with what came from it. The next tracking is sent its lines struck through, as only the agent can tell which open items they brought."""
        note = issue.note
        lines = note.remove_unit_lines(self.L, unit)
        note.set_list("threads", [u for u in note.get_list("threads") if u != unit])
        if not self._is_junk(issue, unit):
            self.reject(issue, unit)
        self.state.forget(self.today, issue.id, lambda kind, item: kind == "links" and item == unit or kind == "lines" and f"<!--ref:{unit} " in item)
        self.state.day(self.today).get("_changes", {}).pop(issue.id, None)  # the sentence may tell of this thread
        rec = self.state.issue(issue.id)
        rec["backfill"] = [u for u in rec.get("backfill", []) if u != unit]
        if lines:
            rec.setdefault("detached", {})[unit] = [_UNSTRUCK_RE.sub(r"- ~~\1~~", l) for l in lines]
        rec["force"] = True
        self.targets.add(issue.id)

    def link(self, issue, unit):
        note = issue.note
        if unit not in note.get_list("threads"):
            note.set_list("threads", note.get_list("threads") + [unit])
            if issue.id in self.drafts:
                return
            rec = self.state.issue(issue.id)
            rec["backfill"] = sorted(set(rec.get("backfill", [])) | {unit})
            self.state.log_change(self.today, issue.id, "links", unit)
        self.targets.add(issue.id)

    def judge(self, issue, row):
        """Take the agent's judgment of the user's part and the stakes; what it leaves out or misspells stays as it was."""
        for key, known in (("role", schemas.ROLES), ("impact", schemas.IMPACTS)):
            if row.get(key) in known:
                issue.note.set(key, row[key])
        if isinstance(row.get("favored"), bool):
            issue.note.set("favored", "true" if row["favored"] else "")

    def create_issue(self, title, units, anchors, summary):
        return self._open(self._draft(title, units, anchors, summary, {}))

    def _draft(self, title, units, anchors, summary, judgment):
        """A new issue in memory only: nothing on disk or in the state knows its id yet."""
        title = sanitize_line(title)[:120] or "issue"
        stem = file_stem(title)
        iid = self._next_id()
        if stem in self.taken_stems:
            stem = f"{stem} {iid}"
        self.taken_stems.add(stem)
        note = Note(f"---\n{self.front()}\n---\n# {title}\n")
        note.set("id", iid)
        note.set("title", title)
        note.set("status", "active")
        note.set("origin", "auto")
        note.set("opened", self.today.isoformat())
        self._fill(note)
        note.set_list("anchors", anchors)
        note.set_list("threads", units)
        if summary:
            note.set_section(self.L["state"], sanitize_block(summary))
        issue = Issue(f"Issues/{stem}.md", note, "")
        self.judge(issue, judgment)
        return issue

    def _open(self, issue):
        """Write a draft and track it from now on. Returns None when it could not be written."""
        if not self.save(issue):
            return None
        self.issues[issue.id] = issue
        rec = self.state.issue(issue.id)
        rec["status"] = "active"
        rec["backfill"] = issue.note.get_list("threads")
        self.log_event(issue, "new")
        self.targets.add(issue.id)
        return issue

    # ---- the user's own edits (update skill)

    def describe(self, issue_id=None):
        """Issue rows for the update skill, or one issue in full. Reads only; no agent besides a vault agent is called."""
        paths = [p for p in self.note_paths() if p.startswith("Issues/")]
        rows, texts = [], self.vault.read(paths)
        originals = self._originals(paths, texts)
        for path, text in sorted(texts.items()):
            try:
                note = Note(text)
            except ValueError:
                continue
            if originals.get(note.get("id"), path) != path:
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
        self.apply_edit(issue_id, patch)
        return self.edited

    def apply_edit(self, issue_id, patch):
        """Apply the user's patch to one issue note. The whole patch is checked before anything changes; raises EditError."""
        issue = self.issues.get(issue_id)
        if not issue:
            raise EditError(f"no issue with id {issue_id}")
        if not isinstance(patch, dict) or not patch or set(patch) - set(_EDIT_KEYS):
            raise EditError(f"the patch must be an object with keys among {', '.join(_EDIT_KEYS)}")
        note = issue.note
        before = note.render()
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
            owner = self._owners().get(unit)
            if owner and not self._free(unit):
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
            self.state.issue(issue.id).pop("quiet", None)  # the user's "closed" means finished
            self._user_status_change(issue)
        for unit in lists["threads_add"]:
            note.set_list("rejected", [u for u in note.get_list("rejected") if u != unit])
            self.link(issue, unit)
        for unit in lists["threads_remove"]:
            self.unlink(issue, unit)
        if lists["anchors_add"] or lists["anchors_remove"]:
            note.set_list("anchors", sorted((set(anchors) | set(lists["anchors_add"])) - set(lists["anchors_remove"])))
            note.set_list("rejected", sorted((set(note.get_list("rejected")) | set(lists["anchors_remove"])) - set(lists["anchors_add"])))
        # The baseline taken after this run includes the edit, so the flag must outlive a pause until tracking resumes.
        self.state.issue(issue.id)["edited"] = True
        if issue.status == "active":
            self.targets.add(issue.id)
        self.edited = issue.path, before, note.render()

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
            self.problem("no providers configured", "n_no_providers")
            return
        args = {"now": self.now.isoformat(), "providers": [
            {"name": p["name"], "guide": self.guide(p["guide"]), "freshness": "freshness" in p["capabilities"]}
            for p in self.providers.values()]}
        try:
            out = self.claude.call("check", args, schemas.CHECK, self.provider_tools(self.providers))
        except AgentError as e:
            self.problem(f"provider check failed: {e}", "n_check")
            return
        seen = {r["name"]: r for r in out["providers"]}
        for name, p in self.providers.items():
            r = seen.get(name)
            if not r or not r["reachable"]:
                self.problem(f"{name}: unreachable, skipped", "n_unreachable", name)
                continue
            fresh = self.now
            if "freshness" in p["capabilities"]:
                try:
                    fresh = min(self.parse_ts(r.get("fresh_until", "")), self.now)
                    fresh = max(fresh, self.now - timedelta(days=3650))
                except ValueError:
                    self.ops.append(f"{name}: no usable fresh_until, assuming now")
            try:
                alive = max(fresh, self.parse_ts(r.get("ingested_at", "")))
            except ValueError:
                alive = fresh
            if self.now - alive > timedelta(hours=self.lim["stale_hours"]):
                self.problem(f"{name}: nothing has come in since {alive:%Y-%m-%d %H:%M}", "n_stale", name, f"{alive:%Y-%m-%d %H:%M}")
            self.fresh[name] = fresh

    def read_nothing(self):
        """Whether this run read no source at all: none answered, or every call that reads messages failed."""
        errors = [e for task, _, e in self.claude.calls if task in ("discover", "track")]
        return bool(self.providers) and (not self.fresh or bool(errors) and all(errors))

    def valid_unit(self, unit):
        return (
            bool(_TOKEN_RE.fullmatch(unit)) and unit.split(":", 1)[0] in self.providers
            and ":" in unit and "~~" not in unit and unit not in self.cfg["exclude"]["units"]
        )

    def common_args(self):
        return {
            "language": self.L["language_name"], "style": self.L["style"], "today": self.today.isoformat(),
            "weekday": f"{self.today:%A}",
            "exclude": self.cfg["exclude"], "user_instructions": self.instructions,
            "user": list(dict.fromkeys(s for p in self.providers.values() for s in p["self_ids"])),
        }

    # ---- step 3: discovery

    def discover(self):
        """Search the time since the last success, a long one in pieces: a piece that fails ends the search, and the next run starts there."""
        listing = [n for n in self.fresh if "list_active" in self.providers[n]["capabilities"]]
        if len(listing) < len(self.fresh):
            self.track_all = True
        spans = {n: windows(self.state.last_ok("discover", n), self.now, self.fresh[n],
                            self.lim["overlap_hours"], _DISCOVER_HOURS, self.lim["backfill_days"]) for n in listing}
        read, saved = {}, True
        for n in range(max(map(len, spans.values()), default=0)):
            part = {name: w[n] for name, w in spans.items() if len(w) > n}
            try:
                covered, written = self._discover_piece(part)
            except AgentError as e:
                self.problem(f"discovery of {', '.join(f'{name} from {since:%m-%d %H:%M}' for name, (since, _) in part.items())} failed: {e}", "n_discover")
                self.track_all = True
                self.unsearched |= set(part)
                break
            saved &= written
            self.unsearched |= set(part) - covered
            if saved:  # a source with a gap stays where the gap begins
                read.update({name: min(part[name][1], self.fresh[name]) for name in set(part) - self.unsearched})
            self._keep_targets()
        if self._open_drafts():
            for name, until in read.items():
                self.state.set_last_ok("discover", name, until)

    def _discover_piece(self, spans):
        """Ask for one window per source and apply the answer, new issues as drafts. Returns (sources read to the end, whether every note was written)."""
        known = {i.id: i for i in self._all() if i.id}
        quiet = [i for i in known.values() if i.status == "closed" and self.state.issue(i.id).get("quiet")]
        args = {
            **self.common_args(),
            "providers": [self._provider_arg(n, *spans[n]) for n in spans],
            "issues": [{
                "id": i.id, "title": i.note.get("title"), "status": i.status, "last_event": i.note.get("last_event"),
                "anchors": i.note.get_list("anchors"), "threads": i.note.get_list("threads"),
                "rejected": i.note.get_list("rejected"),
                # Resting issues pile up over the months, so only the open ones carry their state.
                **({"current_state": i.note.section(self.L["state"]).strip()} if i.status == "active" else {}),
                **({"quiet": True} if i in quiet else {}),
            } for i in known.values() if i.path],
            "history_since": (max(until for _, until in spans.values()) - timedelta(days=self.lim["backfill_days"])).isoformat(),
            "open_requests": [{"id": k, "unit": r.get("unit", k), "title": r["title"]} for k, r in self._open_requests().items()],
        }
        out = self._ask_discovery(args, spans)
        if not set(out["covered"]) >= set(spans):
            self.ops.append("discovery: repeated, the first answer did not cover every source")
            try:
                again = self._ask_discovery(args, spans)
            except AgentError as e:
                self.ops.append(f"discovery: the repeat failed: {e}")
            else:
                if len(set(again["covered"]) & set(spans)) >= len(set(out["covered"]) & set(spans)):
                    out = again
            if not set(out["covered"]) >= set(spans):
                self.problem("discovery: the repeat did not cover every source either", "n_partial")
        unreported = self._unreported(out)
        if unreported:
            self.ops.append(f"discovery: asked again for {len(unreported)} threads it judged but did not report")
            try:
                more = self._ask_discovery({**args, "unreported": unreported}, spans)
            except AgentError as e:
                self.ops.append(f"discovery: the second ask failed: {e}")
            else:
                self._add_unreported(out, more, set(unreported), {r["id"] for r in args["open_requests"]})
        self.record_urls(out.get("urls", []))
        for row in out["active_units"]:
            self.record_title(row["unit"], row.get("title", ""))
            self.targets |= {i.id for i in self.issues.values() if i.status == "active" and row["unit"] in i.note.get_list("threads")}
        moved = {r["unit"] for r in out["active_units"] if r.get("verdict") != "none" and not self._is_room(r["unit"])}
        self.moved |= moved
        back = {row["issue"]: row.get("reason", "") for row in out.get("reopen", [])}
        for issue in quiet:
            if moved & set(issue.note.get_list("threads")):
                back.setdefault(issue.id, "")
        changed = {}
        for iid, reason in back.items():
            issue = known.get(iid)
            if issue in self.skipped:
                self._put_off(iid, reason)
            elif issue and issue.status in _RESTING:
                self.reopen(issue, reason)
                changed[issue.id] = issue
        for hint in out.get("link_hints", []):
            issue = known.get(hint["issue"])
            if issue in self.skipped:
                self._put_off(issue.id, hint.get("reason", ""), [hint["unit"]])
            elif issue and issue.status in ("active", *_RESTING) and self._free(hint["unit"]) and self._linkable(issue, hint["unit"]):
                if issue.status in _RESTING:
                    self.reopen(issue, hint.get("reason", ""))
                self.link(issue, hint["unit"])
                changed[issue.id] = issue
        saved = all([self.save(i) for i in changed.values()])
        saved &= self._new_issues(out["new_issues"])
        self._requests(out.get("requests", []))
        return set(out["covered"]) & set(spans), saved

    def _ask_discovery(self, args, names):
        """One answer of the discovery agent, with every message named by its bare id."""
        out = self.claude.call("discover", args, schemas.DISCOVER, self.provider_tools(names))
        for c in out["new_issues"]:
            c["messages"] = [_bare_id(m, c["units"]) for m in c.get("messages", [])]
        for r in out.get("requests", []):
            r["message_id"] = _bare_id(r.get("message_id", ""), [r["unit"]])
        return out

    @staticmethod
    def _add_unreported(out, more, asked, waiting):
        """Add what the second answer says of the units asked about. It may tell the whole period again, worded anew."""
        for c in more["new_issues"]:
            if not asked & set(c["units"]):
                continue
            same = next((f for f in out["new_issues"] if set(f["units"]) & set(c["units"])
                         and set(f.get("messages", [])) & set(c.get("messages", []))), None)
            if same:
                for key in ("units", "messages", "anchors"):
                    same[key] = list(dict.fromkeys(same.get(key, []) + c.get(key, [])))
            else:
                out["new_issues"].append(c)
        out["link_hints"] = out.get("link_hints", []) + [r for r in more.get("link_hints", []) if r["unit"] in asked]
        # A unit asked about may tell of a waiting request made elsewhere, which the answer then names by its id.
        waiting = waiting - {r.get("id") for r in out.get("requests", [])}
        out["requests"] = out.get("requests", []) + [r for r in more.get("requests", []) if r["unit"] in asked or r.get("id") in waiting]
        out["urls"] = out.get("urls", []) + more.get("urls", [])

    def _unreported(self, out):
        """Units discovery judged to matter without saying where they belong, or naming an issue that does not exist."""
        ids = {i.id for i in self._all()}
        reported = {h["unit"] for h in out.get("link_hints", []) if h["issue"] in ids} | {u for c in out["new_issues"] for u in c["units"]}
        requests = {r["unit"] for r in out.get("requests", [])}
        asked = {r.get("unit", k) for k, r in self.state.data["requests"].items()}
        held = {u for i in self._all() for u in i.note.get_list("threads") + i.note.get_list("rejected")}
        # An issue that holds a room says nothing about a new matter in it.
        placed = {"new": reported | requests | {u for u in held if not self._is_room(u)}, "known": reported | requests | held | asked,
                  "request": reported | requests | held | asked}
        return [r["unit"] for r in out["active_units"] if r["unit"] not in placed.get(r.get("verdict"), {r["unit"]})]

    def _provider_arg(self, name, since, until):
        p = self.providers[name]
        return {"name": name, "guide": self.guide(p["guide"]), "capabilities": p["capabilities"],
                "self_ids": p["self_ids"], "rooms": p["rooms"], "since": since.isoformat(), "until": until.isoformat()}

    def _is_room(self, unit):
        return self.providers.get(unit.split(":", 1)[0], {}).get("rooms", False)

    def _free(self, unit):
        """Whether one more issue may take the unit: a room serves several, a thread only one."""
        return self._is_room(unit) or unit not in self._owners()

    def _linkable(self, issue, unit):
        note = issue.note
        return self.valid_unit(unit) and unit not in note.get_list("threads") and unit not in note.get_list("rejected")

    def _owners(self):
        return {u: i for i in [*self.skipped, *(i for i, _ in self.drafts.values()), *self.issues.values()] for u in i.note.get_list("threads")}

    def _known(self, units, anchors):
        """The issue a reported one already belongs to: it holds one of the threads, or one of the ticket keys."""
        owner = self._owners()
        held = next((owner[u] for u in units if not self._free(u)), None)
        return held or next((i for i in self._all() if set(anchors) & set(i.note.get_list("anchors"))
                             and any(self._linkable(i, u) or self._is_room(u) and u in i.note.get_list("threads") for u in units)), None)

    def _recorded(self, units, messages):
        """Whether one issue already tells of all these messages of a room: the matter was read again in the overlap."""
        rooms = {u for u in units if self._is_room(u)}
        refs = [{r.split(" ")[1] for r in i.note.refs(self.L) if r.split(" ")[0] in rooms} for i in self._all()]
        return bool(rooms and messages) and any(set(messages) <= ids for ids in refs)

    def _new_issues(self, found):
        """Join what discovery found to the issues it belongs to, and draft the rest. Returns False when a note could not be written."""
        saved = True
        keywords = [k.lower() for k in self.cfg["exclude"]["keywords"]]
        for c in sorted(found, key=lambda c: -daily.weight(c.get("role"), c.get("impact"), c.get("favored"))):
            units = [u for u in dict.fromkeys(c["units"]) if self.valid_unit(u)]
            title = sanitize_line(c["title"])
            anchors = [a for a in map(sanitize_line, c.get("anchors", [])) if _is_anchor(a)]
            if not units or any(k in title.lower() for k in keywords) or self._recorded(units, c.get("messages", [])):
                continue
            known = self._known(units, anchors)
            if known in self.skipped:
                self.ops.append(f"not opened, a skipped note holds its thread or ticket key: {title}")
                if known.id:
                    self._put_off(known.id, title, units)
            elif known and known.status in ("active", *_RESTING):
                if known.status in _RESTING:
                    self.reopen(known, title)
                for u in units:
                    if self._free(u) and self._linkable(known, u):
                        self.link(known, u)
                saved &= self.save(known)
            elif known:
                continue
            elif c.get("role") == "informed" and daily.is_minor("informed", c.get("impact"), c.get("favored")):
                self.ops.append(f"not tracked, little to do with the user: {title}")
            else:
                issue = self._draft(title, units, anchors, c.get("summary", ""), c)
                self.drafts[issue.id] = issue, [k for k, r in self.state.data["requests"].items()
                                                if r.get("unit") in units and set(r["messages"]) & set(c.get("messages", []))]
        return saved

    def _open_drafts(self):
        """Track the drafts, most important first, up to the daily cap, and name the rest. Returns False when a note could not be written."""
        day, saved = self.state.day(self.today), True
        drafts, self.drafts = self.drafts.values(), {}
        for issue, asked in sorted(drafts, key=lambda d: -daily.weight(*daily.judged(d[0].note))):
            unit, title = issue.note.get_list("threads")[0], issue.note.get("title")
            if day.get("_created", 0) < self.lim["new_issue_cap"]:
                if self._open(issue):
                    day["_created"] = day.get("_created", 0) + 1
                    for key in asked:
                        self._settle(key)  # the issue speaks for it from now on
                else:
                    saved = False
            elif not any(r["unit"] == unit and (not r.get("room") or r["title"] == title) for r in day.get("_untracked", [])):
                self.state.log_untracked(self.today, {"unit": unit, "title": title, "room": self._is_room(unit)})
        return saved

    def _requests(self, found):
        """Take in requests to the user that are no issue, but for those done already. A known one counts as new only with a newer message.

        `messages` are the ones asking for it. Only a room adds them up - a later request in a thread may want something else.
        """
        known = self.state.data["requests"]
        rows = []
        for r in found:
            try:
                ts = self.parse_ts(r["ts"]).isoformat()
            except ValueError:
                ts = ""
            message = r.get("message_id") or ts
            if r.get("answer") == "done":
                # The answer may stand in another unit. The message comes before the id: an agent may give one id to all requests of a thread.
                asked = [k for k, q in known.items() if not q["done"] and q.get("unit", k) == r["unit"] and message in q.get("messages", [])]
                key = r.get("id") if r.get("id") in asked or not asked else asked[0]
                self._settle(key)
            elif sanitize_line(r["title"]) and self.valid_unit(r["unit"]):
                rows.append((r, ts, message))
        for key, (r, ts, message) in zip(self._request_keys([(r["unit"], r.get("id"), m, r["title"]) for r, _, m in rows]), rows):
            due, old = parse_date(r.get("due", "")), known.get(key, {})
            if old and (not ts or ts <= old["ts"]):
                if due and r.get("answer") == "promised":
                    old["due"] = due.isoformat()
                continue
            unit, title = r["unit"], sanitize_line(r["title"])
            messages = [*old.get("messages", []), message] if self._is_room(unit) else [message]
            # A reminder may leave the date out, or be worded so lightly that it looks like less. What follows an answered request is a new one.
            # The one it repeats in another place lends the same: the agent names it by its id, the titles tell whether it is right.
            twin = known.get(r.get("id"), {})
            if twin.get("done", True) or twin.get("unit", r["id"]) == unit or not _alike(title, twin["title"], named=True):
                twin = {}
            kept = {} if old.get("done") else old or twin
            same = twin.get("same", r["id"]) if twin else kept.get("same", "")
            impacts = [i for i in (r.get("impact"), kept.get("impact")) if i in schemas.IMPACTS]
            known[key] = {"unit": unit, "messages": messages, "ts": ts or self.now.isoformat(), "title": title,
                           "impact": min(impacts, key=schemas.IMPACTS.index, default=""), "favored": r.get("favored") is True or kept.get("favored", False),
                           "due": due.isoformat() if due else kept.get("due", ""), "days": [], "done": False, **({"same": same} if same else {})}
        oldest = (self.now - timedelta(days=60)).isoformat()
        today = self.today.isoformat()
        self.state.data["requests"] = {u: r for u, r in known.items() if r["ts"] >= oldest or not r["done"] and r["due"] >= today}

    def _settle(self, key):
        """Mark a request as done, wherever it was asked."""
        known = self.state.data["requests"]
        same = known.get(key, {}).get("same", key)
        for k, r in known.items():
            if r.get("same", k) == same:
                r["done"] = True

    def _request_keys(self, asked):
        """One key for each (unit, id, message, title) of an answer: that of the known request it repeats, else a new one.

        Where neither message nor id tells, the only open request of a thread is the one asked again if the titles agree; in a room, or among several, nobody can tell.
        """
        known, keys = self.state.data["requests"], [""] * len(asked)

        def left(unit):
            return [k for k, r in known.items() if r.get("unit", k) == unit and k not in keys]
        for n, (unit, _, message, _) in enumerate(asked):
            keys[n] = next((k for k in left(unit) if message in known[k].get("messages", [])), "")
        for n, (unit, rid, _, _) in enumerate(asked):
            # An agent may name the request of another unit, or give the id of a thread's first request to all of them.
            if not keys[n] and rid in known and known[rid].get("unit", rid) == unit and (self._is_room(unit) or rid not in keys):
                keys[n] = rid
        for n, (unit, rid, message, title) in enumerate(asked):
            if not keys[n]:
                waiting = [k for k in left(unit) if not known[k]["done"]]
                again = len(waiting) == 1 and rid not in known and _alike(title, known[waiting[0]]["title"])
                key = f"{unit}#{message}" if self._is_room(unit) or waiting and not again else next(iter(waiting), unit)
                if key in keys:
                    key = f"{unit}#{message}"
                while key in keys:
                    key += "+"
                keys[n] = key
        return keys

    def _open_requests(self):
        """Requests not done yet that this note or a later one may show. Discovery watches them all, or one that is done would return."""
        today = self.today.isoformat()
        return {u: r for u, r in daily.last_asked({u: r for u, r in self.state.data["requests"].items() if not r["done"]}).items()
                if today in r["days"] or len(r["days"]) < _REQUEST_NOTES or r["due"] >= today}

    def show_requests(self):
        """Put into today's note what was shown in fewer than _REQUEST_NOTES notes, or falls due before the next one."""
        today, last = self.today.isoformat(), (self.today + timedelta(days=self.days_covered() - 1)).isoformat()
        for r in self._open_requests().values():
            if len(r["days"]) < _REQUEST_NOTES or today <= r["due"] <= last:
                r["days"] = sorted({*r["days"], today})

    def hand_over(self):
        """Leave a request to the issue that holds its thread and has it among the to-dos of the user."""
        for issue in self.issues.values():
            does = [i["what"] for i in daily.to_do(issue, self.state, self.today)] if issue.status == "active" else []
            for key, r in self.state.data["requests"].items():
                if not r["done"] and r.get("unit", key) in issue.note.get_list("threads") and any(_alike(r["title"], what) for what in does):
                    self._settle(key)

    # ---- step 4: tracking

    def track_targets(self, only=None, exclusive=False):
        """exclusive (an edit) tracks only the named issues; what else this run touched is forced to the next full run.

        What failed before comes last: three that fail every day must not keep the others from being read.
        """
        ids = set(self.targets)
        if only is not None:
            ids |= set(only)
        if only and not exclusive:
            why = {i.id: "its note was skipped" for i in self.skipped} | {i.id: f"{i.stem} is {i.status}" for i in self.issues.values()}
            self.ops += [f"{iid}: not tracked, {why.get(iid, 'no note has this id')}" for iid in only
                         if iid not in self.issues or self.issues[iid].status != "active"]
        for i in self.issues.values():
            rec = self.state.issue(i.id)
            # Named issues bound a refresh; the user's other edits wait for a bare refresh or the next run.
            if rec.get("edited") and not only or only is None and (self.track_all or rec.get("backfill") or rec.get("force")):
                ids.add(i.id)
        if exclusive:
            for iid in (ids - set(only)) & set(self.issues):
                self.state.issue(iid)["force"] = True
            ids = set(only)
        order = sorted(ids & set(self.issues), key=lambda i: (self.state.issue(i).get("unread", 0), i))
        return [self.issues[i] for i in order if self.issues[i].status == "active"]

    def track(self, issue):
        rec = self.state.issue(issue.id)
        spans = {n: windows(self.state.last_ok(issue.id, n), self.now, f, self.lim["overlap_hours"],
                            self.lim["window_chunk_hours"], self.lim["backfill_days"]) for n, f in self.fresh.items()}
        rounds = max((len(w) for w in spans.values()), default=0)
        if not rounds and (rec.get("backfill") or rec.get("force") or rec.get("edited")):
            spans = {n: [(f - timedelta(hours=self.lim["overlap_hours"]), self.now)] for n, f in self.fresh.items()}
            rounds = 1 if spans else 0
        if rounds:
            rec["unread"] = rec.get("unread", 0) + 1
        done = {}
        for i in range(rounds):
            part = {n: w[i] for n, w in spans.items() if len(w) > i}
            sent = [u for u in rec.get("backfill", []) if u.split(":", 1)[0] in part]
            note = issue.note
            rooms = {u for u in note.get_list("threads") if self._is_room(u)}
            others = [i.note.get("title") for i in self.issues.values()
                      if i is not issue and i.status == "active" and rooms & set(i.note.get_list("threads"))]
            timeline = note.section(self.L["timeline"]).strip()
            detached = [l for u, lines in rec.get("detached", {}).items() if u not in note.get_list("threads") for l in lines]
            args = {
                **self.common_args(),
                "issue": {
                    "id": issue.id, "title": note.get("title"), "exit_criteria": note.get("exit_criteria"), "due": note.get("due"),
                    "open_items": [{**i, "what": i["what"] or note.get("title")} for i in rec.get("open", [])], "anchors": note.get_list("anchors"), "threads": note.get_list("threads"),
                    "rejected": note.get_list("rejected"), "role": note.get("role"), "impact": note.get("impact"),
                    "favored": note.get("favored") == "true", "current_state": note.section(self.L["state"]).strip(),
                    # Whole beside struck lines - an item whose own lines are cut off would seem to rest on those.
                    "timeline": "\n".join([timeline, *detached]) if detached else timeline[-8000:],
                    "user_memo": note.section(self.L["memo"]).strip(),
                    "user_edited": bool(rec.get("edited")),
                    **({"same_room": others} if others else {}),
                },
                "providers": [self._provider_arg(n, *part[n]) for n in part],
                "backfill_units": sent,
                "backfill_since": (self.now - timedelta(days=self.lim["backfill_days"])).isoformat(),
            }
            try:
                out = self.claude.call("track", args, schemas.TRACK, self.provider_tools(part))
            except AgentError as e:
                self.problem(f"{issue.stem}: tracking failed: {e}", "n_track", f"[[{issue.stem}]]")
                rec["force"] = True
                return
            before = [dict(i) for i in rec.get("open", [])]
            self.apply_track(issue, out)
            done = out.get("close") or {}
            if not self.save(issue):
                rec["open"] = before  # as in the note, for the next run reads the same messages again
                rec["force"] = True
                return
            # A source without a thread of this issue counts as read even if the agent leaves it out - discovery looks there for the anchors.
            held = {u.split(":", 1)[0] for u in note.get_list("threads") + sent} & set(self.providers)
            covered = set(out["covered"]) | {n for n in part if held and n not in held and "list_active" in self.providers[n]["capabilities"]}
            for name in part:
                if name in covered:
                    self.state.set_last_ok(issue.id, name, min(part[name][1], self.fresh[name]))
            if not covered >= set(part):
                rec["force"] = True
                late, detail = rec["unread"] - _UNREAD_RUNS, f"{issue.stem}: not read to the end in {rec['unread']} runs in a row"
                if late >= 0 and late % _UNREAD_AGAIN == 0:
                    self.problem(detail, "n_unread", f"[[{issue.stem}]]")
                elif late > 0:
                    self.ops.append(detail)
                return
            rec["backfill"] = [u for u in rec.get("backfill", []) if u not in sent]
            self._checkpoint()  # the note holds this window's news, and what is in the note is not logged again
        if rounds:
            for key in ("force", "edited", "unread", "detached"):
                rec.pop(key, None)
        # Only the newest window may close: an older one can call an issue finished that came back later.
        # By the user's own criteria it is finished though others are not; only what the user has to do holds it.
        holding = [i for i in rec.get("open", []) if i["who"] == "user" or not issue.note.get("exit_criteria")]
        if done.get("met") and not rec.get("keep_open") and not holding:
            self.close(issue, done.get("reason", ""))
            if not self.save(issue):
                rec["force"] = True
                return
            for key in daily.spoken_for(self.L, [issue], self.state.data["requests"]):
                self.state.data["requests"][key]["done"] = True  # else it returns, as only an active issue speaks for it

    def apply_track(self, issue, out):
        note, rec = issue.note, self.state.issue(issue.id)
        self.record_urls(out.get("urls", []))
        for l in out.get("links", []):
            self.record_title(l["unit"], l.get("title", ""))
            # A thread that names the ticket may belong to two issues; one that only looks related stays where it is.
            if self._linkable(issue, l["unit"]) and (l["via"] == "anchor" or self._free(l["unit"])):
                self.link(issue, l["unit"])
        threads = {u for u in note.get_list("threads") if self.valid_unit(u)}
        said, dates = {}, []  # said: ref -> (time, what the message says of this kind)
        for f in out["facts"]:
            mid = _bare_id(f["message_id"], [f["unit"]])
            if f["unit"] not in threads or not _TOKEN_RE.fullmatch(mid) or "--" in mid or "~~" in mid or f["kind"] not in schemas.KINDS:
                self.ops.append(f"{issue.stem}: dropped a fact from an unlinked unit or with a malformed id")
                continue
            try:
                time = self.parse_ts(f["ts"]).isoformat()
            except ValueError:
                self.ops.append(f"{issue.stem}: dropped a fact with an unreadable time")
                continue
            text = sanitize_line(f["text"])
            if not text:
                continue
            texts = said.setdefault(f"{f['unit']} {mid} {f['kind']}", (time, []))[1]
            if text not in texts:
                texts.append(text)
            dates.append(time[:10])
        items = []
        for ref, (time, texts) in said.items():
            text = " ".join([t if t[-1] in ".!?" else f"{t}." for t in texts[:-1]] + texts[-1:])
            items.append((time, f"- {text}{self._link(*ref.split(' ')[:2])} <!--ref:{ref}-->", ref))
        note.drop_kind_tags(self.L)
        before = note.refs(self.L)
        read = bool(rec["last_ok"] or before)  # a first tracking that did not finish leaves facts but no last_ok
        # A fact in the log is told from there: the run that read it could not write the note.
        logged = {r: daily.fact_time(l) for d in self.state.data["days"].values() for l in d.get(issue.id, {}).get("lines", []) for r in REF_RE.findall(l)}
        before |= set(logged)
        if note.add_timeline(self.L, items, logged):
            for time, line, ref in items:
                if ref not in before:
                    self.state.log_change(self.today, issue.id, "lines", f"{time[:10]} {line} {time}")
            note.set("last_event", max([d.isoformat() for d in [parse_date(note.get("last_event"))] if d] + dates))
        state_text = sanitize_block(out["current_state"])
        restated = state_text not in ("", note.section(self.L["state"]).strip())
        # An answer that brings neither facts nor a new state changes none of these, unless the user edited the issue or it was never read before.
        owed = out if out["facts"] or restated or rec.get("edited") or not read else {}
        ids = {i["id"] for i in rec.get("open", [])}
        if owed.get("open_items"):
            mine = {i["id"] for i in rec.get("open", []) if i["who"] == "user"}
            rec["open"] = self._merge_items(rec.get("open", []), owed["open_items"])
            self._count(issue)
            if mine - {i["id"] for i in rec["open"] if i["who"] == "user"}:
                self.state.day(self.today).get("_acts", {}).pop(issue.id, None)  # it may tell of what is settled, and the summary may not run again today
        # A new wording with nothing new behind it stays out: a mid-tier model may write there that no message came in.
        if state_text and (out["facts"] or rec.get("edited") or not read or ids != {i["id"] for i in rec.get("open", [])}):
            note.set_section(self.L["state"], state_text)
        if owed.get("blocked"):
            if not note.get("blocked_since"):
                note.set("blocked_since", self.today.isoformat())
        elif "blocked" in owed:
            note.set("blocked_since", "")
        was = note.get("impact")
        self.judge(issue, out)
        if was and was != note.get("impact"):
            self.state.log_change(self.today, issue.id, "was", was)
        for a in out.get("anchors", []):
            self.add_anchor(issue, sanitize_line(a["anchor"]))

    def _merge_items(self, items, rows):
        """The open items after an answer. One the answer does not mention stays: silence does not finish anything."""
        last, items, new = max((int(i["id"]) for i in items), default=0), {i["id"]: i for i in items}, []
        told = set()
        for r in rows:
            iid = "" if r.get("id") in told else r.get("id")  # the second row of an id tells of another item
            told.add(iid)
            item = items.get(iid)
            if r.get("done"):
                items.pop(iid, None)
                continue
            if not item:
                item = {"id": "", "who": "", "what": "", "due": ""}
                new.append(item)
            item["who"] = "other" if r.get("who") == "other" else "user"
            item["what"] = sanitize_line(r.get("what", "")) or item["what"]
            due = self._due(r.get("due", ""))
            if not item["due"].startswith(due):  # an answer that leaves out the date or its hour takes nothing back
                item["due"] = due
        return [*items.values(), *({**item, "id": str(n)} for n, item in enumerate(new, last + 1))]

    def _due(self, value):
        """`YYYY-MM-DD`, with ` HH:MM` when an hour is given; empty when it is no date. An hour in the night counts for the day before: the last to act on."""
        day = parse_date(value)
        if not day or len(value.strip()) <= 10:
            return day.isoformat() if day else ""
        try:
            time = self.parse_ts(value)
        except ValueError:
            return day.isoformat()
        return f"{time:%Y-%m-%d %H:%M}" if time.hour >= _MORNING else (time.date() - timedelta(days=1)).isoformat()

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

    def record_title(self, unit, title):
        title = sanitize_line(title).replace("[", "(").replace("]", ")")[:80]
        if title and self.valid_unit(unit):
            self.state.data["titles"][unit] = title

    def unit_md(self, ref, title=""):
        """A thread by its title, a ticket key as it is; linked when the address is known. Never the raw thread id."""
        if self.valid_unit(ref):
            title = title.replace("[", "(").replace("]", ")")
            text = title or self.state.data["titles"].get(ref) or self.L["thread"].format(ref.split(":", 1)[0])
        else:
            text = ref
        url = self.state.data["urls"].get(ref)
        return f"[{text}]({url})" if url else text

    def linkable(self):
        """What the summary may point at: every thread of a known issue, and every ticket key with an address."""
        issues = self.issues.values()
        anchors = {a for i in issues for a in i.note.get_list("anchors")}
        return sorted(set(self._owners()) | anchors & set(self.state.data["urls"]))

    def close_pending(self):
        for issue in self.issues.values():
            rec = self.state.issue(issue.id)
            if not rec.get("close_pending") or issue.status != "closed":
                rec.pop("close_pending", None)
                continue
            if self.claude.lost >= _GIVE_UP:
                continue
            note = issue.note
            timeline = note.section(self.L["timeline"]).strip()
            args = {**self.common_args(), "issue": {
                "title": note.get("title"), "exit_criteria": note.get("exit_criteria"), "current_state": note.section(self.L["state"]).strip(),
                "timeline": timeline if len(timeline) <= 12000 else timeline[-12000:].partition("\n")[2], "memo": note.section(self.L["memo"]).strip()}}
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

    def tell_late(self):
        """Tell once that a date others promised the user has passed. Nothing about the issue changes.

        Only in a full run: what a refresh logs is told a second time by the next morning's note.
        Before close_idle, which may close the issue on the very day after the date.
        An issue whose note could not be written is left to the next run, which reads the same messages again.
        """
        for issue in self.issues.values():
            note, rec = issue.note, self.state.issue(issue.id)
            if issue.status != "active" or note.get("waiting_on_others") in ("", "0") or note.get("waiting_on_me") not in ("", "0"):
                continue
            own = parse_date(note.get("due"))
            dates = [(own, "")] if own else [(parse_date(i["due"]), i["what"]) for i in rec.get("open", [])]
            passed = [(d.isoformat(), what.rstrip(".")) for d, what in dates if d and 0 < (self.today - d).days <= _LATE_DAYS]
            if not passed or note.render() != issue.original:
                continue
            day, what = max(passed)
            if day > rec.get("late", ""):  # an agent that goes back to an earlier date brings no news
                rec["late"] = day
                self.log_event(issue, "late", f"{what} ({day})" if what else day)

    def close_idle(self):
        """Close what has been quiet for limits.close_idle_days.

        One the user still owes an answer on stays open: silence there means it was forgotten, not finished.
        So does one this run could not read: its tracking did not finish, or a source of its threads (any, if it has none) was down or not searched to the end.
        So does one whose thread moved in this run: the next window reads those messages again and would reopen it.
        """
        down = set(self.providers) - set(self.fresh) | self.unsearched
        for issue in self.issues.values():
            note, rec = issue.note, self.state.issue(issue.id)
            quiet = daily.quiet_days(note, rec.get("resumed", ""), self.today)
            if issue.status != "active" or quiet is None or self._due_ahead(note) or note.get("waiting_on_me") not in ("", "0"):
                continue
            threads = set(note.get_list("threads"))
            sources = {u.split(":", 1)[0] for u in threads} & set(self.providers) or set(self.providers)
            if rec.get("force") or self.moved & threads or down & sources:
                continue
            if quiet >= self.lim["close_idle_days"]:
                self.close(issue, self.L["idle"].format(days=quiet))
                rec["quiet"] = True  # not finished: any news reopens it
                self.save(issue)

    def summarize(self):
        """Ask what to do today and what is new per issue, and keep the answers rendered for the daily note."""
        day = self.state.day(self.today)

        def told(line):
            kind = line.rsplit("-->", 1)[0].rsplit(" ", 1)[-1]
            return f"[{kind}] " + _SOURCE_LINK_RE.sub("", line[13:].split(" <!--ref:")[0])
        issues, changed = {}, {}
        headliners = {i.id for i in daily.headliners(self.L, self.issues.values(), self.state, self.today, self.lim["close_idle_days"])}
        for i in sorted(self.issues.values(), key=lambda i: i.id):
            entry = day.get(i.id, {}) if i.id in headliners else {}
            news = [daily.event(self.L, e) for e in entry.get("events", [])] + [told(l) for l in sorted(entry.get("lines", []), key=daily.fact_time)]
            if entry.get("lines"):
                changed[i.id] = len(entry["lines"])
            if i.status == "active" or i.status == "closed" and i.id in changed:
                due, title = daily.due_in(i.note, self.today), i.note.get("title")
                owed = i.status == "active" and daily.is_owed(i.note, self.today)
                issues[i.id] = {
                    "id": i.id, "title": title, "status": i.status,
                    "to_do": [item["what"] or title for item in daily.to_do(i, self.state, self.today)] or [title] if owed else [],
                    "due_in_days": "" if due is None else str(due), "exit_criteria": i.note.get("exit_criteria"),
                    "current_state": i.note.section(self.L["state"]).strip(), "changes_today": news,
                }
        args = {**self.common_args(), "issues": list(issues.values()), "linkable": self.linkable()}
        try:
            out = self.claude.call("summary", args, schemas.SUMMARY)
        except AgentError as e:
            self.problem(f"summary failed: {e}", "n_summary")
            return
        # A mid-tier model now and then answers for a few issues only, so the ones it left out are asked for once more.
        acted, told = {a["issue"] for a in out["actions"]}, {c["issue"] for c in out["changes"]}
        missing = [r for i, r in issues.items() if i in changed and i not in told
                   or r["to_do"] and i not in acted]
        if missing:
            self.ops.append(f"summary: asked again for {len(missing)} issues it left out")
            try:
                more = self.claude.call("summary", {**args, "issues": missing}, schemas.SUMMARY)
            except AgentError as e:
                self.ops.append(f"summary: the second ask failed: {e}")
            else:
                out = {"actions": out["actions"] + [a for a in more["actions"] if a["issue"] not in acted],
                       "changes": out["changes"] + [c for c in more["changes"] if c["issue"] not in told]}
        refs = "|".join(map(re.escape, sorted(args["linkable"], key=len, reverse=True)))
        # One pass, so nothing written is scanned again: a ref must not match inside a wikilink, nor an id inside a URL.
        pattern = rf"(?P<id>{_ID_RE.pattern})" + (rf"|(?<![\w:/.-])(?P<ref>{refs})(?![\w:/-]|\.\w)" if refs else "")

        def link(m):
            if m.lastgroup == "ref":
                return self.unit_md(m.group())
            return f"[[{self.issues[m.group()].stem}]]" if m.group() in self.issues else m.group()

        def clean(text):
            return re.sub(pattern, link, sanitize_block(" ".join(str(text).split())))

        acts = [(a["issue"], clean(a["do"])) for a in out["actions"]]
        news = [(c["issue"], clean(c["text"])) for c in out["changes"]]
        kept_acts = [(i, t) for i, t in acts if t and i in issues and self.issues[i].status == "active"]
        kept_news = {i: t for i, t in news if t and i in changed}
        dropped = len(acts) - len(kept_acts) + len(news) - len(kept_news)
        if dropped:
            self.ops.append(f"summary: entries dropped for naming no known issue or saying nothing: {dropped}")
        day["_acts"] = {}
        for i, text in kept_acts:
            day["_acts"][i] = f"{day['_acts'][i]} {text}" if i in day["_acts"] else text
        day["_changes"] = {i: {"text": t, "n": changed[i]} for i, t in kept_news.items()}

    def write_guide_note(self):
        """The usage guide in the vault, rewritten whenever its version is not this plugin's.

        Only a note carrying guide_version is the runner's; any other note by that name is the user's and stays.
        """
        old = None
        if self.guide_note is not None:
            try:
                old = Note(self.guide_note)
            except ValueError:
                pass
            if not old or not old.has("guide_version"):
                if self.state.data.get("guide_skipped") != __version__:
                    self.state.data["guide_skipped"] = __version__
                    self.problem(f"{self.L['guide_note']}: a note of yours has this name, so the usage guide was not written", "n_guide", self.L["guide_note"])
                return
            if old.get("guide_version") == __version__:
                return
        body = (Path(__file__).parent / "templates" / f"guide.{self.cfg['language']}.md").read_text(encoding="utf-8")
        note = Note(f"---\n{self.front()}\n---\n{body}")
        if old:
            note.set("created", old.get("created"))
        note.set("guide_version", __version__)
        if self.cfg["vault"]["modified_key"]:
            note.set(self.cfg["vault"]["modified_key"], self.now.strftime(self.cfg["vault"]["modified_format"]))
        try:
            self.put(self.L["guide_note"], note.render())
        except VaultError as e:
            self.problem(f"{self.L['guide_note']}: {e}", "n_write", self.L["guide_note"])
            return
        self.ops.append(f"{self.L['guide_note']}: written for version {__version__}")

    def days_covered(self):
        """Days until the next scheduled note."""
        days = self.cfg["schedule"]["days"]
        return next((n for n in range(1, 8) if DAYS[(self.today + timedelta(days=n)).weekday()] in days), 1)

    def write_daily(self, full):
        if full:
            self.state.day(self.today)["_missed"], earlier = self.missed, []
        else:
            unread = {f"[[{i.stem}]]" for i in self.issues.values() if i.status == "active" and self.state.issue(i.id).get("force")}
            earlier = [line for line, about in self.state.day(self.today).get("_missed", {}).items() if not about or about in unread]
        slow = sorted(self.claude.calls, key=lambda c: -c[1])[:3]
        self.ops += [f"model {s} for the rest of this run" for s in self.claude.switched]
        self.ops.append(f"{len(self.claude.calls)} agent calls, {sum(c[1] for c in self.claude.calls):.0f}s total" + "".join(f"; {t} {s:.0f}s" for t, s, _ in slow))
        for o in self.ops:
            self.log(o)
        body = daily.build(self.L, self.today, list(self.issues.values()), self.state, list(dict.fromkeys(earlier + self.problems)), self.unit_md,
                           self.lim["close_idle_days"], self.days_covered())
        old = self.dailies.get(self.daily_path, "")
        key = self.cfg["vault"]["modified_key"]
        if old.startswith("---\n") and "\n---\n" in old:
            front = old.split("\n---\n", 1)[0]
        else:
            front = f"---\n{self.front()}"
            if not Note(f"{front}\n---\n").has("date"):
                front = front.replace("---", f"---\ndate: {self.today.isoformat()}", 1)
        text = f"{front}\n---\n{body}"
        if key:
            note = Note(text)
            note.set(key, self.now.strftime(self.cfg["vault"]["modified_format"]))
            text = note.render()
        self.put(self.daily_path, text)
        self.state.data["reminded"] = self.reminded

    # ---- entry points

    def run(self, refresh=None, edit=None):
        """Full run, or with refresh (a list of issue ids, possibly empty) a quick pass without discovery or summary.

        edit is (issue id, patch) from the update skill, applied right after loading so a refused patch writes nothing.
        """
        if refresh is None:
            self.state.carry(self.today)
        self.load()
        if edit:
            self.apply_edit(*edit)
            if not self.save(self.issues[edit[0]]):
                raise VaultError(self.ops[-1])
        self._migrate()
        self.apply_old_answers()
        self.name_unusable()
        if self.settled:
            kept = sum(i.status == "active" for i in self.settled)
            self.problem(f"candidates left from an earlier version: {kept} now tracked, {len(self.settled) - kept} not", "n_settled", kept, len(self.settled) - kept)
        for issue in self.issues.values():
            self.save(issue)
        self._checkpoint()
        self.check_providers()
        if self.fresh and refresh is None:
            self.discover()
        self._keep_targets()
        if self.fresh:
            for issue in self.track_targets(refresh, exclusive=edit is not None):
                if self.claude.lost >= _GIVE_UP:
                    self.problem(f"{issue.stem}: not tried, the last {self.claude.lost} calls failed", "n_track", f"[[{issue.stem}]]")
                    self.state.issue(issue.id)["force"] = True
                    continue
                try:
                    self.track(issue)
                except Exception as e:  # one issue's failure must not cost the user the daily note
                    self.log(f"{issue.id} crashed:\n{traceback.format_exc()}")
                    self.problem(f"{issue.stem}: tracking crashed ({type(e).__name__}), see the log", "n_track", f"[[{issue.stem}]]")
                    self.state.issue(issue.id)["force"] = True
                self._checkpoint()
        if refresh is None:
            self.tell_late()
            self.close_idle()
            self._checkpoint()  # why an issue was closed stands only in the state
        self.close_pending()
        self.remember()
        self.hand_over()
        if refresh is None:
            self.summarize()
        self._checkpoint()
        self.write_guide_note()
        if refresh is None:
            self.show_requests()  # the state is not saved between this and the note: only a note that was written counts as shown
            if self.read_nothing():
                self.problem("no message was read", "n_retry", RETRY_MIN, RETRIES)
        self.write_daily(full=refresh is None)
        # The user reads the note of a scheduled day; a refresh or a run on another day leaves its news to the next one.
        days = self.cfg["schedule"]["days"]
        if refresh is None and (not days or DAYS[self.today.weekday()] in days):
            held = {i.id for i in self.skipped}  # the note could not tell the news of these
            self.state.data["untold"] = [r for r in self.state.data["untold"] if r[1][0] in held]
        self.state.prune_days(30)
        self._checkpoint()

    def _keep_targets(self):
        """Discovery names a thread once, so a target stays on record until it has been tracked to the end."""
        for iid in self.targets:
            self.state.issue(iid)["force"] = True
        self._checkpoint()

    def _checkpoint(self):
        if not self.dry_run:
            self.state.save()
