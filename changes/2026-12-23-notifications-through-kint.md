# Minor

#### Added

- **`notifications` in marj's `config.toml` turns unread comments and inbox rows off.** It is `true` by default. With `false`, nothing shows unread and no row tells you of a comment.

#### Changed

- **What you have read, and who hears of a new comment, are kept by kint, a package beside marj that marj now depends on.** If you run marj from a checkout (`uv tool install -e`), install it again, so that kint is installed too.
- **More comments notify you.** In a thread you started or wrote in, a reply from someone else's lemon, a resolution, and a reply in a resolved thread now show unread and in your inbox row, as a person's reply did before.
- **Every comment command that writes a file tells kint, not only a lemon's `--self`.** A comment removed from a file, by `strip` or in an editor, leaves its inbox row when the file is next reported, saved or not.
