import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scratch import setUpModule
from tracker.agent import AgentError, Claude, builtin_tools
from tracker.config import DEFAULTS, load
from tracker.vault import AgentVault, DirVault, VaultError

FAKE = str(Path(__file__).parent / "fake" / "claude")


def make_cfg(**over):
    cfg = json.loads(json.dumps(DEFAULTS))
    cfg["claude"]["bin"] = FAKE
    cfg.update(over)
    return cfg


def hanging():
    """The scripted answer HANG stands for a call that ran into its timeout."""
    real = subprocess.run

    def run(cmd, **kw):
        p = real(cmd, **kw)
        if p.stdout == "HANG":
            raise subprocess.TimeoutExpired(cmd, kw["timeout"])
        return p
    return mock.patch("tracker.agent.subprocess.run", run)


class FakeDir:
    def __init__(self):
        self.dir = Path(tempfile.mkdtemp())
        os.environ["FAKE_CLAUDE_DIR"] = str(self.dir)

    def reply(self, task, *responses):
        (self.dir / f"{task}.json").write_text(json.dumps(list(responses)))

    def calls(self):
        f = self.dir / "calls.jsonl"
        return [json.loads(l) for l in f.read_text().splitlines()] if f.exists() else []


class ClaudeTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeDir()
        self.claude = Claude(make_cfg(), self.fake.dir, lambda m: None)

    def test_builtin_tools_come_from_allow_rules(self):
        self.assertEqual(builtin_tools(["Bash(jira issue view:*)", "mcp__a__b", "Skill(x)", "Read(//v/**)"]), ["Bash", "Read", "Skill"])
        self.assertEqual(builtin_tools(["mcp__a__b"]), [])

    def test_call_pins_permissions_and_returns_structured_output(self):
        self.fake.reply("check", {"ok": 1})
        out = self.claude.call("check", {"a": "한글"}, {"type": "object"}, ["Bash(mail:*)", "mcp__m__search"])
        self.assertEqual(out, {"ok": 1})
        call = self.fake.calls()[0]
        argv = call["argv"]
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "dontAsk")
        self.assertEqual(argv[argv.index("--tools") + 1], "Bash")
        self.assertIn("mcp__m__search", argv)
        self.assertEqual(call["args"], {"a": "한글"})

    def test_fallback_models_are_passed_in_order(self):
        self.fake.reply("summary", {"ok": 1})
        self.claude.call("summary", {}, {"type": "object"})
        self.assertNotIn("--fallback-model", self.fake.calls()[0]["argv"])
        cfg = make_cfg()
        cfg["claude"]["fallback_models"] = ["sonnet", "haiku"]
        Claude(cfg, self.fake.dir, lambda m: None).call("summary", {}, {"type": "object"})
        argv = self.fake.calls()[1]["argv"]
        self.assertEqual(argv[argv.index("--fallback-model") + 1], "sonnet,haiku")

    def chain(self, model="opus", fallbacks=("sonnet", "haiku")):
        cfg = make_cfg()
        cfg["claude"]["model"], cfg["claude"]["fallback_models"] = model, list(fallbacks)
        return Claude(cfg, self.fake.dir, lambda m: None)

    def flags(self, n):
        argv = self.fake.calls()[n]["argv"]
        get = lambda f: argv[argv.index(f) + 1] if f in argv else None
        return get("--model"), get("--fallback-model")

    def test_a_fallback_that_answered_holds_for_the_rest_of_the_run(self):
        claude = self.chain()
        self.fake.reply("summary", {"ok": 1, "_models": ["claude-opus-5-5", "claude-sonnet-5-5"]}, {"ok": 2})
        self.assertEqual(claude.call("summary", {}, {"type": "object"}), {"ok": 1})
        claude.call("summary", {}, {"type": "object"})
        self.assertEqual(self.flags(0), ("opus", "sonnet,haiku"))
        self.assertEqual(self.flags(1), ("sonnet", "haiku"))
        self.assertEqual(claude.switched, ["opus -> sonnet"])

    def test_the_main_model_answering_changes_nothing(self):
        claude = self.chain()
        self.fake.reply("summary", {"ok": 1, "_models": ["claude-opus-5-5"]})
        claude.call("summary", {}, {"type": "object"})
        claude.call("summary", {}, {"type": "object"})
        self.assertEqual(self.flags(1), ("opus", "sonnet,haiku"))
        self.assertEqual(claude.switched, [])

    def test_an_overloaded_model_moves_the_run_to_the_next_one(self):
        claude = self.chain()
        self.fake.reply("summary", "API529", {"ok": 1, "_models": ["claude-sonnet-5-5"]})
        self.assertEqual(claude.call("summary", {}, {"type": "object"}), {"ok": 1})
        self.assertEqual(self.flags(1), ("sonnet", "haiku"))
        self.fake.reply("summary", "API529", {"ok": 2, "_models": ["claude-haiku-5-5"]})
        self.assertEqual(claude.call("summary", {}, {"type": "object"}), {"ok": 2})
        self.assertEqual(self.flags(3), ("haiku", None))
        self.assertEqual(claude.switched, ["opus -> sonnet", "sonnet -> haiku"])

    def test_a_timeout_moves_the_run_to_the_next_model_and_is_not_repeated_on_the_last(self):
        claude = self.chain()
        self.fake.reply("summary", "HANG", {"ok": 1, "_models": ["claude-sonnet-5-5"]})
        with hanging():
            self.assertEqual(claude.call("summary", {}, {"type": "object"}), {"ok": 1})
            self.assertEqual((self.flags(1), claude.switched), (("sonnet", "haiku"), ["opus -> sonnet"]))
            self.fake.reply("summary", "HANG")
            with self.assertRaisesRegex(AgentError, "timed out"):
                claude.call("summary", {}, {"type": "object"})
        self.assertEqual([self.flags(n)[0] for n in range(2, len(self.fake.calls()))], ["sonnet", "haiku"])

    def test_other_errors_and_an_empty_chain_do_not_switch(self):
        claude = self.chain()
        self.fake.reply("summary", "API400", {"ok": 1})
        claude.call("summary", {}, {"type": "object"})
        self.assertEqual(self.flags(1), ("opus", "sonnet,haiku"))
        plain = self.chain(fallbacks=())
        self.fake.reply("summary", "API529", "API529")
        with self.assertRaises(AgentError):
            plain.call("summary", {}, {"type": "object"})
        self.assertEqual(plain.switched, [])

    def test_a_fallback_of_the_main_models_family_is_not_taken_for_a_switch(self):
        claude = self.chain(model="claude-sonnet-5-5", fallbacks=("sonnet", "haiku"))
        self.fake.reply("summary", {"ok": 1, "_models": ["claude-sonnet-5-5"]})
        claude.call("summary", {}, {"type": "object"})
        claude.call("summary", {}, {"type": "object"})
        self.assertEqual(self.flags(1), ("claude-sonnet-5-5", "sonnet,haiku"))

    def test_no_tools_means_empty_tool_set(self):
        self.fake.reply("summary", {"ok": 1})
        self.claude.call("summary", {}, {"type": "object"})
        argv = self.fake.calls()[0]["argv"]
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertNotIn("--allowedTools", argv)

    def test_failure_retries_once_then_succeeds(self):
        self.fake.reply("check", "FAIL", {"ok": 2})
        self.assertEqual(self.claude.call("check", {}, {"type": "object"}), {"ok": 2})
        self.assertEqual(len(self.fake.calls()), 2)

    def test_two_failures_raise_with_denied_tools(self):
        self.fake.reply("check", "FAIL")
        with self.assertRaises(AgentError) as cm:
            self.claude.call("check", {}, {"type": "object"})
        self.assertIn("Bash", str(cm.exception))

    def test_a_failure_is_told_with_its_reason(self):
        """The CLI ends an API error with the subtype `success` and says why in `result`."""
        for reply, words in (("API401", "check failed: API Error: 401 no luck"), ("I cannot do that.", "check failed: no structured output: I cannot do that."),
                             ("FAIL", "check failed: error_max_turns; denied tools: Bash")):
            with self.subTest(reply):
                log = []
                self.fake.reply("check", reply)
                with self.assertRaises(AgentError):
                    Claude(make_cfg(), self.fake.dir, log.append).call("check", {}, {"type": "object"})
                self.assertEqual(log, [words, words])

    def test_a_denied_tool_is_logged_also_when_the_call_succeeds(self):
        log = []
        self.fake.reply("check", {"ok": 1, "_denied": [["mcp__mail__serch", {"query": "x"}], ["Bash", {"command": "mail list |\n head"}], ["mcp__mail__serch", {}]]}, {"ok": 2})
        claude = Claude(make_cfg(), self.fake.dir, log.append)
        self.assertEqual(claude.call("check", {}, {"type": "object"}), {"ok": 1})
        self.assertEqual(log, ["check: denied tools: Bash(mail list | head), mcp__mail__serch"])
        claude.call("check", {}, {"type": "object"})
        self.assertEqual(len(log), 1)


class VaultContract:
    def test_write_read_list_round_trip(self):
        self.vault.write("Issues/a.md", "---\nid: 1\n---\n한글\n")
        self.assertEqual(self.vault.list(), ["Issues/a.md"])
        self.assertEqual(self.vault.read(["Issues/a.md", "Issues/missing.md"]), {"Issues/a.md": "---\nid: 1\n---\n한글\n"})


class DirVaultTest(VaultContract, unittest.TestCase):
    def setUp(self):
        self.vault = DirVault(tempfile.mkdtemp())

    def test_a_write_the_system_refuses_is_a_vault_error(self):
        (self.vault.root / "Daily").write_text("a file where the folder should be")
        for path in ("Issues/" + "가" * 90 + ".md", "Daily/2026-12-09.md"):
            with self.assertRaises(VaultError) as cm:
                self.vault.write(path, "text")
            self.assertIn(path, str(cm.exception))


    def test_a_note_that_cannot_be_read_is_left_out(self):
        for name, content in (("a.md", "가".encode("cp949")), ("b.md", b"b"), ("c.md", b"c")):
            (self.vault.root / name).write_bytes(content)
        (self.vault.root / "c.md").chmod(0)
        (self.vault.root / "folder.md").mkdir()
        self.assertEqual(self.vault.list(), ["a.md", "b.md", "c.md"])
        self.assertEqual(self.vault.read(["a.md", "b.md", "c.md"]), {"b.md": "b"})


class AgentVaultTest(VaultContract, unittest.TestCase):
    def setUp(self):
        self.fake = FakeDir()
        self.root = Path(tempfile.mkdtemp())
        (self.fake.dir / "vault_root").write_text(str(self.root))
        cfg = make_cfg()
        cfg["vault"]["tools"] = ["mcp__vault__write"]
        self.vault = AgentVault(Claude(cfg, self.fake.dir, lambda m: None), cfg, "guide text")

    def test_agent_gets_only_vault_tools_and_the_guide(self):
        self.vault.list()
        call = self.fake.calls()[0]
        self.assertIn("mcp__vault__write", call["argv"])
        self.assertEqual(call["args"]["guide"], "guide text")

    def test_write_that_does_not_stick_is_an_error(self):
        (self.fake.dir / "vault_root").unlink()
        self.fake.reply("vault", {"content_after": "something else"})
        with self.assertRaises(VaultError):
            self.vault.write("Issues/a.md", "text")


class ConfigTest(unittest.TestCase):
    def load(self, text):
        p = Path(tempfile.mkdtemp()) / "config.toml"
        p.write_text(text)
        return load(p)

    def test_defaults_fill_in_and_labels_follow_language(self):
        cfg = self.load('language = "en"\n[vault]\npath = "/v"\n[[providers]]\nname = "mail"\nguide = "g.md"\ntools = ["mcp__m__s"]\n')
        self.assertEqual(cfg["limits"]["new_issue_cap"], 5)
        self.assertEqual(cfg["labels"]["memo"], "Memo")
        self.assertIn("list_active", cfg["providers"][0]["capabilities"])

    def test_errors_name_the_key(self):
        for text, key in [("", "vault.path"), ('[vault]\nmode = "agent"\n', "vault.tools"),
                          ('[vault]\npath = "/v"\n[[providers]]\nname = "a:b"\nguide = "g"\ntools = ["x"]\n', "provider name"),
                          ('[claude]\nfallback_models = "sonnet"\n[vault]\npath = "/v"\n', "claude.fallback_models"),
                          ('[claude]\nfallback_models = ["a,b"]\n[vault]\npath = "/v"\n', "claude.fallback_models"),
                          ('[vault]\npath = "/v"\n[limits]\nmigrate_cap = "5"\n', "limits.migrate_cap"),
                          ('[vault]\npath = "/v"\n[limits]\nmax_turns = true\n', "limits.max_turns"),
                          ('timezone = "Asia/Seol"\n[vault]\npath = "/v"\n', "timezone"),
                          *((f'[vault]\npath = "/v"\n[schedule]\ndays = {d}\n', "schedule.days") for d in ('["Mon"]', '["mon", "tues"]', '"mon"', "[1]")),
                          *((f'[vault]\npath = "/v"\n[schedule]\ntime = {t}\n', "schedule.time") for t in ('"24:00"', '"06:60"', '"6h30"', '""', "06:30:00"))]:
            with self.subTest(text), self.assertRaisesRegex(ValueError, re.escape(key)):
                self.load(text)

    def test_a_schedule_that_systemd_takes_is_taken(self):
        for schedule in ('time = "6:30"', 'time = "23:59"', "days = []", 'days = ["sun"]'):
            with self.subTest(schedule):
                self.load(f'[vault]\npath = "/v"\n[schedule]\n{schedule}\n')


if __name__ == "__main__":
    unittest.main()
