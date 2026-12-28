-- marj's review-comments server (`marj lsp`, docs/marj.md), which
-- reads and writes the comments a file keeps about itself.  lua/marj draws what it sends
-- and calls its commands.  With this directory on 'runtimepath' (`marj editor
-- nvim-path` prints it), `vim.lsp.enable("marj")` starts it.
local marj = require("marj")

return {
  cmd = { "marj", "lsp" },
  filetypes = { "python", "markdown", "html" },
  root_markers = { ".git" },
  handlers = {
    ["marj/threads"] = marj.on_threads,
    -- nvim's own handler loads a file it isn't asked to focus without showing it
    ["window/showDocument"] = marj.show_document,
    ["marj/holds"] = marj.holds,
    ["marj/reveal"] = marj.on_reveal,
  },
  on_attach = marj.on_attach,
}
