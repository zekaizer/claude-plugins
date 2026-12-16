---
name: setup
description: Install, update or remove the office-live daemon on Windows.
disable-model-invocation: true
---

# office-live setup

`OL` below means `"${CLAUDE_PLUGIN_ROOT}/scripts/office-live" --home "${CLAUDE_PLUGIN_DATA}"`.

If the user passed `--uninstall`, run `OL uninstall`, report that the daemon, its scheduled task and `%LOCALAPPDATA%\office-live` are gone, and stop.

## 1. Check the environment

- This session must run in WSL2 on the Windows machine where Office is open. If `/proc/sys/fs/binfmt_misc/WSLInterop` and `WSLInterop-late` are both missing, say so and stop.
- The daemon is reached on `127.0.0.1`, which needs mirrored networking. Run `wslinfo --networking-mode`. If it prints `nat`, tell the user to add the lines below to `%USERPROFILE%\.wslconfig`, run `wsl --shutdown` from Windows, and start again. Do not edit that file yourself.

  ```
  [wsl2]
  networkingMode=mirrored
  ```

## 2. Build and register

Run `OL setup`. If the user passed `--raw <ProgID,...>`, pass it on unchanged: `OL setup --raw <ProgID,...>`. It names the applications the raw commands may read and drive: once named, an application can be made to do anything its automation interface offers. Never add `--raw` or a ProgID the user did not type. A setup without `--raw` turns raw access off.

Setup compiles the daemon with the .NET Framework compiler that ships with Windows, puts it in `%LOCALAPPDATA%\office-live`, and registers a scheduled task named `office-live` that runs only while the user is logged on, without elevation. It needs no administrator rights and replaces an earlier install.

If it fails, show the output. A `csc failed` message carries the compiler errors.

## 3. Verify

Run `OL health`, then `OL list`.

- `health` starts the daemon through the scheduled task and prints its version. Exit code 4 means it did not start: read `daemon.log` in the directory that `setup` printed.
- `list` shows each Office app and its open documents. An app the user has open but that shows `"running": false` is running elevated or in another session. Office and the daemon must both run as the logged-on user without "Run as administrator".

With `--raw`, also run `OL raw list` and report which of the named applications are running.

Tell the user that `/office-live:read` is ready, and that after a plugin update they need to run this setup again. With `--raw`, add that `/office-live:raw` now reads and drives the named applications, and that the next setup turns it off unless `--raw` is passed again.
