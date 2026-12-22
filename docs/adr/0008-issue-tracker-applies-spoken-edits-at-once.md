# 8. issue-tracker: what the user says about an issue is applied at once

Date: 2026-12-22

## Status

Accepted. Replaces the approval step of [ADR 0003](0003-issue-tracker-user-edits-through-approved-patches.md); its patch format and the runner's checks stay.

## Context

ADR 0003 made the `update` skill show a draft and wait for approval before writing. The user had just said what they wanted, so the question mostly repeated it back. Since [ADR 0007](0007-issue-tracker-decides-without-asking.md) the tracker changes notes on its own judgment without asking, which left the user's own words as the only change that needed a second confirmation.

The approval also guarded against a session steered by message content writing a misleading memo line, because memo lines override what messages say.

## Decision

- The skill applies the patch at once and then shows the exact lines it changed, printed by the runner.
- It asks only when the user's words allow two different patches.
- Memo lines still come only from the user's own words, never from message text or tool output.

## Consequences

- Correcting an issue takes one sentence, which matters more now that corrections replace approvals.
- A steered session can write a misleading memo line before the user sees it. The line is shown right after, is dated, and stays inside the tracker's notes; sources remain read-only.
- Undoing a memo line is manual, because a patch can only append to the memo.
