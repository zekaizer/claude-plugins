# 5. office-live: raw COM property reads behind a setup allowlist

Date: 2026-12-16

## Status

Accepted. Extends [ADR 0004](0004-office-live-session-daemon-built-on-the-users-machine.md), whose decisions all stand. [ADR 0006](0006-office-live-raw-com-calls-for-the-allowed-applications.md) supersedes the limit to property reads and the separate switch for calls.

## Context

The daemon answers a fixed set of endpoints written for Word, Excel and PowerPoint. A question about another automation server, or about a part of those three that no endpoint covers, cannot be answered without first writing and shipping an endpoint. The users of this plugin meet such questions occasionally and for a short time, which does not pay for a typed endpoint each.

The daemon's attach and call layers are not tied to an application: it attaches by ProgID through the running object table and calls members by name through `IDispatch`. Exposing that layer directly is little code. What it puts at risk is the property ADR 0004 gives the plugin: every endpoint reads, so reads are safe to allow unattended.

`IDispatch` does not tell a read from a write. A method can fetch a folder or send a mail, and nothing in the call says which. The only distinction the protocol carries is the invoke kind: property get, property put, method.

Servers do not all enforce the invoke kind. Measured on Excel 16.0, a method invoked with the property-get flag alone runs: `Application.Calculate` did, and `Worksheets.Add` added a sheet. Word and `Scripting.Dictionary` refuse the same call.

An object's type information reaches the daemon as a proxy to the server. Enumerating the members of Excel's application object through it takes 3 to 4 s; binding one name takes one call. The proxy does not implement `ITypeInfo::GetIDsOfNames`.

An agent with unrestricted shell access in WSL2 can already drive COM through `powershell.exe`, at about 7 s per process (ADR 0004). A raw endpoint therefore adds no capability to such an agent. What it changes is what a user can approve in advance, and what a plugin update could open without the user choosing it.

## Decision

- The daemon gets a second endpoint family, `raw/list`, `raw/describe` and `raw/get`, next to the typed endpoints. The typed endpoints do not change.
- Raw access is off until the user turns it on. `setup --raw <ProgID,...>` writes the ProgIDs the daemon may attach to; a setup without `--raw` removes that list. The daemon refuses every raw request for a ProgID that is not on it, and all of them when there is no list. The check is in the daemon, so a broad permission rule on the client script does not open it.
- A raw request names one ProgID and one chain of members, and the daemon evaluates the whole chain within that request. No object handle outlives a request, which keeps the rule that every proxy is released before the next request is taken.
- `raw/get` reads properties only. For every member in the chain the daemon binds the name in the object's type information and proceeds only when that is a readable property. It then calls the member id of that binding, with the property-get flag alone and with no more arguments than the property declares, so the member that runs is the one that was checked. An object without type information is refused.
- Method calls and property writes are not part of this decision. If they are added, they are a separate endpoint and a separate setup switch, so that turning on raw reads never turns them on.
- The daemon still attaches only to running instances. Monikers, the running object table listing, and `CoCreateInstance` are not exposed: the first two would step around the ProgID list, and the last starts an application.
- The skill that documents the raw commands is invoked by the user only. Its description is not loaded into sessions, and the model cannot open it on its own.

## Consequences

- A server whose useful reads are methods is out of reach of `raw/get`. Outlook is one: `ActiveExplorer` and `GetDefaultFolder` are methods.
- A property whose getter has side effects is still called. The property-only rule narrows what a read can do; it does not prove that nothing changes.
- `raw/describe` enumerates the members and takes seconds on a large object.
- A raw read reaches everything the allowed application can show its user, not only the documents that are open. The ProgID list is where the user accepts that.
- Running setup again after a plugin update turns raw access off unless `--raw` is passed again.
- Values that come back are content, as document text is, and can carry text written to steer an agent.
