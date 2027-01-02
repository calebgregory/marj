# marj

marj keeps review comments in the file they are about. Small anchor markers in the text mark what a thread is about, and every comment is one JSON line in a section at the end of the file. Editors draw the threads beside the text: marj has a language server (`marj lsp`) with clients for nvim and emacs, and a command line (`marj comments`) for scripts and agents. Python, Markdown and HTML files are supported.

marj also plugs into [lemonaid](https://github.com/petergaultney/lemonaid), so a lemon that wrote a file wakes when you comment in it, and you see its replies in your inbox. [docs/marj.md](docs/marj.md) describes the comment format, the server, the clients and how they work with lemonaid.

marj was called pith, and shipped inside lemonaid, until it moved here (see [Moving from pith](#moving-from-pith)).

## Installing

With [uv](https://docs.astral.sh/uv/):

```sh
uv tool install marj
```

To run marj from a clone instead, so your edits take effect without reinstalling: `git clone https://github.com/calebgregory/marj && uv tool install -e ./marj`.

Then set up your editor's client:

- **nvim** (0.12): put the directory `marj editor nvim-path` prints on `'runtimepath'`, then `require("marj").setup({})` and `vim.lsp.enable("marj")`. [The nvim client](docs/marj.md#the-nvim-client) has the options.
- **emacs** (30): put the directory `marj editor emacs-path` prints on `load-path`, then `(require 'marj)` and `(marj-setup)`. The client's [README](src/marj/lsp/emacs/README.md) has the keys.

## Configuring

marj reads `~/.config/marj/config.toml` (`MARJ_CONFIG` names another file):

```toml
author = "Caleb Gregory"   # what your own comments are signed with; else your login name
reply_to = "branch"        # what a reply in an editor's thread panel answers (the default)
autosave_on_comment = false  # whether an editor saves the file after each comment (the default)

[notifications]
enabled = true             # whether comments show unread and new ones tell you (the default)

[mentions]
by_lemons = true           # whether an @handle a lemon writes mentions someone (the default)

[identity]
prefer = ["config", "system"]  # who signs your comments, first known wins (the default)

[[identity.roots]]             # a different order for the files under a folder
path = "~/work/notes"
prefer = ["relay", "config", "system"]
```

`[identity] prefer` lists identity providers in order, and marj signs a comment you write in an editor with the first one it has; `[[identity.roots]]` gives the files under a folder an order of their own (its `path` absolute, or starting with `~`), and the most specific root that holds a file wins. Scope an identity that carries an email to the folders where you want it, such as a shared vault, so it never signs a comment in, say, a public repository: `config` is `author` above, `system` your login name, and any other name is an identity an editor gave marj, such as `relay`, the Relay login the Obsidian plugin gives each time Obsidian starts. marj keeps such an identity for the whole machine, so every editor on it signs the same way, with Obsidian closed too; list `"relay"` first to sign with it. A comment or resolution signed with an identity that has an id also names it, beside its `author`, so a changed name breaks nothing, and the file keeps a record of that identity: its source, its id, its name and, when the provider gave one, its email. When Relay wins the provider order and the stored login includes an email, marj writes that email into the file's identity record when you comment, reply or resolve a thread from an editor, in source files as well as in synced notes; resolving alone is enough. The identity is what an editor gave marj, not proof of an account: any editor that starts marj may give one, and the latest kept for a source applies on that machine. The order decides only who signs: every identity an editor gave marj counts as you when marj tells your comments, and mentions of you, from other people's. What you write on a page lemonaid serves is signed the same way, except that the name lemonaid has for you (`reader_name`) is used before your login name. The command line signs as a lemon (`--as`, `--self`), whatever this says.

An `@handle` in a comment mentions the person it names, and marj tells them. In nvim and emacs, type `@` and the start of a handle or a name, and the editor's own completion offers the people it fits. marj knows people from a list an editor gives it (none does yet; the Obsidian plugin is to give the people in your Relay), and a file mentions only people from the sources its `[identity]` order lists: with `"relay"` listed for your vault alone, no other file names a colleague. The comment keeps the person's identity key, and the file their name, but not their email. If a handle names nobody, or two people, it stays plain text, and your editor or `marj comments` tells you; a comment written in lemonaid's browser view doesn't. `[mentions] by_lemons = false` keeps the lemons on your machine from mentioning anyone.

`reply_to = "branch"` answers the latest comment in the cursor's branch, so a back-and-forth stays one conversation, asking which when several branches are open below the cursor, and `"cursor"` answers the comment under the cursor. Each editor has a second key for the other one, and a setting of its own that wins over this one.

`[notifications] enabled = true` keeps track, with [kint](kint/README.md), of the comments you haven't read: in a thread you started or wrote in, anyone else's comment or resolution shows unread in your editor, as does a comment that mentions you in any thread, and `~/.local/state/marj/kint/unread.md` lists every one with a link to its line, including a lemon's reply in a file you don't have open. Replying to a comment or resolving it reads it too. `[[notifications.deliveries]]` replaces that file with your own list of deliveries, such as commands that show a row for each file in lemonaid's inbox ([docs/marj.md](docs/marj.md#notifications) has the lines). With `false`, nothing shows unread and nothing tells you of a comment.

`autosave_on_comment = true` has your editor save the file once a comment, reply, resolve, delete or move is confirmed, so a lemon hears of it at once. With `false`, a batch of comments goes out when you save. Each editor has a key that turns this on and off until you quit the editor, and a setting of its own that wins over this one.

## Using marj with lemonaid

Add this to lemonaid's config (`~/.config/lemonaid/config.toml`):

```toml
# marj reads its comments first; Relay reads what marj leaves of the body
[[watch.doc.plugins]]
name = "marj"
command = "marj doc-plugin"

[[watch.doc.plugins]]
name = "relay-comments"
command = "lemonaid-relay-comments"

# Enter on a "lemon replied in your file" row opens the file in your editor
[inbox.openers]
editor = "marj editor open {path} --lemon {under} --focus"

# marj's review-guide skill; install it with `lemonaid skills install review-guide`
[[skills.sources]]
name = "marj"
command = "marj skills-dir"
```

- **The document plugin** (`marj doc-plugin`) lets `lemonaid watch doc` read marj's comments: a comment that waits on a lemon wakes it, and adding a comment is never an edit to the body. List it before `relay-comments`, so Relay reads only what marj leaves of the body.
- **The inbox opener** runs when you press Enter on a reply row in lemonaid's inbox. `marj editor open` shows the file at the lemon's reply in the editor that has it open, or opens one beside the lemon.
- **The skills source** offers marj's `review-guide` skill to lemons: after each round of changes, a lemon writes a guide ordered for reading, opens it in your editor, and answers your comments in their threads.

marj calls `lemonaid` on `PATH` (`MARJ_LEMONAID` names another command).

## Moving from pith

- Install marj as above. lemonaid's releases after the move no longer ship `pith` or its `lsp` extra.
- In lemonaid's config, change pith's commands to marj's (`marj doc-plugin`, `marj editor open`, `marj skills-dir`), and move `author` from `[plugin.pith]` to `~/.config/marj/config.toml`; marj doesn't read `[plugin.pith]`. Keep `name = "pith"` on the `[[watch.doc.plugins]]` entry: lemonaid's watchers remember which comments they have reported under the plugin's name, so renaming it to `marj` reports every unanswered comment once more.
- In your editor setup: `pith editor nvim-path` and `require("pith")` become `marj editor nvim-path` and `require("marj")`, `vim.lsp.enable("pith")` becomes `vim.lsp.enable("marj")`, and in emacs `pith` becomes `marj` in every name (`marj-setup`, `marj-mode`, `marj-command-map`).
- Move pith's state and drafts, so unread replies and saved drafts carry over:

  ```sh
  mv ~/.local/state/pith ~/.local/state/marj
  mv ~/.local/state/nvim/pith ~/.local/state/nvim/marj   # nvim's drafts
  mv ~/.emacs.d/pith ~/.emacs.d/marj                     # emacs's drafts
  ```

- pith's rows for unread replies in lemonaid's inbox (`↳ 💬 <file> · N unread`) don't clear themselves: marj shows its own rows for new replies. Dismissing an old row can mark the replies it shows read, so read the replies you want to keep track of in your editor first, then dismiss the row.
- Reinstall the review-guide skill (`lemonaid skills install review-guide`), so it says `marj comments`.
- Rewrite the files that hold pith's comments in marj's spelling, with `marj migrate <paths>` (files, or directories to walk; `--dry-run` names the files it would change). It gives every comment a short id (`<!-- [lma:SleepRib] -->` becomes `<!--[marj:k7q]-->`), so tell any lemon that is watching one of those files, since the ids it knows are gone. Commit or save the files first: it skips a file an editor holds with unsaved changes, and you can review its changes with `git diff`.

marj reads pith's spelling, `lma:`, for one more release, so a file the migration missed still works until then.

## Developing

```sh
uv run pytest
```

The nvim and emacs client tests run when nvim 0.12 and emacs 30 are on `PATH`, and skip otherwise. Some tests run the real `lemonaid`, from the `lemonaid-inbox` dev dependency, with an inbox, config and state of their own.

[CONTRIBUTING.md](CONTRIBUTING.md) says how to propose a change, and how releases are made.
