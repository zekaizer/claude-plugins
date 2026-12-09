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

On an update, settle the notes the user wrote before it. Run `RUN migrate`: it lists tracked issues whose memo or struck timeline lines were never applied. If the list is empty, go on. If it has at most `limits.migrate_cap` entries (default 5), run `RUN migrate --all`. Otherwise show each one (title, status, the first memo line) and ask whether to apply all of them, some, or none, then run `RUN migrate --all`, `RUN migrate --apply <id> ...` or `RUN migrate --none`. Each applied issue is re-tracked once, about a minute each: offer to do it now with `RUN run --refresh`, or leave it to the next scheduled run. Exit code 75 means a scheduled run is in progress: wait for it and list again. If the choice ends with exit code 3, a scheduled run settled the list first: run `RUN migrate` again; when it is empty, tell the user the issues are waiting as "apply notes written before the update" proposals in today's daily note.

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
3. Write `guides/providers/<name>.md`. Explain, with one concrete example each, how to: get the time ingestion has reached (`freshness`), search by period and keyword (`search`), read one unit's messages in a period (`thread`), and list units active in a period (`list_active`). Say what a unit is for this provider, which field is the message id, and which field is the author. Try each query yourself first; remove from `capabilities` any the provider cannot do, and tell the user what that costs (no `list_active` means no automatic discovery for it).
4. Set `self_ids` to the user's accounts on that provider, and `link_template` if messages have URLs (`{unit_id}` and `{message_id}` are substituted).
5. Run `RUN probe <name>`. If it fails with `denied tools`, show the user those tools and add the read-only ones they approve. If it says the provider is unreachable although it works here, the server is probably connected only to this app: headless runs see servers from `claude mcp add` or an `--mcp-config` file (set `claude.args`), not app connectors.

If the timer should use a different model or endpoint than this session, set `claude.model` and `claude.env`, then rerun the probes. Offer `claude.fallback_models` too: models tried in order when the main one is busy or unavailable, so an unattended run is not lost to an overload. Once a fallback stands in, the rest of that run stays on it; the next run starts from `claude.model` again.

## 4. Exclusions and instructions

Ask for rooms, people or keywords the tracker must ignore and put them in `[exclude]`.

Create the instructions note at `<tracker_dir>/지침.md` (`Instructions.md` when `language = "en"`). Ask two or three questions - what counts as an issue, whose requests come first, the tone of the summary - and write the answers as a few short lines. Tell the user they can edit this note in their vault whenever they like; the next run picks it up.

## 5. Schedule and first run

1. Confirm `[schedule]`, then run `RUN timer install`. On WSL2, if it fails because systemd is off, tell the user to add `systemd=true` under `[boot]` in `/etc/wsl.conf` and run `wsl --shutdown`.
2. Run `RUN doctor` and fix anything marked `FAIL`.
3. Run `RUN run`. It takes a few minutes. It creates at most `limits.candidate_cap` candidate issue notes and writes today's daily note with a box to tick for each. Show the user where the daily note is and how to answer: tick a box under a proposal, or create a note in `<tracker_dir>/Issues/` with just `title` and `status: active` to track something by hand.

Finish with four lines: where the daily note appears, when the next run is, that `<tracker_dir>/사용법.md` (`Guide.md` in English) explains day-to-day use, and that `/issue-tracker:update` records what they know about an issue while `/issue-tracker:refresh` applies ticked boxes right away.
