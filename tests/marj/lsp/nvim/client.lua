-- marj's nvim client (src/marj/lsp/nvim) driven in headless nvim against a real
-- `marj lsp`.  test_nvim_client.py runs it with PLUGIN (the client's directory) and
-- WORK (a scratch directory holding a .git, so the server's workspace is WORK), and
-- `marj` on PATH; it writes one line per check to WORK/results.txt.
local plugin, work = vim.env.PLUGIN, vim.env.WORK
vim.opt.rtp:prepend(plugin)
vim.g.mapleader = " "
vim.cmd("filetype plugin on")
vim.o.swapfile = false
local results, failed = {}, 0
local function check(name, ok, detail)
  results[#results + 1] = (ok and "PASS " or "FAIL ") .. name .. (ok and "" or ("  " .. vim.inspect(detail)))
  if not ok then failed = failed + 1 end
  -- as we go, so a run that hangs still says how far it got
  vim.fn.writefile({ results[#results] }, vim.env.WORK .. "/progress.txt", "a")
end
local function wait(ms, cond) return vim.wait(ms, cond, 20) end
local function text(buf) return table.concat(vim.api.nvim_buf_get_lines(buf or 0, 0, -1, false), "\n") end
local function marj(...)
  return vim.system({ "marj", ... }, { text = true }):wait()
end
local notes = {}
local real_notify = vim.notify
vim.notify = function(msg, level) notes[#notes + 1] = msg end
-- what the client echoes, with the highlight of its first chunk; it goes to notes too
local echoes = {}
local real_echo = vim.api.nvim_echo
vim.api.nvim_echo = function(chunks, history, opts)
  local said = table.concat(vim.tbl_map(function(c) return c[1] end, chunks))
  echoes[#echoes + 1] = { text = said, first_hl = chunks[1] and chunks[1][2] }
  if said ~= "" then notes[#notes + 1] = said end
  return real_echo(chunks, history, opts)
end

local function run()
-- A buffer marked `other_comments` keeps its own comment key, as a vault doc keeps
-- another comment plugin's (in Caleb's config, critic.lua's).
vim.api.nvim_create_autocmd("FileType", {
  pattern = "markdown",
  callback = function(ev)
    if vim.b[ev.buf].other_comments then
      vim.keymap.set("n", "<leader>cc", function() vim.b[ev.buf].other_key_pressed = true end, { buffer = ev.buf })
    end
  end,
})
require("marj").setup({ yield_to = function(buf) return vim.b[buf].other_comments == true end })
vim.lsp.enable("marj")

local errors = {}
local function watch_errors(buf)
  local client = vim.lsp.get_clients({ bufnr = buf, name = "marj" })[1]
  if client.__wrapped then return end
  client.__wrapped = true
  local exec = client.exec_cmd
  client.exec_cmd = function(self, cmd, ctx, handler)
    return exec(self, cmd, ctx, function(err, res, ...)
      if err then errors[#errors + 1] = { cmd.command, err.data and err.data.reason, err.message } end
      return handler(err, res, ...)
    end)
  end
end

local code = work .. "/code.py"
vim.fn.writefile({
  "def f():",
  "    return 1",
  "",
  "x = 2",
  "# [marj:SleepRib]",
  "y = 3",
  "# [/marj:SleepRib]",
  "",
  "# [marj:threads]",
  '# {"id": "SleepRib", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "why 3?\\nsecond line"}',
  '# {"id": "TinOwl", "re": "SleepRib", "span": [0, 3], "author": "BraveFig (Author)", "at": "2026-11-19T19:41:00Z", "body": "because"}',
}, code)
vim.cmd("edit " .. code)
local buf = vim.api.nvim_get_current_buf()
local state = require("marj.state")

-- 1. threads arrive and are drawn
check("threads arrive", wait(8000, function() return state.get(buf) ~= nil end))
watch_errors(buf)
local st = state.get(buf)
check("one thread, two comments", st and #st.threads == 1 and #st.threads[1].comments == 2, st)
local sr, sc, er, ec = state.anchor_range(buf, st.threads[1])
check("anchor covers y = 3", sr == 5 and er == 6, { sr, sc, er, ec })
local concealed = vim.api.nvim_buf_get_extmarks(buf, vim.api.nvim_get_namespaces().marj_conceal, 0, -1, {})
check("both markers concealed", #concealed == 2, concealed)
check("conceallevel raised", vim.wo.conceallevel == 2, vim.wo.conceallevel)
check("thread under cursor on y = 3", state.thread_at(buf, 5, 2) == st.threads[1])
check("no thread on x = 2", state.thread_at(buf, 3, 0) == nil)

-- 2. a comment on a line from the code buffer
vim.api.nvim_win_set_cursor(0, { 2, 4 })
vim.api.nvim_feedkeys(vim.keycode(" ccwhy return 1?<Esc>:w<CR>"), "x", false)
check("comment written into the buffer", wait(8000, function() return text(buf):find("why return 1?", 1, true) ~= nil end), text(buf))
check("two threads now", wait(3000, function() return #state.get(buf).threads == 2 end))
check("draft removed after confirm", wait(3000, function() return #require("marj.drafts").all() == 0 end), require("marj.drafts").all())

-- 3. a visual selection comment
vim.api.nvim_win_set_cursor(0, { 1, 4 })
vim.api.nvim_feedkeys(vim.keycode("vll ccthe name<Esc>:w<CR>"), "x", false)
check("visual comment written", wait(8000, function() return text(buf):find("the name", 1, true) ~= nil end))
wait(3000, function() return #state.get(buf).threads == 3 end)

-- 4. reply from the panel, about part of a comment
vim.api.nvim_feedkeys(vim.keycode(" cp"), "x", false)
local panel_win
for _, w in ipairs(vim.api.nvim_tabpage_list_wins(0)) do
  if vim.bo[vim.api.nvim_win_get_buf(w)].filetype == "marjpanel" then panel_win = w end
end
check("panel opens", panel_win ~= nil)
local panel_lines = vim.api.nvim_buf_get_lines(vim.api.nvim_win_get_buf(panel_win), 0, -1, false)
local row
for i, l in ipairs(panel_lines) do if l:find("why 3?", 1, true) then row = i end end
check("panel shows the body", row ~= nil, panel_lines)
vim.api.nvim_set_current_win(panel_win)
-- select "why" (first three chars of the body line)
local col = panel_lines[row]:find("why 3?", 1, true) - 1
vim.api.nvim_win_set_cursor(panel_win, { row, col })
vim.api.nvim_feedkeys(vim.keycode("vll ccabout why<Esc>:w<CR>"), "x", false)
check("reply with span written", wait(8000, function()
  return text(buf):find('"re": "SleepRib", "span": %[0, 3%][^\n]*"body": "about why"') ~= nil
end), text(buf):match("# %[marj:threads%].*"))
vim.api.nvim_set_current_win(vim.fn.bufwinid(buf))

-- 5. resolve the thread under the cursor
wait(3000, function() return #state.get(buf).threads[#state.get(buf).threads].comments >= 3 end)
local thread = state.find_comment(buf, "SleepRib")
local r = state.anchor_range(buf, thread)
vim.api.nvim_win_set_cursor(0, { r + 1, 0 })
vim.api.nvim_feedkeys(vim.keycode(" cr"), "x", false)
check("resolve written", wait(8000, function() return text(buf):find('"resolves": "SleepRib"', 1, true) ~= nil end))

-- 6. a draft kept by q, offered again
vim.cmd("write")
vim.api.nvim_win_set_cursor(0, { 4, 0 })
vim.api.nvim_feedkeys(vim.keycode(" cckept for later<Esc>q"), "x", false)
check("q keeps a draft", #require("marj.drafts").all() == 1, require("marj.drafts").all())
local offered
vim.ui.select = function(items, opts, on_choice) offered = items; on_choice(items[2]) end
vim.api.nvim_feedkeys(vim.keycode(" cc<Esc>:w<CR>"), "x", false)
check("draft offered", offered and #offered == 2)
check("draft sent", wait(8000, function() return text(buf):find("kept for later", 1, true) ~= nil end))
check("no drafts left", wait(3000, function() return #require("marj.drafts").all() == 0 end))
vim.ui.select = function(items, opts, on_choice) on_choice(items[1]) end

-- 7. a lemon writes the saved file: nvim reloads it on its own
vim.cmd("write")
local before = #errors
-- each lemon reply answers one that has no replies yet, so none needs --after
local res = marj("comments", "reply", code, "--re", "TinOwl", "--as", "BraveFig (Author)", "lemon reply")
check("lemon reply exits 0", res.code == 0, res.stderr)
check("buffer reloads by itself", wait(5000, function() return text(buf):find("lemon reply", 1, true) ~= nil end))
check("still unmodified", not vim.bo[buf].modified)

-- 8. a comment sent before the reload: refused, reloaded, sent again
local res2 = marj("comments", "reply", code, "--re", vim.trim(res.stdout), "--as", "BraveFig (Author)", "second lemon reply")
vim.api.nvim_win_set_cursor(0, { 1, 0 })
vim.api.nvim_feedkeys(vim.keycode(" ccafter a lemon<Esc>:w<CR>"), "x", false)
check("comment lands after the reload", wait(8000, function() return text(buf):find("after a lemon", 1, true) ~= nil end), { notes = notes, errors = errors })
check("and the lemon's reply too", text(buf):find("second lemon reply", 1, true) ~= nil)

-- 8b. a resolve sent before nvim hears of the lemon's write: refused, reloaded, sent again
vim.cmd("write")
local cli = table.concat({ "marj", "comments", "reply", vim.fn.shellescape(code), "--re", vim.trim(res2.stdout), "--as", "'BraveFig (Author)'", "third", ">/dev/null 2>&1" }, " ")
local before_8b = #errors
os.execute(cli) -- blocks without running nvim's event loop, so the watcher can't reload first
local why_return = state.find_comment(buf, (text(buf):match('"id": "(%w+)", "author": "Caleb Gregory", "at": "[^"]+", "body": "why return 1%?"')))
vim.api.nvim_win_set_cursor(0, { state.anchor_range(buf, why_return) + 1, 0 })
vim.api.nvim_feedkeys(vim.keycode(" cr"), "x", false)
check("resolve lands after a refusal", wait(8000, function() return text(buf):find('"resolves": "' .. why_return.root.id .. '"', 1, true) ~= nil end))
local seen = vim.list_slice(errors, before_8b + 1)
check("the server refused it as diverged first", #seen == 1 and seen[1][2] == "diverged", seen)

-- 8c. text chosen before a lemon's write moved it: the comment waits for a new selection
vim.cmd("write")
local notes_before = #notes
vim.api.nvim_win_set_cursor(0, { 4, 0 })
vim.api.nvim_feedkeys(vim.keycode(" cconce more<Esc>"), "x", false)
os.execute(table.concat({ "marj", "comments", "add", vim.fn.shellescape(code), "--lines", "1", "--as", "'BraveFig (Author)'", "moves", ">/dev/null 2>&1" }, " "))
vim.api.nvim_feedkeys(vim.keycode(":w<CR>"), "x", false)
check("comment held for a new selection", wait(8000, function()
  return vim.iter(vim.list_slice(notes, notes_before + 1)):any(function(n) return n:find("select it again", 1, true) ~= nil end)
end), vim.list_slice(notes, notes_before + 1))
check("its draft is kept", #require("marj.drafts").all() == 1)
check("and it wasn't written", text(buf):find("once more", 1, true) == nil)
for _, d in ipairs(require("marj.drafts").all()) do require("marj.drafts").remove(d) end

-- 10. markdown: an inline marker hides in place; a buffer with its own comments keeps its key
local md = work .. "/notes.md"
vim.fn.writefile({
  "# Notes", "", "some <!--[marj:MossCap]-->words<!--[/marj:MossCap]--> here", "",
  "<!-- [marj:threads]", '{"id": "MossCap", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "hm"}', "-->",
}, md)
vim.cmd("edit " .. md)
local mdbuf = vim.api.nvim_get_current_buf()
check("markdown threads arrive", wait(8000, function() return state.get(mdbuf) ~= nil end))
local md_conceal = vim.api.nvim_buf_get_extmarks(mdbuf, vim.api.nvim_get_namespaces().marj_conceal, 0, -1, { details = true })
check("two inline markers concealed in place", #md_conceal == 2 and md_conceal[1][4].conceal == "" and md_conceal[2][4].conceal == "", md_conceal)
local sr2, sc2, er2, ec2 = state.anchor_range(mdbuf, state.get(mdbuf).threads[1])
check("markdown anchor is 'words'", table.concat(vim.api.nvim_buf_get_text(mdbuf, sr2, sc2, er2, ec2, {}), "") == "words")

-- a lemon's write reloads the buffer (:checktime), which sets the filetype again, and the
-- ftplugin maps its key over ours while the client stays attached; ours comes back on top
vim.b[mdbuf].other_comments = true
local md_lines = vim.fn.readfile(md)
md_lines[1] = "# Notes, written by a lemon"
vim.fn.writefile(md_lines, md)
check("a lemon's write reloads the buffer", wait(8000, function()
  vim.cmd("checktime")
  return vim.api.nvim_buf_get_lines(mdbuf, 0, 1, false)[1] == "# Notes, written by a lemon"
end))
local after_reload = vim.fn.maparg(" cc", "n", false, true)
check("a reload keeps our comment key over the ftplugin's", (after_reload.desc or ""):sub(1, 5) == "marj:", after_reload)
vim.b[mdbuf].other_comments = nil

-- html: the server attaches to an .html buffer, and its inline markers hide in place
local page = work .. "/page.html"
vim.fn.writefile({
  "<html>", "<body>", "<p>some <!--[marj:k7q]--><b>bold</b><!--[/marj:k7q]--> words</p>", "</body>", "</html>", "",
  "<!-- [marj:threads]", '{"id": "k7q", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "why bold?"}', "-->",
}, page)
vim.cmd("edit " .. page)
local htmlbuf = vim.api.nvim_get_current_buf()
check("html threads arrive", wait(8000, function() return state.get(htmlbuf) ~= nil end), vim.bo[htmlbuf].filetype)
local html_conceal = vim.api.nvim_buf_get_extmarks(htmlbuf, vim.api.nvim_get_namespaces().marj_conceal, 0, -1, { details = true })
check("two html markers concealed in place", #html_conceal == 2 and html_conceal[1][4].conceal == "" and html_conceal[2][4].conceal == "", html_conceal)
check("an html window conceals", vim.wo[vim.fn.bufwinid(htmlbuf)].conceallevel > 0)
local sr3, sc3, er3, ec3 = state.anchor_range(htmlbuf, state.get(htmlbuf).threads[1])
check("html anchor is '<b>bold</b>'", table.concat(vim.api.nvim_buf_get_text(htmlbuf, sr3, sc3, er3, ec3, {}), "") == "<b>bold</b>")

local vault = work .. "/vault.md"
vim.fn.writefile({ "# Vault", "", "a {==claim==}{>>really?<<} here" }, vault)
vim.cmd("badd " .. vault)
vim.b[vim.fn.bufnr(vault)].other_comments = true
vim.cmd("buffer " .. vim.fn.bufnr(vault))
local vbuf = vim.api.nvim_get_current_buf()
wait(5000, function() return #vim.lsp.get_clients({ bufnr = vbuf, name = "marj" }) > 0 end)
wait(300)
vim.api.nvim_feedkeys(vim.keycode(" cc"), "x", false)
check("a buffer with its own comments keeps its comment key", vim.b[vbuf].other_key_pressed == true)
vim.cmd("edit " .. code)

-- 9. editor open shows a file in a split without taking the cursor
-- run as from a shell, with no lemon: a lemon's call opens a new editor beside it instead
local as_shell = { text = true, env = { FAKE_CHANNEL = "" } }
vim.cmd("write")
local guide = work .. "/guide.md"
vim.fn.writefile({ "# Guide", "", "line three" }, guide)
local wins_before, cur = #vim.api.nvim_tabpage_list_wins(0), vim.api.nvim_get_current_win()
local opened
vim.system({ "marj", "editor", "open", guide, "--line", "3" }, as_shell, function(o) opened = o end)
wait(8000, function() return opened ~= nil end)
check("editor open exits 0", opened and opened.code == 0, opened)
check("a split shows the guide", wait(2000, function() return vim.fn.bufwinid(vim.fn.bufnr(guide)) ~= -1 end))
check("cursor stays put", vim.api.nvim_get_current_win() == cur)
check("guide at line 3", vim.api.nvim_win_get_cursor(vim.fn.bufwinid(vim.fn.bufnr(guide)))[1] == 3)

-- 11. a confirmation removes a draft only if it still holds what was sent
local drafts = require("marj.drafts")
local sent_draft = drafts.new(code, "comment", nil, nil, nil)
sent_draft.body = "as sent"
drafts.save(sent_draft)
drafts.sent(sent_draft)
check("a draft with the server isn't offered", #drafts.matching(code, "comment") == 0)
local newer = vim.deepcopy(sent_draft)
newer.body = "changed while it was sent"
drafts.save(newer)
drafts.confirmed(sent_draft)
check("text changed after sending stays", #drafts.all() == 1 and drafts.all()[1].body == "changed while it was sent", drafts.all())
for _, d in ipairs(drafts.all()) do drafts.remove(d) end

-- 12. a change made in the same step as closing the comment window is kept
vim.cmd("edit " .. code)
vim.api.nvim_win_set_cursor(0, { 1, 0 })
vim.api.nvim_feedkeys(vim.keycode(" cc<Esc>"), "x", false)
local composer = vim.api.nvim_get_current_win()
local composer_buf = vim.api.nvim_win_get_buf(composer)
vim.api.nvim_buf_set_lines(composer_buf, 0, -1, false, { "written as it closed" })
vim.api.nvim_win_close(composer, true)
check("the last change is kept as a draft", #drafts.all() == 1 and drafts.all()[1].body == "written as it closed", drafts.all())
for _, d in ipairs(drafts.all()) do drafts.remove(d) end

-- 13. only a thread's own markers hide, and one edited into code shows again
local hidden = work .. "/hidden.py"
vim.fn.writefile({
  'EXAMPLE = """',
  "# [marj:Root]",
  '"""',
  "# [marj:Root]",
  "x = 1",
  "# [/marj:Root]",
  "# [marj:Reply]",
  "",
  "# [marj:threads]",
  '# {"id": "Root", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "why?"}',
  '# {"id": "Reply", "re": "Root", "author": "BraveFig (Author)", "at": "2026-11-19T19:41:00Z", "body": "because"}',
}, hidden)
vim.cmd("edit " .. hidden)
local hbuf = vim.api.nvim_get_current_buf()
wait(8000, function() return state.get(hbuf) ~= nil end)
local conceal_ns = vim.api.nvim_get_namespaces().marj_conceal
local hidden_rows = vim.tbl_map(function(m) return m[2] end, vim.api.nvim_buf_get_extmarks(hbuf, conceal_ns, 0, -1, {}))
check("only the thread's two marker lines hide", vim.deep_equal(hidden_rows, { 3, 5 }), hidden_rows)
vim.api.nvim_buf_set_text(hbuf, 3, 0, 3, 0, { "y = 2 " })
-- before the server has answered: the client's own check shows the line
state.refresh_conceal(hbuf)
hidden_rows = vim.tbl_map(function(m) return m[2] end, vim.api.nvim_buf_get_extmarks(hbuf, conceal_ns, 0, -1, {}))
check("a marker line with code typed into it shows", vim.deep_equal(hidden_rows, { 5 }), hidden_rows)
wait(500)
hidden_rows = vim.tbl_map(function(m) return m[2] end, vim.api.nvim_buf_get_extmarks(hbuf, conceal_ns, 0, -1, {}))
check("and stays shown once the server answers", not vim.tbl_contains(hidden_rows, 3), hidden_rows)
vim.cmd("edit!")

-- 14. the watch survives the file going away and coming back
local watched = work .. "/watched.py"
vim.fn.writefile({ "a = 1" }, watched)
vim.cmd("edit " .. watched)
local wbuf = vim.api.nvim_get_current_buf()
wait(5000, function() return state.get(wbuf) ~= nil end)
os.remove(watched)
wait(300)
vim.fn.writefile({ "a = 2" }, watched)
check("a file made again reloads", wait(5000, function() return text(wbuf) == "a = 2" end), text(wbuf))

-- 15. an exclusive selection comments on what nvim selected
local inline = work .. "/inline.md"
vim.fn.writefile({ "abcde" }, inline)
vim.cmd("edit " .. inline)
local ibuf = vim.api.nvim_get_current_buf()
wait(8000, function() return state.get(ibuf) ~= nil end)
vim.o.selection = "exclusive"
vim.api.nvim_win_set_cursor(0, { 1, 0 })
vim.api.nvim_feedkeys(vim.keycode("v2l ccon ab<Esc>:w<CR>"), "x", false)
check("the comment is on ab", wait(8000, function() return text(ibuf):find("-->ab<!--", 1, true) ~= nil end), text(ibuf))
vim.o.selection = "inclusive"
vim.cmd("write")

-- 16. a reply about part of a comment that has since changed waits for a new selection
local spanned = work .. "/spanned.py"
vim.fn.writefile({
  "# [marj:Root]",
  "x = 1",
  "",
  "# [marj:threads]",
  '# {"id": "Root", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "hello world"}',
}, spanned)
vim.cmd("edit " .. spanned)
local sbuf = vim.api.nvim_get_current_buf()
wait(8000, function() return state.get(sbuf) ~= nil end)
require("marj.panel").close()
vim.api.nvim_feedkeys(vim.keycode(" cp"), "x", false)
local pwin
for _, w in ipairs(vim.api.nvim_tabpage_list_wins(0)) do
  if vim.bo[vim.api.nvim_win_get_buf(w)].filetype == "marjpanel" then pwin = w end
end
local plines = vim.api.nvim_buf_get_lines(vim.api.nvim_win_get_buf(pwin), 0, -1, false)
local prow
for i, l in ipairs(plines) do if l:find("hello world", 1, true) then prow = i end end
vim.api.nvim_set_current_win(pwin)
vim.api.nvim_win_set_cursor(pwin, { prow, plines[prow]:find("world", 1, true) - 1 })
local notes_16 = #notes
vim.api.nvim_feedkeys(vim.keycode("ve ccabout world<Esc>"), "x", false)
local reply_win = vim.api.nvim_get_current_win()
check("a reply window opens", vim.api.nvim_buf_get_name(0):find("^marj://comment") ~= nil, vim.list_slice(notes, notes_16 + 1))
vim.api.nvim_buf_set_lines(sbuf, 4, 5, false, { '# {"id": "Root", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "hello there"}' })
check("the server reports the changed body", wait(3000, function()
  local _, root = state.find_comment(sbuf, "Root")
  return root ~= nil and root.body == "hello there"
end))
vim.api.nvim_set_current_win(reply_win)
vim.api.nvim_feedkeys(vim.keycode(":w<CR>"), "x", false)
check("the reply waits for a new selection", wait(5000, function()
  return vim.iter(vim.list_slice(notes, notes_16 + 1)):any(function(n) return n:find("no longer says", 1, true) ~= nil end)
end), vim.list_slice(notes, notes_16 + 1))
check("and wasn't written", text(sbuf):find("about world", 1, true) == nil)
for _, d in ipairs(drafts.all()) do drafts.remove(d) end

-- 16b. the same, sent before the client hears of the change: the server checks the quote
vim.api.nvim_buf_set_lines(sbuf, 4, 5, false, { '# {"id": "Root", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "hello world"}' })
wait(3000, function() local _, root = state.find_comment(sbuf, "Root"); return root and root.body == "hello world" end)
pwin = nil
for _, w in ipairs(vim.api.nvim_tabpage_list_wins(0)) do
  if vim.bo[vim.api.nvim_win_get_buf(w)].filetype == "marjpanel" then pwin = w end
end
plines = vim.api.nvim_buf_get_lines(vim.api.nvim_win_get_buf(pwin), 0, -1, false)
for i, l in ipairs(plines) do if l:find("hello world", 1, true) then prow = i end end
vim.api.nvim_set_current_win(pwin)
vim.api.nvim_win_set_cursor(pwin, { prow, plines[prow]:find("world", 1, true) - 1 })
local notes_16b = #notes
vim.api.nvim_feedkeys(vim.keycode("ve ccabout world again<Esc>"), "x", false)
reply_win = vim.api.nvim_get_current_win()
vim.api.nvim_buf_set_lines(sbuf, 4, 5, false, { '# {"id": "Root", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "hello there"}' })
vim.api.nvim_set_current_win(reply_win)
vim.api.nvim_feedkeys(vim.keycode(":w<CR>"), "x", false)
check("the server refuses a reply whose quote changed", wait(5000, function()
  return vim.iter(vim.list_slice(notes, notes_16b + 1)):any(function(n) return n:find("no longer says", 1, true) ~= nil end)
end), vim.list_slice(notes, notes_16b + 1))
wait(500)
check("and it wasn't written either", text(sbuf):find("about world again", 1, true) == nil)
for _, d in ipairs(drafts.all()) do drafts.remove(d) end

-- 17. Enter in the panel jumps to the thread
pwin = nil
for _, w in ipairs(vim.api.nvim_tabpage_list_wins(0)) do
  if vim.bo[vim.api.nvim_win_get_buf(w)].filetype == "marjpanel" then pwin = w end
end
vim.api.nvim_set_current_win(pwin)
vim.api.nvim_win_set_cursor(pwin, { 1, 0 })
vim.api.nvim_feedkeys(vim.keycode("<CR>"), "x", false)
check("Enter jumps to the anchor", vim.api.nvim_get_current_buf() == sbuf and vim.api.nvim_win_get_cursor(0)[1] == 2,
  { vim.api.nvim_get_current_buf(), vim.api.nvim_win_get_cursor(0) })
vim.cmd("edit!")

-- 18. editor open on the file you are in leaves your cursor alone
vim.api.nvim_win_set_cursor(0, { 1, 0 })
local reopened
vim.system({ "marj", "editor", "open", spanned, "--line", "2" }, as_shell, function(o) reopened = o end)
wait(8000, function() return reopened ~= nil end)
wait(300)
check("the cursor stays on line 1", vim.api.nvim_win_get_cursor(0)[1] == 1 and vim.api.nvim_get_current_buf() == sbuf)


-- 19. a draft open in one comment window isn't offered to another
vim.cmd("edit " .. code)
vim.api.nvim_win_set_cursor(0, { 1, 0 })
vim.api.nvim_feedkeys(vim.keycode(" ccstill writing<Esc>"), "x", false)
local first_window = vim.api.nvim_get_current_win()
check("the first window's draft is saved", #drafts.all() == 1)
vim.api.nvim_set_current_win(vim.fn.bufwinid(vim.fn.bufnr(code)))
local offered_19
vim.ui.select = function(items, _, on_choice) offered_19 = items; on_choice(items[1]) end
vim.api.nvim_feedkeys(vim.keycode(" cc<Esc>"), "x", false)
check("it isn't offered while that window has it", offered_19 == nil, offered_19)
vim.api.nvim_win_close(vim.api.nvim_get_current_win(), true)
vim.api.nvim_win_close(first_window, true)
check("closing it keeps its text", #drafts.all() == 1 and drafts.all()[1].body == "still writing", drafts.all())
local again = drafts.all()[1]
check("and frees it to be offered", drafts.claim(again) and not drafts.claim(again))
drafts.release(again)
for _, d in ipairs(drafts.all()) do drafts.remove(d) end

-- 20. a notification about an older buffer hides nothing that isn't its marker now
local stale = work .. "/stale.py"
vim.fn.writefile({ "y = 2", "x = 1" }, stale)
vim.cmd("edit " .. stale)
local stbuf = vim.api.nvim_get_current_buf()
wait(5000, function() return state.get(stbuf) ~= nil end)
require("marj").on_threads(nil, {
  uri = vim.uri_from_bufnr(stbuf), version = 1,
  threads = { {
    anchor = { start = { line = 1, character = 0 }, ["end"] = { line = 1, character = 5 } },
    markers = { { range = { start = { line = 0, character = 0 }, ["end"] = { line = 1, character = 0 } }, text = "# [marj:Root]\n" } },
    comments = { { id = "Root", author = "Caleb Gregory", at = "2026-11-19T19:40:00Z", body = "why?", resolved = false, depth = 0, level = 0, re = vim.NIL, span = vim.NIL } },
  } },
}, { client_id = vim.lsp.get_clients({ bufnr = stbuf, name = "marj" })[1].id })
check("code where a marker was isn't hidden", #vim.api.nvim_buf_get_extmarks(stbuf, conceal_ns, 0, -1, {}) == 0)

-- 21. a one-character exclusive selection is that character
local one = work .. "/one.md"
vim.fn.writefile({ "abcde" }, one)
vim.cmd("edit " .. one)
local obuf = vim.api.nvim_get_current_buf()
wait(8000, function() return state.get(obuf) ~= nil end)
vim.o.selection = "exclusive"
vim.api.nvim_win_set_cursor(0, { 1, 0 })
vim.api.nvim_feedkeys(vim.keycode("v ccon a<Esc>:w<CR>"), "x", false)
check("the comment is on a", wait(8000, function() return text(obuf):find("-->a<!--", 1, true) ~= nil end), text(obuf))
wait(3000, function() return #require("marj.drafts").all() == 0 end) -- removed once the server answers
vim.o.selection = "inclusive"

-- 22. a list of drafts opened before another window saved a draft opens the saved one
vim.cmd("edit " .. code)
-- keyed by the buffer's name, as the client keys it (nvim resolves /tmp to /private/tmp)
local listed = drafts.new(vim.api.nvim_buf_get_name(0), "comment", nil, nil, nil)
listed.body = "old draft"
drafts.save(listed)
local choosers = {}
vim.ui.select = function(items, _, on_choice) choosers[#choosers + 1] = { items = items, choose = on_choice } end
vim.api.nvim_win_set_cursor(0, { 1, 0 })
vim.api.nvim_feedkeys(vim.keycode(" cc"), "x", false)
vim.api.nvim_feedkeys(vim.keycode(" cc"), "x", false)
check("two lists are open", #choosers == 2)
choosers[1].choose(choosers[1].items[2])
vim.cmd("stopinsert")
vim.api.nvim_buf_set_lines(0, 0, -1, false, { "newer saved draft" })
vim.api.nvim_win_close(0, true)
choosers[2].choose(choosers[2].items[2])
vim.cmd("stopinsert")
check("the second list opens the newer text", vim.api.nvim_buf_get_lines(0, 0, -1, false)[1] == "newer saved draft",
  vim.api.nvim_buf_get_lines(0, 0, -1, false))
vim.api.nvim_win_close(0, true)
check("and closing it keeps the newer text", drafts.all()[1] and drafts.all()[1].body == "newer saved draft", drafts.all())

-- 23. clearing a draft and writing drops it and lets it go
vim.ui.select = function(items, _, on_choice) on_choice(items[2]) end
vim.api.nvim_feedkeys(vim.keycode(" cc"), "x", false)
vim.cmd("stopinsert")
vim.api.nvim_buf_set_lines(0, 0, -1, false, { "" })
vim.api.nvim_feedkeys(vim.keycode(":w<CR>"), "x", false)
wait(200)
check("the cleared draft is gone", #drafts.all() == 0, drafts.all())
check("and not held", drafts.claim(listed))
drafts.release(listed)
vim.ui.select = function(items, _, on_choice) on_choice(items[1]) end

-- 24. a selection covers what a yank of it takes, line breaks included
local yanked = vim.api.nvim_create_buf(true, true)
vim.api.nvim_set_current_buf(yanked)
vim.api.nvim_buf_set_lines(yanked, 0, -1, false, { "abcde", "fgh", "", "xéz" })
local taken
vim.keymap.set("x", "<F9>", function()
  local sr, sc, er, ec = require("marj.selection").take(yanked)
  taken = table.concat(vim.api.nvim_buf_get_text(yanked, sr, sc, er, ec, {}), "\n")
end, { buffer = yanked })
local mismatches = {}
for _, sel in ipairs({ "inclusive", "exclusive" }) do
  vim.o.selection = sel
  for _, case in ipairs({ { 1, 0, "vj" }, { 1, 0, "v$" }, { 1, 2, "vjj" }, { 2, 0, "vj" }, { 1, 0, "v" },
      { 4, 0, "vl" }, { 1, 0, "vjl" }, { 4, 1, "v" }, { 3, 0, "vj" }, { 3, 0, "v" }, { 2, 0, "vj" },
      { 4, 2, "vk" } }) do
    vim.api.nvim_win_set_cursor(0, { case[1], case[2] })
    vim.api.nvim_feedkeys(vim.keycode(case[3] .. "<F9>"), "x", false)
    vim.api.nvim_win_set_cursor(0, { case[1], case[2] })
    vim.fn.setreg('"', "")
    vim.api.nvim_feedkeys(vim.keycode(case[3] .. "y"), "x", false)
    if taken ~= vim.fn.getreg('"') then
      mismatches[#mismatches + 1] = { sel, case[3], taken = taken, yank = vim.fn.getreg('"') }
    end
  end
end
vim.o.selection = "inclusive"
check("selections match yanks", #mismatches == 0, mismatches)
vim.o.selection = "old"
vim.api.nvim_win_set_cursor(0, { 1, 0 })
local refused_old
vim.keymap.set("x", "<F8>", function() refused_old = require("marj.selection").take(yanked) == nil end, { buffer = yanked })
vim.api.nvim_feedkeys(vim.keycode("vl<F8>"), "x", false)
vim.o.selection = "inclusive"
check("'selection' old refuses a characterwise selection", refused_old == true)

-- 25. another nvim sharing the state directory: its drafts get other ids, and a draft
-- it holds isn't ours to take
local other_nvim = { "nvim", "--headless", "--clean", "--cmd", "set rtp^=" .. vim.fn.fnameescape(plugin) }
-- two fresh nvims at once, as two editors started together would be
local first_id = vim.list_extend(vim.deepcopy(other_nvim), {
  "-c", "lua io.stdout:write(require('marj.drafts').new('/x', 'comment').id)", "-c", "qa!" })
local one_nvim, two_nvim = vim.system(first_id, { text = true }), vim.system(first_id, { text = true })
local one_id, two_id = one_nvim:wait().stdout, two_nvim:wait().stdout
check("ids differ between nvims", one_id ~= "" and one_id ~= two_id, { one_id, two_id })
local shared = drafts.new(vim.api.nvim_buf_get_name(0), "comment")
shared.body = "held elsewhere"
drafts.save(shared)
local holding = vim.system(vim.list_extend(vim.deepcopy(other_nvim), {
  "-c", ("lua local d = require('marj.drafts'); d.claim({ id = %q }); vim.wait(4000)"):format(shared.id), "-c", "qa!" }))
wait(3000, function() return #drafts.matching(shared.path, "comment") == 0 end)
check("a draft another nvim holds can't be taken", drafts.claim(shared) == false)
check("nor is it offered", #drafts.matching(shared.path, "comment") == 0)
holding:wait()
check("once that nvim exits, it can", drafts.claim(shared) == true)
drafts.release(shared)
drafts.remove(shared)

-- an nvim killed while it holds a draft doesn't keep it held
local killed = drafts.new(vim.api.nvim_buf_get_name(0), "comment")
killed.body = "held by a crash"
drafts.save(killed)
local crashing = vim.system(vim.list_extend(vim.deepcopy(other_nvim), {
  "-c", ("lua require('marj.drafts').claim({ id = %q }); vim.wait(30000)"):format(killed.id) }))
-- not offered once the other nvim holds it (claiming here to find out would take it)
wait(3000, function()
  return not vim.iter(drafts.matching(killed.path, "comment")):any(function(d) return d.id == killed.id end)
end)
check("held while that nvim runs", drafts.claim(killed) == false)
crashing:kill(9)
crashing:wait()
check("free once it is killed", drafts.claim(killed) == true)
drafts.release(killed)
drafts.remove(killed)

-- 25b. clearing the text in an open comment window and typing again keeps the draft held
vim.cmd("edit " .. code)
vim.api.nvim_win_set_cursor(0, { 1, 0 })
vim.api.nvim_feedkeys(vim.keycode(" ccfirst text<Esc>"), "x", false)
local live = vim.api.nvim_get_current_buf()
local live_id = drafts.all()[1].id
vim.api.nvim_buf_set_lines(live, 0, -1, false, { "" })
vim.api.nvim_exec_autocmds("TextChanged", { buffer = live })
vim.api.nvim_buf_set_lines(live, 0, -1, false, { "second text" })
vim.api.nvim_exec_autocmds("TextChanged", { buffer = live })
local contender = vim.system(vim.list_extend(vim.deepcopy(other_nvim), {
  "-c", ("lua io.stdout:write(tostring(require('marj.drafts').claim({ id = %q })))"):format(live_id), "-c", "qa!" }), { text = true }):wait()
check("another nvim can't claim it after a clear", contender.stdout == "false", contender.stdout)
vim.api.nvim_win_close(0, true)
for _, d in ipairs(drafts.all()) do drafts.remove(d) end

-- 26. a confirmed draft stays held until its file is gone
local confirming = drafts.new(vim.api.nvim_buf_get_name(0), "comment")
confirming.body = "sent"
drafts.save(confirming)
drafts.claim(confirming)
drafts.sent(confirming)
local draft_file = vim.fn.stdpath("state") .. "/marj/drafts/" .. confirming.id .. ".json"
local real_close, closes = vim.uv.fs_close, {}
vim.uv.fs_close = function(fd, ...)
  closes[#closes + 1] = vim.fn.filereadable(draft_file) == 1
  return real_close(fd, ...)
end
drafts.confirmed(confirming)
vim.uv.fs_close = real_close
check("the lock goes only after the draft", #closes > 0 and not vim.tbl_contains(closes, true), closes)

-- 27. a lemon's reply is announced and unread until you read it in the panel
local fresh = work .. "/fresh.md"
vim.fn.writefile({ "# Fresh", "", "a claim here", "" }, fresh)
vim.cmd("edit " .. fresh)
local fbuf = vim.api.nvim_get_current_buf()
check("fresh threads arrive", wait(8000, function() return state.get(fbuf) ~= nil end))
vim.api.nvim_win_set_cursor(0, { 3, 0 })
vim.api.nvim_feedkeys(vim.keycode(" ccis this true?<Esc>:w<CR>"), "x", false)
check("a comment on the fresh file", wait(8000, function() return #state.get(fbuf).threads == 1 end))
vim.cmd("write")
local fresh_root = state.get(fbuf).threads[1].root.id
local notes_before = #notes
local lemon_said = marj("comments", "reply", fresh, "--re", fresh_root, "--as", "BraveFig (Author)", "yes, it is")
check("the lemon's reply exits 0", lemon_said.code == 0, lemon_said.stderr)
local function announced()
  for i = notes_before + 1, #notes do
    if notes[i]:find("marj: BraveFig (Author) replied: yes, it is · 1 unread in fresh.md", 1, true) then return true end
  end
end
check("a lemon's reply is announced", wait(8000, announced), vim.list_slice(notes, notes_before + 1))
check("and its thread is unread", state.has_unread(fbuf))
local fresh_thread = state.find_comment(fbuf, fresh_root)
local fsr, fsc = state.anchor_range(fbuf, fresh_thread)
vim.api.nvim_win_set_cursor(0, { fsr + 1, fsc })
vim.api.nvim_exec_autocmds("CursorMoved", { buffer = fbuf })
check("visiting its anchor doesn't read it", state.has_unread(fbuf))
vim.api.nvim_feedkeys(vim.keycode(" ct"), "x", false)
check("reading it in the panel does", not state.has_unread(fbuf))
vim.api.nvim_set_current_win(vim.fn.bufwinid(fbuf))
require("marj.panel").close()

-- 27b. saving after each comment: marj's config.toml says, `setup` over it, and the toggle over both.
-- It comes before anything sets `autosave` or presses the toggle, which outrank the config.
local function autosave_settings()
vim.cmd("edit " .. work .. "/autosave.py")
local asbuf = vim.api.nvim_get_current_buf()
vim.api.nvim_buf_set_lines(asbuf, 0, -1, false, { "a = 1", "b = 2" })
vim.cmd("write")
wait(8000, function() return state.get(asbuf) ~= nil end)
local function config_says(autosave_on_comment)
  vim.fn.writefile({ 'author = "Caleb Gregory"', "autosave_on_comment = " .. tostring(autosave_on_comment) },
    vim.env.MARJ_CONFIG)
  local refreshed = false
  -- the server sends the threads, and the config with them, before it answers
  require("marj.send").run(asbuf, "marj.refresh", function() return { uri = vim.uri_from_bufnr(asbuf) } end,
    function() refreshed = true end)
  check("the server answers a refresh", wait(5000, function() return refreshed end))
end
local comments_made = 0
-- whether a comment you write now is saved to the file
local function saves_a_comment()
  comments_made = comments_made + 1
  local body = "autosave comment " .. comments_made
  vim.api.nvim_win_set_cursor(0, { 1, 0 })
  vim.api.nvim_feedkeys(vim.keycode(" cc" .. body .. "<Esc>:w<CR>"), "x", false)
  -- the client removes the draft when the server confirms the comment, and saves right after
  check(body .. " is confirmed", wait(8000, function()
    return text(asbuf):find(body, 1, true) ~= nil and #drafts.all() == 0
  end), text(asbuf))
  vim.wait(100)
  local saved = not vim.bo[asbuf].modified
    and table.concat(vim.fn.readfile(work .. "/autosave.py"), "\n"):find(body, 1, true) ~= nil
  vim.cmd("silent write")
  return saved
end
config_says(false)
check("a comment isn't saved when config.toml says false", not saves_a_comment())
config_says(true)
local notes_before_setup = #notes
require("marj").setup({})
check("setup without autosave warns of nothing", #notes == notes_before_setup, vim.list_slice(notes, notes_before_setup + 1))
check("a comment is saved when config.toml says true", saves_a_comment())
config_says(false)
check("and not once config.toml says false again", not saves_a_comment())
config_says(true)
vim.api.nvim_feedkeys(" cw", "x", false)
check("the toggle turns off what config.toml turned on", notes[#notes]:find("is off", 1, true) ~= nil, notes[#notes])
check("and a comment isn't saved then", not saves_a_comment())
vim.api.nvim_feedkeys(" cw", "x", false)
check("the toggle turns it on again", notes[#notes]:find("is on", 1, true) ~= nil and saves_a_comment(), notes[#notes])
require("marj").setup({ autosave = false })
check("setup's autosave = false wins over config.toml's true", not saves_a_comment())
config_says(false)
require("marj").setup({ autosave = true })
check("setup's autosave = true wins over config.toml's false", saves_a_comment())
require("marj").setup({ autosave = "off" })
check("setup refuses another autosave", notes[#notes]:find("autosave is true or false", 1, true) ~= nil, notes[#notes])
check("and keeps the one it had", saves_a_comment())
require("marj").setup({ autosave = false })
vim.fn.writefile({ 'author = "Caleb Gregory"' }, vim.env.MARJ_CONFIG)
end
autosave_settings()
vim.cmd("buffer " .. fbuf)

-- 28. with saving turned on, a comment saves the file, so the lemon hears of it at once
vim.api.nvim_feedkeys(vim.keycode(" cw"), "x", false)
vim.api.nvim_win_set_cursor(0, { 1, 0 })
vim.api.nvim_feedkeys(vim.keycode(" ccsaved at once<Esc>:w<CR>"), "x", false)
check("a comment saves the file when saving is on", wait(8000, function()
  return table.concat(vim.fn.readfile(fresh), "\n"):find("saved at once", 1, true) ~= nil
end))
check("and leaves the buffer unmodified", not vim.bo[fbuf].modified)
vim.api.nvim_feedkeys(vim.keycode(" cw"), "x", false)

-- 29. <leader>cx deletes the thread under the cursor, after asking
local real_confirm = vim.fn.confirm
vim.fn.confirm = function() return 1 end
fresh_thread = state.find_comment(fbuf, fresh_root)
fsr, fsc = state.anchor_range(fbuf, fresh_thread)
vim.api.nvim_win_set_cursor(0, { fsr + 1, fsc })
vim.api.nvim_feedkeys(vim.keycode(" cx"), "x", false)
check("<leader>cx deletes the thread here", wait(8000, function() return state.find_comment(fbuf, fresh_root) == nil end))
vim.fn.confirm = real_confirm

-- 30. <leader>cm moves the one thread left to the selected text
vim.cmd("write")
local claim_row
for i, l in ipairs(vim.api.nvim_buf_get_lines(fbuf, 0, -1, false)) do
  if l:find("a claim here", 1, true) then claim_row = i end
end
local claim_col = vim.api.nvim_buf_get_lines(fbuf, claim_row - 1, claim_row, false)[1]:find("claim", 1, true) - 1
vim.api.nvim_win_set_cursor(0, { claim_row, claim_col })
vim.api.nvim_feedkeys(vim.keycode("vllll cm"), "x", false)
local function anchored_text()
  local thread = state.get(fbuf).threads[1]
  local sr, sc, er, ec = state.anchor_range(fbuf, thread)
  return sr and table.concat(vim.api.nvim_buf_get_text(fbuf, sr, sc, er, ec, {}), "\n")
end
check("<leader>cm moves the thread to the selection", wait(8000, function() return anchored_text() == "claim" end), anchored_text())

-- 31. moving a marker by hand: the client asks again, and the anchor follows the marker
vim.cmd("write")
local moved_id = state.get(fbuf).threads[1].root.id
local opening = ("<!--[marj:%s]-->"):format(moved_id)
local line = vim.api.nvim_buf_get_lines(fbuf, claim_row - 1, claim_row, false)[1]
local hand_moved = opening .. line:gsub(vim.pesc(opening), "", 1)
vim.api.nvim_buf_set_lines(fbuf, claim_row - 1, claim_row, false, { hand_moved })
check("the anchor follows a marker moved by hand", wait(8000, function() return anchored_text() == "a claim" end),
  { anchored_text(), markers = #(state.get(fbuf).markers or {}), errors = vim.list_slice(errors, #errors - 2), line = vim.api.nvim_buf_get_lines(fbuf, claim_row - 1, claim_row, false)[1], hand = hand_moved })

-- 32. on a line that wraps, the first comment gets a line of its own below
vim.cmd("write")
local long = work .. "/long.md"
vim.fn.writefile({ "# Long", "", string.rep("word ", 30), "" }, long)
vim.cmd("edit " .. long)
local lbuf = vim.api.nvim_get_current_buf()
wait(8000, function() return state.get(lbuf) ~= nil end)
vim.api.nvim_win_set_cursor(0, { 3, 0 })
vim.api.nvim_feedkeys(vim.keycode(" cca hint for a long line<Esc>:w<CR>"), "x", false)
check("a comment on the long line", wait(8000, function() return #state.get(lbuf).threads == 1 end))
local below = vim.tbl_filter(function(m) return m[4].virt_lines ~= nil end,
  vim.api.nvim_buf_get_extmarks(lbuf, state.ns, 0, -1, { details = true }))
check("its first comment is a line of its own", #below == 1, below)
vim.cmd("write")

-- 33. a reply written while the file was closed, listed in the unread file, is unread on open
local closed = work .. "/closed.md"
vim.fn.writefile({ "# Closed", "", "a point", "" }, closed)
vim.cmd("edit " .. closed)
local cbuf = vim.api.nvim_get_current_buf()
wait(8000, function() return state.get(cbuf) ~= nil end)
vim.api.nvim_win_set_cursor(0, { 3, 0 })
vim.api.nvim_feedkeys(vim.keycode(" ccwhy?<Esc>:w<CR>"), "x", false)
wait(8000, function() return #state.get(cbuf).threads == 1 end)
vim.cmd("write")
local closed_root = state.get(cbuf).threads[1].root.id
vim.cmd("bwipeout! " .. cbuf)
-- a lemon's reply (--self) is unread until read; lemonaid here is the tests' fake
local answer = marj("comments", "reply", closed, "--re", closed_root, "--self", "while you were away")
check("the lemon's reply is written", answer.code == 0, answer.stderr)
local resolved_closed = vim.uv.fs_realpath(closed)
local function unread_file()
  local lines = vim.fn.readfile(vim.env.MARJ_STATE_DIR .. "/kint/unread.md")
  return table.concat(lines, "\n")
end
check("the unread file lists it", unread_file():find("](<" .. resolved_closed .. ":", 1, true) ~= nil, unread_file())
local notes_before_open = #notes
vim.cmd("edit " .. closed)
cbuf = vim.api.nvim_get_current_buf()
check("the reply from while it was closed is unread on open", wait(8000, function()
  return state.get(cbuf) ~= nil and state.has_unread(cbuf)
end))
check("and announced", #notes > notes_before_open, vim.list_slice(notes, notes_before_open + 1))
local away = state.find_comment(cbuf, closed_root)
local asr, asc = state.anchor_range(cbuf, away)
vim.api.nvim_win_set_cursor(0, { asr + 1, asc })
vim.api.nvim_feedkeys(vim.keycode(" ct"), "x", false)
check("reading it in the panel reads it", not state.has_unread(cbuf))
vim.api.nvim_set_current_win(vim.fn.bufwinid(cbuf))
require("marj.panel").close()
check("and it leaves the unread file", wait(8000, function()
  return unread_file():find("](<" .. resolved_closed .. ":", 1, true) == nil
end))

-- 34. threads for an older version of the buffer leave the threads alone
local held = vim.deepcopy(state.get(cbuf).threads)
require("marj").on_threads(nil, { uri = vim.uri_from_bufnr(cbuf), version = -1, threads = {} },
  { client_id = vim.lsp.get_clients({ bufnr = cbuf, name = "marj" })[1].id })
check("an older notification doesn't replace the threads", #state.get(cbuf).threads == #held)
state.forget(cbuf)
require("marj").on_threads(nil, { uri = vim.uri_from_bufnr(cbuf), version = -1, threads = held },
  { client_id = vim.lsp.get_clients({ bufnr = cbuf, name = "marj" })[1].id })
check("nor installs threads on a buffer that has none yet", state.get(cbuf) == nil)
vim.api.nvim_exec_autocmds("TextChanged", { buffer = cbuf })
check("and the buffer gets current threads", wait(8000, function() return state.get(cbuf) ~= nil end))

-- 35. a selection that changed before you chose the thread to move is not used
vim.api.nvim_win_set_cursor(0, { 1, 0 })
vim.api.nvim_feedkeys(vim.keycode(" ccsecond thread<Esc>:w<CR>"), "x", false)
wait(8000, function() return #state.get(cbuf).threads == 2 end)
vim.cmd("write")
local before_move = table.concat(vim.api.nvim_buf_get_lines(cbuf, 0, -1, false), "\n")
local real_select = vim.ui.select
vim.ui.select = function(items, _, on_choice)
  vim.api.nvim_buf_set_lines(cbuf, 0, 0, false, { "a line typed meanwhile" })
  on_choice(items[1])
end
local point_row
for i, l in ipairs(vim.api.nvim_buf_get_lines(cbuf, 0, -1, false)) do
  if l:find("a point", 1, true) then point_row = i end
end
local notes_before_move = #notes
vim.api.nvim_win_set_cursor(0, { point_row, (vim.api.nvim_buf_get_lines(cbuf, point_row - 1, point_row, false)[1]:find("point", 1, true)) - 1 })
vim.api.nvim_feedkeys(vim.keycode("vllll cm"), "x", false)
vim.ui.select = real_select
wait(500)
local after_move = table.concat(vim.api.nvim_buf_get_lines(cbuf, 1, -1, false), "\n")
check("a changed selection is not used to move a thread", after_move == before_move,
  { notes = vim.list_slice(notes, notes_before_move + 1) })
vim.cmd("write")

-- 36. <leader>cu with the panel closed opens it showing only threads with unread comments
local panel = require("marj.panel")
panel.close()
local unread_md = work .. "/unread.md"
vim.fn.writefile({ "# Unread", "", "first point", "", "second point", "", "third point", "" }, unread_md)
vim.cmd("edit " .. unread_md)
local ubuf = vim.api.nvim_get_current_buf()
wait(8000, function() return state.get(ubuf) ~= nil end)
for i, row in ipairs({ 3, 5, 7 }) do
  vim.api.nvim_win_set_cursor(0, { row, 0 })
  vim.api.nvim_feedkeys(vim.keycode((" ccpoint %d?<Esc>:w<CR>"):format(i)), "x", false)
  wait(8000, function() return #state.get(ubuf).threads == i end)
end
vim.cmd("write")
local roots = vim.tbl_map(function(t) return t.root.id end, state.get(ubuf).threads)
local function latest(b, root) local cs = state.find_comment(b, root).comments return cs[#cs].id end
-- a lemon's reply at the end of the thread; returns its id
local function lemon_reply(path, b, root, body)
  local said = marj("comments", "reply", path, "--re", root, "--after", latest(b, root), "--as", "BraveFig (Author)", body)
  local id = vim.trim(said.stdout)
  wait(8000, function() return state.comment_unread(b, id) end)
  return id
end
local one = lemon_reply(unread_md, ubuf, roots[1], "answer one")
check("a reply to the first point is unread", state.comment_unread(ubuf, one))
local two = lemon_reply(unread_md, ubuf, roots[2], "answer two")
check("and one to the second", state.comment_unread(ubuf, two))
local function panel_win_now()
  for _, w in ipairs(vim.api.nvim_tabpage_list_wins(0)) do
    if vim.bo[vim.api.nvim_win_get_buf(w)].filetype == "marjpanel" then return w end
  end
end
local function panel_lines()
  local w = panel_win_now()
  return w and vim.api.nvim_buf_get_lines(vim.api.nvim_win_get_buf(w), 0, -1, false) or {}
end
local function panel_text() return table.concat(panel_lines(), "\n") end
local function row_with(needle)
  for i, l in ipairs(panel_lines()) do if l:find(needle, 1, true) then return i end end
end
-- the header row of `id` in the panel
local function header_of(id)
  for row, info in pairs(select(2, panel.context())) do
    if info.comment and info.comment.id == id and not info.body_start then return row end
  end
end
local function at_cursor()
  return select(2, panel.context())[vim.api.nvim_win_get_cursor(panel_win_now())[1]]
end
vim.api.nvim_win_set_cursor(0, { 1, 0 })
vim.api.nvim_feedkeys(vim.keycode(" cu"), "x", false)
check("<leader>cu opens the panel", panel_win_now() ~= nil)
check("filtered, and says so", panel_text():find("Unread only (2 of 3 threads)", 1, true) ~= nil, panel_text())
check("showing the threads with unread comments", panel_text():find("answer one", 1, true) and panel_text():find("answer two", 1, true), panel_text())
check("and not the read one", panel_text():find("point 3?", 1, true) == nil, panel_text())

-- 37. the dot is on the unread comment, not on the thread
check("an unread comment's header has the dot", (panel_lines()[header_of(one)] or ""):find("● BraveFig", 1, true) ~= nil, panel_lines())
check("its thread's root doesn't", not (panel_lines()[header_of(roots[1])] or ""):find("●", 1, true), panel_lines())
check("nor its thread's first line", not (panel_lines()[row_with("first point")] or ""):find("●", 1, true), panel_lines())

-- 38. in the file, ]u jumps to a thread with an unread comment and reads nothing
vim.api.nvim_win_set_cursor(0, { 1, 0 })
vim.api.nvim_feedkeys(vim.keycode("]u"), "x", false)
local here_thread = state.thread_at(ubuf, vim.api.nvim_win_get_cursor(0)[1] - 1, vim.api.nvim_win_get_cursor(0)[2])
check("]u in the file lands on a thread with an unread comment", here_thread and here_thread.root.id == roots[1],
  { vim.api.nvim_win_get_cursor(0), here_thread and here_thread.root.id })
vim.api.nvim_exec_autocmds("CursorMoved", { buffer = ubuf })
check("and reads nothing", state.comment_unread(ubuf, one))
vim.api.nvim_feedkeys(vim.keycode("[u"), "x", false)
here_thread = state.thread_at(ubuf, vim.api.nvim_win_get_cursor(0)[1] - 1, vim.api.nvim_win_get_cursor(0)[2])
check("[u wraps to the other one", here_thread and here_thread.root.id == roots[2])

-- 39. in the panel, ]u moves to the next unread comment and reads it; its thread stays, undimmed
local pwin = panel_win_now()
local pbuf = vim.api.nvim_win_get_buf(pwin)
vim.api.nvim_set_current_win(pwin)
vim.api.nvim_win_set_cursor(pwin, { 1, 0 })
vim.api.nvim_feedkeys(vim.keycode("]u"), "x", false)
check("]u in the panel lands on the unread comment", at_cursor() and at_cursor().comment and at_cursor().comment.id == one, at_cursor())
check("and reads it", not state.comment_unread(ubuf, one))
check("its dot goes", not (panel_lines()[header_of(one)] or ""):find("●", 1, true), panel_lines())
check("its thread stays in the filtered panel", panel_text():find("answer one", 1, true) ~= nil, panel_text())
local resolved_marks = vim.tbl_filter(function(m) return m[4].hl_group == "MarjResolved" end,
  vim.api.nvim_buf_get_extmarks(pbuf, vim.api.nvim_get_namespaces().marj_panel, 0, -1, { details = true }))
check("nothing is dimmed", #resolved_marks == 0, resolved_marks)

-- 40. ]u goes comment by comment, within a thread too, and [u back
local two_b = lemon_reply(unread_md, ubuf, roots[2], "answer two, again")
vim.api.nvim_win_set_cursor(pwin, { 1, 0 })
vim.api.nvim_feedkeys(vim.keycode("]u"), "x", false)
check("]u lands on the thread's first unread comment", at_cursor().comment.id == two, at_cursor().comment.id)
vim.api.nvim_feedkeys(vim.keycode("]u"), "x", false)
check("then on the next one in the same thread", at_cursor().comment.id == two_b, at_cursor().comment.id)
check("both read", not state.comment_unread(ubuf, two) and not state.comment_unread(ubuf, two_b))
local three = lemon_reply(unread_md, ubuf, roots[3], "answer three")
local one_b = lemon_reply(unread_md, ubuf, roots[1], "answer one, again")
vim.api.nvim_win_set_cursor(pwin, { header_of(two_b), 0 })
panel.at = nil
vim.api.nvim_feedkeys(vim.keycode("[u"), "x", false)
check("[u goes back to the previous unread comment", at_cursor().comment.id == one_b, at_cursor().comment.id)

-- 41. a reply that arrives while the filter is on joins the list
check("a new reply joins the filtered panel", panel_text():find("answer three", 1, true) ~= nil, panel_text())
check("and the count", panel_text():find("Unread only (3 of 3 threads)", 1, true) ~= nil, panel_text())

-- 42. moving onto a comment in the panel reads it; a cursor that stays put reads nothing
local four = lemon_reply(unread_md, ubuf, roots[3], "answer three, again")
vim.api.nvim_win_set_cursor(pwin, { row_with("third point"), 0 })
vim.api.nvim_exec_autocmds("CursorMoved", { buffer = pbuf })
check("a thread's first line reads none of it", state.comment_unread(ubuf, three) and state.comment_unread(ubuf, four))
vim.api.nvim_win_set_cursor(pwin, { row_with("answer three, again"), 0 })
vim.api.nvim_exec_autocmds("CursorMoved", { buffer = pbuf })
check("moving onto a comment's body reads it", not state.comment_unread(ubuf, four))
check("and only it", state.comment_unread(ubuf, three))
-- the cursor on the blank line below the thread, where the next reply's rows will go
local below_thread = row_with("answer three, again") + 1
vim.api.nvim_win_set_cursor(pwin, { below_thread, 0 })
vim.api.nvim_exec_autocmds("CursorMoved", { buffer = pbuf })
local five = lemon_reply(unread_md, ubuf, roots[3], "while you sat")
local sitting = at_cursor()
check("the new reply is drawn where the cursor sits", sitting and sitting.comment and sitting.comment.id == five,
  { sitting and sitting.comment and sitting.comment.id, five })
vim.api.nvim_exec_autocmds("CursorMoved", { buffer = pbuf })
check("a reply arriving under a cursor that stays put stays unread", state.comment_unread(ubuf, five))

-- 43. ]u reads the comment the cursor is already on
vim.api.nvim_win_set_cursor(pwin, { header_of(three), 0 })
panel.at = { header_of(three), 0 }
vim.api.nvim_feedkeys(vim.keycode("[u"), "x", false)
vim.api.nvim_feedkeys(vim.keycode("]u"), "x", false)
vim.api.nvim_feedkeys(vim.keycode("]u"), "x", false)
check("]u and [u read every unread comment they land on", not state.comment_unread(ubuf, three) and not state.comment_unread(ubuf, five),
  { three = state.comment_unread(ubuf, three), five = state.comment_unread(ubuf, five) })
local six = lemon_reply(unread_md, ubuf, roots[3], "the last one")
vim.api.nvim_win_set_cursor(pwin, { header_of(six), 0 })
panel.at = { header_of(six), 0 }
vim.api.nvim_feedkeys(vim.keycode("]u"), "x", false)
check("]u on the only unread comment, under the cursor already, reads it", not state.comment_unread(ubuf, six))
vim.api.nvim_set_current_win(vim.fn.bufwinid(ubuf))

-- 44. turning the filter off and on again drops the threads you read
vim.api.nvim_feedkeys(vim.keycode(" cu"), "x", false)
check("<leader>cu again shows every thread", panel_text():find("Unread only", 1, true) == nil, panel_text())
vim.api.nvim_feedkeys(vim.keycode(" cu"), "x", false)
check("and on again, none are unread", panel_text():find("No unread comments (3 threads)", 1, true) ~= nil, panel_text())
vim.api.nvim_feedkeys(vim.keycode(" cu"), "x", false)

-- 45. <leader>ct moves to the thread's first unread comment in the panel, and reads it
panel.close()
local seven = lemon_reply(unread_md, ubuf, roots[2], "seven")
local t2r, t2c = state.anchor_range(ubuf, state.find_comment(ubuf, roots[2]))
vim.api.nvim_win_set_cursor(0, { t2r + 1, t2c })
vim.api.nvim_feedkeys(vim.keycode(" ct"), "x", false)
check("<leader>ct opens the panel and moves into it", vim.bo.filetype == "marjpanel")
check("onto the first unread comment", at_cursor() and at_cursor().comment and at_cursor().comment.id == seven, at_cursor())
check("and reads it", not state.comment_unread(ubuf, seven))
vim.api.nvim_set_current_win(vim.fn.bufwinid(ubuf))
local t1r, t1c = state.anchor_range(ubuf, state.find_comment(ubuf, roots[1]))
vim.api.nvim_win_set_cursor(0, { t1r + 1, t1c })
vim.api.nvim_feedkeys(vim.keycode(" ct"), "x", false)
check("with nothing unread, onto the thread's first line", vim.bo.filetype == "marjpanel"
  and at_cursor() and at_cursor().thread.root.id == roots[1] and not at_cursor().comment, at_cursor())
vim.api.nvim_set_current_win(vim.fn.bufwinid(ubuf))
panel.close()

-- 46. a reply under a resolved comment shows in the panel, and stays once read
local two_md = work .. "/two.md"
vim.fn.writefile({ "# Two", "", "early point", "", "resolved point", "" }, two_md)
vim.cmd("edit " .. two_md)
local tbuf = vim.api.nvim_get_current_buf()
wait(8000, function() return state.get(tbuf) ~= nil end)
vim.api.nvim_win_set_cursor(0, { 3, 0 })
vim.api.nvim_feedkeys(vim.keycode(" ccearly?<Esc>:w<CR>"), "x", false)
wait(8000, function() return #state.get(tbuf).threads == 1 end)
vim.api.nvim_win_set_cursor(0, { 5, 0 })
vim.api.nvim_feedkeys(vim.keycode(" ccsettled?<Esc>:w<CR>"), "x", false)
wait(8000, function() return #state.get(tbuf).threads == 2 end)
vim.cmd("write")
local early_root, settled_root
for _, t in ipairs(state.get(tbuf).threads) do
  if t.root.body == "early?" then early_root = t.root.id else settled_root = t.root.id end
end
local resolved = marj("comments", "resolve", two_md, settled_root, "--as", "Caleb Gregory")
check("the second thread is resolved", resolved.code == 0, resolved.stderr)
vim.cmd("bwipeout! " .. tbuf)
local late = vim.trim(marj("comments", "reply", two_md, "--re", settled_root, "--self", "a late answer").stdout)
vim.cmd("edit " .. two_md)
tbuf = vim.api.nvim_get_current_buf()
check("the late reply is unread on open", wait(8000, function()
  return state.get(tbuf) ~= nil and state.comment_unread(tbuf, late)
end))
local signs = vim.tbl_map(function(m) return vim.trim(m[4].sign_text or "") end,
  vim.api.nvim_buf_get_extmarks(tbuf, state.ns, 0, -1, { details = true }))
check("its resolved thread's sign says unread", vim.tbl_contains(signs, "●"), signs)
vim.api.nvim_feedkeys(vim.keycode(" cu"), "x", false)
check("the filtered panel shows the late reply", panel_text():find("a late answer", 1, true) ~= nil, panel_text())
pwin = panel_win_now()
pbuf = vim.api.nvim_win_get_buf(pwin)
vim.api.nvim_set_current_win(pwin)
vim.api.nvim_win_set_cursor(pwin, { row_with("a late answer"), 0 })
vim.api.nvim_exec_autocmds("CursorMoved", { buffer = pbuf })
check("landing on it reads it", not state.comment_unread(tbuf, late))
check("and it stays in view", panel_text():find("a late answer", 1, true) ~= nil, panel_text())

-- 47. a thread joining above the cursor doesn't change what the cursor is on
local on_before = at_cursor()
lemon_reply(two_md, tbuf, early_root, "early answer")
check("the early thread joins above", panel_text():find("early answer", 1, true) ~= nil, panel_text())
local on_after = at_cursor()
check("the cursor stays on the same comment", on_after and on_before and on_after.comment
  and on_after.comment.id == on_before.comment.id, { before = on_before and on_before.comment.id, after = on_after and on_after.comment and on_after.comment.id })
vim.api.nvim_set_current_win(vim.fn.bufwinid(tbuf))

-- 48. closing the panel leaves the filter as it was: the next <leader>cu turns it off
panel.close()
vim.api.nvim_feedkeys(vim.keycode(" cu"), "x", false)
check("<leader>cu after closing turns the filter off", panel_win_now() ~= nil
  and panel_text():find("Unread only", 1, true) == nil and panel_text():find("early?", 1, true) ~= nil, panel_text())
panel.close()
vim.cmd("write")

-- 49. the unread line counts what's left, and is yellow while anything is
local function last_echo() return echoes[#echoes] or {} end
lemon_reply(two_md, tbuf, early_root, "count one")
lemon_reply(two_md, tbuf, early_root, "count two")
local left = state.unread_count(tbuf)
check("the line counts the unread comments", left >= 2 and last_echo().text:find(("· %d unread in two.md"):format(left), 1, true) ~= nil,
  { left, last_echo() })
check("with lma yellow", last_echo().first_hl == "MarjUnread", last_echo())
vim.api.nvim_feedkeys(vim.keycode(" cp"), "x", false)
vim.api.nvim_set_current_win(panel_win_now())
vim.api.nvim_win_set_cursor(0, { 1, 0 })
vim.api.nvim_feedkeys(vim.keycode("]u"), "x", false)
check("reading one refreshes it", last_echo().text == ("marj: %d unread in two.md  (]u for the next)"):format(left - 1), last_echo())
local history_lines = #vim.split(vim.fn.execute("messages"), "\n")
for _ = 2, left do vim.api.nvim_feedkeys(vim.keycode("]u"), "x", false) end
check("reading the last says so", last_echo().text == "marj: nothing unread in two.md", last_echo())
check("reading adds nothing to :messages", #vim.split(vim.fn.execute("messages"), "\n") == history_lines)
check("and lma isn't yellow", last_echo().first_hl ~= "MarjUnread", last_echo())
vim.api.nvim_set_current_win(vim.fn.bufwinid(tbuf))
panel.close()

-- 50. a reply to a file in the background leaves the panel on the file you're reading,
-- and its line offers no key that wouldn't reach it
vim.cmd("edit " .. unread_md)
vim.api.nvim_feedkeys(vim.keycode(" cp"), "x", false)
pwin = panel_win_now()
vim.api.nvim_set_current_win(pwin)
vim.api.nvim_win_set_cursor(pwin, { header_of(roots[1]), 0 })
vim.api.nvim_exec_autocmds("CursorMoved", { buffer = vim.api.nvim_win_get_buf(pwin) })
local reading = at_cursor()
check("tbuf stays loaded in the background", vim.api.nvim_buf_is_loaded(tbuf) and vim.fn.bufwinid(tbuf) == -1)
lemon_reply(two_md, tbuf, early_root, "from the background")
check("the panel stays on the file you're reading", panel.source() == ubuf, { panel.source(), ubuf, tbuf })
check("and the cursor on the same comment", at_cursor() and at_cursor().comment and reading.comment
  and at_cursor().comment.id == reading.comment.id, at_cursor())
check("the background file's line offers no key", last_echo().text:find("unread in two.md", 1, true) ~= nil
  and not last_echo().text:find("for the next", 1, true) and not last_echo().text:find("to see", 1, true), last_echo())
vim.cmd("tabnew")
lemon_reply(unread_md, ubuf, roots[1], "from another tab")
check("nor does a line about the panel's file from another tab", last_echo().text:find("unread in unread.md", 1, true) ~= nil
  and not last_echo().text:find("for the next", 1, true), last_echo())
vim.cmd("tabclose")
vim.api.nvim_set_current_win(vim.fn.bufwinid(ubuf))
panel.close()

-- 51. a reply too long for the screen line is shortened to fit, so nvim doesn't ask for Enter
lemon_reply(unread_md, ubuf, roots[2], string.rep("a long first line ", 30))
check("a long reply's line fits the screen line", vim.fn.strdisplaywidth(last_echo().text) <= vim.v.echospace
  and last_echo().text:find("unread in unread.md", 1, true) ~= nil and last_echo().text:find("…", 1, true) ~= nil,
  { width = vim.fn.strdisplaywidth(last_echo().text), space = vim.v.echospace, text = last_echo().text })
lemon_reply(unread_md, ubuf, roots[2], string.rep("漢字", 100))
check("so is one in wide characters, keeping some of its text", vim.fn.strdisplaywidth(last_echo().text) <= vim.v.echospace
  and last_echo().text:find("replied: 漢", 1, true) ~= nil and last_echo().text:find("…", 1, true) ~= nil,
  { width = vim.fn.strdisplaywidth(last_echo().text), space = vim.v.echospace, text = last_echo().text })

-- 52. ]u in the file says so when the only unread comments are in orphaned threads
local orphan = work .. "/orphan.md"
vim.fn.writefile({ "# Orphan", "", "nothing anchored here", "", "<!-- [marj:threads]",
  '{"id": "LoneOwl", "author": "Caleb Gregory", "at": "2026-11-21T19:40:00Z", "body": "where did it go?"}', "-->" }, orphan)
vim.cmd("edit " .. orphan)
local obuf = vim.api.nvim_get_current_buf()
wait(8000, function() return state.get(obuf) ~= nil end)
lemon_reply(orphan, obuf, "LoneOwl", "it was removed")
local notes_before_orphan = #notes
vim.api.nvim_feedkeys(vim.keycode("]u"), "x", false)
check("]u says the unread comments are in orphaned threads", vim.iter(vim.list_slice(notes, notes_before_orphan + 1))
  :any(function(n) return n:find("orphaned", 1, true) ~= nil end), vim.list_slice(notes, notes_before_orphan + 1))
vim.cmd("write")

-- 53. `holds`: the server asks nvim about a file it wasn't given, so `open` won't start a
-- second nvim on it
local sample = work .. "/sample.txt"
vim.fn.writefile({ "plain text" }, sample)
vim.cmd("edit " .. sample)
local probe = [[
import json, sys
from marj.lsp import registry
print(json.dumps(sorted(
    registry.request(r, {"op": "holds", "path": p}, timeout=5)["holds"]
    for r in registry.live() for p in sys.argv[1:2]
)))
]]
local function holds(path)
  local done
  -- not :wait(), which would stop nvim answering the server's question
  vim.system({ "python", "-c", probe, path }, { text = true }, function(o) done = o end)
  wait(10000, function() return done ~= nil end)
  return done and done.code == 0 and vim.json.decode(done.stdout) or done
end
local held = holds(vim.fn.resolve(sample))
check("every server says nvim holds a plain text file it has open", type(held) == "table" and #held > 0
  and vim.iter(held):all(function(h) return h == true end), held)
local not_held = holds(vim.fn.resolve(work) .. "/never-opened.txt")
check("and not one it hasn't", type(not_held) == "table" and #not_held > 0
  and vim.iter(not_held):all(function(h) return h == false end), not_held)

-- 54 to 59 are a function of their own, since a Lua function holds at most 200 locals
local function flat_threads()
-- 54. the panel shows a thread flat until it branches (the pictures in the design doc)
panel.close()
local flat = work .. "/flat.md"
local function at(minute) return ("2026-11-19T19:%02d:00Z"):format(minute) end
vim.fn.writefile(vim.fn.readfile(vim.env.BRANCHING .. "/threads.md"), flat)
vim.cmd("edit " .. flat)
local flbuf = vim.api.nvim_get_current_buf()
wait(8000, function() return state.get(flbuf) ~= nil end)
vim.api.nvim_feedkeys(vim.keycode(" cp"), "x", false)
-- the panel's text with the times left out, as they are local
local function drawn() return (panel_text():gsub(" · %d%d%-%d%d %d%d:%d%d", "")) end
local pictures = table.concat(vim.fn.readfile(vim.env.BRANCHING .. "/panel.txt"), "\n")
check("the panel draws the design's pictures", vim.trim(drawn()) == vim.trim(pictures), vim.split(drawn(), "\n"))

-- 55. which comment a reply in the panel answers, by key and by `reply_to`
local sent_reply
local real_run = require("marj.send").run
require("marj.send").run = function(b, command, argument, done)
  if command ~= "marj.reply" then return real_run(b, command, argument, done) end
  sent_reply = argument()
  done(nil)
end
-- the argument of the reply that `keys` in the panel sends from the comment `id`, at the
-- first `needle` on its body's first line when given, else on its header
local function replied(id, keys, needle)
  sent_reply = nil
  local w = panel_win_now()
  vim.api.nvim_set_current_win(w)
  local target = header_of(id)
  if needle then
    while not (panel_lines()[target] or ""):find(needle, 1, true) do target = target + 1 end
  end
  vim.api.nvim_win_set_cursor(w, { target, needle and panel_lines()[target]:find(needle, 1, true) - 1 or 0 })
  vim.api.nvim_feedkeys(vim.keycode(keys .. "noted<Esc>:w<CR>"), "x", false)
  wait(3000, function() return sent_reply ~= nil end)
  return sent_reply or {}
end
local function reply_targets(keys)
  local targets = {}
  for _, id in ipairs({ "Flat", "FlatC", "RootB", "RootC", "Root", "MidC", "MidB", "NestD", "NestB" }) do
    targets[id] = replied(id, keys).re
  end
  return targets
end
local in_branch = { Flat = "FlatE", FlatC = "FlatE", RootB = "RootF", RootC = "RootE", Root = "RootF",
  MidC = "MidE", MidB = "MidG", NestD = "NestE", NestB = "NestE" }
local here = {}
for id in pairs(in_branch) do here[id] = id end
local targets = reply_targets(" cc")
check("<leader>cc answers the latest comment in the cursor's branch", vim.deep_equal(targets, in_branch), targets)
targets = reply_targets(" cC")
check("<leader>cC answers the comment under the cursor", vim.deep_equal(targets, here), targets)

-- 55b. with several open branches below the cursor's comment, the comment key asks which
local select_before, asked = vim.ui.select, {}
local function choosing(index)
  asked = {}
  vim.ui.select = function(items, opts, on_choice)
    asked[#asked + 1] = { prompt = opts.prompt, items = vim.tbl_map(function(item)
      return (opts.format_item(item):gsub(" · %d%d%-%d%d %d%d:%d%d", "", 1)) -- the time is local
    end, items) }
    on_choice(items[index])
  end
end
choosing(2)
check("you choose the branch to answer", replied("MidB", " cc").re == "MidE")
check("from the newest end of each, then the comment itself", vim.deep_equal(asked, { {
  prompt = "Reply to which comment?",
  items = { "lemon: the 4-piece one: 1, ½, ⅓, ¼", "Caleb: thanks", "This comment: eighths match a standard cup set" },
} }), asked)
choosing(3)
check("or the comment itself", replied("MidB", " cc").re == "MidB")
choosing(1)
check("one open branch asks nothing", replied("MidC", " cc").re == "MidE" and #asked == 0, asked)
check("nor does the other key", replied("MidB", " cC").re == "MidB" and #asked == 0, asked)
check("nor a selection", replied("MidB", "ve cc", "eighths").re == "MidB" and #asked == 0, asked)
choosing(99) -- no choice, as when you dismiss the list
vim.api.nvim_win_set_cursor(panel_win_now(), { header_of("MidB"), 0 })
local wins_before_asking = #vim.api.nvim_tabpage_list_wins(0)
vim.api.nvim_feedkeys(vim.keycode(" cc"), "x", false)
check("choosing nothing opens nothing", #asked == 1 and #vim.api.nvim_tabpage_list_wins(0) == wins_before_asking, asked)
-- the list stays open while a thread changes under it: what it offered may be no answer now
local function choosing_after(change, index)
  local choose
  vim.ui.select = function(items, _, on_choice) choose = function() on_choice(items[index]) end end
  sent_reply = nil
  vim.api.nvim_set_current_win(panel_win_now())
  vim.api.nvim_win_set_cursor(panel_win_now(), { header_of("MidB"), 0 })
  vim.api.nvim_feedkeys(vim.keycode(" cc"), "x", false)
  local windows = #vim.api.nvim_tabpage_list_wins(0)
  change()
  choose()
  local opened = #vim.api.nvim_tabpage_list_wins(0) > windows
  if opened then vim.cmd("stopinsert"); vim.api.nvim_win_close(0, true) end
  return opened
end
local threads_before = state.get(flbuf).threads
local function resolved_meanwhile()
  local changed = vim.deepcopy(threads_before)
  for _, t in ipairs(changed) do
    t.root = t.comments[1]
    for _, c in ipairs(t.comments) do
      if c.id == "MidF" or c.id == "MidG" then c.resolved = true end
      c.branch_ends = vim.tbl_filter(function(id) return id ~= "MidG" end, c.branch_ends)
    end
  end
  state.get(flbuf).threads = changed
end
check("a branch resolved while you chose is refused", not choosing_after(resolved_meanwhile, 1)
  and notes[#notes]:find("the thread changed while you chose", 1, true) ~= nil, notes[#notes])
state.get(flbuf).threads = threads_before
check("one still open isn't", choosing_after(resolved_meanwhile, 2))
state.get(flbuf).threads = threads_before
check("nor is the comment itself", choosing_after(resolved_meanwhile, 3))
state.get(flbuf).threads = threads_before
local function fork_resolved(threads)
  local changed = vim.deepcopy(threads)
  for _, t in ipairs(changed) do
    t.root = t.comments[1]
    for _, c in ipairs(t.comments) do if c.id:find("^Mid.") then c.resolved = true end end
  end
  return changed
end
local function fork_resolved_meanwhile() state.get(flbuf).threads = fork_resolved(threads_before) end
for index, what in ipairs({ "one end", "the other end", "the comment itself" }) do
  check("once the comment itself is resolved meanwhile, " .. what .. " is refused",
    not choosing_after(fork_resolved_meanwhile, index))
  state.get(flbuf).threads = threads_before
end
-- resolved before the list opened, and shown since one of its comments is unread
state.get(flbuf).threads = fork_resolved(threads_before)
state.get(flbuf).unread = { MidG = true }
panel.draw()
check("but a reply into a conversation resolved before isn't", choosing_after(fork_resolved_meanwhile, 1))
state.get(flbuf).threads, state.get(flbuf).unread = threads_before, {}
panel.draw()
local find_before = state.find_comment
local function closed_meanwhile() state.find_comment = function() end end -- as once its buffer is gone
check("a file closed while you chose is refused", not choosing_after(closed_meanwhile, 3)
  and notes[#notes]:find("the thread changed while you chose", 1, true) ~= nil, notes[#notes])
state.find_comment = find_before
vim.ui.select = select_before

-- 56. a selection answers the comment it is in, past its branch lines and its quote
local about = replied("MidC", "ve cc", "⅓ cup")
check("a selection beside a branch line is the text selected", about.re == "MidC" and about.quote == "⅓ cup"
  and vim.deep_equal(about.span, { 10, 15 }), about)
about = replied("MidF", "ve cc", "which")
check("so is one after a quote", about.re == "MidF" and about.quote == "which" and vim.deep_equal(about.span, { 0, 5 }), about)
about = replied("RootF", "Vjj cc", "agreed")
check("and one over several lines", about.re == "RootF" and (about.quote or ""):find("^agreed\n\non both") ~= nil, about)

-- 57. `reply_to` swaps the two keys: in marj's config.toml, and over it in `setup`
local function sends_threads_with(reply_to)
  vim.fn.writefile({ 'author = "Caleb Gregory"', ('reply_to = "%s"'):format(reply_to) }, vim.env.MARJ_CONFIG)
  local received
  local real_on_threads = vim.lsp.handlers["marj/threads"] or vim.lsp.config["marj"].handlers["marj/threads"]
  local clients = vim.lsp.get_clients({ bufnr = flbuf, name = "marj" })
  clients[1].handlers["marj/threads"] = function(err, params, ctx)
    received = params.config.reply_to
    return real_on_threads(err, params, ctx)
  end
  require("marj.send").run(flbuf, "marj.refresh", function() return { uri = vim.uri_from_bufnr(flbuf) } end, function() end)
  wait(5000, function() return received ~= nil end)
  clients[1].handlers["marj/threads"] = real_on_threads
  return received
end
check("the server sends config.toml's reply_to", sends_threads_with("cursor") == "cursor")
targets = reply_targets(" cc")
check("with reply_to cursor, <leader>cc answers the comment under the cursor", vim.deep_equal(targets, here), targets)
targets = reply_targets(" cC")
check("and <leader>cC the latest in its branch", vim.deep_equal(targets, in_branch), targets)
require("marj").setup({ reply_to = "branch" })
targets = reply_targets(" cc")
check("setup's reply_to wins over config.toml's", vim.deep_equal(targets, in_branch), targets)
local notes_before_setup = #notes
require("marj").setup({ reply_to = "sideways" })
check("setup refuses another reply_to", notes[notes_before_setup + 1] and notes[notes_before_setup + 1]:find("reply_to is", 1, true) ~= nil,
  vim.list_slice(notes, notes_before_setup + 1))
-- a key you gave the comment key before <leader>cC had a job keeps answering as the comment key
panel.close()
require("marj").setup({ keys = { comment = "<leader>cC" } })
check("setup says the second reply key has no key", notes[#notes]:find("keys.reply_other", 1, true) ~= nil, notes[#notes])
vim.api.nvim_set_current_win(vim.fn.bufwinid(flbuf))
vim.api.nvim_feedkeys(vim.keycode(" cp"), "x", false)
targets = reply_targets(" cC")
check("and the comment key keeps its own", vim.deep_equal(targets, in_branch), targets)
panel.close()
require("marj").setup({ keys = { comment = "<leader>cc" } }) -- <leader>cC is free again
vim.api.nvim_set_current_win(vim.fn.bufwinid(flbuf))
vim.api.nvim_feedkeys(vim.keycode(" cp"), "x", false)
targets = reply_targets(" cC")
check("once the keys differ, the second reply key works again", vim.deep_equal(targets, here), targets)
require("marj.send").run = real_run
for _, d in ipairs(drafts.all()) do drafts.remove(d) end

-- 58. a resolved branch hides, and the one left is drawn as the last
local function thread_of(comments)
  for _, c in ipairs(comments) do
    c.author, c.at, c.body, c.resolved = c.id, at(c.minute), "b", c.resolved or false
  end
  return { root = comments[1], comments = comments }
end
local render = require("marj.render")
local half = thread_of({
  { id = "A", depth = 0, level = 0, minute = 0 },
  { id = "B", re = "A", depth = 1, level = 1, minute = 1 },
  { id = "C", re = "A", depth = 1, level = 1, minute = 2, resolved = true },
  { id = "D", re = "C", depth = 2, level = 1, minute = 3, resolved = true },
})
local half_out = render.new()
render.thread(half_out, half, 0, false)
local half_drawn = table.concat(half_out.lines, "\n"):gsub(" · [%d:%- ]+", "")
check("the branch left is drawn as the last one", half_drawn == "A\n│ b\n└ B\n    b", half_drawn)

-- 59. a line that wraps goes on beside its branch lines, indented past them
vim.o.columns = 140
panel.close()
vim.api.nvim_set_current_win(vim.fn.bufwinid(flbuf))
vim.api.nvim_buf_set_lines(flbuf, 0, 0, false, {})
local long_body = "words that go on well past the edge of the panel and wrap"
local long_lines = vim.api.nvim_buf_get_lines(flbuf, 0, -1, false)
for i, l in ipairs(long_lines) do long_lines[i] = l:gsub("agreed, renamed it", long_body) end
vim.api.nvim_buf_set_lines(flbuf, 0, -1, false, long_lines)
vim.api.nvim_feedkeys(vim.keycode(" cp"), "x", false)
check("the long reply is drawn", wait(8000, function() return row_with(long_body) ~= nil end), panel_text())
vim.api.nvim_win_set_cursor(panel_win_now(), { row_with(long_body), 0 })
vim.cmd("redraw!")
local at_screen = vim.fn.screenpos(panel_win_now(), row_with(long_body), 1)
local wrapped = ""
for col = 0, 20 do wrapped = wrapped .. vim.fn.screenstring(at_screen.row + 1, at_screen.col + col) end
check("a wrapped line keeps its branch lines", wrapped:find("^  │ │     %a") ~= nil, wrapped)
-- a branch's own first line too: the bar goes on below its ├
vim.api.nvim_win_set_width(panel_win_now(), 20)
local tee_row = header_of("NestB")
vim.api.nvim_win_set_cursor(panel_win_now(), { tee_row, 0 })
vim.cmd("redraw!")
local tee_at = vim.fn.screenpos(panel_win_now(), tee_row, 1)
local function column(row) return vim.fn.screenstring(tee_at.row + row, tee_at.col + 2) end
check("a wrapped header keeps the line of the branch it starts", column(0) == "├" and column(1) == "│",
  { column(0), column(1) })
-- deep in a narrow panel, where a wrapped line can't go in as far as its bars, they leave
-- its text alone; a resize changes which do
local deep = { { id = "L0", depth = 0, level = 0, minute = 0 } }
for level = 1, 12 do
  local re = "L" .. level - 1
  deep[#deep + 1] = { id = "L" .. level, re = re, depth = level, level = level, minute = level }
end
for level = 12, 1, -1 do
  deep[#deep + 1] = { id = "R" .. level, re = "L" .. level - 1, depth = level, level = level, minute = 20 }
end
local deep_thread = thread_of(deep)
local letters = "abcdefghijklmnopqrstuvwxyz"
deep_thread.comments[13].body = letters
deep_thread.markers = {}
state.get(flbuf).threads = { deep_thread }
local function letters_shown(width)
  vim.api.nvim_win_set_width(panel_win_now(), width)
  vim.api.nvim_exec_autocmds("WinResized", {}) -- which nvim fires from its main loop
  local row = row_with("abc")
  vim.api.nvim_win_set_cursor(panel_win_now(), { row, 0 })
  vim.cmd("redraw!")
  local from = vim.fn.screenpos(panel_win_now(), row, 1)
  local height = vim.api.nvim_win_text_height(panel_win_now(), { start_row = row - 1, end_row = row - 1 }).all
  local shown, bars_below = "", 0
  for r = 0, height - 1 do
    for c = 0, width - 1 do
      local cell = vim.fn.screenstring(from.row + r, from.col + c)
      if cell:find("%a") then shown = shown .. cell end
      if r == 1 and cell == "│" then bars_below = bars_below + 1 end
    end
  end
  return shown, bars_below
end
vim.o.columns = 160
for _, case in ipairs({ { 30, 9 }, { 45, 12 }, { 30, 9 } }) do
  local shown, bars_below = letters_shown(case[1])
  check(("%d columns wide, wrapped text keeps its letters and the bars beside it"):format(case[1]),
    shown == letters and bars_below == case[2], { shown, bars_below })
end
vim.cmd("edit!")
end
flat_threads()

-- 60. a comment is unread exactly when the latest threads list it, one you just read aside
local function server_said()
  local sb = vim.api.nvim_create_buf(false, true)
  local function threads(with_reply)  -- fresh each time, since `state.set` fills them in
    local comments = { { id = "c1", author = "Caleb Gregory", body = "q?", re = vim.NIL, span = vim.NIL } }
    if with_reply ~= false then
      comments[2] = { id = "r1", re = "c1", author = "BraveFig (Author)", body = "a", by = "lemon", span = vim.NIL }
    end
    return { { anchor = vim.NIL, markers = {}, comments = comments } }
  end
  local function said(unread, with_reply) return state.set(sb, threads(with_reply), "utf-16", unread) end
  local function r1() return select(2, state.find_comment(sb, "r1")) end

  said({}, false)
  said({})
  check("with nothing listed, a lemon's new reply isn't unread (notifications off)", not state.has_unread(sb))
  local arrived = said({ "r1" })
  check("a listed reply is unread and announced", state.comment_unread(sb, "r1") and #arrived == 1)
  said({})
  check("read elsewhere: the next threads don't list it, so it isn't unread",
    not state.comment_unread(sb, "r1"))
  said({ "r1" })
  state.mark_seen(sb, r1())
  said({ "r1" })
  check("a late threads that still lists what you just read leaves it read", not state.comment_unread(sb, "r1"))
  said({})
  arrived = said({ "c1" })
  check("a resolution of a comment you have read marks it again", state.comment_unread(sb, "c1") and #arrived == 1)
  said({ "r1" })
  check("and so does the reply, listed again once the server stopped listing it", state.comment_unread(sb, "r1"))
  vim.api.nvim_buf_delete(sb, { force = true })
end
server_said()

-- 61. what arrived is announced as a reply or a resolution, never one as the other
local function announced()
  local path = work .. "/announce.md"
  vim.fn.writefile({ "# Announce" }, path)
  local ab = vim.fn.bufadd(path)
  vim.fn.bufload(ab)
  local function comment(id, author, body, re)
    return { id = id, re = re or vim.NIL, author = author, body = body, span = vim.NIL }
  end
  local function send(comments, unread, resolutions)
    local before = #notes
    require("marj").on_threads(nil, {
      uri = vim.uri_from_fname(path), version = vim.NIL, unread = unread,
      unread_resolutions = resolutions or {},
      threads = { { anchor = vim.NIL, markers = {}, comments = comments } },
    }, { client_id = -1 })
    return table.concat(vim.list_slice(notes, before + 1), "\n")
  end
  local root = function() return comment("c1", "Caleb Gregory", "grams?") end
  local peters = function() return comment("r1", "Peter", "about 300", "c1") end
  local by_peter = { resolves = "c1", author = "Peter", by = "person" }

  send({ root() }, {})
  local said = send({ root() }, { "c1" }, { by_peter })
  check("a resolution says who resolved what", said:find("marj: Peter resolved: grams?", 1, true) ~= nil, said)
  check("and not that you replied", said:find("Caleb Gregory replied", 1, true) == nil, said)
  send({ root() }, {})
  said = send({ root(), peters() }, { "r1" }, { { resolves = "r1", author = "Peter", by = "person" } })
  check("a new reply resolved at once is announced as the reply", said:find("marj: Peter replied: about 300", 1, true) ~= nil, said)
  send({ root(), peters() }, {})
  said = send({ root(), peters() }, { "c1", "r1" }, { by_peter, { resolves = "r1", author = "Peter", by = "person" } })
  check("several with a resolution among them are only new", said:find("marj: 2 new · ", 1, true) ~= nil, said)
  send({ root() }, {})
  said = send({ root(), peters(), comment("r2", "Don", "me too", "c1") }, { "r1", "r2" })
  check("several replies are new comments", said:find("marj: 2 new comments · ", 1, true) ~= nil, said)
  vim.api.nvim_buf_delete(ab, { force = true })
end
announced()

-- 62. go to definition on a link to a comment lands one step before it, reading nothing
local function followed()
  local plan_path = work .. "/followed.md"
  vim.fn.writefile({
    "# Plan",
    "",
    "Scale <!--[marj:k7q]-->the flour<!--[/marj:k7q]-->.",
    "",
    "<!-- [marj:threads]",
    '{"id": "k7q", "author": "Caleb Gregory", "at": "2026-12-16T10:00:00Z", "body": "grams?"}',
    '{"id": "p1a", "re": "k7q", "author": "Peter", "at": "2026-12-16T10:01:00Z", "body": "yes"}',
    '{"id": "p1b", "re": "p1a", "author": "Peter", "at": "2026-12-16T10:02:00Z", "body": "and more"}',
    "-->",
  }, plan_path)
  local resolved_plan = vim.uv.fs_realpath(plan_path)
  local listing = work .. "/unread-links.md"
  vim.fn.writefile({
    "## followed.md",
    "",
    "- [Peter](<" .. resolved_plan .. ":3#marj:p1b>): and more",
    "- [Caleb](<" .. resolved_plan .. ":3#marj:k7q>): grams?",
  }, listing)
  local function follow(row)
    if panel.is_open() then panel.close() end
    vim.cmd("edit " .. listing)
    local lbuf = vim.api.nvim_get_current_buf()
    wait(8000, function() return #vim.lsp.get_clients({ bufnr = lbuf, name = "marj" }) > 0 end)
    vim.api.nvim_win_set_cursor(0, { row, 4 })
    -- the docs name the key: nvim's own <C-]>, through the 'tagfunc' an LSP client sets
    vim.api.nvim_feedkeys(vim.keycode("<C-]>"), "x", false)
    return wait(8000, function()
      local pbuf = vim.fn.bufnr(resolved_plan)
      return pbuf ~= -1 and state.get(pbuf) ~= nil and panel.is_open()
        and vim.api.nvim_get_current_buf() ~= lbuf
    end)
  end

  local arrived = follow(3)
  local pbuf = vim.fn.bufnr(resolved_plan)
  local info = panel.info_at_cursor()
  check("following a reply's link opens the panel in its file", arrived, vim.api.nvim_buf_get_name(0))
  check("with the cursor in the panel, on the comment it replies to",
    vim.bo.filetype == "marjpanel" and info and info.comment and info.comment.id == "p1a", info and info.comment)
  local panel_buf = vim.api.nvim_get_current_buf()
  -- the event nvim sends for the placed cursor: placing it isn't a visit
  vim.api.nvim_exec_autocmds("CursorMoved", { buffer = panel_buf })
  check("which stays unread, though the cursor is on it", state.comment_unread(pbuf, "p1a"))
  check("as does the comment the link names", state.comment_unread(pbuf, "p1b"))
  for _ = 1, 10 do
    local here = panel.info_at_cursor()
    if here and here.comment and here.comment.id == "p1b" then break end
    vim.cmd("normal! j")
  end
  vim.api.nvim_exec_autocmds("CursorMoved", { buffer = panel_buf })
  check("moving down onto it reads it", not state.comment_unread(pbuf, "p1b"))

  vim.cmd("wincmd p")
  arrived = follow(4)
  local cursor = vim.api.nvim_win_get_cursor(0)
  check("following a first comment's link leaves the cursor in the file, at the anchor",
    arrived and vim.bo.filetype == "markdown" and cursor[1] == 3, { vim.bo.filetype, cursor })
  check("with the panel open", panel.is_open())
  if panel.is_open() then panel.close() end
end
followed()

-- 63. <leader>cU opens the unread file in a tab of its own, once, and it stays current
local function unread_file_key()
  local path = vim.env.MARJ_STATE_DIR .. "/kint/unread.md"
  local resolved
  local function press()
    local before = #notes
    vim.api.nvim_feedkeys(vim.keycode(" cU"), "x", false)
    wait(8000, function() return #notes > before or (resolved and vim.api.nvim_buf_get_name(0) == resolved) end)
    return table.concat(vim.list_slice(notes, before + 1), "\n")
  end
  vim.cmd("tabonly")
  -- nvim's default; someone who turns it off still gets a current list
  local autoread = vim.o.autoread
  vim.o.autoread = false
  -- a report still running from an earlier step can write the file again after we delete it,
  -- and the key then opens it; so delete and press until the file stays gone
  local said
  for _ = 1, 5 do
    vim.fn.delete(path)
    said = press()
    if said:find("nothing is unread", 1, true) then break end
    vim.cmd("tabonly")
    local opened = vim.fn.bufnr(path)
    if opened ~= -1 then vim.api.nvim_buf_delete(opened, { force = true }) end
  end
  check("with no unread file yet, the key says nothing is unread", said:find("nothing is unread", 1, true) ~= nil, said)
  check("and opens nothing", vim.fn.bufnr(path) == -1)

  vim.fn.mkdir(vim.fs.dirname(path), "p")
  vim.fn.writefile({ "## old.md" }, path)
  resolved = vim.uv.fs_realpath(path)
  press()
  check("the key opens the unread file", vim.api.nvim_buf_get_name(0) == resolved, vim.api.nvim_buf_get_name(0))
  check("in a new tab", #vim.api.nvim_list_tabpages() == 2, #vim.api.nvim_list_tabpages())
  vim.cmd("tabprevious")
  press()
  check("pressed again, it goes back to that tab and opens no other",
    vim.api.nvim_buf_get_name(0) == resolved and #vim.api.nvim_list_tabpages() == 2)
  local ubuf = vim.api.nvim_get_current_buf()
  -- kint replaces the file whole
  vim.fn.writefile({ "## new.md" }, path .. ".tmp")
  vim.uv.fs_rename(path .. ".tmp", path)
  -- kint may write it again meanwhile, so the buffer is checked against the file, whatever
  -- it says, and must no longer say what the tab opened with
  local function on_disk() return table.concat(vim.fn.readfile(path), "\n") end
  check("kint's rewrite reaches the open buffer by itself",
    wait(8000, function() return text(ubuf) ~= "## old.md" and text(ubuf) == on_disk() end), text(ubuf))
  vim.o.autoread = autoread
  vim.cmd("tabonly")
end
unread_file_key()

-- 64. a reveal opens the panel in this tab, and takes the cursor only when asked to
local function revealed_here()
  local plan_path = work .. "/revealed.md"
  vim.fn.writefile({
    "# Plan",
    "",
    "Scale <!--[marj:k7q]-->the flour<!--[/marj:k7q]-->.",
    "",
    "<!-- [marj:threads]",
    '{"id": "k7q", "author": "Caleb Gregory", "at": "2026-12-16T10:00:00Z", "body": "grams?"}',
    '{"id": "p1a", "re": "k7q", "author": "Peter", "at": "2026-12-16T10:01:00Z", "body": "yes"}',
    '{"id": "p1b", "re": "p1a", "author": "Peter", "at": "2026-12-16T10:02:00Z", "body": "and more"}',
    "-->",
  }, plan_path)
  local resolved_plan = vim.uv.fs_realpath(plan_path)
  local listing = work .. "/unread-here.md"
  vim.fn.writefile({ "- [Peter](<" .. resolved_plan .. ":3#marj:p1b>): and more" }, listing)

  -- a panel left open in another tab
  vim.cmd("tabonly")
  vim.cmd("edit " .. plan_path)
  wait(8000, function() return state.get(vim.api.nvim_get_current_buf()) ~= nil end)
  panel.toggle(vim.api.nvim_get_current_buf())
  vim.cmd("tabnew " .. listing)
  local followed_from = vim.api.nvim_get_current_tabpage()
  local lbuf = vim.api.nvim_get_current_buf()
  wait(8000, function() return #vim.lsp.get_clients({ bufnr = lbuf, name = "marj" }) > 0 end)
  vim.api.nvim_win_set_cursor(0, { 1, 4 })
  vim.lsp.buf.definition()
  wait(8000, function() return vim.bo.filetype == "marjpanel" end)
  check("following a link opens the panel in this tab, not the one left open in another",
    vim.bo.filetype == "marjpanel"
      and vim.api.nvim_get_current_tabpage() == followed_from
      and #vim.api.nvim_list_tabpages() == 2,
    { vim.bo.filetype, vim.api.nvim_buf_get_name(0), #vim.api.nvim_list_tabpages() })

  -- editor open --comment, with the file in a split you aren't in
  local function open_at_comment(...)
    vim.cmd("tabonly")
    if panel.is_open() then panel.close() end
    vim.cmd("edit " .. listing)
    vim.cmd("vsplit " .. plan_path)
    vim.cmd("wincmd p")
    local here = vim.api.nvim_get_current_win()
    local done
    vim.system({ "marj", "editor", "open", plan_path, "--comment", "p1b", ... }, as_shell,
      function(o) done = o end)
    wait(8000, function() return done ~= nil end)
    wait(8000, function() return panel.is_open() and panel.info_at_cursor() ~= nil end)
    return here, done
  end
  local here, done = open_at_comment()
  local info = panel.info_at_cursor()
  check("editor open --comment exits 0", done and done.code == 0, done)
  check("without --focus it opens the panel on the comment it replies to",
    info and info.comment and info.comment.id == "p1a", info and info.comment)
  check("and leaves the cursor where it was", vim.api.nvim_get_current_win() == here)
  here = open_at_comment("--focus")
  check("with --focus it takes the cursor into the panel", vim.bo.filetype == "marjpanel")
  vim.cmd("tabonly")
  if panel.is_open() then panel.close() end
end
revealed_here()

-- 65. opened at a reply with --focus, the cursor ends in the panel on the comment the reply
-- answers, and stays there once the show that comes with the reveal has settled, whether the
-- file was open already or not; and so does going to definition on a link to it when the
-- file is loaded already
local function settled_at_a_reply()
  local plan_path = work .. "/settled.md"
  vim.fn.writefile({
    "# Plan",
    "",
    "Scale <!--[marj:k7q]-->the flour<!--[/marj:k7q]-->.",
    "",
    "<!-- [marj:threads]",
    '{"id": "k7q", "author": "Caleb Gregory", "at": "2026-12-16T10:00:00Z", "body": "grams?"}',
    '{"id": "p1a", "re": "k7q", "author": "Peter", "at": "2026-12-16T10:01:00Z", "body": "yes"}',
    '{"id": "p1b", "re": "p1a", "author": "Peter", "at": "2026-12-16T10:02:00Z", "body": "and more"}',
    "-->",
  }, plan_path)
  local resolved_plan = vim.uv.fs_realpath(plan_path)
  local function on_the_reply_s_parent()
    local info = vim.bo.filetype == "marjpanel" and panel.info_at_cursor()
    return info and info.comment and info.comment.id == "p1a" or false
  end
  -- where the cursor is once the reveal and the show have both arrived, and a little after
  local function settled()
    wait(8000, on_the_reply_s_parent)
    vim.wait(500, function() return false end, 20)
    return { on_the_reply_s_parent(), vim.bo.filetype, vim.api.nvim_buf_get_name(0) }
  end
  local function open_at_reply()
    local done
    vim.system({ "marj", "editor", "open", plan_path, "--comment", "p1b", "--focus" }, as_shell,
      function(o) done = o end)
    wait(8000, function() return done ~= nil end)
    return done
  end

  vim.cmd("tabnew")
  if panel.is_open() then panel.close() end
  local done = open_at_reply()
  check("editor open at a reply, the file not open, exits 0", done and done.code == 0, done)
  local where = settled()
  check("the file not open: the cursor settles in the panel on the comment the reply answers",
    where[1], where)

  vim.cmd("tabnew")
  vim.cmd("edit " .. plan_path)
  wait(8000, function() return state.get(vim.fn.bufnr(resolved_plan)) ~= nil end)
  vim.cmd("enew")  -- the file loaded, in a window of this tab, but you elsewhere
  vim.cmd("vsplit " .. plan_path)
  vim.cmd("wincmd p")
  if panel.is_open() then panel.close() end
  done = open_at_reply()
  where = settled()
  check("the file open: the cursor settles in the panel on the comment the reply answers",
    where[1], where)

  vim.cmd("tabnew")
  vim.cmd("edit " .. plan_path)  -- you are in the file's own window
  if panel.is_open() then panel.close() end
  open_at_reply()
  where = settled()
  check("you in the file: the cursor settles in the panel on the comment the reply answers",
    where[1], where)

  local listing = work .. "/settled-links.md"
  vim.fn.writefile({ "- [Peter](<" .. resolved_plan .. ":3#marj:p1b>): and more" }, listing)
  if panel.is_open() then panel.close() end
  vim.cmd("edit " .. listing)
  local lbuf = vim.api.nvim_get_current_buf()
  wait(8000, function() return #vim.lsp.get_clients({ bufnr = lbuf, name = "marj" }) > 0 end)
  vim.api.nvim_win_set_cursor(0, { 1, 4 })
  vim.api.nvim_feedkeys(vim.keycode("<C-]>"), "x", false)
  where = settled()
  check("go to definition, the file loaded: the cursor settles in the panel on the comment the reply answers",
    where[1], where)

  -- a link in the file itself, to one of its comments
  local linked_path = work .. "/settled-self.md"
  vim.fn.writefile({
    "See [Peter](<" .. vim.fn.resolve(work) .. "/settled-self.md:3#marj:p1b>).",
    "",
    "Scale <!--[marj:k7q]-->the flour<!--[/marj:k7q]-->.",
    "",
    "<!-- [marj:threads]",
    '{"id": "k7q", "author": "Caleb Gregory", "at": "2026-12-16T10:00:00Z", "body": "grams?"}',
    '{"id": "p1a", "re": "k7q", "author": "Peter", "at": "2026-12-16T10:01:00Z", "body": "yes"}',
    '{"id": "p1b", "re": "p1a", "author": "Peter", "at": "2026-12-16T10:02:00Z", "body": "and more"}',
    "-->",
  }, linked_path)
  if panel.is_open() then panel.close() end
  vim.cmd("edit " .. linked_path)
  local sbuf = vim.api.nvim_get_current_buf()
  wait(8000, function() return state.get(sbuf) ~= nil end)
  vim.api.nvim_win_set_cursor(0, { 1, 6 })
  vim.api.nvim_feedkeys(vim.keycode("<C-]>"), "x", false)
  where = settled()
  check("go to definition on a link in the file itself: the cursor settles in the panel on the comment the reply answers",
    where[1], where)

  -- the same, with nvim reading the reveal while it still waits for the answer, as it can on a
  -- slow machine: the answer comes 300 ms after the reveal
  local function with_a_late_answer(follow)
    local real = vim.lsp.buf_request_sync
    vim.lsp.buf_request_sync = function(...)
      local results = { real(...) }
      vim.wait(300, function() return false end, 10)
      return unpack(results)
    end
    local ok, err = pcall(follow)
    vim.lsp.buf_request_sync = real
    if not ok then error(err) end
  end
  local function follow_self_link(path, lines, row, col)
    vim.fn.writefile(lines, path)
    if panel.is_open() then panel.close() end
    vim.cmd("edit " .. path)
    local buf = vim.api.nvim_get_current_buf()
    wait(8000, function() return state.get(buf) ~= nil end)
    vim.api.nvim_win_set_cursor(0, { row, col })
    vim.v.errmsg = ""
    with_a_late_answer(function() vim.api.nvim_feedkeys(vim.keycode("<C-]>"), "x", false) end)
    local where = settled()
    where[#where + 1] = vim.v.errmsg  -- E1299 when the panel took the window mid-jump
    return where
  end
  local self_path = vim.fn.resolve(work) .. "/settled-self.md"
  local thread_lines = {
    "<!-- [marj:threads]",
    '{"id": "k7q", "author": "Caleb Gregory", "at": "2026-12-16T10:00:00Z", "body": "grams?"}',
    '{"id": "p1a", "re": "k7q", "author": "Peter", "at": "2026-12-16T10:01:00Z", "body": "yes"}',
    '{"id": "p1b", "re": "p1a", "author": "Peter", "at": "2026-12-16T10:02:00Z", "body": "and more"}',
    "-->",
  }
  where = follow_self_link(self_path, vim.list_extend({
    "See [Peter](<" .. self_path .. ":3#marj:p1b>).",
    "",
    "Scale <!--[marj:k7q]-->the flour<!--[/marj:k7q]-->.",
    "",
  }, thread_lines), 1, 6)
  check("a link in the file itself, the answer late: the cursor settles in the panel on the comment the reply answers",
    where[1] and not where[4]:find("E1299", 1, true), where)
  -- the link inside the thread's own anchor, the cursor where the jump lands: nvim must
  -- finish its jump before the panel takes the cursor
  where = follow_self_link(self_path, vim.list_extend({
    "Scale <!--[marj:k7q]-->[Peter](<" .. self_path .. ":1#marj:p1b>)<!--[/marj:k7q]-->.",
    "",
  }, thread_lines), 1, 23)
  check("a link in its own thread's anchor, the cursor already where the jump lands: the cursor settles in the panel, without an error",
    where[1] and not where[4]:find("E1299", 1, true), where)
  -- an anchor that opens at the end of a line, past where nvim can put the cursor
  where = follow_self_link(self_path, vim.list_extend({
    "See [Peter](<" .. self_path .. ":3#marj:p1b>).",
    "",
    "😀 Scale <!--[marj:k7q]-->",
    "the flour<!--[/marj:k7q]-->.",
    "",
  }, thread_lines), 1, 6)
  check("an anchor that opens at a line's end: the cursor settles in the panel on the comment the reply answers",
    where[1] and not where[4]:find("E1299", 1, true), where)
  -- with 'notagstack' the jump adds nothing to the tag stack, but still to the jump list
  vim.o.tagstack = false
  where = follow_self_link(self_path, vim.list_extend({
    "See [Peter](<" .. self_path .. ":3#marj:p1b>).",
    "",
    "Scale <!--[marj:k7q]-->the flour<!--[/marj:k7q]-->.",
    "",
  }, thread_lines), 1, 6)
  vim.o.tagstack = true
  check("with 'notagstack', the answer late: the cursor settles in the panel on the comment the reply answers",
    where[1] and not where[4]:find("E1299", 1, true), where)

  -- reveals that can't land yet keep one timer between them, not one each
  local function timers()
    local count = 0
    vim.uv.walk(function(handle) if handle:get_type() == "timer" then count = count + 1 end end)
    return count
  end
  local before = timers()
  for _ = 1, 30 do
    require("marj").on_reveal(nil, { uri = vim.uri_from_fname(self_path), thread = "gone", comment = vim.NIL, focus = true })
  end
  check("thirty reveals waiting for a thread that isn't there keep one timer", timers() - before <= 1,
    { before = before, after = timers() })
  if panel.is_open() then panel.close() end
  vim.cmd("tabonly")
end
settled_at_a_reply()
end

-- a script error must still write the results and quit, or nvim waits for input
local ran, problem = xpcall(run, debug.traceback)
check("the script ran to the end", ran, problem)
results[#results + 1] = ("%d failed"):format(failed)
vim.fn.writefile(results, work .. "/results.txt")
vim.cmd("qa!")
