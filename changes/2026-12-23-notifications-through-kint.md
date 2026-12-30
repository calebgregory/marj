# Minor

#### Added

- **The unread file lists every comment you haven't read, with a link to it.** It is `~/.local/state/marj/kint/unread.md`, a heading for each file and a line for each comment, newest file first, and empty once you have read everything. A file that is deleted leaves the list, and its comments come back with it.
- **"Go to definition" on a link to a comment takes you to it,** in any Markdown file: `<C-]>` in nvim and `M-.` in emacs, with no setup. A key that follows Markdown links by itself only opens the file. marj's server answers with where the comment's thread is now, and nvim and emacs open the panel there without reading it, the cursor on the comment it replies to. `marj editor open --comment <id>` does the same from a shell, and so does Enter on a lemon's inbox row (`marj editor open --lemon`), at the comment the row showed, in a running editor or a new one.
- **`<leader>cU` in nvim, `C-c ; U` in emacs, opens the unread file** in a new tab, or goes to the one showing it, and it reloads by itself as kint rewrites it.
- **`[[notifications.deliveries]]` in marj's `config.toml` says how you hear of new comments.** A delivery is an unread file, or commands to run when a file's unread comments change and when none is left. The list replaces the default, the unread file. `[notifications] enabled = false` turns unread comments and deliveries off ([docs/marj.md](https://github.com/calebgregory/marj/blob/main/docs/marj.md#notifications)).
- **A comment you read in one editor, or in Obsidian, stops showing unread in every other editor that has its file open.** Each editor's server asks kint once a second whether anything changed, while it has files open.
- **Replying to a comment or resolving it reads it.** A reply reads the comments above it in its branch, and a resolution reads the comments in the branch it resolves, as the file held them when you resolved it.
- **`marj comments add`, `reply` and `resolve --self` record which lemon wrote the comment.** The comment or resolution names the lemon by its Lemon-ID (`"who": "lemonaid:<Lemon-ID>"`) beside its `author`, which stays as it was, so a program can tell whose lemon it is without going by a display name. The file gets no identity record for a lemon, so marj 0.5.0 and earlier still read it. It is never counted among your own identities. A lemon without a brief, or one that signs with `--as`, still signs with its name alone.

#### Changed

- **The unread replies marj kept itself move to kint, once.** The first time this marj opens kint's store, it moves the replies `unread.db` holds: unread ones stay unread, ones whose inbox row you dismissed are read, and ones gone from their files are left. It marks read the inbox rows marj showed, unless `marj lemonaid-inbox` is configured to update them. `unread.db` stays where it is, unread, and marj logs what moved; `~/.local/state/marj/last-upgraded-to` records that the move is done.
- **Breaking: marj no longer shows rows in lemonaid's inbox by itself.** To keep them, a row for each file under each lemon whose comments you haven't read, and one under no lemon for everyone else's, add these lines to marj's config. Rows under lemons need lemonaid 0.174.0 or later (`lemonaid lemon ls --json`); with an older one, every comment goes in the row under no lemon.

  ```toml
  [[notifications.deliveries]]
  unread_file = "~/.local/state/marj/kint/unread.md"

  [[notifications.deliveries]]
  name = "lemonaid"
  show = "marj lemonaid-inbox show {path}"
  clear = "marj lemonaid-inbox clear {path}"
  ```

- **Breaking: dismissing a row in lemonaid's inbox no longer reads its comments.** Reading them in an editor does. A dismissed row comes back when its own comments change. Enter on a row under a lemon opens the file at the newest comment that row showed; on the row under no lemon, at the newest unread reply by a lemon, as `marj editor open` does.
- **What you have read, and who hears of a new comment, are kept by kint, a package beside marj that marj now depends on.** If you run marj from a checkout (`uv tool install -e`), install it again, so that kint is installed too.
- **A comment by your own lemon notifies you in any thread; another lemon's, only in threads you started or wrote in.** Your own lemons are those that have signed a comment with `--self` on this machine since you installed this marj; marj keeps their Lemon-IDs in `~/.local/state/marj/my-lemons`. Before, any lemon's new thread notified you, and so did a lemon's reply to your comment in any thread.
- **`marj editor open` without `--lemon` finds the lemon whose unread reply is newest by the Lemon-ID the reply is signed with.** A reply signed by name alone, written by an earlier marj or with `--as`, names no lemon, so the editor opens beside the lemon that runs the command.
- **More comments notify you.** In a thread you started or wrote in, a reply from someone else's lemon, a resolution, and a reply in a resolved thread now show unread and in your deliveries, as a person's reply did before.
- **Every comment command that writes a file tells kint, not only a lemon's `--self`.** A comment removed from a file, by `strip` or in an editor, leaves your deliveries when the file is next reported, saved or not.
