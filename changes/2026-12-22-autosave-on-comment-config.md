# Minor

#### Added

- **`autosave_on_comment` in marj's `config.toml` says whether every editor saves the file after a comment.** With `true`, the nvim and emacs clients save once a comment, reply, resolve, delete or move is confirmed, so a lemon hears of it at once. It is `false` by default. An editor's own setting wins over it, whether it turns saving on or off: `autosave` in nvim's `setup`, or `marj-autosave` in emacs. `<leader>cw` and `C-c ; w` still turn saving on and off until you quit the editor.

#### Changed

- **`marj-autosave` in emacs is `config` by default, not nil,** and follows `config.toml`. Set it to nil to keep saving off in emacs whatever `config.toml` says. nvim's `autosave` follows `config.toml` when you leave it out of `setup`, and `autosave = false` there keeps saving off.
