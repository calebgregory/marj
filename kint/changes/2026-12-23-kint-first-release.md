# Minor

#### Added

- **kint keeps notification state for messages in documents.** It records whether a reader has read each message and whether anyone has told them of it, and decides which messages concern them: replies in a thread they take part in, and what their own lemons write. A caller passes it messages, and it never reads the documents. Its store is a SQLite database on this machine, behind an interface other stores can implement ([README](https://github.com/calebgregory/marj/tree/main/kint#readme)).
- **kint tells the reader of unread messages through deliveries** (`kint.delivery`): an unread file, a Markdown list with a link to each message, which the caller gives, and commands the caller configures, run with no shell, `show` when a document's unread messages change and `clear` when none is left. A command gets the document's unread messages on stdin, each as `{message, said, link}`: the message, the line the unread file shows for it, and its link. They count from the document's current text, so a message that leaves the text leaves them, and a document whose file is gone leaves them until it is back. kint never asks a delivery what the reader dismissed.
