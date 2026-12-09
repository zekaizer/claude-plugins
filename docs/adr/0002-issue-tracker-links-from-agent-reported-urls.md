# 2. issue-tracker: link tickets and threads to URLs the agents report

Date: 2026-12-09

## Status

Accepted. Amends the link rule of [ADR 0001](0001-issue-tracker-runner-owns-writes.md).

## Context

ADR 0001 strips every link from agent text and builds links only from a per-provider template. Most sources do not expose a URL pattern the user can write as a template, yet their tools already return each thread's or ticket's address. The notes therefore show tickets as bare ids even when the address is in front of the agent. Accepting a URL from an agent reopens a path ADR 0001 closed: a message can carry a phishing link and ask the agent to report it.

## Decision

- Discovery and tracking agents may report a URL per unit or anchor, taken only from a tool result that gives it as that thread's or ticket's own address, never from message text.
- The runner keeps a reported URL only when the ref is a valid unit or a clean anchor and the URL is a plain http(s) address of bounded length with no character that can end a markdown link or start markup.
- The runner stores the URLs in its state and renders every mention of a known unit or anchor as a link. Agent prose stays link-free; the summary names a ref and the runner substitutes the link.
- Per-provider message templates from ADR 0001 stay and take precedence for timeline lines.

## Consequences

- Tickets and threads become clickable without per-provider URL configuration.
- A URL is trusted to point where the tool said, so a source whose tools return attacker-controlled link fields can still place a misleading link. The character filter keeps such a link from forging controls or markup; it does not vouch for its destination.
- Stored URLs persist and are not re-verified; a moved ticket keeps its old link until an agent reports the new one.
