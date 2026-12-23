# Minor

#### Changed

- **Breaking: a file a lemon comments in with `--self` needs this marj or later.** The comment names the lemon's identity (below), and the file holds a record of it, whatever your identity order lists. marj 0.4.0 and earlier report that record as an error: they still show the threads, but they stop telling you of new replies in the file, and `strip` refuses it. Update marj for everyone who opens files your lemons comment in, and restart editors that have marj running.

#### Added

- **`marj comments add`, `reply` and `resolve --self` record which lemon wrote the comment.** The comment or resolution names the lemon by its Lemon-ID (`"who": "lemonaid:<Lemon-ID>"`) beside its `author`, which stays as it was, so a program can tell whose lemon it is without going by a display name. It is never counted among your own identities. A lemon without a brief, or one that signs with `--as`, still signs with its name alone.
