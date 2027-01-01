# Minor

#### Added

- **peop knows people other than the current user.** `list_identities(sources)` gives everyone the sources know, and `find(handle, sources)` everyone a handle such as `caleb.gregory` names, whatever its letters' case. An `Identity` has an optional `handle`.
- **The `given` source keeps a list of everyone a source knows** (`given.remember_everyone`), replaced whole each time, in a file only the user can read.

#### Changed

- **Breaking: a source module also has `list_identities(state)`.** A source of your own needs one.
