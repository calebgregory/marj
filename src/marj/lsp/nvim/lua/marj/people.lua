-- Offers people to mention while you write a comment: once you type a character after an
-- `@`, nvim's own completion menu lists whom the server offers (`marj.people`).  The server
-- decides whether a handle is being typed and whom the commented file may mention.

local send = require("marj.send")

local M = {}

local function around_cursor(buf)
  local row, col = unpack(vim.api.nvim_win_get_cursor(0))
  local lines = vim.api.nvim_buf_get_lines(buf, 0, -1, false)
  local line = lines[row]
  local before = vim.list_extend(vim.list_slice(lines, 1, row - 1), { line:sub(1, col) })
  local after = vim.list_extend({ line:sub(col + 1) }, vim.list_slice(lines, row + 1))
  return table.concat(before, "\n"), table.concat(after, "\n"), col
end

local function menu_items(people)
  return vim.tbl_map(function(person)
    return {
      word = person.handle,
      menu = person.name .. (person.shared and " (handle shared, so it mentions nobody)" or ""),
      -- the server matched it already, by a name as well as by the handle's start
      equal = 1,
      dup = 1,
    }
  end, people)
end

-- Whether the menu on screen, if any, is one we opened and you haven't chosen from: nvim
-- calls a menu opened by complete() "eval".
local function may_replace_menu()
  local menu = vim.fn.complete_info({ "mode", "pum_visible", "selected" })
  return menu.pum_visible == 0 or (menu.mode == "eval" and menu.selected == -1)
end

-- Offers people in `buf`, where a comment on the buffer `source` is written.
function M.complete_in(buf, source)
  -- nothing is chosen until you choose it, so Enter after a handle is still a new line
  vim.bo[buf].completeopt = "menuone,noselect"
  local latest = 0
  local chosen_at -- the text before the cursor once you chose somebody: not to ask about again

  local function ask()
    latest = latest + 1
    local this = latest
    local before, after = around_cursor(buf)
    if before == chosen_at then return end
    chosen_at = nil
    if not before:find("@[^%s@]+$") or not may_replace_menu() then return end
    local client = send.client(source)
    if not client then return end
    local argument = { uri = vim.uri_from_bufnr(source), before = before, after = after }
    client:request("workspace/executeCommand", { command = "marj.people", arguments = { argument } },
      function(err, offered)
        -- an error needs no message: an older server doesn't know the command
        if err or not offered or this ~= latest then return end
        if vim.api.nvim_get_current_buf() ~= buf or not vim.api.nvim_get_mode().mode:find("^i") then return end
        local now, now_after, col = around_cursor(buf)
        if now ~= before or now_after ~= after or not may_replace_menu() then return end
        -- the menu replaces as many bytes as were typed, so they must be the ones it means
        if before:sub(-#offered.typed) ~= offered.typed then return end
        local only_what_is_typed = #offered.people == 1 and offered.people[1].handle == offered.typed
        local items = only_what_is_typed and {} or menu_items(offered.people)
        -- with no items this closes a menu that no longer fits
        if #items > 0 or vim.fn.pumvisible() == 1 then vim.fn.complete(col - #offered.typed + 1, items) end
      end, source)
  end

  vim.api.nvim_create_autocmd({ "TextChangedI", "TextChangedP" }, { buffer = buf, callback = ask })
  vim.api.nvim_create_autocmd("CompleteDone", {
    buffer = buf,
    callback = function()
      if (vim.v.completed_item.word or "") ~= "" then chosen_at = around_cursor(buf) end
    end,
  })
end

return M
