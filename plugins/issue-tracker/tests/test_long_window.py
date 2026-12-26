import re
import unittest
from unittest import mock

from scratch import setUpModule
from test_run import NO_DISCOVERY, World, done, fact, refusing, track
from tracker.agent import Claude


class LongWindowTest(unittest.TestCase):
    """Discovery reads a window of many days in pieces, oldest first. On the 9th a first run has three: up to 11-30, 12-05 and now."""

    def setUp(self):
        self.w = World(pieces=True)

    def found(self, *issues, **more):
        return {**NO_DISCOVERY, "new_issues": list(issues), **more}

    def issue(self, title, unit, role="owner", impact="fault", **more):
        return {"title": title, "units": [f"mail:{unit}"], "messages": [f"m-{unit}"], "role": role, "impact": impact, "favored": False, **more}

    def moved(self, *units, verdict="known"):
        return [{"unit": f"mail:{u}", "about": "", "verdict": verdict} for u in units]

    def windows(self, start=0):
        return [tuple(p[k][5:16] for k in ("since", "until")) for c in self.w.calls("discover")[start:] for p in c["args"]["providers"][:1]]

    def stems(self):
        return sorted(p.stem for p in (self.w.vault / "Tracker" / "Issues").iterdir())

    def cap(self, n):
        cfg = self.w.home / "config.toml"
        cfg.write_text(cfg.read_text().replace("new_issue_cap = 1", f"new_issue_cap = {n}"))

    def settled(self):
        """Go past the first run."""
        self.w.run(9)
        return len(self.w.calls("discover"))

    def test_the_first_run_reads_two_weeks_in_pieces_oldest_first(self):
        w = self.w
        w.run(9)
        self.assertEqual(self.windows(), [("11-25T06:30", "11-30T06:30"), ("11-30T06:30", "12-05T06:30"), ("12-05T06:30", "12-09T06:30")])
        self.assertEqual([c["args"]["history_since"][5:16] for c in w.calls("discover")], ["11-16T06:30", "11-21T06:30", "11-25T06:30"])
        w.run(10)
        self.assertEqual(self.windows(3), [("12-09T00:30", "12-10T06:30")])

    def test_a_weekend_even_a_long_one_is_one_call(self):
        for friday, back in ((11, 14), (11, 15)):
            with self.subTest(back=back):
                self.w = World(pieces=True)
                self.w.run(friday)
                before = len(self.w.calls("discover"))
                self.w.run(back)
                self.assertEqual(self.windows(before), [("12-11T00:30", f"12-{back}T06:30")])

    def test_a_piece_that_fails_keeps_what_was_read_before_it(self):
        w = self.w
        w.issue(extra="threads:\n  - mail:t1\n")
        w.reply("discover", self.found(self.issue("Leak", "a")), "FAIL")
        w.run(9)
        self.assertEqual(self.windows(), [("11-25T06:30", "11-30T06:30")] + [("11-30T06:30", "12-05T06:30")] * 2)
        self.assertEqual(self.stems(), ["Leak", "SMMU"])
        self.assertIn("- The search for new issues failed.", w.daily(9))
        self.assertEqual(len(w.calls("track")), 2)
        w.reply("discover", NO_DISCOVERY)
        w.run(10)
        self.assertEqual(self.windows(3), [("11-30T00:30", "12-05T00:30"), ("12-05T00:30", "12-10T00:30"), ("12-10T00:30", "12-10T06:30")])
        self.assertNotIn("Not completed", w.daily(10))

    def test_a_run_that_read_one_piece_is_not_one_that_read_nothing(self):
        for answers, code in (((NO_DISCOVERY, "FAIL"), 0), (("FAIL",), 69)):
            with self.subTest(code=code):
                self.w = World(pieces=True)
                self.w.reply("discover", *answers)
                self.assertEqual(self.w.run(9, "--scheduled"), code)

    def test_a_window_does_not_grow_while_the_search_keeps_failing(self):
        w = self.w
        before = self.settled()
        w.reply("discover", "FAIL")
        for day in (10, 11, 14, 15, 16, 17):
            w.run(day)
        self.assertEqual(self.windows(before)[-1], ("12-09T00:30", "12-14T00:30"))
        w.reply("discover", NO_DISCOVERY)
        before = len(w.calls("discover"))
        w.run(18)
        self.assertEqual(self.windows(before), [("12-09T00:30", "12-14T00:30"), ("12-14T00:30", "12-18T06:30")])

    def test_later_pieces_know_what_the_earlier_ones_found(self):
        w = self.w
        self.cap(5)
        leak = "iss-20261209-01"
        w.reply("discover", self.found(self.issue("Leak", "a", summary="- pages leak")),
                self.found(link_hints=[{"unit": "mail:b", "issue": leak, "via": "judgment", "reason": "same leak"}], active_units=self.moved("b")),
                self.found(self.issue("Leak again", "b"), self.issue("Hang", "c")))
        w.run(9)
        calls = w.calls("discover")
        self.assertEqual(len(calls), 3)
        self.assertEqual([[(i["id"], i["title"], i["status"], i["threads"], i["current_state"]) for i in c["args"]["issues"]] for c in calls],
                         [[], [(leak, "Leak", "active", ["mail:a"], "- pages leak")], [(leak, "Leak", "active", ["mail:a", "mail:b"], "- pages leak")]])
        self.assertEqual(self.stems(), ["Hang", "Leak"])
        self.assertIn("threads:\n  - mail:a\n  - mail:b\n", w.note("Issues/Leak.md"))
        self.assertEqual(w.calls("track")[-1]["args"]["backfill_units"] and sorted(u for c in w.calls("track") for u in c["args"]["backfill_units"]), ["mail:a", "mail:b", "mail:c"])

    def test_the_daily_cap_picks_the_most_important_of_all_pieces(self):
        w = self.w
        w.reply("discover", self.found(self.issue("Old wish", "a", "asked", "progress")),
                self.found(link_hints=[{"unit": "mail:b", "issue": "iss-20261209-01", "via": "judgment", "reason": "same wish"}]),
                self.found(self.issue("Line stops", "c", "owner", "schedule")))
        w.run(9)
        self.assertEqual(self.stems(), ["Line stops"])
        self.assertIn("> - Seen but not tracked: Old wish\n", w.daily(9))
        self.assertEqual([list(k for k in d if k.startswith("iss-")) for d in w.state()["days"].values()], [["iss-20261209-02"]])
        self.assertEqual(list(w.state()["issues"]), ["iss-20261209-02"])
        w.reply("discover", self.found(self.issue("Old wish", "a", "asked", "progress")))
        w.run(10)
        self.assertEqual(self.stems(), ["Line stops", "Old wish"])

    def test_what_a_failed_piece_leaves_over_is_still_picked_from(self):
        w = self.w
        w.reply("discover", self.found(self.issue("Old wish", "a", "asked", "progress")), self.found(self.issue("Line stops", "c", "owner", "schedule")), "FAIL")
        w.run(9)
        self.assertEqual(self.stems(), ["Line stops"])
        self.assertIn("Seen but not tracked: Old wish\n", w.daily(9))

    def test_a_request_answered_in_a_later_piece_is_not_shown(self):
        w = self.w
        ask = lambda unit, title: {"unit": f"mail:{unit}", "message_id": f"m-{unit}", "title": title, "ts": "2026-11-28T10:00:00+09:00", "impact": "progress", "favored": False}
        w.reply("discover", self.found(requests=[ask("u1", "Kim wants the log"), ask("u2", "Lee wants a date"), ask("u3", "Han wants a build")]),
                self.found(requests=[done("mail:u1")]), self.found(self.issue("Build broken", "u3")))
        w.run(9)
        self.assertEqual([r["title"] for r in w.calls("discover")[-1]["args"]["open_requests"]], ["Lee wants a date", "Han wants a build"])
        self.assertNotIn("Kim wants", w.daily(9))
        self.assertIn("Lee wants a date", w.daily(9))
        self.assertNotIn("Han wants a build", w.daily(9))
        self.assertIn("[[Build broken]]", w.daily(9))

    def test_a_request_stays_when_the_issue_it_grew_into_is_over_the_cap(self):
        w = self.w
        w.reply("discover", self.found(requests=[{"unit": "mail:u3", "message_id": "m-u3", "title": "Han wants a build", "ts": "2026-11-28T10:00:00+09:00"}]),
                self.found(self.issue("Build broken", "u3", "asked", "progress")), self.found(self.issue("Line stops", "c", "owner", "schedule")))
        w.run(9)
        self.assertIn("Han wants a build", w.daily(9))

    def quiet(self, *replies):
        """SMMU had no news since the 1st; discovery answers these on the 28th, after a run on the 9th."""
        w = self.w
        w.issue(extra="threads:\n  - mail:t1\nopened: 2026-12-01\nlast_event: 2026-12-01\nwaiting_on_me: 0\n")
        w.reply("track", track(waiting_on_me=0))
        before = self.settled()
        w.reply("discover", *replies)
        w.run(28)
        self.assertEqual(len(w.calls("discover")) - before, 4)
        return re.search("status: (.*)", w.note("Issues/SMMU.md")).group(1)

    def test_what_moved_in_an_earlier_piece_is_not_closed_for_silence(self):
        self.assertEqual(self.quiet(NO_DISCOVERY), "closed")
        self.setUp()
        self.assertEqual(self.quiet(self.found(active_units=self.moved("t1")), NO_DISCOVERY), "active")

    def test_what_was_closed_for_silence_reopens_when_it_moved_in_an_earlier_piece(self):
        w = self.w
        w.issue(extra="id: iss-20261110-01\nthreads:\n  - mail:t1\nopened: 2026-11-10\nlast_event: 2026-11-10\n")
        w.reply("track", track(waiting_on_me=0))
        w.run(1)
        self.assertIn("status: closed", w.note("Issues/SMMU.md"))
        w.reply("discover", self.found(active_units=self.moved("t1")), NO_DISCOVERY)
        w.run(15)
        self.assertEqual(self.windows(3), [("12-01T00:30", "12-06T00:30"), ("12-06T00:30", "12-11T00:30"), ("12-11T00:30", "12-15T06:30")])
        self.assertIn("status: active", w.note("Issues/SMMU.md"))

    def test_a_source_not_read_to_the_end_in_one_piece_is_read_again_from_there(self):
        w = self.w
        cut = {**NO_DISCOVERY, "covered": []}
        w.reply("discover", NO_DISCOVERY, cut, cut, self.found(self.issue("Leak", "a")))
        w.run(9)
        self.assertEqual(self.windows(), [("11-25T06:30", "11-30T06:30")] + [("11-30T06:30", "12-05T06:30")] * 2 + [("12-05T06:30", "12-09T06:30")])
        self.assertEqual(self.stems(), ["Leak"])
        self.assertEqual(w.daily(9).count("Not all new messages could be read"), 1)
        w.run(10)
        self.assertEqual(self.windows(4)[0], ("11-30T00:30", "12-05T00:30"))

    def test_a_source_goes_on_while_another_is_held_back(self):
        w = self.w
        cfg = w.home / "config.toml"
        cfg.write_text(cfg.read_text() + '[[providers]]\nname = "chat"\nguide = "guides/mail.md"\ntools = ["mcp__chat__search"]\n')
        w.reply("check", {"providers": [{"name": n, "reachable": True, "fresh_until": "2030-01-01T00:00:00+09:00"} for n in ("mail", "chat")]})
        both = {**NO_DISCOVERY, "covered": ["mail", "chat"]}
        w.reply("discover", NO_DISCOVERY, NO_DISCOVERY, both)
        w.run(9)
        before = len(w.calls("discover"))
        w.run(10)
        self.assertEqual([[(p["name"], p["since"][5:10], p["until"][5:10]) for p in c["args"]["providers"]] for c in w.calls("discover")[before:]],
                         [[("mail", "12-09", "12-10"), ("chat", "11-26", "12-01")], [("chat", "12-01", "12-06")], [("chat", "12-06", "12-10")]])

    def test_a_note_that_could_not_be_written_holds_the_window_back(self):
        w = self.w
        w.reply("discover", NO_DISCOVERY, self.found(self.issue("Leak", "a")), NO_DISCOVERY)
        with refusing("Issues/"):
            w.run(9)
        self.assertEqual((len(w.calls("discover")), self.stems()), (3, []))
        w.reply("discover", self.found(self.issue("Leak", "a")), NO_DISCOVERY)
        w.run(10)
        self.assertEqual(self.windows(3)[0], ("11-26T06:30", "12-01T06:30"))
        self.assertEqual(self.stems(), ["Leak"])

    def test_each_piece_is_asked_again_for_what_it_left_out(self):
        w = self.w
        w.reply("discover", self.found(active_units=self.moved("a", verdict="new")), self.found(self.issue("Leak", "a")), NO_DISCOVERY)
        w.run(9)
        self.assertEqual([c["args"].get("unreported") for c in w.calls("discover")], [None, ["mail:a"], None, None])
        self.assertEqual(self.windows()[:2], [("11-25T06:30", "11-30T06:30")] * 2)
        self.assertEqual(self.stems(), ["Leak"])

    def test_a_run_that_dies_between_two_pieces_leaves_notes_and_state_in_step(self):
        w = self.w
        w.issue(extra="threads:\n  - mail:t1\n")
        w.reply("track", track([fact("m1")], close={"met": True, "reason": "fixed"}), track())
        before = self.settled()
        self.assertIn("status: closed", w.note("Issues/SMMU.md"))
        w.reply("discover", self.found(self.issue("Leak", "a"), reopen=[{"issue": "iss-20261209-01", "reason": "it is back"}]), "FAIL")
        real, calls = Claude.call, []

        def call(claude, task, *args):
            calls.append(task)
            if calls.count("discover") == 2:
                raise KeyboardInterrupt
            return real(claude, task, *args)
        with mock.patch.object(Claude, "call", call), self.assertRaises(KeyboardInterrupt):
            w.run(21)
        self.assertIn("status: active", w.note("Issues/SMMU.md"))
        w.reply("discover", NO_DISCOVERY)
        before = len(w.calls("discover"))
        w.run(22)
        self.assertEqual(self.windows(before)[0], ("12-09T00:30", "12-14T00:30"))
        self.assertIn("(reopened)", w.daily(22))
        self.assertIn("it is back", w.daily(22))
        self.assertFalse(w.state()["issues"]["iss-20261209-01"].get("keep_open"))
        self.assertEqual(w.calls("track")[-1]["args"]["issue"]["id"], "iss-20261209-01")
