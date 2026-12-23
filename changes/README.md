# Change files

A PR that changes `src/` adds one file here describing what it changed for someone using marj. Any other PR needs none, but may add one.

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

While marj is on 0.x, a beta, a breaking change takes `# Minor` instead, and its bullet starts with "Breaking:" in bold, since nothing else in the release notes shows it. `# Major` is for 1.0 and later.

Group bullets under `#### Added`, `#### Changed`, `#### Deprecated`, `#### Removed`, `#### Fixed` or `#### Security`. Write each bullet as one or two sentences: what changed, and the one thing a reader would otherwise find surprising.

A PR never adds a version to `pyproject.toml` (marj takes its version from the release tag) or edits a change file already on main. The `changes` workflow checks this.

## Releasing

A release is made of the change files added since the previous `v*` tag. Its version is that tag's raised by the highest bump among them, and its notes are their entries, grouped by heading in date order. The `release` workflow cuts one daily and on demand; files keep their names. `uv run --no-project scripts/release.py version` and `notes` show what the next release would be.

The workflow publishes through PyPI's trusted publishing, so it holds no token. That needs a one-time setup by a maintainer of the `marj` project on PyPI: a trusted publisher (a pending one, before the first release) with owner `calebgregory`, repository `marj`, workflow `release.yml` and environment `pypi`. If a release fails after tagging, for instance because that setup is missing, fix the cause and run the workflow again (`gh workflow run release.yml -R calebgregory/marj`): it finishes the tagged release before it considers a new one, and reuses any files PyPI already took.
