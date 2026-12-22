# 9. issue-tracker: several issues share a chat room

Date: 2026-12-23

## Status

Accepted.

## Context

A unit (mail thread, ticket, reply thread) belonged to at most one issue, and a request was stored under its unit. That rule keeps one matter from being tracked twice. In a messenger the only unit is often a room, where several matters run side by side. The first matter found took the room, and every later one was merged into its issue or passed over. In a simulated week of chat, one issue held seven unrelated matters.

## Decision

- A provider can declare `rooms = true`: its units are rooms. The default is false and changes nothing.
- A room can be linked to any number of issues. Tracking an issue takes only the messages about it and is told the titles of the other issues in the room.
- A request from a room is stored under the room and the message that asked, so one room holds several.
- What kept matters from being tracked twice is replaced for rooms: discovery sees where each open issue stands, reports the messages that raise a new one, and the runner drops it when an existing issue already cites all of them.

## Consequences

- Separating the matters of a room rests on the model, where the runner used to enforce one issue per unit. Two issues for one matter are possible.
- Every active issue that holds a room is tracked whenever the room is active, so a messenger costs more calls than mail.
- Existing issues keep the rooms they hold. Setting `rooms` does not split an issue that already mixes matters.
