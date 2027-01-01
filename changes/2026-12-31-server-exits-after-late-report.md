# Patch

#### Fixed

- **`marj lsp` exits when the editor asks, even with work still under way.** A report to kint, or a lemon's request on the socket, that ended just after the editor's `exit` made the server send into its closed output. Each failed send was reported by sending again, and the errors it logged could fill the pipe the editor gave its stderr, so the server sometimes never exited. Once the editor asks it to shut down, the server now sends the editor nothing but answers, refuses a lemon's request with an error, and reports a failed send only once.
