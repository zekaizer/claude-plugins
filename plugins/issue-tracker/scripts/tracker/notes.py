"""Issue note model: frontmatter, sections, timeline, sanitizing."""
import re
from itertools import takewhile

REF_RE = re.compile(r"<!--ref:(.+?)-->")
_DATE_BLOCK_RE = re.compile(r"^### (\d{4}-\d{2}-\d{2})\s*$")
_KIND_TAG_RE = re.compile(r"^(- (?:~~)?)\[(\w+)\] (?=.*<!--ref:[^>]* \2-->)", re.M)
_PLAIN_RE = re.compile(r"^[^\s\[\]{}\"'&*!|>%@`#,?-][^\n]*$")
_BLOCK_RE = re.compile(r"[|>][-+\d]*(?:\s+#.*)?")

# Only what is markup beyond doubt, for `a<b, c>d` is a comparison. What slips through is inert by the space sanitize_line adds.
_TAG_RE = re.compile(r"<(?:[/!?][^<>]*"  # </b>, <!doctype>, <?xml?>
                     r"|[A-Za-z][\w:-]*(?:\s*/?|\s+[\w:.-]+\s*=[^<>]*)"  # <b>, <br/>, <a href=x>
                     r"|(?=[^\s<>]*(?:@|:/))[A-Za-z@][^\s<>]*)>", re.A)  # <kim@x.com>, <https://x>


def _strip_once(s):
    s = re.sub(r"[\ud800-\udfff]", "", s)  # half an emoji, which no file takes
    s = " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", s).split()).replace("&lt;", "<")
    s = re.sub(r"<!--.*?-->", " ", s, flags=re.S)
    s = s.replace("%%", "").replace("`", "'").replace("^", "ˆ").replace("~~", "~")
    s = _TAG_RE.sub("", s)
    s = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"[A-Za-z][\w+.-]*://\S*", "", s)
    s = re.sub(r"\[[ xX]\]", "", s)
    return s.replace("![", "[").replace("[[", "[").replace("]]", "]").replace("](", "] (")


def sanitize_line(text):
    """Reduce untrusted text to one inert line - it lands in notes the runner later parses.

    No `~~` survives: a struck timeline line means the user marked it wrong.
    No `^` survives, as it starts block ids and footnotes: a power is written with the look-alike `ˆ`.
    A `<` survives only before a space, where no reader takes it for a tag. `&lt;` would show as it is in Obsidian's editor.

    Runs to a fixed point - removing one pattern can splice the pieces of another together.
    """
    s = str(text)
    while (nxt := _strip_once(s)) != s:
        s = nxt
    return " ".join(re.sub(r"<=(?![=>])", "≤", s).replace("<", "< ").split())


def sanitize_block(text):
    lines = []
    for raw in str(text).splitlines():
        line = sanitize_line(raw)
        while line != (line := sanitize_line(line.lstrip("# \t"))):
            pass
        if line:
            lines.append(line)
    return "\n".join(lines)


def _unquote(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] == '"':
        return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m[1], m[1]), v[1:-1])
    if len(v) >= 2 and v[0] == v[-1] == "'":
        return v[1:-1].replace("''", "'")
    return v


def _quote(v):
    v = str(v)
    plain = _PLAIN_RE.match(v) and v == v.strip() and ": " not in v and " #" not in v and not v.endswith(":")
    if v == "" or plain:
        return v
    return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _split_inline(v):
    items, cur, q = [], "", ""
    for ch in v:
        if q:
            cur += ch
            if ch == q:
                q = ""
        elif ch in "\"'":
            q = ch
            cur += ch
        elif ch == ",":
            items.append(cur)
            cur = ""
        else:
            cur += ch
    items.append(cur)
    return [_unquote(i) for i in items if i.strip()]


def _is_blank(key, lines, above=()):
    """Whether a property says nothing: no value, no items and nobody waiting. A line below it counts, and a comment on either side."""
    value = lines[0].split(":", 1)[1].strip()
    return not above and (value in ("", '""', "''", "[]") or value == "0" and key.startswith("waiting_on_")) and not any(l.strip() for l in lines[1:])


class Note:
    """A note split into frontmatter entries and body lines; untouched parts render byte-identical."""

    def __init__(self, text):
        lines = text.split("\n")
        if not lines or lines[0].strip() != "---":
            raise ValueError("note has no frontmatter")
        try:
            end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
        except StopIteration:
            raise ValueError("frontmatter is not closed") from None
        self._fm = []  # [key, its line and those below it, the comment lines directly above it]
        for line in lines[1:end]:
            m = re.match(r"^([^\s#-][^:]*):(\s.*|)$", line)
            if m:
                self._fm.append([_unquote(m.group(1)), [line], self._take_comments()])
            elif self._fm and (not line.strip() or line[0] in " \t-#"):
                self._fm[-1][1].append(line)
            else:
                self._fm.append([None, [line], self._take_comments()])
        self._body = lines[end + 1:]

    def _take_comments(self):
        """Take the comment lines the last entry ends with: they belong to the entry that follows."""
        if not self._fm:
            return []
        own = self._fm[-1][1]
        n = next((n for n in range(len(own), 0, -1) if not own[n - 1].startswith("#")), 0)
        comments, own[n:] = own[n:], []
        if not own:
            self._fm.pop()
        return comments

    def _entry(self, key):
        return next((e for e in self._fm if e[0] == key), None)

    def has(self, key):
        return self._entry(key) is not None

    def get(self, key):
        """The value as one text, also where YAML lets it go on below the key: a list or a block keeps its lines, any other text is joined."""
        e = self._entry(key)
        if not e:
            return ""
        head, below = e[1][0].split(":", 1)[1].strip(), e[1][1:]
        if _BLOCK_RE.fullmatch(head):
            text = "\n".join(l.strip() for l in takewhile(lambda l: not l.strip() or l[0] in " \t", below)).strip()
            return re.sub(r"\n(\n*)", lambda m: m[1] or " ", text) if head[0] == ">" else text
        if head:  # what follows a blank line or a comment may be the body of a note whose frontmatter lost its last line
            below = takewhile(lambda l: l.strip() and l[0] in " \t" and l.lstrip()[0] != "#", below)
        below = [l.strip() for l in below if l.strip() and l.lstrip()[0] != "#"]
        if not head and below and below[0].startswith("-"):
            items = re.split(r"\n-", "\n" + "\n".join(below))[1:]
            return "\n".join(filter(None, (_unquote(i.replace("\n", " ")) for i in items)))
        text = " ".join(filter(None, [head, *below]))
        if re.fullmatch(r"\[[^\[\]]*\]", text):
            return "\n".join(_split_inline(text[1:-1]))
        return _unquote(text)

    def get_list(self, key):
        e = self._entry(key)
        if not e:
            return []
        head = e[1][0].split(":", 1)[1].strip()
        if head.startswith("["):
            return _split_inline(head.strip("[]"))
        if head:
            return [_unquote(head)]
        return [_unquote(l.strip()[1:]) for l in e[1][1:] if l.strip().startswith("-")]

    def _put(self, key, lines):
        """A blank value takes the key off, unless a comment belongs to it. A key that is blank already stays, as dropping it is no reason to write the note."""
        e = self._entry(key)
        if not e:
            self._fm += [] if _is_blank(key, lines) else [[key, lines, []]]
            return
        comments = [l for l in e[1][1:] if l.lstrip().startswith("#")]
        if _is_blank(key, lines):
            if _is_blank(key, [l for l in e[1] if l not in comments]):
                return
            if not comments and not e[2]:
                self._fm.remove(e)
                return
        e[1] = lines + comments

    def set(self, key, value):
        v = _quote(value)
        self._put(key, [f"{key}: {v}" if v else f"{key}:"])

    def set_list(self, key, items):
        if items:
            self._put(key, [f"{key}:"] + [f"  - {_quote(i)}" for i in items])
        else:
            self._put(key, [f"{key}: []"])

    def tidy(self, keys):
        """Put the given keys in that order and drop the blank ones.

        Any other entry stays where it is: before all of them, after all of them, or behind the one it follows.
        """
        end = max(i for i, e in enumerate(self._fm) if e[0] in keys) + 1
        groups = [[]]
        for e in self._fm[:end]:
            if e[0] not in keys:
                groups[-1].append(e)
            elif not _is_blank(*e):
                groups.append([e])
        ordered = sorted(groups[1:], key=lambda g: keys.index(g[0][0]))
        self._fm = groups[0] + [e for g in ordered for e in g] + self._fm[end:]

    def render(self):
        fm = []
        for _, lines, above in self._fm:
            if fm and fm[-1].startswith("#"):
                fm.append("")  # or the comment below the last key would pass to this one
            fm += above + lines
        return "\n".join(["---"] + fm + ["---"] + self._body)

    def _span(self, heading):
        start = next((i for i, l in enumerate(self._body) if l.strip() == f"## {heading}"), None)
        if start is None:
            return None
        end = next((i for i in range(start + 1, len(self._body)) if re.match(r"#{1,2} ", self._body[i])), len(self._body))
        return start, end

    def has_section(self, heading):
        return self._span(heading) is not None

    def section(self, heading):
        span = self._span(heading)
        return "\n".join(self._body[span[0] + 1:span[1]]) if span else ""

    def set_section(self, heading, content, before=None):
        text = content.strip("\n")
        new = [f"## {heading}"] + (text.split("\n") if text else []) + [""]
        span = self._span(heading) or (before and self._span(before) and (self._span(before)[0],) * 2)
        if span:
            self._body[span[0]:span[1]] = new
        else:
            while self._body and not self._body[-1].strip():
                self._body.pop()
            self._body += [""] + new

    def refs(self, labels):
        return set(REF_RE.findall(self.section(labels["timeline"])))

    def _timeline_blocks(self, labels):
        pre, blocks, cur = [], {}, None
        for line in self.section(labels["timeline"]).split("\n"):
            m = _DATE_BLOCK_RE.match(line)
            if m:
                cur = blocks.setdefault(m.group(1), [])
            elif cur is None:
                pre.append(line)
            elif line.strip():
                cur.append(line)
        return [l for l in pre if l.strip()], blocks

    def _write_timeline(self, labels, pre, blocks):
        out = list(pre)
        for date in sorted(blocks):
            if blocks[date]:
                out += ["", f"### {date}"] + blocks[date]
        self.set_section(labels["timeline"], "\n".join(out), before=labels["memo"])

    def add_timeline(self, labels, items, times):
        """items: (ISO time, line, ref). Lines whose ref is already present are skipped. Returns count added.

        times: {ref: ISO time} of lines already there. A line goes before the first one of its date known to be later; none is moved.
        """
        seen = self.refs(labels)
        pre, blocks = self._timeline_blocks(labels)
        times = dict(times)
        added = 0
        for time, line, ref in items:
            if ref in seen:
                continue
            seen.add(ref)
            times[ref] = time
            block = blocks.setdefault(time[:10], [])
            later = (i for i, l in enumerate(block) if any(times.get(r, "") > time for r in REF_RE.findall(l)))
            block.insert(next(later, len(block)), line)
            added += 1
        if added:
            self._write_timeline(labels, pre, blocks)
        return added

    def drop_kind_tags(self, labels):
        """Take off the `[kind]` earlier versions wrote before a timeline line; the line's ref still holds it."""
        old = self.section(labels["timeline"])
        new = _KIND_TAG_RE.sub(r"\1", old)
        if new != old:
            self.set_section(labels["timeline"], new)

    def remove_unit_lines(self, labels, unit):
        """Take a thread's lines off the timeline and return them."""
        pre, blocks = self._timeline_blocks(labels)
        removed = []
        for date, lines in blocks.items():
            keep = [l for l in lines if not any(r.split(" ")[0] == unit for r in REF_RE.findall(l))]
            removed += [l for l in lines if l not in keep]
            blocks[date] = keep
        if removed:
            self._write_timeline(labels, pre, blocks)
        return removed


def salvage(text):
    """What can still be read of a note whose frontmatter has lost its first or last line. Not for writing: the text stands in it twice."""
    text = re.sub(r"\A\s*---[^\n]*\n", "", text)
    return Note(f"---\n{text}\n---\n{text}")
