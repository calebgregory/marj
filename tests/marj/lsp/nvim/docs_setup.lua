-- nvim set up as docs/marj.md says, start_server included, opened on a note from a directory
-- outside the note's root, as `marj editor open` starts one, so it runs two marj servers:
-- one for its cwd and one for the note's root. With $LATE, the setup runs after startup, as
-- the docs suggest for a fast start. Once nvim has started, it waits for the comments panel
-- to open, as the reveal the launch hands over opens it, writes what it found and how many
-- servers registered to $RESULTS once $ANSWERED exists, and quits whatever happens.
local results = os.getenv("RESULTS")

local function set_up()
  vim.opt.rtp:append(os.getenv("PLUGIN"))
  require("marj").setup({})
  vim.lsp.enable("marj")
  require("marj").start_server()
end

local function check()
  local revealed = vim.wait(20000, function()
    for _, win in ipairs(vim.api.nvim_list_wins()) do
      if vim.bo[vim.api.nvim_win_get_buf(win)].filetype == "marjpanel" then return true end
    end
    return false
  end, 50)
  local records = vim.fn.glob(os.getenv("MARJ_STATE_DIR") .. "/lsp/*.json", true, true)
  -- the reveal comes before the answer to the show it goes with: quitting at once would stop
  -- the server before it answers, so wait until the launch's side has its answer
  vim.wait(20000, function() return vim.uv.fs_stat(os.getenv("ANSWERED")) ~= nil end, 50)
  vim.wait(500, function() return false end, 20)  -- and whatever the show does after
  local info = vim.bo.filetype == "marjpanel" and require("marj.panel").info_at_cursor()
  local on = info and info.comment and info.comment.id or vim.bo.filetype
  return {
    revealed and "revealed" or "not revealed",
    ("servers %d"):format(#records),
    ("the cursor in the panel on %s"):format(on),
  }
end

if not os.getenv("LATE") then set_up() end
vim.api.nvim_create_autocmd("VimEnter", {
  callback = function()
    vim.schedule(function()
      if os.getenv("LATE") then set_up() end
      local ok, found = xpcall(check, debug.traceback)
      vim.fn.writefile(ok and found or { "error: " .. tostring(found) }, results)
      vim.cmd("qa!")
    end)
  end,
})
