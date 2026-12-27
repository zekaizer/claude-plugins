# 1. issue-tracker: a stdlib Python runner owns all writes; agents only return JSON

Date: 2026-12-09

## Status

Accepted. Link rule amended by [ADR 0002](0002-issue-tracker-links-from-agent-reported-urls.md); user edit path added by [ADR 0003](0003-issue-tracker-user-edits-through-approved-patches.md); checkbox proposals replaced by [ADR 0007](0007-issue-tracker-decides-without-asking.md).

## Context

The issue tracker reads untrusted messages (mail, chat, tickets) with an LLM and maintains notes in the user's vault. An agent that both reads those messages and edits notes can be steered by message content, and its edits can only be checked after the fact. The tool is for one person, must run unattended from a timer on Linux and WSL2, and must work with whatever message sources and vault access that person already has, including machines where installing Python packages is not possible.

## Decision

- A Python 3.11+ runner using only the standard library owns ordering, time windows, date arithmetic, state, and every note write.
- LLM work is done by headless `claude -p` calls. Each call pins `--permission-mode dontAsk`, an explicit tool list and a JSON Schema, and the runner uses only the structured output.
- Agents are split by what they can touch. Analysis agents get read-only provider tools and no vault access. The vault is written either by the runner directly (a local folder) or by a vault agent that holds only vault tools and never sees message content.
- Providers and the vault are described by user-written guides plus allow rules. The plugin defines no provider contract and names no provider.
- Agent text is reduced to inert single lines before it reaches a note. Links are built by the runner from a per-provider template. A checkbox counts only when its id matches a proposal the runner opened.
- Progress is recorded in the notes themselves: timeline lines carry a message ref, and a rerun adds only refs that are missing.

## Consequences

- The runner hands an agent that reads messages no write-capable tool, and a call that no rule allows is denied. The allow rules in the user's own settings count too: one that lets Claude write or send with a tool lets these agents use it as well.
- Supporting a new message source needs a guide and allow rules, not code.
- The runner cannot verify that an agent read every message. A window advances only for providers the agent reports as covered, which bounds the risk but does not remove it. The exception is a provider that holds no thread of an issue: tracking that issue does not wait for it, since discovery searches it.
- Vault agent mode costs one extra call per write and relies on the agent copying text verbatim; the runner compares what was stored with what it sent and treats a difference as a failed write.
- Moving to a fixed pipeline later means replacing the agent calls, not the note model or the state.
