# Minor

#### Added

- **nvim and emacs offer people to mention as you write a comment.** Type `@` and the start of a handle, or of a first or last name, and the editor's own completion lists whom it fits; a bare `@` lists nobody. They come from the same list as mentions do, so a file offers only people from the sources its `[identity]` order lists, and nobody until an editor gives marj a list. In emacs, a completion package that opens its own list shows them instead.
- **A client can ask whom to offer** with the server's `marj.people` command ([docs](https://github.com/calebgregory/marj/blob/main/docs/marj.md#the-editor-server-marj-lsp)).
