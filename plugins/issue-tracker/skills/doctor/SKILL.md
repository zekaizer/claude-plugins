---
name: doctor
description: Check the issue tracker installation. Use when the daily note did not appear, a run failed, or the user asks whether the tracker is healthy.
---

# Issue tracker doctor

Run:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/issue_tracker.py" --home "${CLAUDE_PLUGIN_DATA}" doctor
```

Report each `FAIL` line with its suggested fix, and the last run line. If everything is `ok` but the user still has a problem, read the newest `.log` file in `${CLAUDE_PLUGIN_DATA}/log/`, which holds everything that went wrong in a run (the daily note names only what affects the user), then test the failing part with `probe vault` or `probe <provider name>` in place of `doctor`.

Fix problems the user asks you to fix. Do not edit `config.toml` or guides without saying what you are changing.
