# Minor

#### Added

- **`marj comments list --json` prints a file's comments for a program that shows them.** It gives the text without markers or the threads section, each comment and resolution as a message (key, kind, thread, author with identity and email, whether a lemon wrote it, time, body, resolved; a resolution keyed `resolution:<id>@<at>:<who>`), and each thread's anchor as byte offsets into that text. With `-` as the path it reads `{path, text}` lines from stdin, so a web app can show notes it holds in memory without writing them to disk.
