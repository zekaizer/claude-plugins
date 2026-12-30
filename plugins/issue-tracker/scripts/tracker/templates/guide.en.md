# How to use the issue tracker

> The tracker maintains this note and replaces it when the plugin is updated. Keep your own notes in `Instructions.md` or in an issue's memo. Remove `guide_version` from the frontmatter and the tracker leaves this note alone.

At a set time (weekday mornings by default) the tracker reads your mail, chat and tickets and updates the issue notes (`Issues/`) and that day's daily note (`Daily/YYYY/MM/YYYY-MM-DD.md`). Your part is to read. The tracker finds, groups and closes issues without asking; step in only when you notice something wrong.

## Morning: read the daily note

| Section | What it holds |
|---|---|
| Do today | Open requests to you, what you promised and work of yours that is not finished: up to five, what matters most for your work first, with the reason in brackets (for an issue on its last day also the hour, when one is stated) and what is new, or else where it stands, on the line below. The rest has one line each under the folded `Also to do`; what has been quiet for long (14 days by default) and has no deadline, or one more than a week past, goes under `Unanswered for long`. A one-off request that is no issue stays until it is done, also when you only promised it, for three notes at most and once more in the last note before its deadline. Of these, errands that nobody's work depends on, such as leave, training and events, are gathered under the folded `Chores`; its title says how many of them are due before the next note |
| What changed | Up to three changes that touch your work in issues not among the numbered to-dos above, and issues whose deadline comes before the next note. The rest has one line each, the latest news, under the folded `Also changed`, where threads the tracker grouped follow `Linked`. An issue it created, closed or reopened is marked next to its name. `Seen but not tracked` names what fell outside the daily cap |
| Not completed | A source that could not be reached, an issue that could not be read, or something you wrote in a note that has no effect (once a week until you correct it). The section is absent when there is nothing. Run `/issue-tracker:doctor` if a source or an issue fails again and again |

Where an ongoing issue stands is in the `Current state` of its note; open it when you need it. Tickets and threads are shown as links when the tracker knows their address.

## What the tracker does by itself

- It judges your part in each issue (`role`) and what is at stake for the work (`impact`) and orders the note by them. Ordinary progress you are only copied on is not tracked.
- It makes an issue of anything you have a part in that takes more than a day. There is a daily cap; what falls outside it is found again when it gets new messages.
- It groups threads and tickets about the same problem into that issue.
- Of the issues in which you owe no answer, it closes the finished ones and those that have been quiet for long (14 days by default) with no deadline ahead. A finished one reopens when new work comes up, a quiet one on any news.
- When you only wait for others in an issue and a deadline passes, the next note says so once, as `promised date passed` next to the name. If a new date is set and passes too, it says so again.

## Correcting a mistake

What you correct as described below stays through every later tracking. `role`, `impact`, `favored`, `next_due`, `waiting_on_me` and `waiting_on_others` are the tracker's own values. Do not edit them: news overwrites what you change there, and until then a to-do may be missing or out of order. Put a deadline in `due` and anything else in the memo.

| What is wrong | In the issue note | Afterwards |
|---|---|---|
| It is not an issue | `status: dropped` | Never created or reopened again |
| A thread does not belong | Remove it from `threads` | The lines and to-dos that came from it go, and it is not linked again |
| A ticket key does not belong | Remove it from `anchors` | It is not added again |
| It matters but ranks low, or the other way round | Add a line to the memo ("this is my decision") | Judged again with the memo at the next tracking. For a whole kind of matter, write it in `Instructions.md` |
| Something you already did is still under `Do today` | Add a line to the memo ("answered by phone on 12/18"). If the issue is finished, `status: closed` | The tracker knows only what messages say. With the memo it is gone from the next run on, though a `due` you set may keep it there until that day. A one-off request without a link to an issue note cannot be marked; it goes after the notes named above |
| Closed but not finished | `status: active` | Not closed on the tracker's judgment again, only by you or after a long silence |

You can also just tell `/issue-tracker:update`.

## An issue note

| Part | Written by | What it is |
|---|---|---|
| Frontmatter | Both | `status`, `exit_criteria`, `anchors`, `threads` and more, as far as they have a value; see "Telling the tracker what you know" below |
| Current state | Tracker | Rewritten when new messages arrive or you changed something. Edits here are overwritten; put corrections in the memo |
| Timeline | Tracker | Facts from messages, by date. Unlinking a thread removes the lines that came from it, and only those |
| Closing summary | Tracker | Outcome, decisions and loose ends, written when the issue is closed |
| Memo | You | The tracker never edits it; it only appends what you say in `/issue-tracker:update`. What you write here overrides what messages say |

## Telling the tracker what you know

The easiest way is `/issue-tracker:update` in Claude Code, for example: "SMMU issue: the vendor will send a patch by next Tuesday, set the due date to that day." It applies the change, re-tracks the issue at once, and shows the lines it changed and the new current state.

You can also edit the note yourself. For a tracked (`active`) issue, a change to the memo, struck lines, `exit_criteria`, `anchors` or `threads` is picked up by the next run (or a `/issue-tracker:refresh` that names no issue), which rewrites the current state even when no new message arrived. A paused or closed issue picks it up once it is tracked again.

A key without a value is not written. When a key from the table is not in the note, add it as a property (`Add property` in Obsidian). To take back what you set, delete the value or the key.

| You do | Result |
|---|---|
| Write a correction or context in the memo | The current state is rewritten to agree with it |
| Strike a wrong timeline line with `~~` | The line stays but is ignored, and state that rested on it goes |
| Fill in `exit_criteria` | The issue is closed once it is met and you owe no answer, unless you reopened it yourself. Several lines or a list are fine |
| Put a date (`YYYY-MM-DD`) in `due` | That is the deadline, ahead of the one found in messages (`next_due`). `2026/12/18` works too; unless it starts with the year it has no effect |
| Add `<provider>:<id>` to `threads` | That thread is followed, starting with its recent history |
| Add a ticket key to `anchors` | Threads that mention the key from then on are found and linked. Put an older one in `threads` |
| Set `status` to `paused`, `closed`, `active` or `dropped` | Tracking stops, the issue closes with a closing summary (and reopens when new work comes up), tracking resumes, or the issue is never tracked again |
| Create a note in `Issues/` with only `title` and `status: active` | Tracked by hand from the next run |

## Changing how the tracker judges

Write in `Instructions.md` what counts as an issue, which people and projects matter most and how the summary should read. The next run follows it.

## Skills

| Skill | When |
|---|---|
| `/issue-tracker:update` | Say something you learned about an issue |
| `/issue-tracker:refresh` | Apply what you changed in the notes now instead of at the next run |
| `/issue-tracker:doctor` | The daily note did not appear or a run failed |
| `/issue-tracker:setup` | Change message sources, the vault or the schedule |

## What the tracker never touches

- An issue's memo, apart from appending what you say in `/issue-tracker:update`
- Frontmatter keys and sections you added to an issue note
- `Instructions.md`
- Your message sources: it is given read-only tools and told never to send, edit or delete anything. If your own Claude Code settings allow sending or writing, that permission holds for the tracker too
