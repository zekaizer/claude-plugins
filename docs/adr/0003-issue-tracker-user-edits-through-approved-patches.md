# 3. issue-tracker: the user's edits reach notes as a patch the user approved

Date: 2026-12-10

## Status

Accepted. Adds a write path to [ADR 0001](0001-issue-tracker-runner-owns-writes.md). The approval step is replaced by [ADR 0008](0008-issue-tracker-applies-spoken-edits-at-once.md).

## Context

Users tell the tracker things the messages do not carry: a verbal promise, a corrected deadline, a ticket that belongs to an issue. Editing frontmatter and sections by hand is error-prone, so an `update` skill takes these in conversation. That conversation runs in the user's interactive session, which can also read messages through provider tools. ADR 0001 keeps every component that reads messages away from the vault, so this skill cannot simply write notes.

## Decision

- The skill never writes the vault. It turns what the user said into a JSON patch, and the runner applies it through `edit`, inside a run that holds the run lock.
- The patch may only append memo lines, set `title`, `status`, `exit_criteria` and the user's own `due`, and attach or detach threads and anchors. The runner checks the whole patch before changing anything: allowed keys and statuses, strict dates, units of a configured provider, none linked to another issue unless it is a chat room ([ADR 0009](0009-issue-tracker-several-issues-share-a-chat-room.md)), plain anchors, and single-line text without comment markers.
- Nothing is applied without a dry run whose added and removed lines the skill shows verbatim and the user approves. Memo lines come only from the user's own words, never from message text or tool output.
- Memo lines may keep links, unlike agent text: they are the user's words, approved as written.

## Consequences

- Users can correct an issue in one sentence and see the re-tracked state at once.
- The control on what enters a memo is the user's approval of the exact lines, not the runner's filter. A session steered by message content can propose a misleading line, but cannot apply it unseen.
- The runner's checks bound the structure of a note, not the meaning of what the user approves.
