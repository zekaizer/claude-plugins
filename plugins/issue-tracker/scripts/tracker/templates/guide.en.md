# How to use the issue tracker

> The tracker maintains this note and replaces it when the plugin is updated. Keep your own notes in `Instructions.md` or in an issue's memo. Remove `guide_version` from the frontmatter and the tracker leaves this note alone.

At a set time (weekday mornings by default) the tracker reads your mail, chat and tickets and updates the issue notes (`Issues/`) and that day's daily note (`Daily/YYYY-MM-DD.md`). Your part is to read. The tracker finds, groups and closes issues without asking; step in only when you notice something wrong.

## Morning: read the daily note

| Section | What it holds | What to do |
|---|---|---|
| Summary | `Do today`: open requests to you and what you promised. A one-off request that is no issue shows up once. `Watch`: issues tied together, a ticket status that disagrees with reports, a deadline nearing on a blocked issue. The numbers next to an issue name are its metrics | Read it first and work from the top |
| Metrics | Per issue: quiet days, blocked days, requests waiting on you and on others, days until due | Look at issues that are long quiet or close to due |
| Changes by issue | Facts recorded since yesterday, and issues the tracker created, grouped, closed or reopened. `Not tracked` names what fell outside the daily cap | If something is wrong, see "Correcting a mistake" |
| Operations | Failures, delays and anything skipped | Run `/issue-tracker:doctor` if a problem repeats |

Tickets and threads are shown as links when the tracker knows their address.

## What the tracker does by itself

- It makes an issue of anything you have a part in that takes more than a day. There is a daily cap; what falls outside it is found again when it gets new messages.
- It groups threads and tickets about the same problem into that issue.
- It closes issues that are finished, and issues that have been quiet for long (14 days by default) with no deadline ahead. It reopens them when they move again.

## Correcting a mistake

A correction is final; the tracker does not undo it.

| What is wrong | In the issue note | Afterwards |
|---|---|---|
| It is not an issue | `status: dropped` | Never created or reopened again |
| A thread does not belong | Remove it from `threads` | The lines that came from it go, and it is not linked again |
| A ticket key does not belong | Remove it from `anchors` | It is not added again |
| Closed but not finished | `status: active` | Not closed on the tracker's judgment again, only by you or after a long silence |

You can also just tell `/issue-tracker:update`.

## An issue note

| Part | Written by | What it is |
|---|---|---|
| Frontmatter | Both | `status`, `exit_criteria`, `anchors`, `threads` and more; see "What you can change" below |
| Current state | Tracker | Rewritten when new messages arrive or you changed something. Edits here are overwritten; put corrections in the memo |
| Timeline | Tracker | Facts from messages, by date. Unlinking a thread removes the lines that came from it, and only those |
| Closing summary | Tracker | Outcome, decisions and loose ends, written when the issue is closed |
| Memo | You | The tracker never edits it; it only appends lines you approved in `/issue-tracker:update`. What you write here overrides what messages say |

## Telling the tracker what you know

The easiest way is `/issue-tracker:update` in Claude Code, for example: "SMMU issue: the vendor will send a patch by next Tuesday, set the due date to that day." It shows the change as a draft, applies it once you approve, re-tracks the issue at once and shows its new current state.

You can also edit the note yourself. For a tracked (`active`) issue, a change to the memo, struck lines, `exit_criteria`, `anchors` or `threads` is picked up by the next run (or a `/issue-tracker:refresh` that names no issue), which rewrites the current state even when no new message arrived. A paused or closed issue picks it up once it is tracked again.

| You do | Result |
|---|---|
| Write a correction or context in the memo | The current state is rewritten to agree with it |
| Strike a wrong timeline line with `~~` | The line stays but is ignored, and state that rested on it goes |
| Fill in `exit_criteria` | The issue is closed once it is met |
| Put a date (`YYYY-MM-DD`) in `due` | That is the deadline, ahead of the one found in messages (`next_due`) |
| Add `<provider>:<id>` to `threads` | That thread is followed, starting with its recent history |
| Add a ticket key to `anchors` | Threads mentioning the key are found and linked |
| Set `status` to `paused`, `closed`, `active` or `dropped` | Tracking stops, the issue closes with a closing summary, tracking resumes, or the issue is never tracked again |
| Create a note in `Issues/` with only `title` and `status: active` | Tracked by hand from the next run |

## Changing how the tracker judges

Write in `Instructions.md` what counts as an issue, whose requests come first and how the summary should read. The next run follows it.

## Skills

| Skill | When |
|---|---|
| `/issue-tracker:update` | Record something you learned about an issue, after a draft |
| `/issue-tracker:refresh` | Apply what you changed in the notes now instead of at the next run |
| `/issue-tracker:doctor` | The daily note did not appear or a run failed |
| `/issue-tracker:setup` | Change message sources, the vault or the schedule |

## What the tracker never touches

- An issue's memo, apart from appending lines you approved in `/issue-tracker:update`
- Frontmatter keys and sections you added to an issue note
- `Instructions.md`
- Your message sources: it only reads them, and never sends, edits or deletes anything
