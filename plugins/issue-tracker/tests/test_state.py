import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from tracker.state import State, parse_decisions, proposal_id, render_proposal, weekdays_between, windows

KST = timezone(timedelta(hours=9))
LABELS = {"approve": "Approve", "reject": "Reject", "pending": "pending"}


def dt(day, hour=0):
    return datetime(2026, 12, day, hour, tzinfo=KST)


class WindowsTest(unittest.TestCase):
    def test_overlap_and_fresh_until_bound(self):
        w = windows(dt(8, 6), dt(9, 6), dt(9, 5), 6, 48, 21)
        self.assertEqual(w, [(dt(8, 0), dt(9, 5))])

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


class WeekdaysTest(unittest.TestCase):
    def test_weekend_is_not_counted(self):
        self.assertEqual(weekdays_between(date(2026, 12, 4), date(2026, 12, 7)), 1)
        self.assertEqual(weekdays_between(date(2026, 12, 7), date(2026, 12, 11)), 4)


class ProposalTextTest(unittest.TestCase):
    def test_id_is_stable_and_key_dependent(self):
        self.assertEqual(proposal_id("link", "iss-1", "mail:t"), proposal_id("link", "iss-1", "mail:t"))
        self.assertNotEqual(proposal_id("link", "iss-1", "mail:t"), proposal_id("unlink", "iss-1", "mail:t"))
        self.assertRegex(proposal_id("link", "iss-1", "mail:t"), r"^[0-9a-f]{16}$")

    def test_render_then_parse_round_trip(self):
        pid = proposal_id("link", "iss-1", "mail:t")
        text = "\n".join(render_proposal({"id": pid, "text": "Link X", "state": "open"}, LABELS))
        self.assertEqual(parse_decisions(text), {})
        self.assertEqual(parse_decisions(text.replace(f"[ ] Approve ^p-{pid}-y", f"[x] Approve ^p-{pid}-y")), {pid: "y"})
        both = text.replace("[ ]", "[x]")
        self.assertEqual(parse_decisions(both), {pid: "conflict"})

    def test_accepted_but_unapplied_shows_no_boxes(self):
        lines = render_proposal({"id": "a" * 16, "text": "Link X", "state": "accepted"}, LABELS)
        self.assertEqual(len(lines), 1)
        self.assertIn("pending", lines[0])


class StateTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "state.json"

    def test_open_dedupes_and_rejection_suppresses(self):
        s = State(self.path)
        pid = s.propose("link", "iss-1", "mail:t", "Link X", date(2026, 12, 9))
        self.assertIsNone(s.propose("link", "iss-1", "mail:t", "Link X again", date(2026, 12, 10)))
        s.decide(pid, "n")
        self.assertIsNone(s.propose("link", "iss-1", "mail:t", "Link X", date(2026, 12, 11)))
        self.assertEqual(s.proposals[pid]["state"], "rejected")

    def test_first_decision_wins(self):
        s = State(self.path)
        pid = s.propose("close", "iss-1", "", "Close", date(2026, 12, 9))
        s.decide(pid, "y")
        s.decide(pid, "n")
        self.assertEqual(s.proposals[pid]["state"], "accepted")
        self.assertEqual([p["id"] for p in s.unapplied()], [pid])
        s.mark_applied(pid)
        self.assertEqual(s.unapplied(), [])
        self.assertEqual(s.propose("close", "iss-1", "", "Close", date(2026, 12, 20)), pid)

    def test_rejection_is_handed_to_the_runner_once(self):
        s = State(self.path)
        pid = s.propose("candidate", "iss-2", "", "New", date(2026, 12, 9))
        s.decide(pid, "n")
        self.assertEqual([p["id"] for p in s.unapplied()], [pid])
        s.mark_applied(pid)
        self.assertEqual(s.unapplied(), [])

    def test_expiry_counts_weekdays_and_allows_reproposal(self):
        s = State(self.path)
        pid = s.propose("close", "iss-1", "", "Close", date(2026, 12, 4))
        s.expire(date(2026, 12, 7), ttl_days=3)
        self.assertEqual(s.proposals[pid]["state"], "open")
        s.expire(date(2026, 12, 9), ttl_days=3)
        self.assertEqual(s.proposals[pid]["state"], "expired")
        self.assertEqual(s.propose("close", "iss-1", "", "Close", date(2026, 12, 10)), pid)

    def test_save_and_reload(self):
        s = State(self.path)
        s.set_last_ok("iss-1", "mail", dt(9, 6))
        s.log_change(date(2026, 12, 9), "iss-1", "lines", "- x")
        s.save()
        r = State(self.path)
        self.assertEqual(r.last_ok("iss-1", "mail"), dt(9, 6))
        self.assertIsNone(r.last_ok("iss-1", "jira"))
        self.assertEqual(r.day(date(2026, 12, 9))["iss-1"]["lines"], ["- x"])


if __name__ == "__main__":
    unittest.main()
