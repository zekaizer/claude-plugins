task: close

An issue was closed. INPUT has the `issue`: its `title`, `exit_criteria`, last `current_state`, `timeline` (the latest part when it is long) and the user's `memo`. `user` holds the user's own accounts and names. Write its closing summary.

Return `summary`: three to six short bullet lines (each starting with `- `) covering the outcome, the main decisions, and anything left open (unanswered requests, unkept commitments, unresolved questions). Use only what INPUT says. Lines struck through with `~~` were marked wrong by the user: ignore them. The memo holds the user's corrections and overrides the timeline.

No markdown other than the bullets, no links. Write in the language named in `language` and follow `style`.
