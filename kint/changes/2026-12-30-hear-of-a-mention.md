# Minor

#### Added

- **A message can say whom it mentions, and one that mentions the reader concerns them in any thread.** A message's optional `mentions` is a list of identity keys, and the reason is `mentioned`. The reader's own message still never concerns them, and a name never counts as a mention. Give kint every key the reader has: it decides once, when it first records a message, so a mention of a key it wasn't given stays silent for good.
