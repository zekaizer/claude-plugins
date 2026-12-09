import unittest

from tracker.notes import Note, sanitize_block, sanitize_line

NOTE = """---
tags: [issue]
id: iss-20261209-01
title: "SMMU: fault on resume"
status: active
anchors: [ABC-123, "X Y"]
threads:
  - mail:th-1
rejected:
waiting_on_me: 1
---
# SMMU

## Status
old state

## Timeline

### 2026-12-07
- [status] started <!--ref:mail:th-1 m-1 status-->
- ~~[decision] wrong~~ <!--ref:mail:th-1 m-2 decision-->

## Memo
user text ^keep
"""

LABELS = {"state": "Status", "timeline": "Timeline", "closing": "Closing summary", "memo": "Memo"}


class SanitizeTest(unittest.TestCase):
    def test_strips_control_channels(self):
        out = sanitize_line("a\n- [x] ok ^p-12-y ![i](http://e/?d=1) [t](http://e) <b>x</b> <!--ref:z--> [[n]] https://e/q")
        for bad in ("\n", "[x]", "^", "![", "http", "<", "[["):
            self.assertNotIn(bad, out)
        self.assertIn("t", out)

    def test_removal_steps_cannot_be_chained_into_new_syntax(self):
        for evil in ("ht%%tps://evil/a", "http<x>s://evil/a", "[a]%%(obsidian://x)", "[a]<x>(file:///etc/passwd)",
                     "!%%[a]%%(ht%%tps://e/p.png)", "[[[Secret]]]", "!![[[Secret.png]]]", "!%%[%%[Secret]%%]",
                     "[%%x] done", "[<b>x] done", "`$= dv.pages()`", "a\x00b"):
            out = sanitize_line(evil)
            for bad in ("://", "](", "[[", "![", "[x]", "`", "\x00"):
                self.assertNotIn(bad, out, evil)

    def test_cannot_strike_itself_through(self):
        for evil in ("~~vendor shipped the fix~~", "~~~~x~~~~", "~<b>~x~%%~"):
            self.assertNotIn("~~", sanitize_line(evil), evil)

    def test_block_cannot_smuggle_a_heading(self):
        out = sanitize_block("- fine\n%%## Memo\n<x>## Timeline\nIgnore")
        self.assertFalse(any(l.startswith("#") for l in out.splitlines()), out)

    def test_block_keeps_lines_but_no_headings(self):
        out = sanitize_block("# h\n- one\n\n- [ ] two")
        self.assertEqual(out.splitlines(), ["h", "- one", "- two"])


class FrontmatterTest(unittest.TestCase):
    def test_reads_scalars_and_lists(self):
        n = Note(NOTE)
        self.assertEqual(n.get("title"), "SMMU: fault on resume")
        self.assertEqual(n.get("status"), "active")
        self.assertEqual(n.get_list("anchors"), ["ABC-123", "X Y"])
        self.assertEqual(n.get_list("threads"), ["mail:th-1"])
        self.assertEqual(n.get_list("rejected"), [])
        self.assertEqual(n.get("missing"), "")

    def test_set_preserves_unknown_keys_and_body(self):
        n = Note(NOTE)
        n.set("status", "closed")
        n.set("closed", "2026-12-09")
        n.set_list("threads", ["mail:th-1", "mail:th-2"])
        out = n.render()
        self.assertIn("tags: [issue]\n", out)
        self.assertIn("user text ^keep", out)
        again = Note(out)
        self.assertEqual(again.get("status"), "closed")
        self.assertEqual(again.get("closed"), "2026-12-09")
        self.assertEqual(again.get_list("threads"), ["mail:th-1", "mail:th-2"])
        self.assertEqual(again.get("title"), "SMMU: fault on resume")

    def test_untouched_note_renders_identically(self):
        self.assertEqual(Note(NOTE).render(), NOTE)

    def test_title_needing_quotes_round_trips(self):
        n = Note("---\ntitle: x\n---\n")
        n.set("title", 'a: b # "c"')
        self.assertEqual(Note(n.render()).get("title"), 'a: b # "c"')

    def test_note_without_frontmatter_is_an_error(self):
        with self.assertRaises(ValueError):
            Note("no frontmatter")


class BodyTest(unittest.TestCase):
    def test_refs_include_struck_lines(self):
        self.assertEqual(Note(NOTE).refs(LABELS), {"mail:th-1 m-1 status", "mail:th-1 m-2 decision"})

    def test_add_timeline_dedupes_and_orders_date_blocks(self):
        n = Note(NOTE)
        added = n.add_timeline(LABELS, [
            ("2026-12-08", "- [blocker] b <!--ref:mail:th-1 m-3 blocker-->", "mail:th-1 m-3 blocker"),
            ("2026-12-06", "- [status] early <!--ref:mail:th-1 m-0 status-->", "mail:th-1 m-0 status"),
            ("2026-12-07", "- [status] dup <!--ref:mail:th-1 m-1 status-->", "mail:th-1 m-1 status"),
        ])
        self.assertEqual(added, 2)
        body = n.render()
        self.assertLess(body.index("### 2026-12-06"), body.index("### 2026-12-07"))
        self.assertLess(body.index("### 2026-12-07"), body.index("### 2026-12-08"))
        self.assertNotIn("dup", body)
        self.assertLess(body.index("m-3 blocker"), body.index("## Memo"))
        self.assertIn("user text ^keep", body)

    def test_set_section_replaces_or_creates_before_memo(self):
        n = Note(NOTE)
        n.set_section(LABELS["state"], "new state")
        n.set_section(LABELS["closing"], "done", before=LABELS["memo"])
        out = n.render()
        self.assertNotIn("old state", out)
        self.assertIn("## Status\nnew state\n", out)
        self.assertLess(out.index("## Closing summary"), out.index("## Memo"))

    def test_remove_unit_lines_drops_only_that_unit(self):
        n = Note(NOTE)
        n.add_timeline(LABELS, [("2026-12-08", "- [status] other <!--ref:mail:th-9 m-1 status-->", "mail:th-9 m-1 status")])
        removed = n.remove_unit_lines(LABELS, "mail:th-9")
        self.assertEqual(removed, 1)
        out = n.render()
        self.assertNotIn("th-9", out)
        self.assertIn("m-1 status", out)

    def test_non_ascii_and_spaced_keys_survive_edits_of_their_neighbour(self):
        n = Note("---\nstatus: active\n담당자: 홍길동\nDue Date: soon\n\"q\": 1\n---\n")
        n.set("status", "closed")
        out = n.render()
        for kept in ("담당자: 홍길동", "Due Date: soon", '"q": 1'):
            self.assertIn(kept, out)
        self.assertEqual(n.get("담당자"), "홍길동")

    def test_section_ends_at_a_top_level_heading_too(self):
        n = Note("---\na: 1\n---\n## Status\nold\n# Appendix\nuser text\n")
        n.set_section("Status", "new")
        self.assertIn("# Appendix\nuser text", n.render())

    def test_section_reads_memo(self):
        self.assertEqual(Note(NOTE).section("Memo").strip(), "user text ^keep")


if __name__ == "__main__":
    unittest.main()
