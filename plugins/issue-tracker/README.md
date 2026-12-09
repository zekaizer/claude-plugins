# issue-tracker

Tracks issues across your message sources and writes a daily note to your vault before work.

Each morning a scheduled runner asks Claude to read what changed in your mail, chat or tickets, then updates one note per issue and one daily note with a short prose summary of what the day adds up to, a metrics table, per-issue changes and proposals you answer by ticking a checkbox. It is built for one person.

## Requirements

- Linux or WSL2 with systemd user services
- Python 3.11 or newer (standard library only)
- Claude Code CLI on `PATH`
- A Markdown vault, and at least one message source reachable from Claude Code as an MCP server, a CLI or a skill

## Install

```
/plugin marketplace add zekaizer/claude-plugins
/plugin install issue-tracker@lukelee
/issue-tracker:setup
```

`setup` asks where your vault is, which message sources to read, and what you care about, then tests each piece with the same flags a scheduled run uses and installs a systemd timer.

## Daily use

Everything happens in your vault, under `Tracker/` by default.

| You do | Result |
|---|---|
| Read `Daily/YYYY-MM-DD.md` | Summary, metrics, what changed per issue, proposals |
| Tick `Approve` or `Reject` under a proposal | Applied on the next run |
| Create a note in `Issues/` with `title` and `status: active` | Tracked from the next run, with recent history backfilled |
| Add `threads` or `anchors` to an issue's frontmatter | Those threads, with their recent history, and anything mentioning those keys are followed from the next run |
| Strike through a wrong timeline line with `~~` | Kept, ignored, never added again; the next run rewrites the current state without it |
| Write in an issue's memo section | The next run rewrites the current state with it, even without new messages; it overrides what messages say |
| Change `status` to `paused`, `closed` or `active` | Honoured; closing adds a closing summary |
| Edit the instructions note (`지침.md` or `Instructions.md`) | Guides what counts as an issue and how the summary reads |

`/issue-tracker:update` records what you tell it about an issue (a correction, status, deadline, exit criteria, ticket or thread): it shows the change as a draft, applies it once you approve, and re-tracks the issue at once. `/issue-tracker:refresh` applies ticked boxes now instead of at the next run. `/issue-tracker:doctor` checks the installation.

## How it stays safe

- Agents that read messages get read-only provider tools and cannot touch the vault.
- Every agent call runs with `--permission-mode dontAsk` and an explicit tool list, so your own permission defaults do not apply.
- The runner writes all notes itself. Text from agents is stripped of links, images, HTML and checkbox syntax first, and links to messages are built from a template you configure.
- A thread or ticket is linked only when an agent saw its address in a tool result, not in message text. The runner keeps such a URL only if it is a plain http(s) address that cannot break out of a markdown link.
- A fact is recorded only for a thread linked to that issue, with a reference to the message it came from.

## Files

Configuration and state live in the plugin data directory (`~/.claude/plugins/data/<plugin id>/`): `config.toml`, `guides/`, `state.json` and `log/`. `log/<date>.calls.jsonl` records every agent call and its answer, which is where to look when a note says something unexpected. Uninstalling the plugin deletes this directory unless you pass `--keep-data`; your vault is never deleted.

## Runner commands

`setup`, `doctor`, `refresh` and `update` wrap these. `RUN` is `python3 <data dir>/issue_tracker.py`.

| Command | Does |
|---|---|
| `RUN run` | The daily run |
| `RUN run --dry-run` | Calls the agents, writes nothing, prints what it would write |
| `RUN run --refresh [ISSUE_ID ...]` | Applies checkboxes and tracks the affected issues only |
| `RUN run --no-create` | Lists candidate issues without creating notes |
| `RUN issues [ISSUE_ID]` | Lists issues as JSON, or shows one in full |
| `RUN edit ISSUE_ID [--dry-run] < patch.json` | Applies a patch to one issue and re-tracks it; `--dry-run` prints the diff |
| `RUN probe vault` / `RUN probe <provider>` | Tests one piece with real run flags |
| `RUN timer install` / `remove` / `status` | Manages the systemd user timer |
| `RUN doctor` | Checks the installation |

## Development

```
cd scripts && PYTHONPATH=. python3 -m unittest discover -s ../tests
```

Tests drive whole runs against `tests/fake/claude`, a scripted stand-in for the CLI.
