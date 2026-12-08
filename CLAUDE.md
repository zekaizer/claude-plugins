# claude-plugins

Public Claude Code plugin marketplace `lukelee`. The security and path rules in @README.md apply to every change.

## Layout

- Each plugin lives in `plugins/<name>/` with its manifest at `plugins/<name>/.claude-plugin/plugin.json`.
- Components (`skills/`, `commands/`, `agents/`, `hooks/hooks.json`, `.mcp.json`) go at the plugin root, never inside `.claude-plugin/`.
- Register every plugin in `.claude-plugin/marketplace.json` with `"source": "./plugins/<name>"`.

## Naming

- Plugin names are kebab-case and permanent once published - users invoke skills as `<plugin>:<skill>`, so a rename breaks them.

## Versioning

- Bump `version` in `plugin.json` (semver) in the same commit as any change to that plugin - installed copies do not update otherwise.

## Validation

- The pre-commit hook runs gitleaks and `claude plugin validate` on the staged tree; never bypass it with `--no-verify`.
- Enable it once per clone: `git config core.hooksPath .githooks`.

## Context cost

- Skill and agent descriptions load into every session; keep each to the trigger conditions only.
- Check a plugin's projected token cost with `claude plugin details <name>` before committing a new or enlarged component.

## Scripts and hooks

- Shebang `#!/usr/bin/env bash`, executable bit set, no dependence on the user's interactive shell or dotfiles.
- Reference plugin files only through `${CLAUDE_PLUGIN_ROOT}`.

## Language

- All content is English: manifests, skill and agent descriptions, skill bodies, docs, comments.
