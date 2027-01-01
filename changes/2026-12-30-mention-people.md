# Minor

#### Added

- **An `@handle` in a comment mentions the person it names, and tells them.** It works in every editor and in `marj comments add` and `reply`, typed in full; a handle in code is left alone. The person needs marj 0.7.0 or later to hear of it. If a handle names nobody, or two people, it stays plain text, and the editor or the command tells you.
- **marj knows people from a list an editor gives it** (`marj.identities`), and keeps it for every editor on your machine. No editor gives one yet, so until the Obsidian plugin does, a handle names nobody. A file mentions people only from the sources its `[identity]` order lists, so nobody can be mentioned until you list `relay` for a folder.
- **`[mentions] by_lemons = false` keeps the lemons on your machine from mentioning anyone.** By default they can, as you can.
