# claude-plugins

Claude Code plugin marketplace `lukelee`.

## Install

```
/plugin marketplace add zekaizer/claude-plugins
/plugin install <plugin>@lukelee
```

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
