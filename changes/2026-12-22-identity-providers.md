# Minor

#### Changed

- **Breaking: a file with identity records needs this marj or later.** A comment signed with an identity that has an id (below) names it, and the file holds a record of that identity. marj 0.4.0 and earlier report that record as an error: they still show the threads, but they stop telling you of new replies in the file, and `strip` refuses it. Files get identity records only where your identity order lists a provider that gives an id, such as `relay`, which it doesn't by default. Update marj for everyone who opens those files before you list one.
- **Each record in a threads section names its kind, and marj skips kinds and versions it doesn't know.** marj writes `"kind"` (`comment`, `resolution`, `identity`) on every new record, and still reads a record without one by its fields. It brings each record up to the current version one step at a time, and skips a record a later marj wrote instead of reporting an error, so later kinds of records won't break this version. `marj migrate` rewrites older records in the current version.

#### Added

- **Your comments can be signed with an identity from a provider, in an order you set.** `[identity] prefer` in marj's config lists the providers, `config` (your `author`) and `system` (your login name) by default, and marj signs a comment you write in an editor with the first one it has. `[[identity.roots]]` gives the files under a folder an order of their own. An editor can give marj an identity when it starts marj (`initializationOptions.identity`), as the Obsidian plugin gives your Relay login. marj keeps it for every editor on the machine, and signs with it where you list its source, such as `relay`. A comment or resolution signed with an identity that has an id names it (`who`) beside its `author`, and marj counts a comment as yours by that id. A resolution `marj comments` writes says a lemon wrote it (`"by": "lemon"`), as a comment does.
