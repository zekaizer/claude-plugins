---
name: refresh
description: Apply what the user changed in the issue tracker's notes now and re-track those issues, without waiting for the next scheduled run.
---

# Issue tracker refresh

Run, adding issue ids (like `iss-20261209-01`) after `--refresh` if the user named specific issues:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/issue_tracker.py" --home "${CLAUDE_PLUGIN_DATA}" run --refresh
```

This tracks the named issues, or with none named the issues the user edited by hand, and rewrites today's daily note. It skips discovery and the summary. Exit code 75 means the scheduled run is in progress; say so and do not retry in a loop.

Relay the output: how many notes were written and every line starting with `!`.
