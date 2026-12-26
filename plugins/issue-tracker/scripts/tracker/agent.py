"""Headless `claude -p` calls with a pinned permission mode and tool allow-list."""
import json
import os
import subprocess
import time
from pathlib import Path

PROMPTS = Path(__file__).parent / "prompts"
_BUSY = (429, 503, 529)  # api_error_status values a fallback model can get past


class AgentError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def _names(name, model_id):
    """Whether a configured model name (an alias like "sonnet" or a full id) names the model id the CLI reports."""
    return model_id == name or f"-{name}-" in f"-{model_id}-"


def builtin_tools(rules):
    """Built-in tool names an allow-list needs enabled: 'Bash(x:*)' -> Bash, MCP rules -> none."""
    return sorted({r.split("(")[0] for r in rules if not r.startswith("mcp__")})


def _command_rule(rules):
    """What the allow-list accepts of Bash, in words: a denied loop or pipe otherwise makes an agent give up unread."""
    commands = [r[5:-1].removesuffix(":*") for r in rules if r.startswith("Bash(")]
    if not commands:
        return ""
    names = ", ".join(f"`{c}`" for c in commands)
    return (f"\n\nBash accepts only commands that begin with: {names}. One plain command per call: no loop, variable, `cd`, pipe, `;` or `&&`. "
            "To read many units, send many calls, several at a time. If a call is denied, its form was wrong: send it again as a plain command.")


class Claude:
    def __init__(self, cfg, cwd, log, trace=None):
        self.cfg, self.cwd, self.log, self.trace = cfg, cwd, log, trace
        self.calls = []
        # The run's model chain. Once a fallback answers or the current model is busy, the rest of the run starts
        # further down it - the CLI alone would retry the busier model at every turn of every call.
        self.chain = [cfg["claude"]["model"], *cfg["claude"]["fallback_models"]]
        self.at = 0
        self.switched = []

    def _trace(self, task, args, result):
        """Append the call to the trace file - the only record of why a note changed."""
        if self.trace:
            slim = json.loads(json.dumps(args), object_hook=lambda d: {k: v for k, v in d.items() if k != "guide"})
            # Half an emoji in an answer is written as the JSON escape it came as.
            with open(self.trace, "a", encoding="utf-8", errors="backslashreplace") as f:
                f.write(json.dumps({"task": task, "args": slim, "result": result}, ensure_ascii=False) + "\n")

    def command(self, schema, tools):
        c, lim = self.cfg["claude"], self.cfg["limits"]
        cmd = [
            c["bin"], "-p", "--permission-mode", "dontAsk", "--output-format", "json",
            "--no-session-persistence", "--max-turns", str(lim["max_turns"]),
            "--json-schema", json.dumps(schema), "--tools", ",".join(builtin_tools(tools)),
        ]
        if tools:
            cmd += ["--allowedTools", *tools]
        model, rest = self.chain[self.at], self.chain[self.at + 1:]
        if model:
            cmd += ["--model", model]
        if rest:
            cmd += ["--fallback-model", ",".join(rest)]
        return cmd + list(c["args"])

    def call(self, task, args, schema, tools=()):
        """Run one task prompt and return its structured output. Retries once; raises AgentError."""
        prompt = (PROMPTS / f"{task}.md").read_text(encoding="utf-8")
        # After a rejected answer a mid-tier model tends to send an empty one that passes.
        prompt += "\n\nAnswer once, with every required field. If the answer is rejected, send all of it again, corrected, never a shorter one."
        prompt += _command_rule(tools)
        prompt += "\n\nINPUT:\n" + json.dumps(args, ensure_ascii=False, indent=1)
        err, tries = None, 2
        while tries:
            start = time.monotonic()
            try:
                out, used = self._once(prompt, schema, list(tools))
                self.calls.append((task, time.monotonic() - start, ""))
                self._trace(task, args, out)
                self._follow(used)
                return out
            except AgentError as e:
                err = e
                self.calls.append((task, time.monotonic() - start, str(e)))
                self.log(f"{task} failed: {e}")
                self._trace(task, args, {"error": str(e)})
                if e.status in _BUSY and self.at + 1 < len(self.chain):
                    self._move(self.at + 1)
                else:
                    tries -= 1
        raise err

    def _move(self, to):
        self.switched.append(f"{self.chain[self.at] or 'default'} -> {self.chain[to]}")
        self.log(f"model {self.switched[-1]} for the rest of this run")
        self.at = to

    def _follow(self, used):
        """Move to the furthest fallback that answered. One named like the current model cannot be told apart from it."""
        current = self.chain[self.at]
        for i in range(len(self.chain) - 1, self.at, -1):
            name = self.chain[i]
            if current and (_names(name, current) or _names(current, name)):
                continue
            if any(_names(name, m) for m in used):
                self._move(i)
                return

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
            raise AgentError(f"{res.get('subtype', 'no structured output')}{detail}", res.get("api_error_status"))
        used = [u.get("canonicalModel") or m for m, u in (res.get("modelUsage") or {}).items()]
        return out, used
