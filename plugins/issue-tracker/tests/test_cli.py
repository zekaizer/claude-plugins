import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from scratch import setUpModule
from tracker.cli import main, unit_files
from tracker.config import DEFAULTS


class CliTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp()) / "data"

    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main(["--home", str(self.home), *args])
        return code, out.getvalue()

    def test_install_copies_a_runnable_runner_and_keeps_existing_config(self):
        self.assertEqual(self.cli("install")[0], 0)
        self.assertTrue((self.home / "issue_tracker.py").exists())
        self.assertTrue((self.home / "tracker" / "prompts" / "track.md").exists())
        (self.home / "config.toml").write_text("# mine\n")
        self.cli("install")
        self.assertEqual((self.home / "config.toml").read_text(), "# mine\n")

    def test_the_data_directory_is_closed_to_other_accounts(self):
        """It holds tokens and what messages say. The user may have it from an earlier version, open."""
        self.home.mkdir(parents=True, mode=0o755)
        for _ in range(2):
            self.cli("install")
            self.assertEqual(self.home.stat().st_mode & 0o777, 0o700)

    def test_unconfigured_run_says_what_to_do(self):
        self.cli("install")
        code, out = self.cli("run")
        self.assertEqual(code, 2)
        self.assertIn("vault.path", out)
        self.assertIn("/issue-tracker:setup", out)

    def test_doctor_reports_each_problem_with_a_fix(self):
        self.cli("install")
        code, out = self.cli("doctor")
        self.assertEqual(code, 1)
        self.assertIn("FAIL config", out)
        self.assertIn("->", out)

    def test_timer_units_carry_schedule_timezone_and_path(self):
        cfg = json.loads(json.dumps(DEFAULTS))
        cfg["schedule"] = {"days": ["mon", "fri"], "time": "07:15"}
        units = unit_files(Path("/data"), cfg)
        self.assertIn("OnCalendar=Mon,Fri *-*-* 07:15:00 Asia/Seoul", units["issue-tracker.timer"])
        self.assertIn("Persistent=true", units["issue-tracker.timer"])
        self.assertIn("/data/issue_tracker.py --home /data run --scheduled\n", units["issue-tracker.service"])
        self.assertIn('Environment="PATH=', units["issue-tracker.service"])

    def test_the_service_is_started_again_when_a_run_fails_but_not_for_ever(self):
        unit, service = unit_files(Path("/data"), DEFAULTS)["issue-tracker.service"].split("[Service]")
        self.assertIn("\nStartLimitBurst=4\nStartLimitIntervalSec=43200\n", unit)
        self.assertIn("\nRestart=on-failure\nRestartSec=900\n", service)


if __name__ == "__main__":
    unittest.main()
