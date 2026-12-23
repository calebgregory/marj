# Change files

A PR that changes `src/` adds one file here describing what it changed for someone using marj. Any other PR needs none, but may add one.

[kint](../kint/README.md) has versions and change files of its own: a PR that changes `kint/src/` adds one to [`kint/changes/`](../kint/changes/), written the same way, for someone using kint. A PR that changes both adds one to each.

## Writing one

Name it `YYYY-MM-DD-two-to-six-word-title.md`: the date the work started, then a short title in lowercase kebab-case, such as `2026-12-14-marj-first-release.md`.

The first line names the kind of release the change needs, and the rest is the entry for the release notes:

```markdown
# Patch

#### Fixed

- **`marj comments reply` keeps the thread's anchor.** It used to move it to the reply's line.
```

- `# Patch`: a fix or a small tweak.
- `# Minor`: a new feature or a significant change.
- `# Major`: a breaking change.

While marj and kint are on 0.x, a beta, a breaking change takes `# Minor` instead, and its bullet starts with "Breaking:" in bold, since nothing else in the release notes shows it. `# Major` is for 1.0 and later.

Group bullets under `#### Added`, `#### Changed`, `#### Deprecated`, `#### Removed`, `#### Fixed` or `#### Security`. Write each bullet as one or two sentences: what changed, and the one thing a reader would otherwise find surprising.

A PR never adds a version to a `pyproject.toml` (both projects take theirs from the release tag) or edits a change file already on main. The `changes` workflow checks this.

## Releasing

A release of a project is made of the change files added to its folder since its previous tag. Its version is that tag's raised by the highest bump among them, and its notes are their entries, grouped by heading in date order. The `release` workflow runs daily and on demand; files keep their names.

| Project | Tags | Change files | What the next release would be |
|---|---|---|---|
| marj | `v0.5.0` | `changes/` | `uv run --no-project scripts/release.py marj version`, or `notes` |
| kint | `kint-v0.1.0` | `kint/changes/` | `uv run --no-project scripts/release.py kint version`, or `notes` |

A run releases each project only if it has new change files, kint first. marj depends on kint, so marj isn't tagged until kint's release is finished, nor at a commit that has kint changes still to release, nor while its `pyproject.toml` asks for a kint that isn't released. The run then fails and says why, and the next one tries again.

The workflow publishes through PyPI's trusted publishing, so it holds no token. That needs a one-time setup on PyPI for each of the two projects, by a maintainer of it: a trusted publisher (a pending one, before the project's first release) with owner `calebgregory`, repository `marj`, workflow `release.yml` and environment `pypi`. If a release fails after tagging, for instance because that setup is missing, fix the cause and run the workflow again (`gh workflow run release.yml -R calebgregory/marj`): for each project, it finishes a tagged release before it considers a new one, and reuses any files PyPI already took.
