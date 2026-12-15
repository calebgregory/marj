# Minor

#### Changed

- **`marj editor open` opens a new editor beside the lemon unless an editor already has the file open.** It shows the file in an editor that has it open, in any buffer and wherever it is; otherwise it opens a new `$EDITOR` window beside the lemon, which closes when you quit the editor. It used to reuse the editor in the lemon's terminal workspace that started most recently, even one you hadn't looked at in hours. Run with no lemon, as from a shell, it still uses the editor whose workspace holds the file, or the one in your terminal workspace.
