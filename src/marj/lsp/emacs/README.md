# marj's emacs client

Review comments kept in the file they are about, drawn from what `marj lsp` sends and written
through its commands. It needs emacs 30. [docs/marj.md](../../../../docs/marj.md) describes
marj; this file covers setting the client up.

## Setup

```elisp
(add-to-list 'load-path
             (string-trim (shell-command-to-string "marj editor emacs-path")))
(require 'marj)
(marj-setup)
```

`marj-setup` turns `marj-mode` on in every Python, Markdown and HTML buffer, and starts the server for
the directory emacs starts in, so a lemon's `marj editor open` reaches emacs before you open a
file. The client runs `marj lsp` over a connection of its own, beside eglot, which keeps its own
server for your Python buffers. Your choices are `defcustom`s in the `marj` group
(`M-x customize-group RET marj`): `marj-autosave`, `marj-reply-to`,
`marj-yield-function`, `marj-panel-width`, `marj-drafts-directory` and the rest.

The marks go in the left margin, since a terminal frame has no fringe. The client widens the
margin of a buffer with threads; a hook that sets a window's margins to 0 afterwards hides
them.

## Keys

Under `C-c ;` (`marj-command-map`), in a buffer and in the thread panel:

| Key | Command | |
|---|---|---|
| `c` | `marj-comment` | comment on the region or the line; in the panel, reply to the latest comment in the branch at point, asking which when several branches are open below it, or with the region active, to the comment it is in, about that part |
| `C` | `marj-reply-other` | in the panel, reply to the comment at point, which starts a branch when it has a reply already |
| `r` | `marj-resolve` | resolve the thread here; in the panel, the comment here and its replies |
| `x` | `marj-delete` | delete the thread here, or in the panel the comment and its replies, after asking |
| `m` | `marj-move` | move a thread to the region |
| `p` | `marj-toggle-panel` | the thread panel |
| `t` | `marj-show-thread` | move to the thread here in the panel |
| `u` | `marj-toggle-unread` | show only threads with unread comments |
| `U` | `marj-open-unread-file` | open kint's unread file in a new tab; `M-.` on a line there opens the panel at that comment, reading nothing |
| `n`, `N` | `marj-next-unread`, `marj-previous-unread` | in the panel, the next unread comment, which reads it; in the file, the next thread with one. `n` and `N` repeat under `repeat-mode` |
| `w` | `marj-toggle-autosave` | turn saving the file after each comment on or off, in every buffer until you quit emacs |
| `h` | `marj-toggle-markers` | show the hidden markers |
| `d` | `marj-list-drafts` | the comments the server never confirmed |

Setting `marj-reply-to` to `cursor` swaps what `c` and `C` answer in the panel. Left nil, it follows
`reply_to` in marj's `config.toml`, which every editor shares.

`marj-autosave` says whether to save the file once a comment, reply, resolve, delete or move is
confirmed, so the lemon hears of it at once: `t` saves it, and nil leaves a batch of comments to go
out on one save. Left at `config`, its default, it follows `autosave_on_comment` in marj's
`config.toml`, which is off unless you turn it on.

The panel shows a thread as a flat list of comments until one has several replies. Each of those
starts a branch, with lines beside it that start at the comment they answer (`├`, `│`, `└`). A reply about part of a comment starts with
that part, `on "…":`.

In the panel, `RET` goes to the thread's text, `g` redraws and `q` closes. In the buffer you
write a comment in, `C-c C-c` sends it and `C-c C-k` closes it, keeping a draft. Typing a
character after an `@` there lists the people you can mention: `M-<down>` and `M-<up>` move
through them, `M-RET` takes one, and `C-M-i` completes what you typed.

## For evil users

The letters under `C-c ;` are the nvim client's letters under `<leader>c`, so this gives you the
nvim client's keys. Set your leader first, with `evil-set-leader`.

```elisp
(with-eval-after-load 'marj
  (with-eval-after-load 'evil
    (evil-define-key '(normal visual) marj-mode-map
      (kbd "<leader>c") marj-command-map
      (kbd "]u") #'marj-next-unread
      (kbd "[u") #'marj-previous-unread)
    ;; the panel is read-only, so it starts in motion state
    (evil-set-initial-state 'marj-panel-mode 'motion)
    (evil-define-key '(motion visual) marj-panel-mode-map
      (kbd "<leader>c") marj-command-map
      (kbd "RET") #'marj-panel-jump   ; motion state has its own RET
      (kbd "]u") #'marj-next-unread
      (kbd "[u") #'marj-previous-unread)
    ;; and you write a comment in insert state, where C-c C-c still sends it
    (evil-set-initial-state 'marj-compose-mode 'insert)))
```

A selection in visual state is commented on as `y` would yank it: in visual-line state, the
lines and their final line break.

## Another comment system's keys

In a buffer with no threads, `marj-yield-function` can hand `C-c ; c` and `C-c ; p` to whatever
else binds them there, such as another comment plugin in a notes vault:

```elisp
(setq marj-yield-function (lambda (buffer) (buffer-local-value 'my-other-comments-mode buffer)))
```
