---
name: doctor
description: Check the issue tracker installation. Use when the daily note did not appear, a run failed, or the user asks whether the tracker is healthy.
---

# Issue tracker doctor

Run:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/issue_tracker.py" --home "${CLAUDE_PLUGIN_DATA}" doctor
```

Report each `FAIL` line with its suggested fix, and the last run line. Where a fix says `issue_tracker.py <command>`, run the command above with `<command>` in place of `doctor`. If everything is `ok` but the user still has a problem, read the newest `.log` file in `${CLAUDE_PLUGIN_DATA}/log/`, which holds what went wrong in a run (the daily note names only what affects the user). A run that died before it could open the log, on a broken `config.toml` for example, left its error only in `journalctl --user -u issue-tracker`. Then test the failing part with `probe vault` or `probe <provider name>` in place of `doctor`.

To make today's note again after a fix, use `run` in place of `doctor`. It takes 5 to 15 minutes, longer than a foreground command may, so run it in the background and wait for it to end.

Fix problems the user asks you to fix. Do not edit `config.toml` or guides without saying what you are changing.
