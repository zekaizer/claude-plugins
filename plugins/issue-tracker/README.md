# issue-tracker

Tracks issues across your message sources and writes a daily note to your vault before work.

Each morning a scheduled runner asks Claude to read what changed in your mail, chat or tickets, then updates one note per issue and one daily note that holds what to do today and what changed, nothing else. Both are ranked by what matters for your work: your part in it, what is at stake, and how close the deadline is. What ranks lower gets one line each in a folded callout (Obsidian shows it closed), so the note stays short and nothing disappears silently. Where an issue stands is in its own note. You only have to read: it creates, groups and closes issues without asking, and what you correct stays corrected. It is built for one person.

## Requirements

- Linux or WSL2 with systemd user services (systemd 244 or newer)
- Python 3.11 or newer (standard library only)
- Claude Code CLI on `PATH`
- A Markdown vault, and at least one message source reachable from Claude Code as an MCP server, a CLI or a skill

## Install

```
/plugin marketplace add zekaizer/claude-plugins
/plugin install issue-tracker@lukelee
/issue-tracker:setup
```

`setup` asks where your vault is, which message sources to read, and what you care about, then tests each piece with the same flags a scheduled run uses and installs a systemd timer. On WSL2 it also offers to register a Windows task named `issue-tracker`, as WSL and its timers stop when the last window closes. `/issue-tracker:setup --uninstall` removes both.

A scheduled run that fails or can read no message is started again up to three times, 15 minutes apart. The daily note written meanwhile says so, and the next one replaces it.

## Updating

Update the plugin (`claude plugin update issue-tracker@lukelee` in a terminal), then run `/issue-tracker:setup` again.

The timer runs a copy of the runner kept in the plugin data directory, so updating the plugin alone changes nothing about the scheduled run: it keeps the previous version until `setup` copies the new one. `setup` keeps your configuration. `/issue-tracker:doctor` reports `installed runner matches the plugin version` once the copy is current.

Until then `update` and `refresh` already use the new version while the timer uses the old one. Both read the same state and notes, but the usage guide in your vault is rewritten by whichever ran last.

## Daily use

Everything happens in your vault, under `Tracker/` by default. The tracker keeps a usage guide there, `사용법.md` or `Guide.md` (the English text is [guide.en.md](scripts/tracker/templates/guide.en.md)): how to read the daily note, correct an issue and what the tracker never touches. It is rewritten when the plugin is updated.

`/issue-tracker:update` records what you tell it about an issue (a correction, status, deadline, exit criteria, ticket or thread): it applies the change, shows you exactly what it wrote, and re-tracks the issue at once. `/issue-tracker:refresh` applies what you changed in the notes now instead of at the next run. `/issue-tracker:doctor` checks the installation.

## How it stays safe

- Agents that read messages are given read-only provider tools and nothing that reaches the vault.
- Every agent call runs with `--permission-mode dontAsk` and an explicit tool list: what no rule allows is denied. The allow rules in your own Claude Code settings count too, and your MCP servers are loaded. If your settings let Claude send or write with a tool, an agent that reads messages may use it as well; `setup` looks for such rules. To leave only the servers you name, set `claude.args` to `["--strict-mcp-config", "--mcp-config", "<file>"]`.
- The runner writes all notes itself. Text from agents is stripped of links, images, HTML and checkbox syntax first, and links to messages are built from a template you configure.
- A thread or ticket is linked only when an agent saw its address in a tool result, not in message text. The runner keeps such a URL only if it is a plain http(s) address that cannot break out of a markdown link.
- A fact is recorded only for a thread linked to that issue, with a reference to the message it came from.
- Creating, linking, closing and reopening happen without approval, so a misleading message can cause a wrong change. It stays inside the tracker's own notes, is named in that day's daily note, and can be undone in the issue note.

## Files

Configuration and state live in the plugin data directory (`~/.claude/plugins/data/<plugin id>/`): `config.toml`, `guides/`, `state.json` and `log/`. `log/<date>.calls.jsonl` records every agent call and its answer, which is where to look when a note says something unexpected. `setup` makes the directory readable for your account only, as it holds message contents and, in `config.toml`, perhaps a token. Uninstalling the plugin deletes this directory unless you pass `--keep-data`; your vault is never deleted.

## Runner commands

`setup`, `doctor`, `refresh` and `update` wrap these. `RUN` is `python3 <data dir>/issue_tracker.py`.

| Command | Does |
|---|---|
| `RUN run` | The daily run |
| `RUN run --dry-run` | Calls the agents, writes nothing, prints what it would write |
| `RUN run --refresh [ISSUE_ID ...]` | Tracks the named issues; without ids, the issues you edited by hand |
| `RUN issues [ISSUE_ID]` | Lists issues as JSON, or shows one in full |
| `RUN edit ISSUE_ID [--dry-run] < patch.json` | Applies a patch to one issue, prints the diff and re-tracks it; `--dry-run` only prints |
| `RUN probe vault` / `RUN probe <provider>` | Tests one piece with real run flags |
| `RUN timer install` / `remove` / `status` | Manages the systemd user timer. `remove` takes the Windows task along |
| `RUN timer windows` | On WSL2: registers the Windows task that starts the scheduled run (by `RUN timer run`) at the time of `[schedule]` |
| `RUN doctor` | Checks the installation, the installed timer, on WSL2 the Windows task, and the last daily run |

## Development

```
cd scripts && PYTHONPATH=. python3 -m unittest discover -s ../tests
```

Tests drive whole runs against `tests/fake/claude`, a scripted stand-in for the CLI.
