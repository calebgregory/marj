# kint

kint (pronounced _KEE-yint_) keeps notification state for messages in documents: whether a reader has read each message, and whether anyone has told them of it yet. It decides which messages concern a reader, such as a reply in a thread they wrote in, and keeps that state in a store: a SQLite database on this machine for now.

kint works only from what it is given. A parser turns a document's comments into messages and passes them in, and kint never reads the files. It answers only for the current reader. [marj](https://github.com/calebgregory/marj) is its first caller, for review comments kept in the files they are about.

The name comes from "ken", which shares its root with "notify": to make known.

## Messages

A message is the general form of a comment, and serializes as JSON:

```
{key, kind, thread, author: {identity?, name, email?}, by_lemon, at, body, resolved, mentions?}
```

- `key` names one message in its document, whatever its kind, and is opaque to kint. A caller that reuses ids puts the time in the key, so a new message never counts as read because an older one was.
- `kind` is `comment` or `resolution`. A resolution is a message of its own, with its own author and time.
- `thread` is the id of the thread's first comment.
- `author.identity` is a key such as `relay:u123` or `lemonaid:<Lemon-ID>`. `author.name` is shown, and decides whose a message is only when the identity can't. `author.email` is an address to deliver to, and never decides a match.
- `by_lemon` marks a message an agent (a lemon) wrote.
- `at` is when it was written, in ISO 8601 UTC.
- `mentions` is a list of the identity keys of the people it names, such as `["relay:u123"]`. The caller works out whom a message names; kint doesn't look for them in `body`.

A `Reader` is the reader's identity keys, and their names for messages written before identities.

## Which messages concern the reader

A message by the reader never does. Whose a message is: when it names an identity from a source the reader has a key from, the keys decide; otherwise the name does.

- **The reader takes part in its thread:** they wrote a comment in it. Any other message in it then concerns them, whoever wrote it, a lemon included, and resolved or not, since a reply after a resolution reopens the talk.
- **The reader's own lemon wrote it,** in any thread. The caller says which authors are the reader's lemons (`open_local_store(is_my_lemon=...)`).
- **It mentions the reader,** in any thread, resolved or not: one of the reader's identity keys is in `mentions`. A name never decides this. So the caller should give every key the reader has, since a mention of one it leaves out is recorded as not concerning them, for good.

## The calls

The calls make up the `kint.Store` protocol, which a store implements as a module of functions that take its own state first. `kint.store.local` is the one there is now: `open_local_store()` opens it and returns a `LocalStore`. A caller that shows a document, such as an editor's language server, makes three calls:

| Call | When | What kint does |
|---|---|---|
| `get_document_key(store, path) -> document_key` | before any other call for a file | names the document with an opaque string |
| `list_unread(store, document_key, messages, reader) -> keys` | when it shows the document's messages | records each message it hasn't seen, and answers which are unread |
| `mark_as_read(store, document_key, keys, reader)` | when the reader has read messages | marks them read |

`messages` is every message the document holds, not only the ones that changed. Whether a message concerns the reader depends on the others in its thread, and the store decides it once, when it first records the message: a reply passed without the reader's earlier comment in its thread is recorded as not concerning them, for good.

A host, which tells the reader of new messages, calls `list_unread` for the document that changed, then `list_untold(store)`, tells the reader of each message it answers, and calls `mark_as_told(store, document_key, keys)` after. A host that stops between the two tells the reader twice rather than never.

A caller that keeps showing a document while others change the store, such as an editor that should stop showing a message unread once the reader reads it elsewhere, opens a watch with `watch_changes(store)` and asks `changed()` as often as it likes: it is true once anyone has committed a change since the watch opened or last said so, and the local store answers it from memory, without reading the database. Asking again writes nothing when nothing is new, so callers that ask after each other's changes don't wake each other. Close the watch when done.

## Deliveries

`kint.delivery` is a host. `open_deliveries(state_dir, configs)` takes the deliveries the caller configures, and `observe(store, state, deliveries, document_key=..., path=..., messages=..., places=..., reader=...)` records a document's messages and brings every delivery in line with what is unread, in every document it has observed. `places` gives, for each key, a link to the message, which kint writes without reading, and for a resolution the key of what it resolves, since a message says nothing about places in a file. Messages are listed in the order the caller gives them.

- **`UnreadFile(path)`** is a Markdown file with a heading for each document and the caller's link to each unread message, `[author](<link>): first line`, newest document first, rewritten in one step and empty when nothing is unread. A message's text is cut to one line and escaped, so it can't become a link, a heading or markup.
- **`from_templates(name, show, clear)`** is commands. kint splits each template into words, fills in the values (`{channel}`, `{summary}`, `{title}`, `{metadata}`, `{path}`, `{document_key}`, `{count}`) word by word, and runs it with no shell, with the document's unread messages on stdin as a JSON list of `Entry`s: `{message, said, link}`, where `said` is the line the unread file shows for the message and `link` the link its caller gave. The program, the first word, can't be a value. `show` runs when a document's unread messages differ from what it last showed, and `clear` once none is left. A document's messages are marked told once every delivery has shown them. A command that fails or runs past its time is stopped, logged and run again at the next `observe`.

A document whose file is gone leaves every delivery, but its messages stay unread, so they come back with the file. kint never asks a delivery what the reader dismissed. Deliveries change one caller at a time, under a lock the commands inherit; `list_unread` never waits on it.

## What the store guarantees

- **A caller showing a document and a host can't miss each other.** `list_unread` records and answers in one transaction, so whichever comes first records a message, and the other finds the record. Several processes can call it at once.
- **"Read" is final.** Recording a message never changes its record, so a message once read stays read.
- **"Told" is kept apart from "unread".** A message an editor recorded first is still untold, so a host still tells the reader of it, unless the reader has read it by then.
- **A message written before the store was turned on never notifies,** in any document, nor does one whose time can't be read. Any other message the store hasn't seen is new, even in a document it has never seen.
- **A moved or copied file keeps its state.** When the store meets a document it has no records for, a message that matches one under another document takes that record's read and told state. A match has the same key and the same author: by identity when both name one, so a renamed author still matches, and by name otherwise.

## Development

```sh
uv run pytest
```

A PR that changes `src/` here adds a change file to [`changes/`](changes/README.md). kint is released from it with a version and `kint-v*` tags of its own.
