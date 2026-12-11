"""The review-comments language server, `marj lsp`, and how lemons reach it.

`server` is built on pygls and lsprotocol; `registry` and `cli` use only the standard
library, so marj's other commands start without loading them.
"""
