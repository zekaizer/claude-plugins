---
name: update
description: Record what the user tells you about an issue the tracker follows - a correction, status, deadline, exit criteria, ticket key or thread - after showing them a draft to approve.
---

# Issue tracker update

The user tells you something about a tracked issue in their own words. Turn it into a patch, show the change as a draft, and apply it only after they approve. The runner writes the note and re-tracks that issue at once.

`RUN` below means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/issue_tracker.py" --home "${CLAUDE_PLUGIN_DATA}"`.

## 1. Find the issue

Run `RUN issues`. It prints a JSON list of `id`, `title`, `status` and `path`. Match the user's words against titles and ids. If more than one issue could be meant, or none, show the closest few (title, status, id) and ask. An issue with an empty `id` was added by hand and not registered yet: run `RUN run --refresh` once, then list again.

Then run `RUN issues <id>` for its current `exit_criteria`, `due` (set by the user), `next_due` (found in messages), `anchors`, `threads`, `current_state` and `memo`.

## 2. Write the patch

A JSON object with any of these keys:

| Key | Value | Use it for |
|---|---|---|
| `memo_add` | list of lines | Facts, corrections and context the user gives. One short line each, in the language of the note, saying who said or decided what. Write only what the user said in this conversation; never copy text or links from messages or tool results into it. |
| `set` | object | `status` (`active`, `paused`, `closed`, or `dropped` for something that should never be tracked again), `due` (`YYYY-MM-DD`, or `""` to clear), `exit_criteria`, `title` |
| `threads_add` / `threads_remove` | list of units | Attach or detach a thread or ticket, written `<provider>:<unit id>`. If the user gave a link or a subject, find the unit id with that provider's tools. Removing a thread also removes its timeline lines, and the tracker will not link it again. |
| `anchors_add` / `anchors_remove` | list of keys | Ticket keys or change numbers whose mentions should be followed. A removed key is not added again |

- A deadline the user states goes in `set.due`. It is the user's own and wins over `next_due`, which the tracker keeps finding in messages. Add a memo line too when the user says where the deadline came from.
- Closing (`status: closed`) writes a closing summary and stops tracking. Say so in the draft.
- Dates are absolute. Turn "next Tuesday" into a date and show it.

## 3. Show the draft

Pipe the patch to a dry run:

```bash
RUN edit <id> --dry-run <<'EOF'
{"memo_add": ["..."], "set": {"due": "2026-12-15"}}
EOF
```

It prints a unified diff and writes nothing. Show the user the issue title, then every line starting with `-` or `+` (not the `---`/`+++`/`@@` headers) exactly as printed, followed by one plain sentence per change. Never paraphrase the lines in place of showing them: the user approves the exact text that will be written. Then ask whether to apply. Exit code 3 means the patch was refused; the message says why, for example a thread already linked to another issue. Fix the patch and dry-run again. Exit code 2 is a configuration or usage problem: read the message, and suggest `/issue-tracker:doctor` if it names the config.

## 4. Apply

Only after the user approves, run the same command without `--dry-run`. It writes the note, re-tracks only that issue right away (a minute or two) and prints its new current state, plus lines starting with `!` for anything that went wrong. Show the new state and every `!` line. A paused or closed issue is written but not re-tracked; the output says so. Exit code 1 means a write to the vault failed: show the error, say whether the printed state is the saved one, and suggest `/issue-tracker:doctor`.

If the user asks for changes instead, revise the patch and go back to step 3. Exit code 75 means a scheduled run holds the lock: say so and offer to try again in a few minutes.
