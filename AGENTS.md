# Agent instructions — hikaxpro_hacs

Home Assistant custom integration for Hikvision AX Pro. Library dependency: [`petrleocompel/hikaxpro`](https://github.com/petrleocompel/hikaxpro).

When starting work here, also read `hikaxpro` `AGENTS.md` if that repo is available locally (sibling path `../hikaxpro/AGENTS.md`).

## Commit messages

- `feat: …`, `fix: …`, `docs: …`, `chore: …` — same conventional style as the library.

### Agent attribution

Every commit containing agent work must end with one Git trailer per contributing agent, including the agent writing the commit when it contributed changes. The committing agent is responsible for preserving delegated contributions when combining or squashing work.

```text
Co-authored-by: Agent name <agent-email>
```

For all Antigravity contributions, including delegated work, use this exact trailer regardless of the model.

```text
Co-authored-by: Google Antigravity <noreply@google.com>
```

For other agents, use the actual agent and model from the task metadata and a verified or established repository identity. If the provider has no known address, use a clearly non-deliverable alias under `agents.invalid`.

Keep the human Git author unchanged. Exclude review-only runs, failed runs without retained changes, and duplicate trailers. Verify trailers with `git log -1 --format='%(trailers:key=Co-authored-by)'` before handoff.

## Changelog

Update root `CHANGELOG.md` for every released integration version:

```markdown
## vX.Y.Z
- **fix**: …
- **feat**: …
```

## Version + library pin

In `custom_components/hikvision_axpro/manifest.json`:

- `"version"` — integration semver (bump when shipping)
- `"requirements"` — pin `hikaxpro==X.Y.Z` when adopting a new library release

Keep changelog header, manifest version, and pin change in sync in the same release commit set.

## Checklist

1. [ ] Commit style `feat:` / `fix:` / …
2. [ ] `CHANGELOG.md` updated
3. [ ] `manifest.json` version bumped
4. [ ] `hikaxpro` pin updated when the library fix/feature is required
5. [ ] Library published to PyPI (or user deferred) before relying on a new pin
