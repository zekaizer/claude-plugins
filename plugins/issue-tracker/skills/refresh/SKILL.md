---
name: refresh
description: Apply what the user changed in the issue tracker's notes now and re-track those issues, without waiting for the next scheduled run.
---

# Issue tracker refresh

Run, adding issue ids (like `iss-20261209-01`) after `--refresh` if the user named specific issues, and with a timeout of 10 minutes, as each issue takes a minute or two:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/issue_tracker.py" --home "${CLAUDE_PLUGIN_DATA}" run --refresh
```

When the user names an issue by its title, look its id up first. The same command with `issues` in place of `run --refresh` lists every `id`, `title` and `status`. If more than one could be meant, ask.

This tracks the named issues, or with none named the issues the user edited by hand (a note they just created only gets its id: look it up with `issues` and name it), and rewrites today's daily note. It skips discovery and the summary. Exit code 75 means the scheduled run is in progress; say so and do not retry in a loop. If the timeout cuts it off, what was tracked is kept: run it once more for the rest. Named issues are all tracked again, so name fewer at a time then.

Relay the output: how many notes were written and every line starting with `!`, among them any id that was not tracked and why.
