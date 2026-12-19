# Minor

#### Added

- **`marj doc-plugin` adds a comment when lemonaid asks.** Its new `comment` request starts a thread on a range of a file's text, or replies to a thread by the key its `threads` answer gave, refused when the thread has changed since, and answers with the new text without writing the file, so lemonaid can add a comment you write in a browser ([docs/marj.md](../docs/marj.md#watching-a-file-for-comments)).
- **`marj doc-plugin` describes each whole thread.** Its `threads` answer now gives the passage a thread is on, whether it is resolved, and every comment in full with its author, time and whether a lemon wrote it, so a reader such as lemonaid's stand can show the thread and mark its passage.
- **`marj doc-plugin` writes lemonaid's comment itself when asked.** Its `write-comment` request adds the same comment through marj's own write path, under its lock, only while the file still holds the text lemonaid read. When an editor has the file open, the comment goes into its buffer as a versioned edit instead, so saving the buffer keeps it. A request can name the file's device and inode and the folder it must be in, and marj refuses any other file.
