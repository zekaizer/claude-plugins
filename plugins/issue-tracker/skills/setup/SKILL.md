---
name: setup
description: Set up or reconfigure the issue tracker - vault, message providers, user instructions and the daily timer.
disable-model-invocation: true
---

# Issue tracker setup

Walk the user through setup in this conversation. The tracker is a personal tool: ask only what you cannot find out yourself, propose a default with every question, and keep going after each answer.

`RUN` below means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/issue_tracker.py" --home "${CLAUDE_PLUGIN_DATA}"`. The data directory `${CLAUDE_PLUGIN_DATA}` holds `config.toml`, `guides/` and the runner's state. Uninstalling the plugin deletes it unless the user passes `--keep-data`; tell them once at the end.

If the user passed `--uninstall`, run `RUN timer remove`, which on WSL2 removes the Windows task too, pass on what it says and that notes in the vault were left alone, and stop.

## 1. Install the runner

Run `RUN install`. It copies the runner into the data directory and creates `config.toml` from the template when none exists. If `config.toml` already existed, read it and treat the rest as an update: keep what is there, ask only about what the user wants to change, and skip finished steps.

Notes the user wrote before an update are applied by the scheduled runs, at most `limits.migrate_cap` issues per run. When the update comes from a version that asked for approval (daily notes with checkboxes), tell the user once: boxes already ticked are applied on the next run, unanswered candidates are kept only if the user owes something on them or a deadline is ahead, and nothing asks for approval from then on.

## 2. Vault

Find out how the tracker reaches the user's notes.

- A local folder is the simplest and fastest. If the vault is on this machine, set `vault.mode = "dir"` and `vault.path`.
- Otherwise use `vault.mode = "agent"`: list the vault tools available in this session (an MCP server, a CLI), let the user pick, put their allow rules in `vault.tools`, and write `guides/vault.md` explaining how to list notes under a folder, read a note verbatim, and write a note's full text with those tools. Include one worked example per operation.

Read the vault's own conventions if it has any (a README or CLAUDE.md at its root) and set `language`, `vault.note_frontmatter`, `vault.modified_key` and `vault.modified_format` to match. Confirm `vault.tracker_dir` (default `Tracker`).

Then run `RUN probe vault`. It writes, lists and reads back `.probe.md` in this month's folder, `Daily/YYYY/MM/`, with the exact flags a real run uses. Do not continue until it prints `ok`. In agent mode, delete the probe note afterwards.

## 3. Providers

A provider is any source of messages: an MCP server, a CLI, or a skill. Offer the MCP servers and skills visible in this session and ask for CLI names. One server that holds several sources, such as an archive of mail and chat, needs one provider per source, as `rooms`, `self_ids` and `link_template` differ: give them the same `tools`, and let each guide name its source and how to ask for that one alone. For each provider the user picks:

1. Choose a short `name` (lowercase, no `:` or `/`).
2. Build `tools` from read-only operations only. For MCP, name tools one by one. For a CLI, read its `--help` and allow subcommands as `Bash(<cmd> <sub>:*)`; never allow the bare command. For a skill, add `Skill(<name>)`. Never include anything that sends, posts, comments, edits or deletes. The allow rules in the user's own settings (`permissions.allow` in `~/.claude/settings.json`) apply to these calls too: if one covers an MCP tool or a command that sends or writes, tell the user, and offer to shut the other servers out with `claude.args = ["--strict-mcp-config", "--mcp-config", "<file>"]`, a file in the data directory with this tracker's servers only (not where the organization deploys a managed MCP file: Claude Code refuses to start with the flag there).
3. Write `guides/providers/<name>.md`. Explain, with one concrete example each, how to: get the time up to which it holds the messages and, where it can tell, when it last finished an ingestion (`freshness`; with only the time of the newest message, a quiet weekend looks like a stopped ingestion), search by period and keyword (`search`), read one unit's messages in a period (`thread`), and list units active in a period (`list_active`). Say what a unit is for this provider, which field is the message id, and which field is the author. For a messenger, use the reply thread as the unit where people reply in threads; where a unit is a whole room or a one-to-one chat, set `rooms = true`, so that each matter in it gets an issue of its own. Try each query yourself first; remove from `capabilities` any the provider cannot do, and tell the user what that costs (no `list_active` means no automatic discovery for it).
4. Set `self_ids` to the user's accounts on that provider and their name as others write it there, and `link_template` if messages have URLs (`{unit_id}` and `{message_id}` are substituted).
5. Run `RUN probe <name>`. If it fails with `denied tools`, show the user those tools and add the read-only ones they approve. If it says the provider is unreachable although it works here, the server is probably connected only to this app: headless runs see servers from `claude mcp add` or an `--mcp-config` file (set `claude.args`), not app connectors.

The timer does not get what the user's shell exports. If the model is reached through variables set there (address, token, proxy, certificate), copy them into `[claude.env]`; what Claude Code's `settings.json` sets reaches it anyway. Set `claude.model` if the timer should use another model than this session. Rerun the probes after a change. Offer `claude.fallback_models` too: models tried in order when the main one is busy, silent or unavailable, so an unattended run is not lost to an overload. Once a fallback stands in, the rest of that run stays on it; the next run starts from `claude.model` again.

## 4. Exclusions and instructions

Ask for rooms, people or keywords the tracker must ignore and put them in `[exclude]`.

Create the instructions note at `<tracker_dir>/지침.md` (`Instructions.md` when `language = "en"`). Ask two or three questions - what counts as an issue, which people and projects matter most for their work, the tone of the daily note - and write the answers as a few short lines. Tell the user they can edit this note in their vault whenever they like; the next run picks it up.

## 5. Schedule and first run

1. Confirm `[schedule]`, then run `RUN timer install`, also after an update or a change of `[schedule]`: systemd keeps what was installed last. A line starting with `note:` names variables that only this shell has; ask which of them the model needs and put those into `[claude.env]`. On WSL2, if it fails because systemd is off, tell the user to add `systemd=true` under `[boot]` in `/etc/wsl.conf` and run `wsl --shutdown`. On plain Linux the timer runs only while the user is logged in: if the machine is on without a login at that hour, have them run `loginctl enable-linger`.
2. Only on WSL2 (`/proc/sys/kernel/osrelease` contains `microsoft`): WSL stops when its last window closes, and the timer with it, so a Windows task has to start the run. Ask the user whether to register it, saying that it wakes the PC at the time of `[schedule]` where the power plan allows wake timers, and needs them logged in to Windows (a locked screen will do). If they agree, run `RUN timer windows`, and again after any change of `[schedule]`. If they do not, tell them the run waits until they open WSL and is cut off when they close it, and that `doctor` will keep naming the missing task.
3. Make the first run through the service, so that it runs exactly as every later one will: `systemctl --user restart issue-tracker.service`. It takes 5 to 15 minutes, longer than a foreground command may, so run it in the background and wait for it to end. After an update this step is not needed. The service does nothing after a scheduled run of the same day that could read the messages; if you changed the sources since, use `RUN run` instead.
4. Run `RUN doctor`, which also checks that run. Fix anything marked `FAIL`, except a Windows task the user declined. When the last run failed, fix the cause and make the run again with `RUN run`, in the background too: the service does nothing once a scheduled run of that day could read messages, even if a later part of it failed.
5. The first run creates at most `limits.new_issue_cap` issue notes and writes today's daily note. Show the user where the daily note is and that reading it is enough. To correct something, they edit the issue note (`status: dropped` for something that is no issue), and to track something by hand they create a note in `<tracker_dir>/Issues/` with just `title` and `status: active`.

Finish with four lines: where the daily note appears, when the next run is (on WSL2 also that `/issue-tracker:setup --uninstall` removes the timer and the Windows task), that `<tracker_dir>/사용법.md` (`Guide.md` in English) explains day-to-day use, and that `/issue-tracker:update` records what they know about an issue while `/issue-tracker:refresh` applies hand edits right away.
