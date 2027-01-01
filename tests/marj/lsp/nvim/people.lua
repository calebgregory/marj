-- Offering people in the comment window (marj.people), in an nvim driven as you would: this
-- script runs in one nvim and types into another, since nvim takes typed keys only when no
-- script is running in it.  test_nvim_client.py runs it, with PLUGIN and WORK as client.lua
-- has them; it writes one line per check to WORK/results.txt.
local work = vim.env.WORK
local results, failed = {}, 0
local function check(name, ok, detail)
  results[#results + 1] = (ok and "PASS " or "FAIL ") .. name .. (ok and "" or ("  " .. vim.inspect(detail)))
  if not ok then failed = failed + 1 end
end

local editor = vim.fn.jobstart({ vim.v.progpath, "--embed", "--headless", "--clean", "-u", "NONE" }, { rpc = true })
local function lua(code, ...) return vim.rpcrequest(editor, "nvim_exec_lua", code, { ... }) end
local function typed(keys) vim.rpcrequest(editor, "nvim_input", keys) end
local function wait(ms, condition) return vim.wait(ms, condition, 20) end
local function settle() vim.wait(300) end

local function line() return lua("return vim.api.nvim_get_current_line()") end
local function offered()
  return lua([[
    if vim.fn.pumvisible() == 0 then return {} end
    return vim.tbl_map(function(item) return item.word end, vim.fn.complete_info({ "items" }).items)
  ]])
end
local function until_offered(expected)
  return wait(5000, function() return vim.deep_equal(offered(), expected) end)
end
local function until_line(expected) return wait(3000, function() return line() == expected end) end

local function run()
  local path = work .. "/people.md"
  vim.fn.writefile({ "Scale the flour.", "" }, path)
  lua([[
    local path = ...
    vim.opt.rtp:prepend(vim.env.PLUGIN)
    vim.g.mapleader = " "
    vim.o.swapfile = false
    require("marj").setup({})
    vim.lsp.enable("marj")
    vim.cmd("filetype plugin on")
    vim.cmd.edit(path)
    _G.note = vim.api.nvim_get_current_buf()
  ]], path)
  check("the note's threads arrive", wait(10000, function() return lua("return require('marj.state').get(note) ~= nil") end))
  lua([[
    local client = require("marj.send").client(note)
    client:request_sync("workspace/executeCommand", { command = "marj.identities", arguments = { {
      source = "relay",
      identities = {
        { id = "u1", name = "Caleb Gregory", handle = "caleb.gregory" },
        { id = "u2", name = "Sam Lee", handle = "sam" },
        { id = "u3", name = "Sam Roe", handle = "sam.roe" },
        { id = "u4", name = "Pat One", handle = "pat" },
        { id = "u5", name = "Pat Two", handle = "pat" },
      },
    } } }, 5000, note)
    _G.asked = 0
    local request = client.request
    client.request = function(self, method, params, ...)
      if params and params.command == "marj.people" then asked = asked + 1 end
      return request(self, method, params, ...)
    end
  ]])

  typed("<Space>cc")
  check("the comment window opens", wait(3000, function() return lua("return vim.api.nvim_get_mode().mode") == "i" end))
  typed("ask @")
  until_line("ask @")
  settle()
  check("a bare @ offers nobody and asks the server nothing", #offered() == 0 and lua("return asked") == 0, offered())
  typed("s")
  check("a character after the @ offers people", until_offered({ "sam", "sam.roe" }), offered())
  check("nobody is chosen for you", line() == "ask @s", line())
  typed("a")
  check("typing on keeps the menu", until_line("ask @sa") and until_offered({ "sam", "sam.roe" }), { line(), offered() })
  typed("<C-n>")
  until_line("ask @sam")
  settle()
  typed("<C-n>")
  check("moving through the menu writes each handle and keeps the list",
    until_line("ask @sam.roe") and #offered() == 2, { line(), offered() })
  typed("<C-y>")
  settle()
  check("once you choose, the menu stays closed", #offered() == 0 and line() == "ask @sam.roe", { line(), offered() })
  typed(", @greg")
  check("a name offers its handle", until_offered({ "caleb.gregory" }), { line(), offered() })
  typed("<C-n><C-y>")
  check("the handle replaces what you typed of the name", until_line("ask @sam.roe, @caleb.gregory"), line())
  typed(" and `@s`")
  until_line("ask @sam.roe, @caleb.gregory and `@s`")
  settle()
  check("the menu is closed after a code span", #offered() == 0, offered())
  typed("<CR>@pat")
  check("a handle two people share is offered for both", until_offered({ "pat", "pat" }), { line(), offered() })
  local first = lua("return vim.fn.complete_info({ 'items' }).items[1].menu")
  check("and says it mentions nobody", first == "Pat One (handle shared, so it mentions nobody)", first)
  typed("<BS><BS><BS>zz")
  check("a menu that no longer fits closes",
    until_line("@zz") and wait(3000, function() return #offered() == 0 end), { line(), offered() })
  typed("<BS><BS>sam")
  check("the menu is back", until_offered({ "sam", "sam.roe" }), { line(), offered() })
  typed("<C-n>")
  until_line("@sam")
  settle()
  typed("<C-y>")
  settle()
  check("it stays closed after a handle that starts another", #offered() == 0 and line() == "@sam", { line(), offered() })
  typed("<BS>")
  check("and comes back once you change what you chose", until_offered({ "sam", "sam.roe" }), { line(), offered() })
  typed("<Left>")
  check("moving the cursor off the handle closes it",
    wait(3000, function() return #offered() == 0 end) and line() == "@sa", { line(), offered() })
  typed("<End>m")
  check("also for the same handle typed again", until_line("@sam") and until_offered({ "sam", "sam.roe" }), { line(), offered() })
  typed("<CR>x")
  check("Enter with nobody chosen is a new line", until_line("x"), line())
  typed("<Esc>")
  wait(1000, function() return lua("return vim.api.nvim_get_mode().mode") == "n" end)
  typed(":w<CR>")
  local written = '"mentions": {"sam.roe": "relay:u3", "caleb.gregory": "relay:u1", "sam": "relay:u2"}'
  local function text() return table.concat(lua("return vim.api.nvim_buf_get_lines(note, 0, -1, false)"), "\n") end
  check("the comment mentions whom it names",
    wait(8000, function() return text():find(written, 1, true) ~= nil end), text())
  check("nvim reported no error", lua("return vim.v.errmsg") == "", lua("return vim.v.errmsg"))
end

-- a script error must still write the results and quit, or nvim waits for input
local ran, problem = xpcall(run, debug.traceback)
check("the script ran to the end", ran, problem)
results[#results + 1] = ("%d failed"):format(failed)
vim.fn.writefile(results, work .. "/results.txt")
pcall(vim.rpcnotify, editor, "nvim_command", "qa!")
vim.fn.jobwait({ editor }, 3000)
vim.fn.jobstop(editor)
vim.cmd("qa!")
