# 6. office-live: raw COM calls methods and sets properties for the allowed applications

Date: 2026-12-16

## Status

Accepted. Supersedes two decisions of [ADR 0005](0005-office-live-raw-com-reads-behind-a-setup-allowlist.md): that raw access reads properties only, and that calls would need a setup switch of their own. Narrows the rule of [ADR 0004](0004-office-live-session-daemon-built-on-the-users-machine.md) that the daemon only reads to the typed endpoints and `raw/get`.

## Context

ADR 0005 limited raw access to property reads. That leaves out the applications whose object model is built from methods. Outlook is one: `ActiveExplorer`, `GetDefaultFolder` and the `Item` of its collections are methods, so nothing past its top-level objects can be read. It also leaves out every task that is not a read.

The user who names an application with `setup --raw` is the owner of that application's data and runs the daemon as themself. Raw access exists for work no typed endpoint covers, and a second switch for calls would be asked for every time it is used.

ADR 0005 recorded that an agent with unrestricted shell access can already drive COM through `powershell.exe`. Calls through the daemon add speed and structure, not capability, for such an agent.

## Decision

- `setup --raw <ProgID,...>` allows everything the automation interface of the named applications offers. There is no second switch.
- `raw/call` evaluates a chain whose steps may be properties or methods. `raw/set` assigns a value to the property at the end of a chain. `raw/describe` follows a chain of either kind.
- `raw/get` keeps the property-only check of ADR 0005, and `raw/list` is unchanged. These two are the raw commands that are safe to allow unattended.
- The commands that may run a method take POST. The client sends a POST again only when the first attempt never reached a daemon; after any other failure, or a timeout, it reports and leaves the decision to the caller.
- Everything else in ADR 0005 stands: off until setup names the applications, the list checked in the daemon, one chain per request with no handle kept, attaching to running instances only, a skill that only the user invokes.

## Consequences

- An allowed application can be made to do anything its user can do in it through automation: send mail, delete, save over a file, run a macro and through it any program.
- Text inside a document or a message can steer an agent into such a call. The ProgID list and the permission rules on the client's `raw call`, `raw set` and `raw describe` commands are what stands between the two.
- A call that the client timed out on may still finish in the application. A caller that repeats it without reading the state first can run it twice.
- Arguments are strings, numbers and booleans. A method that takes an object, or returns a value through an argument, cannot be called.
- The plugin no longer only reads. Its documentation says so where it describes raw access.
