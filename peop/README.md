# peop

peop knows who somebody is. For now it answers one question, "who am I?", by asking a list of sources in order, such as the name you set in a config, your login name, or an account another program knows you by. [marj](https://github.com/calebgregory/marj) is its first caller, to sign review comments.

peop takes a source's word for who you are and proves nothing. That is enough to sign a comment, but it must never decide what somebody is allowed to do.

## An identity

An `Identity` is `{name, key?, email?}`: who somebody is, a person or a lemon (an agent that [lemonaid](https://github.com/petergaultney/lemonaid) runs), as one source knows them.

- `key` is an `IdentityKey`, written `<source>:<id>`, such as `relay:u123`. It is the only thing that decides who somebody is, so a changed name breaks nothing. An identity from a source that has no ids has none.
- `email` is how to reach them, when the source knows it. It never decides who they are.

## Sources

A source is a module of functions that take its own state first (`peop.SourceFunctions`), and a `peop.Source` is one with its state, ready to ask. The caller decides which sources count and in what order:

```py
import peop
from peop.sources import config, given, system

peop.who_am_i(
    [
        peop.Source(given, given.Given(directory, "relay")),
        peop.Source(config, "Caleb Gregory"),
        peop.Source(system, None),
    ]
)
```

| Source | State | Who it answers |
|---|---|---|
| `config` | the name the caller's config gives, or None | that name, with no key |
| `system` | None | the login name, with no key; always known |
| `given` | a directory, and the name of a source such as `relay` | the current user's identity that another program last gave for that source |

`given` is for a program that knows you only while it runs, as marj's Obsidian plugin knows your Relay login. `given.from_json` checks what the program gave (`{source, id, name, email?}`), and `given.remember` keeps it in `<source>.json` in the directory, replacing the one before. `given.list_given` answers every source the directory has an identity for, so a caller can recognize the current user by any of them, and not only by the one that signs.

## Your lemons

`peop.my_lemons` keeps, in a file the caller chooses, which lemons have signed something on this machine. Those are yours, but none of them is ever you: `given` refuses an identity from `lemonaid`.

## Development

```sh
uv run pytest
```

A PR that changes `src/` here adds a change file to [`changes/`](changes/README.md). peop is released from it with a version and `peop-v*` tags of its own.
