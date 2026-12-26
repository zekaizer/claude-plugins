---
name: setup
description: Set up or reconfigure the issue tracker - vault, message providers, user instructions and the daily timer.
disable-model-invocation: true
---

# Issue tracker setup

Walk the user through setup in this conversation. The tracker is a personal tool: ask only what you cannot find out yourself, propose a default with every question, and keep going after each answer.

`RUN` below means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/issue_tracker.py" --home "${CLAUDE_PLUGIN_DATA}"`. The data directory `${CLAUDE_PLUGIN_DATA}` holds `config.toml`, `guides/` and the runner's state. Uninstalling the plugin deletes it unless the user passes `--keep-data`; tell them once at the end.

If the user passed `--uninstall`, run `RUN timer remove`, say the timer is gone and that notes in the vault were left alone, and stop.

## 1. Install the runner

Run `RUN install`. It copies the runner into the data directory and creates `config.toml` from the template when none exists. If `config.toml` already existed, read it and treat the rest as an update: keep what is there, ask only about what the user wants to change, and skip finished steps.

Notes the user wrote before an update are applied by the scheduled runs, at most `limits.migrate_cap` issues per run. When the update comes from a version that asked for approval (daily notes with checkboxes), tell the user once: boxes already ticked are applied on the next run, unanswered candidates are kept only if the user owes something on them or a deadline is ahead, and nothing asks for approval from then on.

## 2. Vault

Find out how the tracker reaches the user's notes.

- A local folder is the simplest and fastest. If the vault is on this machine, set `vault.mode = "dir"` and `vault.path`.
- Otherwise use `vault.mode = "agent"`: list the vault tools available in this session (an MCP server, a CLI), let the user pick, put their allow rules in `vault.tools`, and write `guides/vault.md` explaining how to list notes under a folder, read a note verbatim, and write a note's full text with those tools. Include one worked example per operation.

Read the vault's own conventions if it has any (a README or CLAUDE.md at its root) and set `language`, `vault.note_frontmatter`, `vault.modified_key` and `vault.modified_format` to match. Confirm `vault.tracker_dir` (default `Tracker`).

Then run `RUN probe vault`. It writes, lists and reads back `Daily/.probe.md` with the exact flags a real run uses. Do not continue until it prints `ok`. In agent mode, delete the probe note afterwards.

## 3. Providers

A provider is any source of messages: an MCP server, a CLI, or a skill. Offer the MCP servers and skills visible in this session and ask for CLI names. For each provider the user picks:

1. Choose a short `name` (lowercase, no `:` or `/`).
2. Build `tools` from read-only operations only. For MCP, name tools one by one. For a CLI, read its `--help` and allow subcommands as `Bash(<cmd> <sub>:*)`; never allow the bare command. For a skill, add `Skill(<name>)`. Never include anything that sends, posts, comments, edits or deletes.
3. Write `guides/providers/<name>.md`. Explain, with one concrete example each, how to: get the time up to which it holds the messages and, where it can tell, when it last finished an ingestion (`freshness`; with only the time of the newest message, a quiet weekend looks like a stopped ingestion), search by period and keyword (`search`), read one unit's messages in a period (`thread`), and list units active in a period (`list_active`). Say what a unit is for this provider, which field is the message id, and which field is the author. For a messenger, use the reply thread as the unit where people reply in threads; where a unit is a whole room or a one-to-one chat, set `rooms = true`, so that each matter in it gets an issue of its own. Try each query yourself first; remove from `capabilities` any the provider cannot do, and tell the user what that costs (no `list_active` means no automatic discovery for it).
4. Set `self_ids` to the user's accounts on that provider and their name as others write it there, and `link_template` if messages have URLs (`{unit_id}` and `{message_id}` are substituted).
5. Run `RUN probe <name>`. If it fails with `denied tools`, show the user those tools and add the read-only ones they approve. If it says the provider is unreachable although it works here, the server is probably connected only to this app: headless runs see servers from `claude mcp add` or an `--mcp-config` file (set `claude.args`), not app connectors.

If the timer should use a different model or endpoint than this session, set `claude.model` and `claude.env`, then rerun the probes. Offer `claude.fallback_models` too: models tried in order when the main one is busy, silent or unavailable, so an unattended run is not lost to an overload. Once a fallback stands in, the rest of that run stays on it; the next run starts from `claude.model` again.

## 4. Exclusions and instructions

Ask for rooms, people or keywords the tracker must ignore and put them in `[exclude]`.

Create the instructions note at `<tracker_dir>/지침.md` (`Instructions.md` when `language = "en"`). Ask two or three questions - what counts as an issue, which people and projects matter most for their work, the tone of the daily note - and write the answers as a few short lines. Tell the user they can edit this note in their vault whenever they like; the next run picks it up.

## 5. Schedule and first run

1. Confirm `[schedule]`, then run `RUN timer install`. On WSL2, if it fails because systemd is off, tell the user to add `systemd=true` under `[boot]` in `/etc/wsl.conf` and run `wsl --shutdown`.
2. Run `RUN doctor` and fix anything marked `FAIL`.
3. Run `RUN run`. It takes a few minutes. It creates at most `limits.new_issue_cap` issue notes and writes today's daily note. Show the user where the daily note is and that reading it is enough. To correct something, they edit the issue note (`status: dropped` for something that is no issue), and to track something by hand they create a note in `<tracker_dir>/Issues/` with just `title` and `status: active`.

Finish with four lines: where the daily note appears, when the next run is, that `<tracker_dir>/사용법.md` (`Guide.md` in English) explains day-to-day use, and that `/issue-tracker:update` records what they know about an issue while `/issue-tracker:refresh` applies hand edits right away.
