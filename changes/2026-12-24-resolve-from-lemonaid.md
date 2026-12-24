# Minor

#### Added

- **`marj doc-plugin` resolves a thread when lemonaid asks.** A `comment` or `write-comment` request with `resolves <key>` resolves the thread, and `threads` marks each open thread `resolvable`, so lemonaid can offer it. A thread that changed since it was read is left open.
