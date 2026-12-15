# Minor

#### Changed

- **`marj editor open` prefers the editor you were last in, else opens a new one beside the lemon.** It shows the file in an editor that already has it open, wherever that is; else, among the editors it used to choose from, in the one you were in most recently, if you were in it within `recent_focus_minutes` (marj's config, 10 by default); else in a new `$EDITOR` window beside the lemon. It used to pick the editor that started most recently, even one you hadn't looked at in hours. The nvim and emacs clients tell the server when the editor gains or loses focus; in tmux they hear of it only with `set -g focus-events on`.
