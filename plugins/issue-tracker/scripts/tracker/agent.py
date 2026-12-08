"""Headless `claude -p` calls with a pinned permission mode and tool allow-list."""
import json
import os
import subprocess
import time
from pathlib import Path

PROMPTS = Path(__file__).parent / "prompts"


class AgentError(Exception):
    pass


def builtin_tools(rules):
    """Built-in tool names an allow-list needs enabled: 'Bash(x:*)' -> Bash, MCP rules -> none."""
    return sorted({r.split("(")[0] for r in rules if not r.startswith("mcp__")})


class Claude:
    def __init__(self, cfg, cwd, log):
        self.cfg, self.cwd, self.log = cfg, cwd, log
        self.calls = []

    def command(self, schema, tools):
        c, lim = self.cfg["claude"], self.cfg["limits"]
        cmd = [
            c["bin"], "-p", "--permission-mode", "dontAsk", "--output-format", "json",
            "--no-session-persistence", "--max-turns", str(lim["max_turns"]),
            "--json-schema", json.dumps(schema), "--tools", ",".join(builtin_tools(tools)),
        ]
        if tools:
            cmd += ["--allowedTools", *tools]
        if c["model"]:
            cmd += ["--model", c["model"]]
        return cmd + list(c["args"])

    def call(self, task, args, schema, tools=()):
        """Run one task prompt and return its structured output. Retries once; raises AgentError."""
        prompt = (PROMPTS / f"{task}.md").read_text(encoding="utf-8")
        prompt += "\n\nINPUT:\n" + json.dumps(args, ensure_ascii=False, indent=1)
        err = None
        for _ in range(2):
            start = time.monotonic()
            try:
                out = self._once(prompt, schema, list(tools))
                self.calls.append((task, time.monotonic() - start, ""))
                return out
            except AgentError as e:
                err = e
                self.calls.append((task, time.monotonic() - start, str(e)))
                self.log(f"{task} failed: {e}")
        raise err

    def _once(self, prompt, schema, tools):
        timeout = self.cfg["limits"]["call_timeout_min"] * 60
        try:
            p = subprocess.run(
                self.command(schema, tools), input=prompt, capture_output=True, text=True,
                timeout=timeout, cwd=self.cwd, env={**os.environ, **self.cfg["claude"]["env"]},
            )
        except subprocess.TimeoutExpired:
            raise AgentError(f"timed out after {timeout}s") from None
        except FileNotFoundError:
            raise AgentError(f"{self.cfg['claude']['bin']} not found") from None
        try:
            res = json.loads(p.stdout)
        except json.JSONDecodeError:
            raise AgentError(f"exit {p.returncode}: {(p.stderr or p.stdout).strip()[-300:]}") from None
        out = res.get("structured_output")
        if res.get("is_error") or not isinstance(out, dict):
            denied = sorted({d.get("tool_name", "?") for d in res.get("permission_denials", [])})
            detail = f"; denied tools: {', '.join(denied)}" if denied else ""
            raise AgentError(f"{res.get('subtype', 'no structured output')}{detail}")
        return out
