# Minor

#### Added

- **`<leader>cC` in nvim's panel and `C-c ; C` in emacs's reply to the comment under the cursor.** `reply_to = "cursor"` in marj's `config.toml`, or in one editor's own settings, makes that the comment key's job and gives the new key the other one.
- **`marj/threads` carries a `level` for each comment, to indent it by, its `branch_ends`, the comments a reply there could answer, and a `config` object with the settings clients follow.**

#### Changed

- **The nvim and emacs panels show a thread as one flat conversation until it branches.** Only a comment with several replies indents them, with lines beside each branch; `↳` is gone, and a reply about part of a comment starts with `on "…":`.
- **The comment key in the panel replies to the latest comment in the cursor's branch, not to the one under the cursor.** When several branches are open below the cursor's comment, it asks which. A selection still replies to the comment it is in. If your nvim `setup` already uses `<leader>cC` for another of marj's keys, that key keeps it, and `setup` asks you to choose `keys.reply_other`.
