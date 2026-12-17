-- A thread as lines of text, for the panel.  Each comment is a header (its author
-- and time) and its body below.  A thread reads as one flat conversation until a comment
-- has several replies; each of those starts a branch, one `level` deeper:
--
--   Sam Lee · 11-19 19:40
--   │ why not `yield_results` here?
--   ├ BraveFig (Author) · 11-19 19:41
--   │   on "yield_results": it needs no keys, but...
--   │ Sam Lee · 11-19 19:43
--   │   fair
--   └ TinOwl (Reviewer) · 11-19 19:42
--       `xf_mapping` fails fast
--
-- `rows[row]` says what each line shows: { comment, body_start } for a body line, where
-- `body_start` is the character offset into the body at which the line starts (a reply's
-- `span` counts characters, which in Lua are UTF-32 units); { comment } for the others.

local M = {}

-- What the panel's window needs so that a wrapped line goes on past its branch lines, two
-- columns in, keeping at least MIN_WRAPPED columns for its text in a narrow panel.
local MIN_WRAPPED = 10
M.BREAKINDENTOPT = ("shift:2,min:%d,list:-1"):format(MIN_WRAPPED)
M.FORMATLISTPAT = "^[ │├└]*" -- what list:-1 indents past

-- `at` is UTC; we show it in local time, month and day first.
function M.when(at)
  local y, mo, d, h, mi, s = (at or ""):match("^(%d+)%-(%d+)%-(%d+)T(%d+):(%d+):(%d+)")
  if not y then return at or "" end
  local as_if_local = os.time({ year = y, month = mo, day = d, hour = h, min = mi, sec = s })
  local utc_offset = os.time() - os.time(os.date("!*t"))
  return os.date("%m-%d %H:%M", as_if_local + utc_offset)
end

local function chars(text)
  return vim.fn.strchars(text)
end

local function byte_of(text, char)
  local ok, byte = pcall(vim.str_byteindex, text, "utf-32", char, false)
  return ok and byte or #text
end

-- The branch lines before each shown comment, by its id: `header`, before its header, and
-- `body`, before its body lines, each two columns per level and two more for a body,
-- where the line to a comment's own branches starts.  A branch whose later siblings are
-- all hidden is drawn as the last one.
local function branch_lines(shown)
  local level_of, last_reply_to, branches_below = {}, {}, {}
  for _, comment in ipairs(shown) do
    level_of[comment.id] = comment.level
    if comment.re then
      last_reply_to[comment.re] = comment.id
      branches_below[comment.re] = comment.level > level_of[comment.re]
    end
  end
  local lines = {}
  local beside = {} -- beside[level]: what runs down beside the branch drawn now at that level
  for _, comment in ipairs(shown) do
    local level = comment.level
    local starts_branch = comment.re and level > level_of[comment.re]
    local is_last = starts_branch and last_reply_to[comment.re] == comment.id
    if starts_branch then beside[level] = is_last and "  " or "│ " end
    local around = table.concat(beside, "", 1, level)
    local header = starts_branch and table.concat(beside, "", 1, level - 1) .. (is_last and "└ " or "├ ") or around
    lines[comment.id] = { header = header, body = around .. (branches_below[comment.id] and "│ " or "  ") }
  end
  return lines
end

-- Appends one thread's lines to `out` = { lines, hls, rows, bars }, each line indented by
-- `indent` spaces.  `bars` are where a `│` goes on beside a wrapped line, and what
-- is `first` there, on the line's own row.  `with_resolved` false leaves resolved comments out.  `unread(comment)`, when given, marks the comments
-- it is true for with a dot before the author.
function M.thread(out, thread, indent, with_resolved, unread)
  local by_id = {}
  for _, comment in ipairs(thread.comments) do by_id[comment.id] = comment end
  -- each comment's body lines, so a reply's span can light up its parent's text
  local body_rows = {}

  local function add(text, row_info)
    out.lines[#out.lines + 1] = text
    out.rows[#out.lines] = row_info
    return #out.lines - 1
  end
  local function hl(row, s, e, group)
    out.hls[#out.hls + 1] = { row = row, col_start = s, col_end = e, group = group }
  end

  local function hl_branch_lines(row, branches)
    local drawn = branches:gsub("%s+$", "") -- an empty body line ends at its last bar
    if drawn ~= "" then hl(row, indent, indent + #drawn, "MarjBranch") end
    for bar in branches:gmatch("()│") do
      out.bars[#out.bars + 1] = { row = row, col = indent + bar - 1, first = "│" }
    end
    local tee = branches:find("├", 1, true)
    if tee then out.bars[#out.bars + 1] = { row = row, col = indent + tee - 1, first = "├" } end
  end

  local shown = vim.tbl_filter(function(c) return with_resolved or not c.resolved end, thread.comments)
  local branches_of = branch_lines(shown)
  local margin = (" "):rep(indent)
  for _, comment in ipairs(shown) do
    local branches = branches_of[comment.id]
    local pad = margin .. branches.header
    local dot = unread and unread(comment) and "● " or ""
    local stamp = " · " .. M.when(comment.at) .. (comment.resolved and " · resolved" or "")
    local header = pad .. dot .. comment.author .. stamp
    local row = add(header, { comment = comment, thread = thread })
    hl_branch_lines(row, branches.header)
    if dot ~= "" then hl(row, #pad, #pad + #dot, "MarjUnread") end
    local author_start = #pad + #dot
    hl(row, author_start, author_start + #comment.author, comment.resolved and "MarjResolved" or "MarjAuthor")
    hl(row, author_start + #comment.author, #header, "MarjTime")

    local body_pad = margin .. branches.body
    local parent = comment.re and by_id[comment.re]
    local about = ""
    if comment.span and parent then
      local quoted = vim.fn.strcharpart(parent.body, comment.span[1], comment.span[2] - comment.span[1])
      about = 'on "' .. quoted:gsub("%s*\n%s*", " ") .. '": '
    end

    local start = 0
    body_rows[comment.id] = {}
    for i, body_line in ipairs(vim.split(comment.body, "\n", { plain = true })) do
      local before = body_pad .. (i == 1 and about or "")
      local text = body_line == "" and before:gsub("%s+$", "") or before .. body_line
      local r = add(text, { comment = comment, thread = thread, body_start = start, prefix = #before })
      hl_branch_lines(r, branches.body)
      if #before > #body_pad then hl(r, #body_pad, math.min(#before, #text), "MarjQuote") end
      if comment.resolved and body_line ~= "" then hl(r, #before, #text, "MarjResolved") end
      body_rows[comment.id][#body_rows[comment.id] + 1] = { row = r, start = start, text = body_line, prefix = #before }
      start = start + chars(body_line) + 1
    end
  end

  -- a reply about part of its parent lights that part up
  for _, comment in ipairs(thread.comments) do
    local parent_rows = comment.span and comment.re and body_rows[comment.re]
    if parent_rows and (with_resolved or not comment.resolved) then
      local s, e = comment.span[1], comment.span[2]
      for _, r in ipairs(parent_rows) do
        local line_end = r.start + chars(r.text)
        if s < line_end and e > r.start then
          local from = byte_of(r.text, math.max(s, r.start) - r.start)
          local to = byte_of(r.text, math.min(e, line_end) - r.start)
          hl(r.row, r.prefix + from, r.prefix + to, "MarjSpan")
        end
      end
    end
  end
end

function M.new()
  return { lines = {}, hls = {}, rows = {}, bars = {} }
end

-- Writes `out` into a scratch buffer and highlights it, for a window with `width` columns
-- of text.
function M.write(buf, ns, out, width)
  vim.bo[buf].modifiable = true
  vim.api.nvim_buf_set_lines(buf, 0, -1, false, out.lines)
  vim.bo[buf].modifiable = false
  vim.api.nvim_buf_clear_namespace(buf, ns, 0, -1)
  for _, h in ipairs(out.hls) do
    pcall(vim.api.nvim_buf_set_extmark, buf, ns, h.row, h.col_start, { end_col = h.col_end, hl_group = h.group })
  end
  -- a line too long for the window goes on below beside the same bars, but for those deeper
  -- than its text then starts
  local bars = vim.tbl_filter(function(bar)
    return vim.fn.strdisplaywidth(out.lines[bar.row + 1]:sub(1, bar.col)) < width - MIN_WRAPPED
  end, out.bars)
  for _, bar in ipairs(bars) do
    vim.api.nvim_buf_set_extmark(buf, ns, bar.row, bar.col, {
      virt_text = { { "│", "MarjBranch" } }, virt_text_pos = "overlay", virt_text_repeat_linebreak = true,
      priority = 100,
    })
    if bar.first ~= "│" then -- over the bar, on the first row only
      vim.api.nvim_buf_set_extmark(buf, ns, bar.row, bar.col, {
        virt_text = { { bar.first, "MarjBranch" } }, virt_text_pos = "overlay", priority = 200,
      })
    end
  end
end

-- The comment a visual selection in a rendered buffer lies in, and the span of its body
-- the selection covers, or nil when the selection leaves the comment's body.
function M.span(rows, buffer_lines, sr, sc, er, ec)
  local first, last = rows[sr + 1], rows[er + 1]
  if not (first and last and first.body_start and last.body_start and first.comment == last.comment) then
    return nil
  end
  local function offset(info, text, col)
    local in_body = math.max(0, math.min(col - info.prefix, #text - info.prefix))
    return info.body_start + vim.str_utfindex(text:sub(info.prefix + 1), "utf-32", in_body, false)
  end
  local s = offset(first, buffer_lines[sr + 1], sc)
  local e = offset(last, buffer_lines[er + 1], ec)
  if e <= s then return nil end
  return first.comment, { s, e }
end

return M
