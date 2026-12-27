# 7. issue-tracker: the tracker decides without asking, the user corrects

Date: 2026-12-22

## Status

Accepted. Replaces the checkbox proposals of [ADR 0001](0001-issue-tracker-runner-owns-writes.md). The patch of [ADR 0003](0003-issue-tracker-user-edits-through-approved-patches.md) stays; its approval step is replaced by [ADR 0008](0008-issue-tracker-applies-spoken-edits-at-once.md).

## Context

The tracker asked the user to approve every new issue, uncertain link, ticket key, close and reopen. Unanswered questions stayed for days and came back after they expired, so a user who only wants to read faced dozens of open choices each morning, however few were new. The judgment behind them comes from a mid-tier model and is sometimes wrong.

## Decision

- The tracker creates, links, closes and reopens issues itself. Nothing it writes waits for an answer.
- Whatever it did appears in the daily note of that day. What a refresh or a run on an unscheduled day did appears once more, in the note of the next scheduled run, which is the one the user reads.
- The user corrects by editing the issue note or through the `update` skill, and a correction is final: a thread or ticket key the user removed is not attached again, an issue the user reopened is not closed on the agent's word again, and a dropped issue never comes back.
- Volume is bounded by a daily cap on new issues. What falls outside the cap is named once and found again when it gets new messages; there is no backlog.
- Answers the user ticked before this change are applied once on the first run.

## Consequences

- Doing nothing keeps the notes the same length.
- A wrong judgment, or a message written to provoke one, now changes a note without approval. The damage is limited to the tracker's own notes, is shown the same day and can be undone; sources stay read-only.
- A relevant thread can go untracked until it is active again.
- Correcting needs more effort than ticking a box, which is acceptable only while mistakes are rare. The rate has to be measured on real runs.
