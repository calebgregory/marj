# Minor

#### Added

- **You hear of a comment that mentions you, in any thread, resolved or not.** A comment can now hold `mentions`, the identity each `@handle` in it names, and one that names an identity of yours shows unread and in your deliveries. No editor or command writes `mentions` yet; this version is the one to have before they do, since an earlier marj records such a comment as not for you, for good. marj 0.6 reads a file with `mentions` and ignores them.

#### Fixed

- **marj recognizes you by every identity an editor gave it, whether or not `[identity]` lists it.** With the default config, a comment signed with your Relay login counted as someone else's, and so could show unread to you. `[identity] prefer` and `[[identity.roots]]` now decide only who signs your comments.
