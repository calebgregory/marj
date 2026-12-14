# Minor

#### Added

- **marj is a project of its own, on PyPI as `marj`.** It was pith, which shipped inside lemonaid; install it with `uv tool install marj`, and see the README's "Moving from pith" for the config, editor setup and state to move. Its settings are in `~/.config/marj/config.toml` (`MARJ_CONFIG` names another file), no longer lemonaid's `[plugin.pith]`.
- **`marj migrate <paths>` rewrites files pith wrote** in marj's spelling: markers, ids and the section header, and moves unread replies' inbox rows to the new ids. `--dry-run` names the files it would change.

#### Changed

- **marj writes shorter markers and ids**: `<!--[marj:k7q]-->` and `# [marj:k7q]`, with ids of three lowercase letters and digits, under a `[marj:threads]` section header. It still reads pith's `lma:` markers and word-pair ids, for one more release.
- **The editor server gives a duplicated id a new one.** When a change to an open document leaves two different comments with one id, as a sync of comments made apart does, it keeps the id for the earlier comment and renames the other, as an edit to the buffer.
