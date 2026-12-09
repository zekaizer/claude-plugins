# claude-plugins

Claude Code plugin marketplace `lukelee`.

## Install

```
/plugin marketplace add zekaizer/claude-plugins
/plugin install <plugin>@lukelee
```

## Plugins

| Plugin | Install | What it does |
|---|---|---|
| [issue-tracker](plugins/issue-tracker/README.md) | `/plugin install issue-tracker@lukelee` | Tracks issues across your message sources and writes a daily note to your vault before work. |
| [office-live](plugins/office-live/README.md) | `/plugin install office-live@lukelee` | Reads documents open in Word, Excel and PowerPoint on Windows from Claude Code in WSL2, including unsaved content. |

## Development

Enable the secret-scanning pre-commit hook once per clone (requires [gitleaks](https://github.com/gitleaks/gitleaks) in `PATH`):

```
git config core.hooksPath .githooks
```

## Plugin authoring rules

This repository is public. Every plugin must follow these rules:

- Never commit credentials. Reference them from `.mcp.json` and scripts as environment variables (`${ENV_VAR}`).
- Never hardcode absolute local paths. Use `${CLAUDE_PLUGIN_ROOT}` for files inside the plugin.
- Never include internal hostnames, internal URLs, or employer project names.
