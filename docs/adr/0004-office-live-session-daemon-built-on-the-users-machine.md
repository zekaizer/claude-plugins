# 4. office-live: a daemon in the user's desktop session, built from source on their machine

Date: 2026-12-10

## Status

Accepted.

## Context

`office-live` lets an agent in WSL2 read documents that are open in Word, Excel and PowerPoint, including unsaved content. Office exposes this only through COM, and a running instance is reachable only from a process in the same logon session at the same integrity level. Measured on Windows 11 with OpenSSH 9.5, a process reached through the sshd service (session 0) or started elevated in the user's session gets `MK_E_UNAVAILABLE`. A non-elevated process in the user's session attaches, also while the workstation is locked.

Starting a process per call is too slow for bursts of reads. Windows PowerShell 5.1 spends about 7 s binding COM members in each new process and over 6 s in `Add-Type`. A call that enters through sshd costs about 2.4 s before any work.

The plugin is distributed from a public repository to machines where nothing can be assumed beyond Windows 11 itself.

## Decision

- One daemon per user runs in the interactive session, non-elevated, and serves reads over HTTP on `127.0.0.1`. The WSL side reaches it through mirrored networking.
- The daemon binds a port that Windows assigns and writes it, with a token it generates at every start, to a file in its install directory. The client reads that file. A fixed port is not used because WSL mirrored networking reserves host port ranges, which made a fixed port fail to bind.
- The daemon is started on demand by running a scheduled task registered as "run only when the user is logged on" with limited privileges, and exits after an idle period. The task fixes the session and integrity level regardless of how the caller was started.
- The daemon is written in C# and compiled during setup with the .NET Framework compiler that ships with Windows (`csc.exe`, C# 5). The repository carries source only.
- All COM calls run on one STA thread fed by a queue, with an OLE message filter that retries rejected calls. They go through `IDispatch` by member name. C# `dynamic` is not used because its binder loads the Office type library on the first use of every interface, measured at 5 to 12 s each.
- The daemon only attaches to running instances and only reads. It never starts Office and never moves the selection, activates a window, saves or closes.

## Consequences

- Nothing has to be installed on Windows, and no binary is downloaded or committed.
- The daemon is limited to C# 5 and the .NET Framework class library; no NuGet packages.
- Its logic cannot be unit-tested on Linux. Verification is an integration test against real Office on a Windows machine.
- WSL2 in NAT mode needs its own port forward to reach the daemon. Machines that block unsigned executables cannot run it.
- Starting the daemon and running setup go through WSL interop; every read goes over the loopback socket.
- Adding writes later means a separate endpoint family, so that reads stay safe to allow unattended.
