# Minor

#### Added

- **kint keeps notification state for messages in documents.** It records whether a reader has read each message and whether anyone has told them of it, and decides which messages concern them: replies in a thread they take part in, and what their own lemons write. A caller passes it messages, and it never reads the documents. Its store is a SQLite database on this machine, behind an interface other stores can implement ([README](https://github.com/calebgregory/marj/tree/main/kint#readme)).
