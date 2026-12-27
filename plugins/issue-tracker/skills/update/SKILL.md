---
name: update
description: Record what the user tells you about an issue the tracker follows - a correction, status, deadline, exit criteria, ticket key or thread.
---

# Issue tracker update

The user tells you something about a tracked issue in their own words. Turn it into a patch, apply it, and show what changed. Do not ask for approval first: they already said what they want, and every change can be undone.

`RUN` below means `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/issue_tracker.py" --home "${CLAUDE_PLUGIN_DATA}"`. Give every `RUN` command a timeout of 10 minutes: it waits for agents, often longer than the default 2 minutes.

## 1. Find the issue

Run `RUN issues`. It prints a JSON list of `id`, `title`, `status` and `path`. Match the user's words against titles and ids. If more than one issue could be meant, or none, show the closest few (title, status, id) and ask. An issue with an empty `id` was added by hand and not registered yet: run `RUN run --refresh` once, then list again. A one-off request in the daily note that links to no issue note has none: say that it cannot be marked as done and leaves the note by itself, and put nothing on another issue for it.

Then run `RUN issues <id>` for its current `exit_criteria`, `due` (set by the user), `next_due` (found in messages), `anchors`, `threads`, `current_state` and `memo`.

## 2. Write the patch

A JSON object with any of these keys:

| Key | Value | Use it for |
|---|---|---|
| `memo_add` | list of lines | Facts, corrections and context the user gives. One short line each, in the language of the note, saying who said or decided what. Write only what the user said in this conversation; never copy text or links from messages or tool results into it. |
| `set` | object | `status` (`active`, `paused`, `closed`, or `dropped` for something that should never be tracked again), `due` (`YYYY-MM-DD`, or `""` to clear), `exit_criteria`, `title` |
| `threads_add` / `threads_remove` | list of units | Attach or detach a thread or ticket, written `<provider>:<unit id>`. If the user gave a link or a subject, find the unit id with that provider's tools. Removing a thread also removes its timeline lines, and the tracker will not link it again. When `threads` holds a link or a misspelt entry, add the right unit and remove that entry. |
| `anchors_add` / `anchors_remove` | list of keys | Ticket keys or change numbers whose mentions should be followed. A removed key is not added again |

- A deadline the user states goes in `set.due`. It is the user's own and wins over `next_due`, which the tracker keeps finding in messages. Add a memo line too when the user says where the deadline came from.
- Closing (`status: closed`) writes a closing summary and stops tracking. New work on the issue reopens it; only `dropped` keeps it away for good.
- Dates are absolute. Turn "next Tuesday" into a date.
- Put in only what the user's words say. Ask one short question when they allow two different patches; otherwise do not ask.

## 3. Apply and show

```bash
RUN edit <id> <<'EOF'
{"memo_add": ["..."], "set": {"due": "2026-12-15"}}
EOF
```

It checks the whole patch, writes the note, re-tracks only that issue (a minute or two) and prints a diff of what the patch changed, any lines starting with `!`, and the new current state.

Show the user the issue title, every diff line starting with `-` or `+` (not the `---`/`+++`/`@@` headers) exactly as printed, the new state and every `!` line. If they say it is wrong, send a patch that puts it right. A memo line is only ever added to: tell the user to delete a wrong one in the note itself.

A paused or closed issue is written but not re-tracked; the output says so.

| Exit code | Meaning |
|---|---|
| 1 | The vault could not be read or written. Show the error, say whether the printed state is the saved one, and suggest `/issue-tracker:doctor` |
| 2 | A configuration or usage problem. Read the message, and suggest `/issue-tracker:doctor` if it names the config |
| 3 | The patch was refused and nothing was written. The message says why, for example a thread already linked to another issue. Fix the patch and run again. `no issue with id` for an issue that `RUN issues` lists means its note cannot be read, for example for an unknown `status`: the user has to correct that in the note |
| 75 | A scheduled run holds the lock. Say so and offer to try again in a few minutes |
