"""Headless `claude -p` calls with a pinned permission mode and tool allow-list."""
import json
import os
import subprocess
import time
from pathlib import Path

PROMPTS = Path(__file__).parent / "prompts"
_TIMED_OUT = 408
_BUSY = (_TIMED_OUT, 429, 503, 529)  # api_error_status values a fallback model can get past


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


def _one_line(text, limit):
    return " ".join(str(text or "").split())[:limit]


def _denied(res):
    """The tool calls the allow-list refused, a command or skill with its start: a typo in a rule shows there."""
    calls = [(d.get("tool_name", "?"), d.get("tool_input") or {}) for d in res.get("permission_denials", [])]
    return sorted({f"{name}({_one_line(what, 60)})" if (what := args.get("command") or args.get("skill")) else name for name, args in calls})


class Claude:
    def __init__(self, cfg, cwd, log, trace=None):
        self.cfg, self.cwd, self.log, self.trace = cfg, cwd, log, trace
        self.calls = []
        self.lost = 0  # calls in a row that failed as a whole
        self.denied = []  # in the last call; empty when it failed, as the error names them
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
        """Run one task prompt and return its structured output. Raises AgentError.

        A busy or silent model is left for the next of the chain. Any other failure is tried once more, but not a
        timeout: it would cost the same long wait again.
        """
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
                self.lost = 0
                self._trace(task, args, out)
                if self.denied:
                    self.log(f"{task}: denied tools: {', '.join(self.denied)}")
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
                    tries = 0 if e.status == _TIMED_OUT else tries - 1
        self.lost += 1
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
        self.denied = []
        try:
            p = subprocess.run(
                self.command(schema, tools), input=prompt, capture_output=True, text=True,
                timeout=timeout, cwd=self.cwd, env={**os.environ, **self.cfg["claude"]["env"]},
            )
        except subprocess.TimeoutExpired:
            raise AgentError(f"timed out after {timeout}s", _TIMED_OUT) from None
        except FileNotFoundError:
            raise AgentError(f"{self.cfg['claude']['bin']} not found") from None
        try:
            res = json.loads(p.stdout)
        except json.JSONDecodeError:
            raise AgentError(f"exit {p.returncode}: {(p.stderr or p.stdout).strip()[-300:]}") from None
        denied = _denied(res)
        out = res.get("structured_output")
        if res.get("is_error") or not isinstance(out, dict):
            # An API error ends with the subtype `success`; what went wrong stands in `result`.
            kind = res.get("subtype", "success") if res.get("is_error") else "no structured output"
            why = ": ".join(filter(None, [kind.removeprefix("success"), _one_line(res.get("result"), 300)])) or "no reason given"
            detail = f"; denied tools: {', '.join(denied)}" if denied else ""
            raise AgentError(f"{why}{detail}", res.get("api_error_status"))
        self.denied = denied
        used = [u.get("canonicalModel") or m for m, u in (res.get("modelUsage") or {}).items()]
        return out, used
