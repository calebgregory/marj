-- Review comments kept in the file they are about, drawn from what marj's server
-- (`marj lsp`, configured in lsp/marj.lua) sends, and written through its
-- commands.  The server owns the format: we never write a marker or a record ourselves.
--
--   vim.opt.rtp:append(<`marj editor nvim-path`>)
--   require("marj").setup({ keys = { ... }, yield_to = function(buf) ... end })
--   vim.lsp.enable("marj")
--
--   state     each buffer's threads, anchor marks and concealed markers
--   render    a thread as lines, for the panel
--   panel     every thread beside the buffer
--   compose   the window you write a comment in
--   drafts    what you wrote, until the server confirms it
--   send      the server's commands, reloading once when a lemon wrote the file
--
-- One key, <leader>cc by default, comments: on code it anchors a new thread on the line
-- or the selection; in the panel it replies to the latest comment in the cursor's branch,
-- asking which when several branches are open below it, or with a selection, to the
-- comment selected in, about that part of it.  <leader>cC there replies to the comment
-- under the cursor, which can start a branch; `reply_to` swaps the two keys.  <leader>ct
-- on a thread's anchor moves you to it in the panel.  <leader>cx deletes a comment
-- and its replies, or a whole thread on its anchor; <leader>cm moves a thread to the
-- selected text; <leader>cw turns on saving the file after each comment, so the lemon
-- hears of it at once, or off again (off by default, so a batch of comments goes out on
-- one :w; `autosave` sets which it starts as).
--
-- A lemon's reply that arrives while you work is announced and marked unread until you
-- read it in the panel, which takes it off kint's deliveries, such as the unread file.
-- <leader>cu shows only threads with unread comments in the panel; ]u and [u jump to the
-- next or previous unread comment in the panel, or thread with one in the file.
-- <leader>cU opens the unread file (marj's config says which) in a new tab; "go to
-- definition" on a line there opens the panel at that comment, reading nothing.

local compose = require("marj.compose")
local drafts = require("marj.drafts")
local panel = require("marj.panel")
local render = require("marj.render")
local selection = require("marj.selection")
local send = require("marj.send")
local state = require("marj.state")

local M = {}

local config = {
  keys = {
    comment = "<leader>cc", resolve = "<leader>cr", thread = "<leader>ct", panel = "<leader>cp",
    delete = "<leader>cx", move = "<leader>cm", autosave = "<leader>cw", unread = "<leader>cu",
    next_unread = "]u", prev_unread = "[u", reply_other = "<leader>cC", unread_file = "<leader>cU",
  },
  -- what the comment key answers in the panel: "branch", the latest comment in the
  -- cursor's branch, or "cursor", the comment under it; keys.reply_other answers the other.
  -- nil takes `reply_to` from marj's config.toml, which every editor shares.
  reply_to = nil,
  -- whether to save the file once the server confirms a comment, reply, resolve, delete or
  -- move.  nil takes `autosave_on_comment` from marj's config.toml, which every editor shares.
  autosave = nil,
  -- yield_to(buf): true to leave the comment and panel keys to the buffer's own mappings
  -- in a buffer with no threads (a vault doc whose comments are CriticMarkup)
  yield_to = function(_) return false end,
}

-- `reply_to` in marj's config.toml, as the server last sent it with a file's threads
local shared_reply_to = "branch"

local function reply_to()
  return config.reply_to or shared_reply_to
end

-- `autosave_on_comment` in marj's config.toml, sent the same way
local shared_autosave = false

local function autosave()
  if config.autosave ~= nil then return config.autosave end
  return shared_autosave
end

local function notify(message, level)
  vim.notify("marj: " .. message, level or vim.log.levels.INFO)
end

local function path_of(buf)
  return vim.api.nvim_buf_get_name(buf)
end

-- ── What the server sends ────────────────────────────────────────────

local function redraw_views(buf)
  if panel.source() == buf then panel.draw() end
end

-- The unread line: what arrived, if anything, and how many comments in the file you
-- haven't read, with "marj" yellow while any are.  Shown when a reply arrives and again as
-- you read; the next message nvim shows replaces it.  It keeps to one screen line, so
-- nvim never stops to ask for Enter, and only an arrival goes into :messages.
local function show_unread_line(buf, arrived, resolved_by)
  resolved_by = resolved_by or {}
  local name = vim.fn.fnamemodify(path_of(buf), ":t")
  local count = state.unread_count(buf)
  local first = arrived[1]
  -- several say how many, and call none a reply when a resolution is among them
  local a_resolution = vim.iter(arrived):any(function(c) return resolved_by[c.id] ~= nil end)
  local news = #arrived > 1 and (a_resolution and "%d new · " or "%d new comments · "):format(#arrived) or ""
  local left = count > 0 and ("%d unread in %s"):format(count, name) or ("nothing unread in %s"):format(name)
  -- a key only where it reaches this file: the panel showing it, or this file in front
  local in_front = vim.api.nvim_get_current_buf() == buf
  local in_panel = vim.bo.filetype == "marjpanel"
  local shown_in_panel = panel.is_open() and panel.source() == buf and (in_front or in_panel)
  local hint = count == 0 and "" or shown_in_panel and ("  (%s for the next)"):format(config.keys.next_unread)
    or in_front and not panel.is_open() and ("  (%s to see)"):format(config.keys.panel)
    or ""
  -- one screen line: the count stays; the hint goes first, then the reply's text shrinks,
  -- then only who replied is left
  local room = vim.v.echospace - 1
  local function width(...) return vim.fn.strdisplaywidth(table.concat({ "marj: ", ... })) end
  if #arrived == 1 then
    local said = first.body:match("^[^\n]*")
    -- a resolution says who resolved it and what, from the comment it resolves
    local who = resolved_by[first.id] or first.author
    local did = resolved_by[first.id] and "resolved" or "replied"
    news = ("%s %s: %s · "):format(who, did, said)
    if width(news, left, hint) > room then hint = "" end
    local spare = room - width(("%s %s:  · "):format(who, did), left, hint)
    if vim.fn.strdisplaywidth(said) > spare then
      -- by display width, so a wide character counts as the two cells it takes
      local cut = vim.fn.strcharpart(said, 0, math.max(spare - 1, 0))
      while cut ~= "" and vim.fn.strdisplaywidth(cut) > spare - 1 do
        cut = vim.fn.strcharpart(cut, 0, vim.fn.strchars(cut) - 1)
      end
      news = cut ~= "" and ("%s %s: %s… · "):format(who, did, cut) or ("%s %s · "):format(who, did)
    end
  end
  if width(news, left, hint) > room then hint = "" end
  if width(news, left, hint) > room then news = "" end
  local rest = ": " .. news .. left .. hint
  vim.api.nvim_echo({ { "marj", count > 0 and "MarjUnread" or "Normal" }, { rest } }, #arrived > 0, {})
end

local function announce(buf, arrived, resolved_by)
  if #arrived > 0 then show_unread_line(buf, arrived, resolved_by) end
end

-- The server's `marj/reveal`, sent after its answer to "go to definition" on a link to a
-- comment, or after the show `marj editor open` asks for, which can still come before nvim
-- has loaded the file or had its threads: held until the buffer has threads, and dropped
-- after a few seconds.
local pending_reveal
local reveal_timer

-- The window a "go to definition" of ours was asked in, and its tag stack and jump list then:
-- the jump that follows the answer adds to them (to the jump list alone with 'notagstack'),
-- and a reveal that comes with the answer waits until it has, since nvim can read the reveal
-- while it still waits for the answer, before it jumps.
local awaited_jump

local function jump_mark(win)
  local stack = vim.fn.gettagstack(win)
  local jumps, at = unpack(vim.fn.getjumplist(win))
  return vim.inspect({ stack.length, stack.curidx, stack.items[#stack.items], #jumps, at, jumps[#jumps] })
end

vim.api.nvim_create_autocmd("LspRequest", {
  group = vim.api.nvim_create_augroup("marj_jumps", { clear = true }),
  callback = function(ev)
    local request = ev.data.request
    local client = vim.lsp.get_client_by_id(ev.data.client_id)
    if request.type == "pending" and request.method == "textDocument/definition"
      and client and client.name == "marj" then
      local win = vim.api.nvim_get_current_win()
      awaited_jump = { win = win, mark = jump_mark(win) }
    end
  end,
})

local function jump_awaited()
  local jump = awaited_jump
  if not jump then return false end
  if vim.api.nvim_win_is_valid(jump.win) and jump_mark(jump.win) == jump.mark then return true end
  awaited_jump = nil
  return false
end

local function try_reveal()
  local want = pending_reveal
  if not want then return end
  if vim.uv.now() > want.until_ms then
    pending_reveal = nil
    return
  end
  local buf = vim.fn.bufnr(want.fname)
  local held = buf ~= -1 and vim.api.nvim_buf_is_loaded(buf) and state.get(buf)
  if not held then return end
  -- with focus, once the jump has taken you there; without, once a window of this tab shows it
  local here = vim.api.nvim_get_current_tabpage()
  local shown = want.focus and vim.api.nvim_get_current_buf() == buf
    or (not want.focus and vim.iter(vim.fn.win_findbuf(buf)):any(function(win)
      return vim.api.nvim_win_get_tabpage(win) == here
    end))
  if not shown then return end
  -- a link in the file itself is in the buffer already, so the file showing says nothing of
  -- whether nvim has jumped
  if want.after_a_jump and jump_awaited() then return end
  for _, thread in ipairs(held.threads) do
    if thread.root.id == want.thread then
      pending_reveal = nil
      panel.reveal(buf, thread, want.comment, want.focus)
      return
    end
  end
end

function M.on_reveal(_, params)
  pending_reveal = {
    fname = vim.uri_to_fname(params.uri),
    thread = params.thread,
    comment = params.comment ~= vim.NIL and params.comment or nil,
    focus = params.focus == true,
    after_a_jump = params.at ~= nil and params.at ~= vim.NIL,
    until_ms = vim.uv.now() + 5000,
  }
  -- the file may still be loading, waiting for its threads, or not yet jumped to: try until
  -- it is done or too old
  -- one timer, which a later reveal restarts
  reveal_timer = reveal_timer or vim.uv.new_timer()
  reveal_timer:start(0, 50, vim.schedule_wrap(function()
    try_reveal()
    if not pending_reveal and reveal_timer then
      reveal_timer:stop()
      reveal_timer:close()
      reveal_timer = nil
    end
  end))
end

function M.on_threads(_, params, ctx)
  shared_reply_to = params.config and params.config.reply_to or shared_reply_to
  if params.config and params.config.autosave_on_comment ~= nil then
    shared_autosave = params.config.autosave_on_comment
  end
  local buf = vim.fn.bufnr(vim.uri_to_fname(params.uri))
  if buf == -1 or not vim.api.nvim_buf_is_loaded(buf) then return end
  -- threads for an older version of the buffer would place anchors from text that has
  -- moved since; keep what we have and ask for threads for the buffer as it is now
  local now = vim.lsp.util.buf_versions[buf]
  local stale = params.version ~= vim.NIL and params.version ~= nil and now and params.version ~= now
  if stale then
    state.on_stale(buf)
    return
  end
  local client = vim.lsp.get_client_by_id(ctx.client_id)
  local unread = params.unread ~= vim.NIL and params.unread or nil
  local resolutions = params.unread_resolutions ~= vim.NIL and params.unread_resolutions or nil
  announce(buf, state.set(buf, params.threads, client and client.offset_encoding or "utf-16", unread, resolutions))
  -- the panel follows you, not the server: a file updated in the background stays there
  if vim.api.nvim_get_current_buf() == buf then panel.follow(buf) end
  redraw_views(buf)
  try_reveal()
end

local function usable_window()
  local win = vim.api.nvim_get_current_win()
  if vim.api.nvim_win_get_config(win).relative == "" then return win end
  for _, each in ipairs(vim.api.nvim_tabpage_list_wins(0)) do
    if vim.api.nvim_win_get_config(each).relative == "" then return each end
  end
end

-- `marj editor open`: show the file in a split of this tab, or in the window that
-- already shows it, and leave the cursor where it was unless asked to take it.
function M.show_document(err, params, ctx)
  if params.external then return vim.lsp.handlers["window/showDocument"](err, params, ctx) end
  local fname = vim.uri_to_fname(params.uri)
  local before = vim.api.nvim_get_current_win()
  local buf = vim.fn.bufadd(fname)
  vim.fn.bufload(buf)
  vim.bo[buf].buflisted = true
  local win = vim.fn.win_findbuf(buf)[1]
  if not (win and vim.api.nvim_win_get_tabpage(win) == vim.api.nvim_get_current_tabpage()) then
    vim.api.nvim_set_current_win(usable_window() or before)
    vim.cmd("vertical sbuffer " .. buf)
    win = vim.api.nvim_get_current_win()
  end
  if win == before and not params.takeFocus then
    -- you are in that window: moving its cursor would be taking the cursor, so we say
    -- where instead
    if params.selection then
      notify(("%s, line %d"):format(vim.fn.fnamemodify(fname, ":~:."), params.selection.start.line + 1))
    end
    return { success = true }
  end
  if params.selection then
    local client = vim.lsp.get_client_by_id(ctx.client_id)
    local row, col = state.to_byte(buf, params.selection.start, client and client.offset_encoding or "utf-16")
    vim.api.nvim_win_set_cursor(win, { row + 1, col })
    vim.api.nvim_win_call(win, function() vim.cmd("normal! zz") end)
  end
  vim.api.nvim_set_current_win(params.takeFocus and win or before)
  return { success = true }
end

-- ── Commenting ───────────────────────────────────────────────────────

-- The selection, or the cursor's line, as 0-based (row, byte col) start and exclusive end.
local function chosen_text(buf)
  local mode = vim.fn.mode()
  if mode == "\22" then
    notify("a block selection can't be commented; use v or V", vim.log.levels.WARN)
    return nil
  end
  if mode ~= "v" and mode ~= "V" then
    local row = vim.api.nvim_win_get_cursor(0)[1] - 1
    return row, 0, row, #vim.api.nvim_get_current_line()
  end
  return selection.take(buf)
end

-- Saving after a confirmed change, when turned on: the lemon's watcher reads the file.
local function save_if_auto(buf)
  if not autosave() or not vim.api.nvim_buf_is_loaded(buf) or not vim.bo[buf].modified then return end
  local ok, err = pcall(vim.api.nvim_buf_call, buf, function() vim.cmd("silent write") end)
  if not ok then
    notify("couldn't save the file, so the lemon won't hear of it until you do: " .. tostring(err),
      vim.log.levels.WARN)
  end
end

-- You've read `comment` in the panel: kint's deliveries drop it.
local function seen(buf, comment)
  local cleared = state.mark_seen(buf, comment)
  if #cleared > 0 then
    redraw_views(buf)
    show_unread_line(buf, {})
    send.run(buf, "marj.seen", function() return { uri = vim.uri_from_bufnr(buf), ids = cleared } end,
      function() end)
  end
end

-- keys.reply_other, or nil and the name of the key that has it already: a key you chose for
-- something else before `reply_other` had a default keeps its job.
local function reply_other_key()
  local lhs = config.keys.reply_other
  if not lhs then return nil end
  for name, other in pairs(config.keys) do
    if name ~= "reply_other" and other and vim.keycode(other) == vim.keycode(lhs) then return nil, name end
  end
  return lhs
end

-- The panel's key that answers the comment under the cursor.
local function reply_here_key()
  return reply_to() == "cursor" and config.keys.comment or reply_other_key()
end

local function kept(draft, message)
  drafts.returned(draft)
  -- a reply's draft is offered on the comment it answers, which may not be the latest now
  local key = reply_here_key()
  local offers = draft.kind ~= "reply" and config.keys.comment
    or key and key .. " on that comment" or "replying to that comment"
  notify(message .. " Your draft is kept; " .. offers .. " offers it again.", vim.log.levels.WARN)
end

local function comment_on_code(buf)
  local sr, sc, er, ec = chosen_text(buf)
  if not sr then return end
  local selected = vim.api.nvim_buf_get_text(buf, sr, sc, er, ec, {})
  local function still_selected()
    local ok, now = pcall(vim.api.nvim_buf_get_text, buf, sr, sc, er, ec, {})
    return ok and vim.deep_equal(now, selected)
  end
  compose.open({
    path = path_of(buf), source = buf, kind = "comment", title = "Comment",
    on_submit = function(draft)
      send.run(buf, "marj.comment", function()
        -- you may have typed, or nvim reloaded the file, since you chose the text
        if not still_selected() then
          kept(draft, "The text you selected has changed; select it again.")
          return nil
        end
        local encoding = send.client(buf).offset_encoding
        return {
          uri = vim.uri_from_bufnr(buf),
          range = { start = state.to_lsp(buf, sr, sc, encoding), ["end"] = state.to_lsp(buf, er, ec, encoding) },
          body = draft.body,
        }
      end, function(err)
        if not err then
          drafts.confirmed(draft)
          save_if_auto(buf)
        elseif send.reason(err) == "moved" then
          kept(draft, "The buffer changed while the comment was written; select the text again.")
        else
          kept(draft, err.message or vim.inspect(err))
        end
      end)
    end,
  })
end

-- Calls `answer` with the comment a reply to the conversation at `comment` goes to: the end
-- of its branch, or when several branches are open below it, the one you choose.
local function with_branch_end(source, comment, answer)
  local choices = {}
  for _, id in ipairs(comment.branch_ends) do
    local _, branch_end = state.find_comment(source, id)
    choices[#choices + 1] = branch_end
  end
  if #choices < 2 then return answer(choices[1] or comment) end
  choices[#choices + 1] = comment
  vim.ui.select(choices, {
    prompt = "Reply to which comment?",
    format_item = function(c)
      -- the time, since two may start with the same words
      local who = c == comment and "This comment" or ("%s · %s"):format(c.author, render.when(c.at))
      return who .. ": " .. c.body:match("^[^\n]*")
    end,
  }, function(chosen)
    if not chosen then return end
    -- the threads can change while the list is open, and the file can close
    local _, now = state.find_comment(source, comment.id)
    -- resolved meanwhile, it would hide your reply; resolved before, you replied there knowing
    local resolved_meanwhile = now and now.resolved and not comment.resolved
    if now and not resolved_meanwhile and (chosen.id == now.id or vim.tbl_contains(now.branch_ends, chosen.id)) then
      local _, current = state.find_comment(source, chosen.id)
      answer(current)
    else
      notify("the thread changed while you chose; reply again to choose from it as it is now", vim.log.levels.WARN)
    end
  end)
end

local function open_reply(source, comment, span)
  compose.open({
    path = path_of(source), source = source, kind = "reply", re = comment.id, title = "Reply to " .. comment.author,
    -- the text the span covers, so we can tell at sending that it still says that
    span = span, quote = span and vim.fn.strcharpart(comment.body, span[1], span[2] - span[1]),
    on_submit = function(draft)
      send.run(source, "marj.reply", function()
        if draft.span then
          local _, parent = state.find_comment(source, draft.re)
          local now = parent and vim.fn.strcharpart(parent.body, draft.span[1], draft.span[2] - draft.span[1])
          if now ~= draft.quote then
            kept(draft, "The comment you replied about no longer says what you selected; select it again.")
            return nil
          end
        end
        -- the server checks the quote too, against the text it edits, which can be newer
        -- than the threads we were last sent
        return {
          uri = vim.uri_from_bufnr(source), re = draft.re, body = draft.body,
          span = draft.span, quote = draft.span and draft.quote,
        }
      end, function(err)
        if err then
          kept(draft, err.message or vim.inspect(err))
        else
          drafts.confirmed(draft)
          save_if_auto(source)
        end
      end)
    end,
  })
end

-- `to` is which comment to answer without a selection, as `reply_to`.
local function reply(source, rows, rendered_buf, to)
  if selection.is_visual() then
    local sr, sc, er, ec = selection.take(rendered_buf)
    if not sr then return end
    local lines = vim.api.nvim_buf_get_lines(rendered_buf, 0, -1, false)
    local comment, span = render.span(rows, lines, sr, sc, er, ec)
    if not comment then
      notify("select text inside one comment to reply about it", vim.log.levels.WARN)
      return
    end
    open_reply(source, comment, span)
    return
  end
  local info = rows[vim.api.nvim_win_get_cursor(0)[1]]
  if not info then return end
  local here = info.comment or info.thread.root
  if to == "cursor" then return open_reply(source, here) end
  with_branch_end(source, here, function(comment) open_reply(source, comment) end)
end

local function resolve(source, comment)
  if comment.resolved then
    notify("that comment is resolved already")
    return
  end
  send.run(source, "marj.resolve", function()
    return { uri = vim.uri_from_bufnr(source), id = comment.id }
  end, function(err)
    if err then notify(err.message or vim.inspect(err), vim.log.levels.WARN) else save_if_auto(source) end
  end)
end

-- Deletes `comment` and every reply below it; a thread's first comment takes the thread.
local function delete(source, thread, comment)
  local below = #state.below(thread, comment)
  local what = comment == thread.root and "this thread" or ("%s's comment"):format(comment.author)
  local question = below > 0 and ("Delete %s and %d %s below it?"):format(what, below, below == 1 and "reply" or "replies")
    or ("Delete %s?"):format(what)
  if vim.fn.confirm(question, "&Delete\n&Keep", 2) ~= 1 then return end
  send.run(source, "marj.delete", function()
    return { uri = vim.uri_from_bufnr(source), id = comment.id }
  end, function(err)
    if err then notify(err.message or vim.inspect(err), vim.log.levels.WARN) else save_if_auto(source) end
  end)
end

-- Moves a thread's anchor to the selected text.  The markers are hidden, so this is the
-- way to re-anchor one; with several threads in the file, you choose which.
local function move(buf)
  local mode = vim.fn.mode()
  if mode ~= "v" and mode ~= "V" then
    notify("select the text to move a thread to, then " .. config.keys.move, vim.log.levels.WARN)
    return
  end
  local sr, sc, er, ec = selection.take(buf)
  if not sr then return end
  local selected = vim.api.nvim_buf_get_text(buf, sr, sc, er, ec, {})
  local st = state.get(buf)
  -- a thread whose anchor is gone can be moved too, which is how to repair it
  local threads = st and st.threads or {}
  if #threads == 0 then
    notify("no thread in this file to move")
    return
  end
  local function moved(thread)
    if not thread then return end
    send.run(buf, "marj.reanchor", function()
      -- the buffer may have changed or reloaded since you selected, as before a resend
      local ok, now = pcall(vim.api.nvim_buf_get_text, buf, sr, sc, er, ec, {})
      if not (ok and vim.deep_equal(now, selected)) then
        notify("the text you selected has changed; select it again", vim.log.levels.WARN)
        return nil
      end
      local encoding = send.client(buf).offset_encoding
      return {
        uri = vim.uri_from_bufnr(buf), id = thread.root.id,
        range = { start = state.to_lsp(buf, sr, sc, encoding), ["end"] = state.to_lsp(buf, er, ec, encoding) },
      }
    end, function(err)
      if err then notify(err.message or vim.inspect(err), vim.log.levels.WARN) else save_if_auto(buf) end
    end)
  end
  if #threads == 1 then return moved(threads[1]) end
  vim.ui.select(threads, {
    prompt = "Move which thread here?",
    format_item = function(t) return ("%s: %s"):format(t.root.author, (t.root.body:match("^[^\n]*"))) end,
  }, moved)
end

-- Keys for the panel: reply, resolve, delete, the unread filter and its jumps.
local function rendered_keys(context)
  return function(rendered_buf)
    vim.keymap.set("n", config.keys.unread, function() panel.toggle_unread(panel.source()) end,
      { buffer = rendered_buf, desc = "marj: show only unread threads, or all" })
    for lhs, step in pairs({ [config.keys.next_unread] = 1, [config.keys.prev_unread] = -1 }) do
      vim.keymap.set("n", lhs, function()
        if not panel.visit_unread(step) then notify("nothing unread") end
      end, { buffer = rendered_buf, desc = "marj: the next or previous unread thread" })
    end
    vim.keymap.set({ "n", "x" }, config.keys.comment, function()
      local source, rows = context()
      reply(source, rows, rendered_buf, reply_to())
    end, { buffer = rendered_buf, desc = "marj: reply here, to the comment `reply_to` says" })
    local other_key = reply_other_key()
    if other_key then
      vim.keymap.set({ "n", "x" }, other_key, function()
        local source, rows = context()
        reply(source, rows, rendered_buf, reply_to() == "branch" and "cursor" or "branch")
      end, { buffer = rendered_buf, desc = "marj: reply here, to the comment `reply_to` doesn't say" })
    end
    vim.keymap.set("n", config.keys.resolve, function()
      local source, rows = context()
      local info = rows[vim.api.nvim_win_get_cursor(0)[1]]
      if info then resolve(source, info.comment or info.thread.root) end
    end, { buffer = rendered_buf, desc = "marj: resolve this comment and its replies" })
    vim.keymap.set("n", config.keys.delete, function()
      local source, rows = context()
      local info = rows[vim.api.nvim_win_get_cursor(0)[1]]
      if info then delete(source, info.thread, info.comment or info.thread.root) end
    end, { buffer = rendered_buf, desc = "marj: delete this comment and its replies" })
  end
end

-- Markers moved by hand, or threads for an older version: the server sends the threads
-- again, from the buffer as it is now.  At most once per version of the buffer, so a
-- marker that can never match (whatever the reason) doesn't ask forever.
local asked_at = {}
state.on_stale = function(buf)
  local version = vim.lsp.util.buf_versions[buf]
  if version ~= nil and asked_at[buf] == version then return end
  asked_at[buf] = version
  send.run(buf, "marj.refresh", function() return { uri = vim.uri_from_bufnr(buf) } end, function() end)
end

panel.on_open = rendered_keys(panel.context)
panel.on_visit = function(source, comment) seen(source, comment) end

-- ── Buffers the server attaches to ───────────────────────────────────

-- A lemon writes a file whose buffer has no unsaved changes, and nvim reloads it; nvim
-- itself only looks on focus and after shell commands, so we watch.  We watch the file's
-- directory, not the file: a write that replaces the file, or removes it and makes it
-- again, ends a watch on the file itself.
local watchers = {}

local function unwatch(buf)
  local handle = watchers[buf]
  watchers[buf] = nil
  if handle and not handle:is_closing() then
    handle:stop()
    handle:close()
  end
end

local function watch(buf)
  unwatch(buf)
  local path = path_of(buf)
  if path == "" then return end
  local name = vim.fs.basename(path)
  local handle = vim.uv.new_fs_event()
  if not handle then return end
  local ok = handle:start(vim.fs.dirname(path), {}, vim.schedule_wrap(function(err, changed)
    if err or watchers[buf] ~= handle or not vim.api.nvim_buf_is_loaded(buf) then return end
    -- some systems name no file; then any change in the directory is worth a look
    if changed and vim.fs.basename(changed) ~= name then return end
    if not vim.bo[buf].modified then vim.cmd("checktime " .. buf) end
  end))
  if ok then
    watchers[buf] = handle
  else
    handle:close()
  end
end

local function map(buf, lhs, modes, action, desc)
  local before = {}
  for _, mode in ipairs(modes) do
    local existing = vim.fn.maparg(lhs, mode, false, true)
    -- our own earlier mapping, when we map again after a reload, is not theirs to yield to
    local ours = (existing.desc or ""):sub(1, 4) == "marj:"
    if existing.buffer == 1 and not ours then before[mode] = existing end
  end
  vim.keymap.set(modes, lhs, function()
    local mode = vim.fn.mode():sub(1, 1):lower() == "n" and "n" or "x"
    local theirs = before[mode]
    if theirs and not (state.get(buf) and #state.get(buf).threads > 0) and config.yield_to(buf) then
      if theirs.callback then return theirs.callback() end
      return vim.api.nvim_feedkeys(vim.keycode(theirs.rhs), "m", false)
    end
    action(buf)
  end, { buffer = buf, desc = desc })
end

local function map_shared_keys(buf)
  map(buf, config.keys.comment, { "n", "x" }, comment_on_code, "marj: comment on this line or selection")
  map(buf, config.keys.panel, { "n" }, panel.toggle, "marj: toggle the thread panel")
end

function M.on_attach(_, buf)
  map_shared_keys(buf)
  local function here()
    local cursor = vim.api.nvim_win_get_cursor(0)
    return state.thread_at(buf, cursor[1] - 1, cursor[2])
  end
  vim.keymap.set("n", config.keys.thread, function()
    local thread = here()
    if not thread then return notify("no thread here") end
    panel.show_thread(buf, thread)
  end, { buffer = buf, desc = "marj: move to the thread here in the panel" })
  vim.keymap.set("n", config.keys.unread, function() panel.toggle_unread(buf) end,
    { buffer = buf, desc = "marj: show only unread threads in the panel, or all" })
  for lhs, step in pairs({ [config.keys.next_unread] = 1, [config.keys.prev_unread] = -1 }) do
    vim.keymap.set("n", lhs, function()
      local cursor = vim.api.nvim_win_get_cursor(0)
      local thread = state.unread_thread(buf, cursor[1] - 1, cursor[2], step)
      if not thread then
        -- the anchors are where a jump goes, and an orphaned thread has none
        return notify(state.unread_count(buf) > 0
          and ("unread only in orphaned threads (%s to see)"):format(config.keys.panel) or "nothing unread")
      end
      local sr, sc = state.anchor_range(buf, thread)
      vim.api.nvim_win_set_cursor(0, { sr + 1, sc })
    end, { buffer = buf, desc = "marj: the next thread with an unread comment" })
  end
  vim.keymap.set("n", config.keys.delete, function()
    local thread = here()
    if thread then delete(buf, thread, thread.root) else notify("no thread here") end
  end, { buffer = buf, desc = "marj: delete the thread here" })
  vim.keymap.set("x", config.keys.move, function() move(buf) end,
    { buffer = buf, desc = "marj: move a thread to the selected text" })
  vim.keymap.set("n", config.keys.move, function() move(buf) end,
    { buffer = buf, desc = "marj: move a thread to the selected text" })
  vim.keymap.set("n", config.keys.resolve, function()
    local thread = state.thread_at(buf, vim.api.nvim_win_get_cursor(0)[1] - 1, vim.api.nvim_win_get_cursor(0)[2])
    if thread then resolve(buf, thread.root) else notify("no thread here") end
  end, { buffer = buf, desc = "marj: resolve the thread here" })

  watch(buf)
  local group = vim.api.nvim_create_augroup("marj_buf_" .. buf, { clear = true })
  vim.api.nvim_create_autocmd("BufEnter", {
    group = group, buffer = buf,
    callback = function()
      panel.follow(buf)
      -- after the jump that entered it, which still has the window to finish with
      vim.schedule(try_reveal)
    end,
  })
  -- A reload (:edit, :checktime after a lemon writes the file) sets the filetype again, and
  -- its ftplugin maps its own keys over ours; the client stays attached, so map ours again.
  vim.api.nvim_create_autocmd("FileType", { group = group, buffer = buf, callback = function() map_shared_keys(buf) end })
  vim.api.nvim_create_autocmd("BufWinEnter", { group = group, buffer = buf, callback = function() state.allow_conceal(buf) end })
  -- :saveas and :file change the name we watch for
  vim.api.nvim_create_autocmd("BufFilePost", { group = group, buffer = buf, callback = function() watch(buf) end })
  vim.api.nvim_create_autocmd({ "BufUnload", "BufWipeout" }, {
    group = group, buffer = buf,
    callback = function()
      unwatch(buf)
      state.forget(buf)
      vim.api.nvim_del_augroup_by_id(group)
    end,
  })
end

-- ── Setup ────────────────────────────────────────────────────────────

-- The unread file the server names (`marj.unread_file`): the window that shows it, else a
-- new tab.  kint rewrites it while it is open, so the buffer reloads by itself ('autoread',
-- with the watch every buffer of ours has).  One that doesn't exist yet isn't opened, so no
-- empty buffer stands at its path for someone to save.
local function open_unread_file()
  local client = vim.lsp.get_clients({ name = "marj" })[1]
  if not client then return notify("marj lsp isn't running") end
  client:request("workspace/executeCommand", { command = "marj.unread_file", arguments = {} },
    function(err, result)
      if err then return notify("couldn't ask for the unread file: " .. err.message, vim.log.levels.WARN) end
      local path = result and result.path
      if path == nil or path == vim.NIL then return notify("no unread file: " .. tostring(result and result.why)) end
      if not vim.uv.fs_stat(path) then return notify("nothing is unread") end
      local buf = vim.fn.bufnr(path)
      local win = buf ~= -1 and vim.fn.win_findbuf(buf)[1]
      if win then return vim.api.nvim_set_current_win(win) end
      vim.cmd.tabnew(vim.fn.fnameescape(path))
      vim.bo.autoread = true
    end)
end

local function list_drafts()
  local items = vim.tbl_map(function(draft)
    local what = draft.kind == "reply" and ("reply to " .. draft.re) or "comment"
    return { filename = draft.path, lnum = 1, text = what .. ": " .. (draft.body:match("^[^\n]*")) }
  end, drafts.all())
  if #items == 0 then
    notify("no drafts")
    return
  end
  vim.fn.setqflist({}, " ", { title = "marj drafts", items = items })
  vim.cmd.copen()
end

-- Starts `marj lsp` without waiting for a Python, Markdown or HTML buffer, so a lemon's
-- `marj editor open` reaches this nvim from the start.  Call it after enabling the
-- server; a buffer that opens later attaches to it, or to a server for its own workspace.
function M.start_server()
  if #vim.lsp.get_clients({ name = "marj" }) > 0 then return end
  local server = vim.lsp.config["marj"]
  if not server then return end
  vim.lsp.start(vim.tbl_extend("force", server, { root_dir = vim.fn.getcwd() }), { attach = false })
end

-- The server's `marj/holds`: whether a loaded buffer is of the file, which the server knows
-- of only for the files it was given, so `marj editor open` doesn't start a second nvim on it.
function M.holds(_, params)
  local path = vim.uri_to_fname(params.uri)
  local resolved = vim.fn.resolve(path)
  for _, buf in ipairs(vim.api.nvim_list_bufs()) do
    local name = vim.api.nvim_buf_get_name(buf)
    if vim.api.nvim_buf_is_loaded(buf) and name ~= "" and (name == path or vim.fn.resolve(name) == resolved) then
      return { holds = true }
    end
  end
  return { holds = false }
end

function M.setup(opts)
  opts = opts or {}
  config.keys = vim.tbl_extend("force", config.keys, opts.keys or {})
  local _, taken_by = reply_other_key()
  if taken_by then
    notify(("%s is keys.%s, so keys.reply_other has no key; set it to another one")
      :format(config.keys.reply_other, taken_by), vim.log.levels.WARN)
  end
  config.yield_to = opts.yield_to or config.yield_to
  if type(opts.autosave) == "boolean" then
    config.autosave = opts.autosave
  elseif opts.autosave ~= nil then
    notify(("autosave is true or false, not %s"):format(vim.inspect(opts.autosave)), vim.log.levels.WARN)
  end
  if opts.reply_to == "branch" or opts.reply_to == "cursor" then
    config.reply_to = opts.reply_to
  elseif opts.reply_to ~= nil then
    notify(('reply_to is "branch" or "cursor", not %s'):format(vim.inspect(opts.reply_to)), vim.log.levels.WARN)
  end
  vim.keymap.set("n", config.keys.unread_file, open_unread_file,
    { desc = "marj: open the unread file in a new tab" })
  vim.keymap.set("n", config.keys.autosave, function()
    config.autosave = not autosave()
    notify("saving after each comment is " .. (config.autosave and "on" or "off"))
  end, { desc = "marj: save the file after each comment, or stop" })
  vim.api.nvim_create_user_command("MarjDrafts", list_drafts,
    { desc = "List the comments you wrote that the server never confirmed" })
  vim.api.nvim_create_user_command("MarjMarkers", function()
    state.show_markers = not state.show_markers
    for _, buf in ipairs(vim.api.nvim_list_bufs()) do state.refresh_conceal(buf) end
  end, { desc = "Show or hide the comment markers" })
end

return M
