import time
import unittest

from tracker.notes import REF_RE, Note, salvage, sanitize_block, sanitize_line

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
                     "[%%x] done", "[<b>x] done", "`$= dv.pages()`", "a\x00b", "[\u00a0] done"):
            out = sanitize_line(evil)
            for bad in ("://", "](", "[[", "![", "[x]", "[ ]", "`", "\x00"):
                self.assertNotIn(bad, out, evil)

    def test_numbers_and_comparisons_keep_their_meaning(self):
        for text, want in (
                ("BER 10^-12 달성", "BER 10ˆ-12 달성"), ("2^10개", "2ˆ10개"), ("크기는 2^n-1", "크기는 2ˆn-1"),
                ("지연 <5ms, 처리량 >10GB/s 확인", "지연 < 5ms, 처리량 >10GB/s 확인"),
                ("온도 < 85도이고 전압 > 0.9V이면 통과", "온도 < 85도이고 전압 > 0.9V이면 통과"),
                ("지연<목표,처리량>기준", "지연< 목표,처리량>기준"), ("I<Imax and V>Vmin", "I< Imax and V>Vmin"),
                ("if a<b && c>=d", "if a< b && c>=d"), ("p99 <= 5 ms, x<=3", "p99 ≤ 5 ms, x≤3"), ("A <=> B <- C", "A < => B < - C"),
                ("drops <-3dB>", "drops < -3dB>"), ("x <", "x <")):
            self.assertEqual(sanitize_line(text), want)
            self.assertEqual(sanitize_line(want), want)

    def test_markup_is_taken_out_whole(self):
        for text in ("a <b>x</b> c", "a <br/>x c", "a <B >x c", 'a <a href="u">x c', "a <img src = u onerror=f()>x c", "a <!doctype html>x c",
                     "a <?php f() ?>x c", "a <!-- n -->x c", "a <kim@x.com>x c", "a <https://e/q?d=1>x c", "a <@U02>x c", "a <x-y:z>x c"):
            self.assertEqual(sanitize_line(text).replace(" ", ""), "axc", text)

    def test_what_is_left_of_markup_is_inert(self):
        """No reader takes a `<` before a space for a tag, a comment or an autolink."""
        for evil in ("<scr<b>ipt>x", "<<b>script>x", "<<<b>b>b onclick=f()>x", "<b disabled>x", "<b\nonclick=f()>x", "<img src=x onerror=f()",
                     "<<!-- -->!--ref:mail:t1 m1 status-->", "<!<b>--ref:mail:t1 m1 status-->", "<!-%%-ref:mail:t1 m1 status-->", "<!--ref:x",
                     "&lt;!--ref:mail:t1 m1 status-->", "&l%%t;script>x", "&lt;b onclick>x", "5<b.x@e>", "<5@e.com>", "<=obsidian:/open>", "<7:/x>",
                     "<b\u00a0x>y", "</", "<!", "<?", "a<", "<~~b>x", "<`b`>x", "<[ ]b>x", "<[t](u)b>x"):
            for out in (sanitize_line(evil), sanitize_block(evil), sanitize_line(sanitize_line(evil))):
                self.assertNotRegex(out, r"<\S", evil)
                self.assertNotIn("&lt;", out, evil)
                self.assertFalse(REF_RE.search(out), evil)

    def test_no_block_id_or_footnote_is_formed(self):
        """Obsidian takes `^id` at the end of a line for a block id, `^[x]` and `[^x]` for footnotes."""
        for evil in ("done ^abc", "done ^10", "^10", "2^10", "x^p-0123456789abcdef-y", "a %%^%%b", "a <b>^</b>b", "k@e.co^abc", "a^[note]", "a[^1]"):
            for out in (sanitize_line(evil), sanitize_block(evil)):
                self.assertNotIn("^", out, evil)

    def test_half_an_emoji_goes_and_a_whole_one_stays(self):
        """A mail cut in the middle of an emoji leaves a lone surrogate, which no file takes."""
        for text, want in (("Boot \ud83d hang", "Boot hang"), ("hang\ude00!", "hang!"), ("\ud83d", ""), ("done 😀", "done 😀"), ("<\ud83db>x", "x")):
            self.assertEqual(sanitize_line(text), want)
            self.assertEqual(sanitize_block(text), want)

    def test_a_long_run_of_open_tags_is_quick(self):
        start = time.monotonic()
        for evil in ("<a " * 3000, "<a" + " " * 9000, "<a " + "=" * 9000, "<" * 9000, "<a@" * 3000, "<" + "a@" * 5000):
            sanitize_line(evil)
        self.assertLess(time.monotonic() - start, 5)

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

    def test_a_value_over_several_lines_is_one_text(self):
        for name, value, want in (
            ("list", "\n  - patch merged\n  - 'seen on the board: twice'", "patch merged\nseen on the board: twice"),
            ("list at the margin", "\n- patch merged\n\n# ask Kim\n- verified\n  on the board", "patch merged\nverified on the board"),
            ("list on one line", " [patch merged, \"a, b\"]", "patch merged\na, b"),
            ("empty list", " []", ""),
            ("empty items", "\n  -\n  - ", ""),
            ("block", " |-\n  patch merged\n\n    # 3 of 3 boards\n  verified", "patch merged\n\n# 3 of 3 boards\nverified"),
            ("block with an indent", " |2+\n  patch merged\n", "patch merged"),
            ("folded", " >-\n  patch merged\n  and verified\n\n  no crash", "patch merged and verified\nno crash"),
            ("block without a line", " |-", ""),
            ("text going on below", " patch merged\n  and verified", "patch merged and verified"),
            ("text below its key", "\n  patch merged\n  and verified", "patch merged and verified"),
            ("quoted", " \"patch: merged\n  and \\\"verified\\\"\"", "patch: merged and \"verified\""),
            ("quoted with a line break in it", ' "patch merged\\nC:\\\\new"', "patch merged\nC:\\new"),
            ("one line", " | is no block", "| is no block"),
            ("brackets that are no list", " [BSP] boots [v2]", "[BSP] boots [v2]"),
            ("a link", " [[Other]]", "[[Other]]"),
            ("a comment below", " merged\n  # ask Kim\n  # or Lee", "merged"),
        ):
            with self.subTest(name):
                text = f"---\nid: a\nexit_criteria:{value}\nstatus: active\n---\nbody\n"
                n = Note(text)
                self.assertEqual(n.get("exit_criteria"), want)
                self.assertEqual((n.get("id"), n.get("status")), ("a", "active"))
                self.assertEqual(n.render(), text)
                n.set("exit_criteria", "done")
                self.assertEqual(n.get("exit_criteria"), "done")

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

    def test_a_value_that_says_nothing_is_not_written(self):
        n = Note("---\ntitle: x\nclosed:\nanchors: []\nwaiting_on_others: 0\n---\n")
        before = n.render()
        for key in ("closed", "due", "waiting_on_me", "waiting_on_others"):
            n.set(key, "")
        for key in ("waiting_on_me", "waiting_on_others"):
            n.set(key, 0)
        for key in ("anchors", "threads"):
            n.set_list(key, [])
        self.assertEqual(n.render(), before)
        for text in ("0", "[]"):
            n.set("title", text)
            n.tidy(("title",))
            self.assertEqual(n.get("title"), text)

    def test_clearing_takes_the_key_with_its_items_off(self):
        n = Note("---\nstatus: active\nexit_criteria:\n  - patch merged\nthreads:\n  - mail:t1\nwaiting_on_me: 2\nmine: 1\n---\n")
        n.set("exit_criteria", "")
        n.set_list("threads", [])
        n.set("waiting_on_me", 0)
        self.assertEqual(n.render(), "---\nstatus: active\nmine: 1\n---\n")

    def test_tidy_orders_the_given_keys_and_drops_the_empty_ones(self):
        n = Note("---\nfirst: 1\n\nid: a\nunder id: 2\ndue: \"\"\nunder due: 3\nrejected: []\nthreads:\n  - t\nmine:\ntitle: x\nlast: 4\n---\nbody\n")
        n.tidy(("title", "due", "threads", "rejected", "id"))
        self.assertEqual(n.render(), "---\nfirst: 1\n\ntitle: x\nthreads:\n  - t\nmine:\nid: a\nunder id: 2\nunder due: 3\nlast: 4\n---\nbody\n")

    def test_tidy_keeps_what_the_user_wrote_above_or_under_an_empty_key(self):
        n = Note("---\n# ask Kim\ndue:\nblocked_since:\n  # no\nexit_criteria:\n  - merged\nid:\n\n---\n")
        n.tidy(("due", "blocked_since", "exit_criteria", "id"))
        self.assertEqual(n.render(), "---\n# ask Kim\ndue:\nblocked_since:\n  # no\nexit_criteria:\n  - merged\n---\n")

    def test_a_comment_moves_with_the_key_below_it(self):
        n = Note("---\n# mine\n# since May\nid: a\nbudget: 3\n# from the contract\ndue: 2026-12-20\n# what it is\ntitle: x\n# until then\nlast: 4\n---\nbody\n")
        n.tidy(("title", "due", "id"))
        want = "---\n# what it is\ntitle: x\n# from the contract\ndue: 2026-12-20\n# mine\n# since May\nid: a\nbudget: 3\n# until then\nlast: 4\n---\nbody\n"
        self.assertEqual(n.render(), want)
        n = Note(want)
        n.tidy(("title", "due", "id"))
        self.assertEqual(n.render(), want)

    def test_a_comment_outlives_what_is_written_to_its_key(self):
        text = "---\n# mine\nwaiting_on_me: 1\n  # Monday call\n# both\nthreads:\n  # vendor\n  - mail:t1\n# end\n---\n"
        n = Note(text)
        n.set("waiting_on_me", 2)
        n.set_list("threads", ["mail:t1", "mail:t2"])
        self.assertEqual(n.render(), "---\n# mine\nwaiting_on_me: 2\n  # Monday call\n# both\nthreads:\n  - mail:t1\n  - mail:t2\n  # vendor\n# end\n---\n")
        n.set("waiting_on_me", 0)
        n.set_list("threads", [])
        self.assertEqual(n.render(), "---\n# mine\nwaiting_on_me: 0\n  # Monday call\n# both\nthreads: []\n  # vendor\n# end\n---\n")
        self.assertEqual((n.get("waiting_on_me"), n.get_list("threads")), ("0", []))

    def test_a_comment_under_the_last_key_does_not_pass_to_a_key_added_later(self):
        n = Note("---\nid: a\ndue: 2026-12-20\n# from the contract\n---\n")
        for keys in (("due", "next_due", "id"), ("next_due", "due", "id")):
            n.set("next_due", "2026-12-18")
            n.tidy(keys)
            n = Note(n.render())
        self.assertEqual(n.render(), "---\nnext_due: 2026-12-18\ndue: 2026-12-20\n# from the contract\n\nid: a\n---\n")

    def test_comments_and_odd_lines_render_as_they_were(self):
        for front in ("# a\n\n# b\nid: 1", "id: 1\n# a\nodd line\n# b\nother line\n# c", "# only", "id: 1\n\n# a\n\ndue:\n# b\n\n# c\nx: 1\n#", ""):
            text = f"---\n{front}\n---\nbody\n"
            self.assertEqual(Note(text).render(), text)

    def test_a_note_with_half_a_frontmatter_can_still_be_read(self):
        for name, text in (("no last line", NOTE.replace("---\n# SMMU", "# SMMU")), ("no first line", NOTE.removeprefix("---\n")),
                           ("a line above", "\ufeff" + NOTE), ("blank above", "\n" + NOTE.replace("---\n# SMMU", "# SMMU"))):
            with self.subTest(name):
                with self.assertRaises(ValueError):
                    Note(text)
                n = salvage(text)
                self.assertEqual((n.get("id"), n.get_list("threads"), n.get_list("anchors")), ("iss-20261209-01", ["mail:th-1"], ["ABC-123", "X Y"]))
                self.assertEqual((n.section("Status").strip(), len(n.refs(LABELS))), ("old state", 2))
        self.assertEqual(salvage("---\nstatus: active\nid: iss-20261209-01\n# SMMU\n\n- waiting\n  - for Kim\n").get("id"), "iss-20261209-01")
        self.assertEqual((salvage("").get("id"), salvage("my own words").get_list("threads")), ("", []))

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
        ], {})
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
        n.add_timeline(LABELS, [("2026-12-08", "- [status] other <!--ref:mail:th-9 m-1 status-->", "mail:th-9 m-1 status")], {})
        removed = n.remove_unit_lines(LABELS, "mail:th-9")
        self.assertEqual(removed, ["- [status] other <!--ref:mail:th-9 m-1 status-->"])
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
