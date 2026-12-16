# office-live

Reads documents open in Word, Excel and PowerPoint on Windows from Claude Code in WSL2, including unsaved content.

Claude asks a small daemon in your Windows desktop session, and the daemon asks the running Office apps over COM. Claude sees the document as it is on screen: text you have not saved, the cells you selected, the slide you are on. Nothing is written back.

## Requirements

- Windows 11 with WSL2 in mirrored networking mode (`networkingMode=mirrored` under `[wsl2]` in `%USERPROFILE%\.wslconfig`)
- Microsoft Office desktop apps, running as your normal user and not "as administrator"
- Claude Code running inside WSL2, with `curl` and `bash`

Nothing else is installed on Windows. Setup compiles the daemon from the C# source in this plugin with the .NET Framework compiler that ships with Windows.

## Install

```
/plugin marketplace add zekaizer/claude-plugins
/plugin install office-live@lukelee
/office-live:setup
```

Run `/office-live:setup` again after every plugin update. `/office-live:setup --uninstall` removes the daemon, its scheduled task and its files.

`/office-live:setup --raw <ProgID,...>` also turns on [raw COM reads](#raw-com-reads) for the applications you name.

## Use

Ask about what you have open: "summarize the doc I have open in Word", "what is wrong with the formula in the cell I selected", "tighten the wording on this slide". The `read` skill lists the open documents and fetches the parts it needs.

## What it reads

| App | Structure | Content |
|---|---|---|
| Word | Headings with their level, position and section end | Text by position as the final document reads (tracked deletions left out, list numbers, footnotes), tables as tab-separated rows, headers, footers and text boxes, comments, tracked changes, search, pictures and shapes, any range as an image, the selection |
| Excel | Worksheets with their used range, tables, filter, defined names | Any range as values, formulas or displayed text, with its merged areas and hidden rows and columns, notes and threaded comments, search, charts with their data and as images, pictures and shapes, the selection |
| PowerPoint | Slides with their titles and sections | Every shape of a slide with its kind, text and outline levels, connectors with the shapes they join, SmartArt nodes, chart data, tables and speaker notes, comments, search, a slide or a shape as an image, the slide on screen |

## Raw COM reads

For a question no command above answers, the daemon can read properties of a running application directly: one that the plugin does not cover, or a part of Word, Excel or PowerPoint that no command returns.

It is off until you name the applications by ProgID:

```
/office-live:setup --raw Excel.Application,Visio.Application
```

Then ask through `/office-live:raw`, for example `/office-live:raw which conditional formats does the active sheet have?`. Claude does not open that skill on its own.

- The list holds what the last setup named. A setup without `--raw`, such as the one after a plugin update, turns raw reads off.
- A raw read follows a chain of properties from the application object, such as `ActiveWorkbook`, `Worksheets`, `Item(1)`, `Name`. It cannot call a method or set a value.
- It reaches everything the application can show you, not only the documents that are open.

## How it stays safe

- The daemon listens on `127.0.0.1` only, on a port Windows assigns at start. It writes the port and a random token to `%LOCALAPPDATA%\office-live\endpoint`, and refuses requests without that token. The token changes every time the daemon starts.
- The daemon only attaches to applications that are already running: Word, Excel and PowerPoint, and those you named with `--raw`. It never starts one.
- Every endpoint reads. None changes a document, moves the selection, activates a window, saves or closes.
- A raw read is checked member by member against the application's type information and goes ahead only for a readable property. The check does not rely on the application refusing a method that is called as a property: Excel does not refuse. A property that changes something when it is read is still read.
- The daemon refuses a raw read for an application that is not on your list, whatever the client asks.
- Images travel in the response. Excel and PowerPoint can only export to a file, so the daemon has them write into `%LOCALAPPDATA%\office-live\tmp` and deletes the file before it answers. The client keeps the PNG in the plugin data directory for a day.
- The daemon runs as you, without elevation, and exits after 15 minutes without a request.
- Document text reaches Claude as content. A document can contain text written to steer an agent, so the skill tells Claude to treat it as data.

## Limits

- Raw reads cannot reach data that an application returns only from a method. Outlook's folders are an example.
- Listing the members of a large object for a raw read takes several seconds.
- Outlook, Protected View documents and Office for the web are not read. A Protected View document is listed, and reading it returns an error that asks you to click Enable Editing.
- Word tables with merged or nested cells are read by a guess at where each row ends, so a row that starts with an empty cell can come out misaligned.
- A Word equation is read as flat text: a superscript comes out as a plain digit. Render it with `word image` to see it.
- Pictures and drawing shapes on an Excel sheet are listed but cannot be fetched as images. Charts can.
- Excel comments need a version with threaded comments (Microsoft 365, Excel 2021 or later).
- Excel can run as several processes. The daemon sees the one that registered first.
- While a dialog is open in an Office app or a cell is being edited, reads fail with `busy`.
- The daemon reads one request at a time. While an Office app does not answer for over 20 seconds, every other request fails with `not_responding` until it does.
- An Office app that runs elevated, or in another user's session, is invisible to the daemon.
- WSL2 in NAT mode cannot reach the daemon.
- Machines that block unsigned executables (AppLocker, WDAC) cannot run the daemon.

## Client commands

The skills wrap `scripts/office-live --home <plugin data dir>`.

| Command | Does |
|---|---|
| `setup [--raw ProgID,...]` / `uninstall` | Builds and registers the daemon and sets the applications raw reads may attach to, or removes it |
| `health` | Starts the daemon when needed and prints its version |
| `stop` | Stops the daemon |
| `list` | Running Office apps and their open documents |
| `word outline` / `text` / `selection` / `stories` / `comments` / `revisions` / `find` / `shapes` / `image` | Reads the active or named Word document |
| `excel sheets` / `range` / `selection` / `comments` / `find` / `charts` / `shapes` / `image` | Reads the active or named workbook |
| `ppt slides` / `slide` / `selection` / `comments` / `find` / `image` | Reads the active or named presentation |
| `raw list` / `describe` / `get` | Lists the allowed applications, the members of an object, or reads a chain of properties |

An `image` command saves a PNG and prints its path. Arguments are `key=value` pairs, for example `word text offset=1200 max_chars=4000` or `excel range sheet=Data range=A1:D20 formulas=1`.

## Development

The daemon cannot be built or tested on Linux. `tests/test_integration.py` runs against real Office: open the fixtures with `tests\fixtures.ps1` in the Windows desktop session, then run `python3 -m unittest -v tests/test_integration.py` in WSL2 on the same machine. Its `Raw` and `RawOff` classes need neither Office nor the fixtures.

[ADR 0004](../../docs/adr/0004-office-live-session-daemon-built-on-the-users-machine.md) records why the daemon runs in the desktop session and why it is compiled on the user's machine. [ADR 0005](../../docs/adr/0005-office-live-raw-com-reads-behind-a-setup-allowlist.md) records how raw reads are kept to properties and to the applications the user named.
