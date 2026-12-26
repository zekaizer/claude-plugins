import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from scratch import setUpModule
from tracker.state import State, parse_decisions, windows

KST = timezone(timedelta(hours=9))


def dt(day, hour=0):
    return datetime(2026, 12, day, hour, tzinfo=KST)


class WindowsTest(unittest.TestCase):
    def test_overlap_and_reads_past_the_newest_message(self):
        # A query that ends at the newest message leaves it out where the end is exclusive.
        w = windows(dt(8, 6), dt(9, 6), dt(9, 5), 6, 48, 21)
        self.assertEqual(w, [(dt(8, 0), dt(9, 6))])

    def test_first_run_backfills(self):
        w = windows(None, dt(9, 6), dt(9, 6), 6, 24 * 30, 3)
        self.assertEqual(w, [(dt(6, 6), dt(9, 6))])

    def test_long_gap_is_chunked_in_order(self):
        w = windows(dt(1, 6), dt(9, 6), dt(9, 6), 6, 48, 21)
        self.assertEqual(w[0][0], dt(1, 0))
        self.assertEqual(w[-1][1], dt(9, 6))
        self.assertTrue(all(b - a <= timedelta(hours=48) for a, b in w))
        self.assertTrue(all(w[i][1] == w[i + 1][0] for i in range(len(w) - 1)))

    def test_nothing_new_gives_no_window(self):
        self.assertEqual(windows(dt(9, 6), dt(9, 6), dt(8, 0), 6, 48, 21), [])


class DecisionsTest(unittest.TestCase):
    def test_ticked_boxes_by_proposal(self):
        a, b, c = "a" * 16, "b" * 16, "c" * 16
        text = f"- X\n  - [x] Approve ^p-{a}-y\n  - [ ] Reject ^p-{a}-n\n  - [ ] Approve ^p-{b}-y\n  - [X] Reject ^p-{b}-n\n"
        self.assertEqual(parse_decisions(text), {a: "y", b: "n"})
        self.assertEqual(parse_decisions(f"  - [x] Approve ^p-{c}-y\n  - [x] Reject ^p-{c}-n\n"), {c: "conflict"})


class StateTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "state.json"

    def test_save_and_reload(self):
        s = State(self.path)
        s.set_last_ok("iss-1", "mail", dt(9, 6))
        s.log_change(date(2026, 12, 9), "iss-1", "lines", "- x")
        s.save()
        r = State(self.path)
        self.assertEqual(r.last_ok("iss-1", "mail"), dt(9, 6))
        self.assertIsNone(r.last_ok("iss-1", "jira"))
        self.assertEqual(r.day(date(2026, 12, 9))["iss-1"]["lines"], ["- x"])

    def test_untold_news_moves_ahead_of_the_days_own_once(self):
        s, ninth, tenth = State(self.path), date(2026, 12, 9), date(2026, 12, 10)
        for day, item in ((ninth, "a"), (ninth, "b"), (tenth, "c")):
            s.log_change(day, "iss-1", "lines", item)
        s.log_untracked(ninth, {"unit": "mail:t9"})
        s.save()
        r = State(self.path)
        r.carry(tenth)
        r.carry(tenth)
        self.assertEqual(r.day(tenth), {"iss-1": {"lines": ["a", "b", "c"]}, "_untracked": [{"unit": "mail:t9"}]})
        self.assertEqual(r.day(ninth)["iss-1"]["lines"], ["a", "b"])

    def test_state_of_earlier_versions_has_nothing_untold(self):
        self.path.write_text('{"format": 1, "days": {"2026-12-09": {"iss-1": {"lines": ["a"]}, "_untracked": []}}}')
        s = State(self.path)
        s.carry(date(2026, 12, 10))
        self.assertEqual(s.day(date(2026, 12, 10)), {})


if __name__ == "__main__":
    unittest.main()
