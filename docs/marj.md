# marj: review comments in a file

marj keeps review comments in the file they are about: small anchor markers in the body
mark the text a thread is about, and every comment is one JSON line in a section at the
end of the file that we only ever append to. Editors render the threads beside the text;
the raw file is not meant to be read as a conversation. It has a CLI (`marj comments`), a
language server (`marj lsp`) with nvim and emacs clients, and a lemonaid document plugin
(`marj doc-plugin`), so a lemon's doc waiter wakes for your comments.

Python, Markdown and HTML (`.html`, `.htm`) files are supported.

marj works on its own, and plugs into [lemonaid](https://github.com/petergaultney/lemonaid)
for lemons: it imports nothing from lemonaid, and asks it for what it needs with lemonaid's
own commands (`lemonaid brief id --self --json`, `lemonaid watch doc --signature`), and
lemonaid runs it as a [document
plugin](https://github.com/petergaultney/lemonaid/blob/main/docs/doc-plugins.md). What you
have read, and how you hear of new comments, are kept by [kint](../kint/README.md), and who
you are is answered by [peop](../peop/README.md), two packages beside marj that marj depends
on.

## Setting it up

The [README](../README.md) says how to install marj, configure it, and add it to lemonaid's
config. marj keeps its own state (the editor servers' sockets, file locks, and kint's state,
in `kint/`) in `MARJ_STATE_DIR`, else `~/.local/state/marj`.

## Upgrading to 0.6.0

With 0.6.0, the comments you haven't read are listed in one file, the unread file, which
`<leader>cU` in nvim and `C-c ; U` in emacs open; `<C-]>` in nvim or `M-.` in emacs, with
the cursor on a line's link (the author's name), opens that comment in the panel. lemonaid's
inbox rows for comments are something you turn on. What you have read is kept by kint, and
lemons sign their comments with their Lemon-ID.

A lemon's comment stays readable by marj 0.5.0 and earlier, so the people you share files with
can upgrade when they like. A comment signed with a person's identity that has an id, such as
`relay` (`[identity] prefer`, which doesn't list one by default), adds an identity record to
the file, which marj 0.5.0 and earlier report as an error: they still show the threads, but
they stop telling you of new replies in that file, and `marj comments strip` refuses it. So
update everyone who shares those files first.

1. Quit every editor that runs marj: nvim, emacs and Obsidian. An editor server left running
   is the old marj, which keeps its own unread state after the new one has taken it over.
   `pgrep -fl "marj lsp"` should print nothing.
2. If you use marj's rows in lemonaid's inbox, add these lines to marj's config now, before
   you update: a lemon's comment can run the first start of the new marj as soon as it is
   installed. Rows under each lemon need lemonaid 0.174.0 or later. marj 0.5.0 ignores these
   lines.

   ```toml
   [[notifications.deliveries]]
   unread_file = "~/.local/state/marj/kint/unread.md"

   [[notifications.deliveries]]
   name = "lemonaid"
   show = "marj lemonaid-inbox show {path}"
   clear = "marj lemonaid-inbox clear {path}"
   ```

3. Update marj (`uv tool upgrade marj`, or however you installed it), which brings kint with
   it.
4. If you use lemonaid, restart the document plugin it keeps running, so it reads files the
   way the new marj writes them: `pkill -f "marj doc-plugin"`. lemonaid starts it again.
5. Start your editors.

The first time the new marj opens kint, whether for an editor or a lemon's comment, it moves
the unread replies the old marj kept: the unread ones stay unread, and those whose inbox row
you dismissed are read ([Notifications](#notifications) has the details). It lists what you
haven't read in the unread file, and marks read the inbox rows the old marj showed. With the
lines from step 2, it leaves the rows of the files it moved replies in to marj's own rows,
which replace them, and still marks the rest read. A reply that was unread when you upgraded
shows in its file's row under no lemon, since the old marj didn't record which lemon wrote it.
After the upgrade, a reply goes under the lemon that wrote it when it signed with `--self` and
lemonaid can say which lemon that is; a person's reply, or a lemon's signed by name alone,
goes in the file's row under no lemon.

To go back, quit your editors, install the earlier marj (`uv tool install marj==0.5.0`), and
if you use lemonaid, restart the document plugin. Going back loses some of what you have
read, and some of what you haven't:

- The old marj reads its own unread state again, as it left it at the upgrade, and doesn't
  see what you read meanwhile. Its inbox rows that the upgrade marked read don't come back,
  and the old marj takes a row marked read as one you dismissed, so it counts that row's
  replies as read.
- A file that gained a person's identity record meanwhile is reported as an error, as above.
- If you upgrade again, the new marj goes on from kint's state as you left it: it doesn't
  move the old marj's unread state a second time, so what the old marj recorded meanwhile
  stays behind.

## Notifications

kint tells you of comments you haven't read through deliveries. The default is one: the
unread file, `kint/unread.md` in marj's state directory, a Markdown list with a heading
for each file and a link to each comment you haven't read, newest file first:

```markdown
## plan.md

- [Peter](</Users/you/notes/plan.md:31#marj:p1a>): is this still true?
- [Peter](</Users/you/notes/plan.md:44#marj:k7q>) resolved: grams?
```

kint rewrites it whenever a file is reported and what is unread changes, and it is empty
when you have read everything. Each comment takes one line, cut short, with its text
escaped so it can't become a link, a heading or a marker. A file that is gone leaves the
list, but its comments stay unread, so they come back with it, as after a branch switch.

- **A link names the comment by its id,** after the file and the line its thread starts on
  (a resolution's names the comment it resolves). "Go to definition" with the cursor on the
  link, in the unread file the author's name, in any Markdown file, asks marj's server,
  which answers with where that comment's thread is now: `<C-]>` in nvim and `M-.` in emacs
  (`xref-find-definitions`), which need no setup. nvim and emacs then open the panel there,
  reading nothing: the cursor goes on the comment it replies to, in the panel, so one move
  down reads it, or for a thread's first comment, stays in the file at the thread's anchor.
  A comment that is gone takes you to the link's line and says so. Anything that follows
  `path:line`, such as `gF`, still lands near it. A key that follows Markdown links by
  itself, as a link plugin or script does, only opens the file, at the top, with no panel.
- **`<leader>cU` in nvim, `C-c ; U` in emacs,** opens the unread file in a new tab, or
  goes to the one already showing it. It reloads by itself whenever kint rewrites it.
  With deliveries configured, it is the first `unread_file` among them; when there is
  none, or nothing is unread yet, the key says so and opens nothing.

`[[notifications.deliveries]]` in marj's config lists the deliveries, and replaces the
default, so to keep the unread file beside another delivery, list it too. A delivery is
an `unread_file`, an absolute path (`~` is expanded), or commands: `show` runs when a
file's unread comments change, and `clear`, which is optional, once none is left. These
rows in lemonaid's inbox are what marj showed before it had deliveries: for each file, a row
under each lemon whose comments you haven't read, and one under no lemon for everyone
else's:

```toml
[[notifications.deliveries]]
unread_file = "~/.local/state/marj/kint/unread.md"

[[notifications.deliveries]]
name = "lemonaid"
show = "marj lemonaid-inbox show {path}"
clear = "marj lemonaid-inbox clear {path}"
```

- `marj lemonaid-inbox` finds a lemon by the Lemon-ID its comments are signed with, among
  the lemons running with a brief (`lemonaid lemon ls`, lemonaid 0.174.0 or later; with an
  older lemonaid every comment goes in the row under no lemon). A lemon that has ended keeps
  the row it had; one that ended before marj ever showed its row, and a comment signed by
  name alone, go in the row under no lemon. A row is shown again only when its own
  comments change, so a row you dismissed stays dismissed while another lemon's changes.
  It keeps what each row showed in marj's state directory (`lemonaid-inbox.json`), with
  each lemon's channel once found. Enter on a lemon's row (lemonaid's `editor` opener,
  with `--lemon {under}`) opens the file at the newest comment that row showed, reading
  nothing.

- kint splits a command into words as a shell would, then fills in each word's values,
  and runs it with no shell, so a comment's text can't become part of a command. The
  first word, the program, can't be a value. A command's output is ignored. The
  values are `{channel}` (`marj:|<path>`), `{summary}` (the newest unread comment,
  `Peter: is this still true?`), `{title}` (`↳ 💬 plan.md · 2 unread`), `{metadata}`
  (`{"opener": "editor", "path", "open_uri"}` as JSON, which lemonaid's `editor` opener
  reads), `{path}`, `{document_key}` (kint's key for the file) and `{count}`. A command also
  gets the file's unread comments on stdin, as a JSON list of `{message, said, link}`: the
  message, the line the unread file shows for it, and the link to the comment.
- Each delivery needs a `name` of its own, since kint records per name what it showed. A
  command that fails, or runs longer than 30 seconds and is stopped, is logged, and kint
  runs it again the next time any file is reported. After a command fails to show or clear
  a file, kint shows it again, or clears it once nothing is unread, since the command may
  have done part of it. Commands run in the editor server's background, so a slow one
  never holds up the editor; a CLI command waits for them.
- kint never asks a delivery what you dismissed. Dismissing a row in lemonaid's inbox
  doesn't read the comments: reading them in an editor does. A dismissed row comes back
  when the comments it counts change (with `marj lemonaid-inbox`, that row's own).
- You read a comment when you move onto it in an editor's comments panel, when you reply
  below it (which reads the comments above your reply in its branch), or when you resolve
  it (which reads it and the replies below it that the file held when you resolved it, so a
  reply that arrives later is still unread).
- `[notifications] enabled = false` turns kint off: nothing shows unread, and no delivery
  runs. A delivery marj can't read is reported, and the rest are kept.
- marj kept unread replies itself before kint, in `unread.db` in its state directory. The
  first time marj opens kint's store and finds that database, it moves them, once: a reply
  still unread stays unread (and isn't told again), one whose inbox row you dismissed is
  read, and one gone from its file is left behind. kint takes over a second after the
  newest comment marj had seen, so a comment written since then is new. marj marks read
  the inbox rows it showed, except, with `marj lemonaid-inbox` configured, those of the
  files it moved replies in, which that delivery updates. It logs what it moved, records
  in `last-upgraded-to` that marj's state is upgraded to 0.6.0, and never reads
  `unread.db` again. If the move fails, kint stays closed until it succeeds, so nothing is
  recorded before it: comments are still written, and marj tries again the next time it
  opens kint.

## Anchors

An anchor's id is the id of the thread's first comment. Markers and the threads section are spelled with the key `marj:` (`[marj:k7q]`, `[marj:threads]`), and marj writes no spaces inside a marker's HTML comment.

| Marker | Where | What removing it removes |
|---|---|---|
| `# [marj:k7q]`, `# [/marj:k7q]` | Python, alone on a line | its line and the line ending after it |
| `<!--[marj:k7q]-->`, `<!--[/marj:k7q]-->` | Markdown, inline | only itself |
| `<wbr><!--[marj:k7q] wbr-->` | Markdown, inline, where a comment starts a line's text (see below) | only itself, its own `<wbr>` included |
| `<!--[marj:k7q]:-->`, `<!--[/marj:k7q]:-->` | Markdown, alone on a line | its line and the line ending after it |
| `<!--[marj:k7q]-->`, `<!--[/marj:k7q]-->` | HTML, anywhere | only itself |

marj reads a marker with spaces or tabs inside its HTML comment (`<!-- [marj:k7q] -->`), so a hand-written one works. It also reads the key `lma:`, which pith and marj wrote before (`<!-- [lma:SleepRib] -->`, `[lma:threads]`), until `marj migrate` has rewritten those files (see "Ids").

A marker with no closing marker is a point anchor.

```python
def f():
    # [marj:k7q]
    results = executor.map(work, items)
    # [/marj:k7q]
    return results
```

- A marker's *carrier* is what removing it removes, and its spelling alone decides it, as
  the table says, so editing the text around a marker never changes it. A marker spelled
  for its own line that has other text beside it carries only itself; one on the body's
  last line, which has no line ending, carries just the line. The anchored text runs from
  the end of the opening carrier to the start of the closing one.
- In Markdown, a comment doesn't change how the document renders. CommonMark reads a
  line whose text starts with `<!--` as an HTML block rather than Markdown, even a
  list item's or a block quote's text, or a line in the middle of a paragraph, which
  it then ends. So marj writes an opening marker after the line's block syntax,
  next to the text: after a heading's `#`s and inside a table row's first cell as is,
  and after a list item's or block quote's markers, or at a paragraph line's start,
  with an empty `<wbr>` in front, spelled `<wbr><!--[marj:X] wbr-->`. `<wbr>` is a
  workaround: an HTML word-break opportunity, which renders nothing, so the line no
  longer starts with `<!--`; it belongs to the marker, which says so with ` wbr`, and
  goes when the marker does; a `<wbr>` anyone else wrote is left alone. A closing
  marker goes before a heading's closing `#`s, a trailing backslash or a table row's
  last `|`. A comment is refused where no marker can be invisible: in YAML
  frontmatter, on a table's delimiter row or an empty heading, or starting on a
  thematic break or a setext underline (one that ends on either gets its closing
  marker on a line of its own after it). Whatever the rules place, marj renders
  the document with and without the markers (CommonMark with tables, through markdown-
  it-py) and refuses the comment if the HTML differs, as on a link reference
  definition.
- In HTML, a browser hides a comment wherever it sits, so a marker never changes how a
  page renders, and marj writes it inline at the selection's ends, trimmed of whitespace.
  HTML needs no `<wbr>` and no marker spelled for its own line: it isn't read line by
  line, and a comment at a line's start is still a comment. A selection that starts or
  ends inside a tag (its attributes included), inside another HTML comment, inside an
  element whose content a browser reads as text (`<script>`, `<style>`, `<textarea>`,
  `<title>`, `<noscript>`, `<xmp>`, `<iframe>`, `<noembed>`, `<noframes>`, `<plaintext>`),
  or inside inline SVG or MathML (`<svg>`, `<math>`), which a browser parses by other rules
  (marj reads the HTML inside their `<foreignObject>`, `<desc>`, `<title>` and MathML text
  elements as HTML, to find where they end),
  grows to cover the tag, the comment or the whole element, and a point there goes before
  it; markers there are text, not markers. A script ends where a browser ends it, through
  `<!--<script>` stretches that a `</script>` doesn't close, and a `/>` closes only an
  SVG or MathML tag, as in a browser. A `<noscript>` ends at the later of where a browser
  that runs scripts ends it and where one that doesn't does; when the two read the page
  differently after that, as when a textarea one of them opens runs past the other's
  end, the noscript counts as never closed, as does a `<plaintext>`.
  `<pre>` and `<code>` are not among them: a comment inside them is still a comment and
  shows nothing, so a comment can be on part of a line of code. A marker never goes right
  after a `<pre>` tag, before the line feed a browser drops there, however it is written
  (`&#10;` and `&NewLine;` too), nor before a byte order mark. A page with a tag, a
  comment or such an element that is never closed is refused until it is closed. As for Markdown, marj compares what a reader sees of the
  page with and without the markers, and refuses the comment if it differs. A browser
  may draw a few letters after a marker a fraction of a pixel apart, as it does after an
  empty `<span>`. — [code](../src/marj/comments/kinds/html.py)
- marj writes inline Markdown markers around the selected text, trimmed of
  whitespace at its ends. It writes the own-line spelling around a fenced block,
  indented like the fence so a fence inside a list item stays inside it, and on a line
  that holds only markers, where an inline marker would change what the others remove.
  It never writes inside an existing marker or between a CR and its LF.
- A Python point anchor covers the line below it. A Markdown or HTML point anchor is a
  position.
- Ranges may nest or overlap.
- Markers inside Python strings and Markdown code (code spans, and fenced and indented
  code blocks wherever a CommonMark parser finds them, in lists and quotes too) are
  text, not markers. A Python marker is a whole line in the file as written, so a comment after a
  string's closing quotes is code. A selection that starts or ends inside code grows to
  cover it. Around a fenced block, each marker takes a line of its own, so the fence
  still starts its line, and a point at or inside a fence goes on its own line before
  it. A closing fence may be longer than the opening one.
- A Python marker never goes inside a string that spans lines or after a backslash
  continuation: the range grows a line at a time until it is outside both. It can't go
  above a shebang or an encoding line, which Python reads by position.
- A Python file with a string that is never closed, which is common while typing, can't
  be commented on or stripped until the string is closed. Its threads are still read,
  and the open string is reported as an error.
- Inserted markers and records use the file's line ending. marj doesn't write to a
  file that ends lines with a bare CR.
- Before it returns an edit, marj parses the result and refuses the edit unless it
  reads back exactly what it added: the new comment once, its anchor, every marker and
  anchor that was there before, and no new errors. It also refuses an id the file
  already uses.

## Ids

- marj writes an id as three lowercase letters and digits (`k7q`, `3fa`), unique in its
  file: it picks one at random that no comment or marker in the file uses, in any case.
  A file that holds every three-character id gets four. Every command and record names
  the file with the id, so a short id is enough; in prose, cite a thread with its file
  ("thread k7q in design.md"), since a search for `k7q` alone finds other files' threads.
- marj never picks an id on its list of forbidden ids,
  [`forbidden_ids.txt`](../src/marj/comments/forbidden_ids.txt): three-letter words we
  don't want in a file, and their spellings with digits.
- marj reads any id that matches `[A-Za-z0-9][\w-]*`, so ids pith wrote (`SleepRib`) and
  hand-written ones work. `threads` is reserved.
- Comments made apart: when a change to an open document (a sync, say) leaves two
  different comments with one id, the editor server keeps the id for the one with the
  earlier `at` (the first in the file, when they tie) and gives the other a new id, in
  its records (every copy), its markers, and the replies and resolutions that name it,
  as an edit to the buffer, which the editor saves as it saves the buffer; nothing is
  asked of the person. Records and markers don't say whose is whose, so the server goes
  by the document's text as it last was with every id its own: the comment it held
  there is ours (matched by id, author, time and parent, so an edited body still
  matches), and so are the replies and resolutions it held that name the id. Two anchors
  with one id have the same markers, so only where ours stood tells them apart: the
  server takes the body with every marker taken out, which the change must have left as
  it was, and ours is the one anchor whose markers stand where ours stood in it. A sync
  that also changed the body's text leaves an anchored collision as it is. One case it
  can't see: a sync that moves our anchor and puts theirs exactly where ours stood looks
  like a plain append, so the anchors are assigned by the old place. The rest came with
  the other comment.
  The new id comes from the renamed comment's record, so two servers that repair the
  same text write the same id. The server leaves the id shared, and its error showing,
  when that can't settle it: a document that opened with the id shared, more than two
  different comments, a record it held with the id that now differs in author, time or
  parent, markers that could pair more than one way, a body whose text changed while both
  comments have anchors, or a
  repair that wouldn't leave fewer errors. Ids are matched exactly, in
  their case. — [code](../src/marj/comments/edits/repair.py)
- `marj migrate <paths>` rewrites files pith or an earlier marj wrote: every marker in
  today's spelling, every id that isn't three or more lowercase letters and digits
  replaced by a new one (in its record, the records that name it, and its markers), the
  threads header as `[marj:threads]`, and every record in today's version. It walks
  directories (but not hidden ones, `node_modules` or `__pycache__`), skips a file an
  editor holds with unsaved changes, and with `--dry-run` only names the files it would
  change. A comment that gets a new id was written before kint, so it counts as read. Markers inside code stay as written. Ids in inbox rows lemonaid showed
  before, and in notes that cite a thread, keep the old id.

## The threads section

```python
# [marj:threads]
# {"id": "k7q", "author": "Sam Lee", "at": "2026-11-19T19:40:00Z", "body": "why not `yield_results`?"}
# {"id": "3fa", "re": "k7q", "span": [8, 22], "author": "BraveFig (Author)", "at": "2026-11-19T19:41:12Z", "body": "it fails fast"}
# {"resolves": "3fa", "author": "Sam Lee", "at": "2026-11-19T19:50:30Z"}
```

```markdown
<!-- [marj:threads]
{"id": "k7q", "author": "Sam Lee", "at": "2026-11-19T19:40:00Z", "body": "..."}
-->
```

In Python and Markdown the header is a whole line at column 0, exactly as shown, so an
indented or quoted example is text; HTML's may also start partway through a line (below).
In Python the section starts at the header and runs to the end of the file; in
Markdown and HTML it is one HTML comment at the end of the file. In Python and Markdown,
the one line ending before the header belongs to the section, since marj always writes one
there. In Markdown and HTML we
write `>` as
`\u003e` inside it so a body can't close the comment.

In HTML, marj writes the section right after the page's last character, `</html>` when the
file has one, with every line ending inside the comment, since a browser reads text after
`</html>` into the body (where it would make `body:empty` false, say):

```html
</html><!--[marj:threads]
{"id": "k7q", "author": "Sam Lee", "at": "2026-11-19T19:40:00Z", "body": "..."}
-->
```

Its header may start partway through a line, and no line ending before it is the
section's; a line ending after its `-->`, which an editor may add on save, is. marj still
reads a section in Markdown's spelling in an HTML file. A header inside a tag, a comment
or a text element is text.

Each record names its `kind`:

| Record | Fields |
|---|---|
| Comment | `"kind": "comment"`, `id`, `author`, `at` (ISO 8601, with a UTC offset of zero), `body` (Markdown), and `"by": "lemon"` on a comment `marj comments` wrote; a comment without it is a person's. A comment signed with an identity that has an id also has `who`, the identity's key ([README](../README.md#configuring)). A comment that mentions people has `mentions`, the identity key each handle in its body names: `{"caleb.gregory": "relay:u123"}`, without the `@`. marj ignores an entry whose handle is empty or has a space in it, or whose value isn't an identity's key, and a handle that names two people when capitalized two ways; the others still count |
| Reply | a comment with `re`, the id of the comment it answers, and optionally `span`: `[start, end]`, a range of characters in that comment's body |
| Resolution | `"kind": "resolution"`, `resolves`, `author`, `at`, `"by": "lemon"` on one `marj comments` wrote, and `who` when its signer's identity has an id, as on a comment |
| Identity | `"kind": "identity"`, `key` (`<source>:<id>`, such as `relay:…`), `name`, `at`, and `email` when the provider gave one: what an identity provider says of whoever a comment's `who` names |

```python
# {"kind": "identity", "key": "relay:u123", "name": "Sam Lee", "email": "sam@example.com", "at": "2026-11-19T19:40:00Z"}
# {"kind": "comment", "id": "k7q", "author": "Sam Lee", "who": "relay:u123", "at": "2026-11-19T19:40:00Z", "body": "why not `yield_results`?"}
```

- marj writes an identity record before the first comment that names it, and again
  whenever the file has none for its key or the one it has gives another name or email,
  except for a lemon (`lemonaid:<Lemon-ID>`), whose name is the comment's `author` and which
  has no email, so marj 0.5.0 and earlier, which take an identity record for an error, read
  a lemon's comments. Of
  several records for one key, the one with the latest `at` counts. Deleting a comment
  also removes the identity records no remaining comment or resolution names, as its signer or in
  `mentions`, except in a
  file holding records a later marj wrote (below), which may name one. Another copy of the
  file may hold a new comment that names one, so a `who` with no identity record isn't an
  error: the key still says who signed, and the signer's next comment writes the record
  again.
- Records have versions ([`record_versions`](../src/marj/comments/record_versions.py)). A
  record names its version in `v`, except in version 2, today's: a record with no `v` is
  version 2 when it has a `kind`, and version 1, which an earlier marj wrote, when it
  doesn't; version 1 tells a resolution from a comment by `resolves`. marj reads every
  record in today's version, through one step per version, and `marj migrate` rewrites
  older ones in it. It skips a record whose kind it doesn't know, or whose version is
  later than its own, since a later marj wrote it: it isn't an error, `strip` removes it
  with the section, and no other edit changes it. Deleting the last comment leaves the
  section when it holds such a record, and `migrate` and the repair of shared ids change
  no id in such a file, since the record may name one. For the same reason a new comment's
  id avoids every id it may use, and deleting a comment such a record may name, or one
  above it in its thread, is refused. marj reads the ids a record it skips may use from
  its string values, at any depth, that are whole ids, leaving out its top-level `kind`.
  So a later kind of record must write each comment id it uses or names as a string value
  of its own (`"re": "k7q"`), not as an object's key (`{"k7q": 2}`) or inside a longer
  string, for this marj to protect it.

- A comment without `re` starts a thread, and its anchor has its id. A thread whose anchor
  is gone is an *orphan*.
- A resolution closes the comment it names and every reply below it.
- Readers keep fields they don't know.
- Records are only appended, except by `strip` and by deleting a comment, which only the
  editor offers (see below). A body never changes once written, so a `span` stays valid.
- Removing every marker and the section, which `strip` does, gives back the file as it
  was before any comment, with one exception: a comment on a last line that has no line
  ending leaves one there. Empty lines just above the section go with it, since a
  formatter may add some (ruff wants two before a top-level comment after a function). `strip` removes only markers whose id is a thread's first
  comment in the file, so a marker-shaped example stays even where the reader takes it
  for a marker. It refuses an id with two opening or two closing markers, or a closing
  marker before its opening one, since one may be an example, and it refuses a Python file with a string that is never
  closed, a Markdown section with no closing `-->`, and a section with a line that isn't
  a record, since it can't tell what is safe to remove.

## Reading threads

- Threads come in the order their anchors appear, orphans last. Replies form a tree, each
  comment's replies in the order they were written.
- A comment *waits on* a name when it is a leaf, it is not in a resolved branch, someone
  else wrote it, and it is meant for that name: a person's comment and a comment that
  starts a thread are meant for everyone, and a lemon's reply only for the author of the
  comment it answers. So two lemons answering one person don't wake each other, and a
  reviewer lemon's new thread still reaches the author lemon. A comment whose replies
  were all resolved still counts as answered.
- A duplicate id, a `re` or `resolves` that names no comment, an anchor with no comment,
  a time that isn't UTC, and a line that isn't JSON are errors. marj reports them and
  never rewrites the file to fix them. Threads leave out a comment whose id an earlier
  record used, and any comment in a cycle of replies.

## Reading and writing comments from a shell

`marj comments` reads and writes the threads, so nobody writes the JSON by hand. It
makes each comment's id and timestamp, keeps the file's line endings, and replaces the
file in one step. A write the model refuses leaves the file as it was and exits 2.

```sh
marj comments list <path> [--unanswered (--self | --me <name>)] [--resolved]
marj comments list <path | -> --json
marj comments add <path> --lines <a>[-<b>] [--quote <text>] (--self | --as <name>) <body | ->
marj comments reply <path> --re <id> [--after <id>] (--self | --as <name>) <body | ->
marj comments resolve <path> <id> (--self | --as <name>)
marj comments strip <path>
```

- `list` prints each thread's anchored lines and its comments as a tree, and leaves
  resolved branches out unless `--resolved`. With `--unanswered`, it prints only the
  threads with a comment waiting on `--me`, and marks those comments `UNANSWERED`. It
  prints format errors to stderr and exits 1 when there are any.
- `list --json` prints, for a program that shows comments, the file's text without its
  markers or threads section, its comments and resolutions as messages (the shape
  notifications read: `key`, `kind`, `thread`, `author` with the `identity` and `email`
  its identity record gives, `by_lemon`, `at`, `body`, `resolved`, and for a comment that
  mentions people `mentions`, a list of their identity keys), and beside them each
  thread's place: its anchor as UTF-8 byte offsets into that text, or null for an orphan,
  and its comments' keys in tree order with `re`, `span` and depth
  ([`messages`](../src/marj/comments/messages.py)). It shows no marker or section text
  even where `strip` would refuse the file. With `-` as the path, it reads lines of
  `{"path": ..., "text": ...}` from stdin and answers each with one line, so a host that
  holds a note's text in memory reads many notes with one process.
- `add` and `reply` print the new comment's id. A body of `-` is read from stdin. The
  comments they write are marked as a lemon's (`"by": "lemon"`).
- `--self` signs with the signature the calling lemon's own doc waiter counts as its own
  for that file, which `lemonaid watch doc --signature` prints. With `list
  --unanswered`, it counts that signature as yours. A lemon that signs with it can't
  drift from the name its own waiter matches.
- `add`, `reply` and `resolve --self` also record which lemon wrote it: `who` is
  `lemonaid:<Lemon-ID>`, the id `lemonaid brief id --self --json` gives, with no identity
  record (above). marj asks lemonaid on each call, and
  a lemon's identity is never one of yours: an editor can't give marj an identity from
  `lemonaid`. Before it writes, marj adds the Lemon-ID to the lemons that have signed on
  this machine (`my-lemons` in marj's state directory), which are your own lemons (see
  kint's rule below). A lemon with no Lemon-ID signs with its name alone, as `--as`
  always does, and so does one whose Lemon-ID lemonaid can't give at that moment: the
  comment is written either way. An editor server that an older marj started ignores the
  Lemon-ID, so a comment it writes to an unsaved buffer has the name alone until you restart
  the editor.
- An `@handle` in the body of an `add` or a `reply` mentions the person it names, as in an
  editor ([below](#the-editor-server)). One that mentions nobody stays plain text, and the
  command says why on stderr and still succeeds. With `[mentions] by_lemons = false` in
  marj's config, no lemon's comment on this machine mentions anyone.
- `reply` to a comment that already has replies needs `--after`, the id of its newest
  reply you have read, and refuses while a newer one exists, printing the comment and the
  replies you haven't read; a first reply needs nothing. Two replies to one comment are
  fine once the second writer has seen the first. The check runs on the text the reply is
  written into, under the writers' lock and through the editor server alike.
- `add --quote` anchors on that text within `--lines`, where it must appear once. Only
  Markdown and HTML can anchor part of a line; in Python an anchor covers whole lines.
- Every comment command that writes a file (`add`, `reply`, `resolve`, `strip`) reports
  what the file holds now to kint, while it holds the file's lock, so a strip can't come
  between the two; a write sent to an editor's buffer is reported by that editor's server.
  Outside the vault nothing else watches a file for you, so this is how you hear of a
  lemon's reply with the file closed. When kint can't be told, the comment is still
  written and the command says so.
- kint records each comment it is shown once, by its id and time (so a new comment that
  reuses a stripped one's id is new), and decides then whether it concerns you: any comment
  by someone else, a lemon included, in a thread you started or wrote in, resolved or not,
  and any resolution of such a thread; and, in any thread, any comment by one of your own
  lemons, and any by someone else whose `mentions` holds the key of an identity of yours. A comment written before kint was turned on never
  concerns you. A comment is yours when it records an `identity` from a provider you have one
  from and the ids match, so two
  people with one name stay apart and a rename keeps a thread yours; otherwise, as for
  comments written before identities, when its `author` is one of your names.
- kint counts from the text it is given, so a comment stripped or deleted leaves its
  deliveries ([Notifications](#notifications)) when the file is next reported, and comes
  back with it if it comes back. With lemonaid's rows configured, Enter on a row runs the
  `[inbox.openers]` `editor` command
  ([inbox-items.md](https://github.com/petergaultney/lemonaid/blob/main/docs/inbox-items.md)).
- The editor server reports an open document whenever its comments change, and
  `marj.scan` reports a file no editor has open, for a client that sees files change on
  disk, as the Obsidian plugin does for its vault. A file whose threads can't be read whole
  is left for later. Reports wait their turn behind deliveries, which can be slow, and a
  later report of a file replaces one still waiting.
- A write follows a symlink and changes the file it names, whose extension decides its
  kind. If the file changes while a command computes, whether an editor saved it or
  another command wrote it, `reply`, `resolve` and `strip` start again from the new text,
  up to three times, and `add` refuses, since its line numbers may name other code by
  then. A save that lands in the instant between the last check and the replace is still
  lost from the file; the editor holds it unsaved.
- marj's own writers of one file take turns, so two commands never lose each other's
  comment. A command that waits more than five seconds for its turn, such as behind a
  suspended one, refuses and asks you to try again.
- `--lines` counts lines from 1, and the empty line after a file's last line ending is
  not one.
- `--as` and `--me` take the signature a lemon uses in Relay and on GitHub,
  `SleepRib (Author)`. `--me` also counts the spaced spelling, `Sleep Rib (Author)`.
- When an editor running `marj lsp` has the file open and its buffer has unsaved
  changes, a write goes to that buffer instead of the file, and reaches the file when
  you save. A buffer without unsaved changes is left to the editor to reload, and writes
  made before it reloads go to the file too. `list` reads a buffer with unsaved changes,
  so it shows unsaved comments and replies. A write refuses while the buffer and the file
  have both changed since they last matched, until you save or reload, and `add` refuses
  if the buffer changes between the command reading it and the server writing to it. The
  server learns of your typing a moment after you type, so a write in that moment can
  still go to the file; the editor then asks which version to keep.

## The editor server: `marj lsp`

An editor starts `marj lsp` over stdio for its Python, Markdown and HTML buffers. The server uses full document sync and reparses each
buffer on every change, so it sees what you type before you save. It sends:

- A diagnostic at each anchor, a hint with the author and first line of the thread's
  first comment and its reply count, and an error at each format error.
- `marj/threads`, a notification with `uri`, `version`, `threads` and `unread`, on open
  and whenever the buffer's comments, resolutions or set of anchors change, when a client
  asks with `marj.refresh`, and when what is unread changes, as after `marj.seen`, a
  resolve, or a reply you wrote. While it has documents open, the server asks kint each
  second whether anyone else changed it, as when you read a comment in another editor or
  in Obsidian, and sends the threads again where what is unread changed. `unread` is the
  ids of the comments to show unread, which is kint's answer for this text: a resolution
  shows as the comment it resolves, and with `[notifications] enabled = false` it is empty. While the text can't be read whole, it is what the
  last notification carried. A comment is unread exactly when the latest notification
  lists it, except one the client has just reported read, which it keeps unmarked until a
  notification no longer lists it. `unread_resolutions` holds a `{resolves, author, by}`
  for each unread resolution, so a client can say who resolved what: nvim and emacs
  announce `Peter resolved: <the comment's first line>`, a comment new to the buffer as a
  reply even when it was resolved too, and several at once as `N new comments`, or `N new`
  when a resolution is among them. An edit that only moves text sends nothing, so a client
  tracks each anchor from where the last notification put it. Each thread has an `anchor`
  range, or `null` for an orphan, and its `comments` in tree order, each with `id`, `re`,
  `span`, `author`, `by` (`lemon` or `person`), `at`, `body`, `resolved`, its `depth`
  below the first comment and the `level` to indent it by, and `markers`, the ranges of
  its own markers, each the `range`
  of what removing it removes and that `text`, for a client that hides them.
  `level` grows only where a thread branches: it is 0 for the first comment, the parent's
  level for an only reply, and the parent's level plus one for each reply of a comment with
  several, resolved replies included. So a thread reads as one flat conversation until it
  branches, the same in every client. `branch_ends` are the ids of the comments a
  reply to the conversation there could answer without starting a branch: those at or below
  it that have no reply, newest first, passing over a resolved exchange below an open
  comment. `config` holds the settings from marj's config that
  clients follow, unless their own settings say otherwise: `{reply_to, autosave_on_comment}`,
  the first `branch` or `cursor`, the second a boolean ([README](../README.md#configuring)).

Clients write comments through `workspace/executeCommand`, each with one object argument,
and the server answers with `workspace/applyEdit`:

| Command | Argument | Returns |
|---|---|---|
| `marj.comment` | `{uri, range, body}` | `{id}` |
| `marj.reply` | `{uri, re, body, span?, quote?}` | `{id}` |
| `marj.resolve` | `{uri, id}` | `{}` |
| `marj.delete` | `{uri, id}` | `{}` |
| `marj.reanchor` | `{uri, id, range}` | `{}` |
| `marj.identities` | `{source, identities}`, `identities` a list of `{id, name, handle?, email?}` | `{kept, skipped}`; keeps everyone a provider has, for mentions (see below) |
| `marj.people` | `{uri, before, after?}`, the text on either side of the cursor in a comment being written | `{typed, people}`, `people` a list of `{handle, name, shared}`: whom to offer (see below) |
| `marj.refresh` | `{uri}` | `{}`; sends `marj/threads` again |
| `marj.seen` | `{uri, ids}` | `{}`; marks these comments, and the resolutions of them, read, then reports the document to kint, which updates its deliveries |
| `marj.scan` | `{uri}` | `{}`; checks a file no editor has open for comments that arrived (see above); an open document is checked as it changes |

`delete` removes a comment, every reply below it and their resolutions, and for a
thread's first comment its markers too; with the file's last comment, the section goes
as well. `reanchor` moves a thread's markers to the range. Both are the editor's alone:
the socket `marj comments` writes through refuses them, so a lemon can't delete a
comment or move a thread.

A command the server declines fails with LSP's `RequestFailed` (-32803), the reason as
its message, and `data.reason` set for the two a client can act on: `diverged`, the file
changed on disk since the buffer last matched it and no edit went out (reload an
unmodified buffer, then send again; after an edit went out, the reason is null, since a
resend could write the comment twice), and `moved`, the buffer changed while the server
wrote a comment (choose the text again).

A reply's `quote` is the text its `span` covered when you chose it; the server refuses
the reply (`moved`) when the comment no longer says that.

These comments are signed with the first identity marj has in the order for the file
(the most specific `[[identity.roots]]` entry that holds it, else `[identity] prefer`;
[README](../README.md#configuring)): by default `author` from marj's config, else your login
name. A client may give an identity when it starts the server, as
`initializationOptions.identity`, `{source, id, name, email?}` (the Obsidian plugin gives
`relay`); marj keeps it in its state directory (`identities/<source>.json`) for every editor
on the machine, and signs with it when the order lists its source. Listed or not, it counts
as you: a comment that carries its key is yours, and a mention of it is for you.

A client that knows a provider's people gives them with `marj.identities`: once when it
starts, and again when the list changes. No client does yet; the Obsidian plugin is to
give the people in your Relay. marj keeps the list in its state directory
(`identities/<source>.everyone.json`, which only you can read, since it holds names and
emails) in place of the one before, so every editor and `marj comments` can use it with
that client closed. marj skips an entry with no `id` or `name`. It refuses a list in
which nobody has a usable handle, an empty one included, or one that gives an `id` two
different sets of details, and keeps the last one: a client that misread its provider
mustn't wipe it. Send two people who share a handle both with it, so marj can say that
the handle is ambiguous. A handle is made of letters, digits and `.` `_` `-` `+` `'`,
with at least one letter or digit, and doesn't end in a `.`; an entry with no handle, or
one that breaks this, is kept but can't be mentioned.

When you write a comment or a reply, marj looks up each `@handle` in its body, outside
code, among the people of the sources the file's identity order lists, and writes whom
it names in the comment's `mentions`. The file gets an identity record for someone it
has none for, without their email. It looks for exactly the handle you wrote, whatever
its letters' case; only if nobody has it does it try without a `.`, `-` or `'` at the
end, and then without a possessive `'s`, so `@sam.` and `@sam's` mention `sam`, and
`@sam_` never does. A handle that names nobody, or two people, stays plain text, and the
server says so with `window/showMessage` once the comment is written. In a file whose
order lists only `config` and `system`, no one can be mentioned, and marj says so only
of a handle that a source it was given knows, since an `@` in a comment on code is often
a decorator.

A client offers people while you write a comment with `marj.people`, which it can ask after
each change that follows an `@`. The server says whether a handle is being typed there: not
before its first letter or digit, so a bare `@` offers nobody, nor where an `@handle` wouldn't
mention anyone, as in code. It offers people of the file's sources whose handle, or a word of
it or of their name, starts with what was typed, best first and at most 50, so the client
doesn't filter them again. The handle picked replaces `typed`, the end of `before`. `shared`
marks a handle that two people have, which mentions neither. The file needn't be open.

The server also listens on a socket in marj's state directory (`lsp/<pid>.sock`, with a
record beside it), through which `marj comments` writes to an unsaved buffer and a
lemon reaches your editor:

```sh
marj editor open <path> [--line <n> | --comment <id>] [--lemon <channel>] [--focus]
marj editor notify <message>
```

`open` shows a file in an editor with `window/showDocument`: in an editor that already has the file open, in any buffer, wherever it is, else in a new editor beside the lemon. A second nvim on the file would stop at the swap-file prompt, and two buffers on one file can overwrite each other's changes. The server knows only the Python, Markdown and HTML files the editor gave it, so for any other file it asks the editor (`marj/holds`, a request with `{uri}` answered `{holds}`). Every editor is asked at once, so a stalled one holds up the rest for at most a second; one that doesn't say in time, or whose server can't get an answer from it, is asked last. When several have the file open, the one in the caller's terminal workspace comes first, then the newest.

The lemon is the one `--lemon` names, as the inbox opener does with the row's lemon (`{under}`), and with no line asked for it opens at the newest comment that lemon's row last showed (`marj lemonaid-inbox`), reading nothing; without it, or with an empty `--lemon` (a row drawn under no lemon), the lemon still running whose reply in the file you haven't read is newest, found by the Lemon-ID the reply is signed with, else the caller when a lemon runs the command. With no line asked for, it opens at the newest reply by a lemon that you haven't read, in an editor's buffer when one has the file open. When lemonaid can't open an editor beside the lemon, `open` exits 1, and the inbox falls back to the row's URI. With no lemon at all, as when you run the command in a shell, `open` asks the servers whose workspace holds the path, then the one in your own terminal workspace; with none answering, it prints why and exits 1.

A new editor is `$EDITOR` (else nvim), started with `+<line>` before the file, as vi and emacs take it, in a new window or tab beside the lemon (`lemonaid lemon open-beside`; see [open-beside.md](https://github.com/petergaultney/lemonaid/blob/main/docs/open-beside.md)). It closes when you quit the editor. Only nvim and emacs (`emacs` or `emacsclient`) have a marj client, so marj warns that any other editor opens the file without its comments. The program is found on `PATH` first, so a missing one fails here and the inbox falls back to the row's URI.

`--comment` opens the file at that comment as following a link to it does ([Notifications](#notifications)): the panel opens with its cursor one step before the comment, reading nothing. Without `--line` or `--comment`, it opens the same way at the comment the lemon's inbox row last showed, or else at the latest reply you haven't read, from the lemon `--lemon` names or else from any lemon, if there is one; with `--line`, or with no such comment, the file opens at the line and the panel stays as it is. That reply counts even when its lemon has ended, since you still haven't read it. A new editor is given only the line, so once it has started, `open` leaves a small process behind that waits up to 10 seconds for a server started since the launch to hold the file, and then reveals the comment there as in a running editor. It never takes an editor that was already running for the new one, so `emacsclient` joining an emacs whose marj server already runs gets the line only. It gives up, leaving the line only, when the editor takes longer than that, and when more than one new editor holds the file, as when two opens of it start editors at once, since nothing says which editor is its own; and while another new editor's server hasn't answered, it waits. An editor can run several marj servers, as nvim does for its cwd and for each file's root; each says it holds what the editor holds, and `open` counts them as one editor, by the editor's process each server records, and goes to the one that has the file open. When another open's editor holds the file first, and alone, it can still take the comment. Without `--focus` the cursor stays where it is; with it, lemonaid also brings the editor's pane forward (`lemonaid go --pane`), from a pane of the same tmux server or WezTerm instance. A terminal workspace is a tmux session or a WezTerm workspace (`marj.location`); cmux has none, so there the caller's terminal workspace doesn't count. `notify` shows a message, and with no server prints why and exits 1.

## The nvim client

marj ships an nvim client beside the server, as a plugin directory that
`marj editor nvim-path` prints. It needs nvim 0.12. Put the directory on
`'runtimepath'`, set it up, and enable the server:

```lua
vim.opt.rtp:append(vim.trim(vim.fn.system({ "marj", "editor", "nvim-path" })))
require("marj").setup({
  -- these are the defaults
  keys = {
    comment = "<leader>cc", resolve = "<leader>cr", thread = "<leader>ct", panel = "<leader>cp",
    delete = "<leader>cx", move = "<leader>cm", autosave = "<leader>cw", unread = "<leader>cu",
    next_unread = "]u", prev_unread = "[u", reply_other = "<leader>cC", unread_file = "<leader>cU",
  },
  -- "branch" or "cursor": what the comment key answers in the panel, over `reply_to` in
  -- marj's config.toml, which nil follows
  reply_to = nil,
  -- true or false: whether to save the file after each comment, over `autosave_on_comment`
  -- in marj's config.toml, which nil follows
  autosave = nil,
  -- true in a buffer without threads leaves the comment and panel keys to the
  -- buffer's own mappings, such as another comment plugin's in a vault doc
  yield_to = function(buf) return false end,
})
vim.lsp.enable("marj")
require("marj").start_server() -- so `marj editor open` reaches nvim before a file is open
```

`vim.fn.system` waits for Python to start; to keep startup fast, ask with
`vim.system` and set up in its callback, as enabling after startup attaches the
server to the buffers already open.

- **Threads.** The client lights up the text each thread is about, puts the first
  line of its first comment after it (on a line of its own below when the line would
  wrap), and hides the markers. `:MarjMarkers` shows them again. When a hidden marker is
  no longer where the last notification put it, as after moving one by hand, or the
  notification described an older version of the buffer, the client asks for the
  threads again, at most once per version of the buffer. A Markdown window hides markers only while its `'conceallevel'` is
  above 0, so a renderer that raises it while it draws decides when.
- **Comment.** `<leader>cc` on code opens a small window to write a comment on the
  line or the selection; `:w` sends it and `q` keeps it as a draft. In the panel, the
  same key replies to the latest comment in the cursor's branch, so a back-and-forth stays
  one conversation. When several branches are open below the cursor's comment, it asks which
  one to answer, newest first, or that comment itself. `<leader>cC` in the panel replies to the comment under the cursor,
  which starts a branch when it has a reply already. With a selection, either key replies to
  the comment selected in, about that part. `reply_to = "cursor"`, in marj's config or in
  `setup`, swaps what the two keys do without one. A resolved exchange is over, so a reply
  from above it passes it over; when every reply to a comment is resolved, the reply answers
  that comment, and starts a branch beside the resolved one, so that it shows.
- **Mention.** In the comment window, typing a character after an `@` opens nvim's own
  completion menu with the people the file may mention: `<C-n>` and `<C-p>` move through it,
  and `<C-y>`, or typing on, takes the one you are on. Nothing is chosen until you choose it,
  so Enter is still a new line.
- **Read.** `<leader>cp` opens the panel, every thread of the buffer beside it;
  moving through it lights up each thread's text, and `Enter` jumps there. A thread reads
  as a flat list of comments until one has several replies; each of those starts a branch,
  with lines beside it that start at the comment they answer (`├`, `│`, `└`, in `MarjBranch`). A reply about part of a comment
  starts with that part, `on "…":`.
  `<leader>ct` on a thread's anchor moves you to that thread in the panel, onto its
  first unread comment if it has one, opening the panel if it is closed.
- **Resolve.** `<leader>cr` resolves the thread under the cursor, or in the panel, the
  comment under the cursor and its replies.
- **Delete.** `<leader>cx` deletes the thread under the cursor, or in the panel, the
  comment under the cursor and its replies, after asking.
- **Move.** `<leader>cm` with a selection moves a thread's anchor to it, asking which
  thread when the file has several.
- **Replies.** A comment is unread when the server says so (`unread` in `marj/threads`,
  from kint), such as someone else's reply in a thread you wrote in, until you read it
  in the panel: moving the cursor onto it there reads it, and nothing in the file does.
  The client drops its mark at once and keeps it off until the server agrees, and with
  `[notifications] enabled = false` nothing is unread. Its thread's sign shows `●` by the anchor, and in the panel the dot is beside
  each unread comment. A line at the bottom says what arrived and how many comments in
  the file you haven't read, with `marj` yellow while any are, and counts down as you
  read. In the panel, `]u` and `[u` jump to the next or previous unread comment and
  read it; in the file, they jump to the next or previous thread with one.
  `<leader>cu` shows only threads with unread comments in the panel, opening it if it
  is closed, for every buffer until you press it again; a thread you read meanwhile
  stays until you turn the filter off. A reply under a resolved comment is unread too:
  the panel shows the resolved comments around it while you read it. A reply written
  while the file was closed is unread when the file opens; each one you read leaves the
  unread file, and any other delivery, when the file is next reported. `<leader>cU` opens
  the unread file, and `<C-]>` on a line's link, the author's name, opens the panel at
  that comment ([Notifications](#notifications)).
- **Saving.** The client can save the file once the server confirms a comment, reply,
  resolve, delete or move, so a lemon hears of it at once. It is off by default, so a batch
  of comments goes out on one `:w`. `autosave_on_comment = true` in marj's config turns it on
  for every editor, and `autosave` in `setup`, `true` or `false`, wins over that. `<leader>cw`
  turns it on or off in every buffer until you quit nvim, whatever the settings say. A failed
  save is reported and the comment stays in the buffer.
- **Drafts.** The client saves what you write as you type, in nvim's state
  directory, and deletes it once the server confirms the comment. A refusal, a closed
  window or nvim exiting keeps it, the comment key offers it again on the same file (a
  reply's, when you reply to the same comment, as `<leader>cC` on it does),
  and `:MarjDrafts` lists what is left.
- **A lemon's writes.** The client watches each file the server has open, and reloads
  a buffer without unsaved changes when a lemon writes its file. When the server
  refuses a command because the file changed before nvim noticed (`diverged`), the
  client reloads an unmodified buffer and sends it once more. A comment checks first
  that the text you chose is still there, and asks you to choose it again if not,
  keeping your draft.
- **`marj editor open`** shows the file in a vertical split of the current tab,
  or in the window already showing it, and leaves the cursor where it was unless
  given `--focus`.

## The emacs client

marj ships an emacs client beside the server, in the directory `marj editor emacs-path`
prints. It needs emacs 30. Put the directory on `load-path` and set it up:

```elisp
(add-to-list 'load-path
             (string-trim (shell-command-to-string "marj editor emacs-path")))
(require 'marj)
(marj-setup)
```

It meets the same stories as the nvim client, with emacs's conventions: the keys are
under `C-c ;`, the marks are in the left margin (a terminal frame has no fringe), the
panel is a side window, and you write a comment in a buffer at the bottom, where `C-c C-c`
sends it and `C-c C-k` keeps a draft. The client's
[README](../src/marj/lsp/emacs/README.md) lists the keys and has a recipe that gives evil
users the nvim client's keys.

- **Its own connection.** The client runs `marj lsp` over a JSON-RPC connection of its
  own, not through eglot, since eglot gives a buffer one server and a Python buffer's
  is its type checker. So the client sends the buffer's text to the server itself and
  applies the server's edits to the buffer in one undo step.
- **A lemon's writes.** A buffer without unsaved changes reloads through
  `auto-revert-mode`, which the client turns on in marj's buffers unless
  `global-auto-revert-mode` is on.
- **Mentioning people.** In the buffer you write a comment in, typing a character after an `@`
  lists the people the file may mention in `*Completions*`, where `M-<down>`, `M-<up>` and
  `M-RET` choose one, as in any in-buffer completion. `C-M-i` completes one without the list.
  It is a `completion-at-point` function, so a package that opens its own list, such as
  company or corfu with `corfu-auto`, shows them instead.
- **Drafts** are in `marj-drafts-directory`, held with emacs's own file locks, so a
  second emacs never takes a draft the first has open, and a draft an emacs held when it
  crashed is free again.
- **`marj editor open`** shows the file in the frame you last used: in a window already
  showing it, else in a new window beside the selected one. One emacs daemon may have
  frames in several terminals, and the server can't tell the client which one is beside
  the lemon, so the frame you last used stands in for it. The server records the terminal
  of the frame selected when it started (an `emacsclient -t` frame carries its client's
  `TMUX` and `WEZTERM_PANE`), so `--focus` brings that terminal forward.

## Watching a file for comments

With `marj doc-plugin` in `[[watch.doc.plugins]]`, `lemonaid watch doc` asks marj for a
Python, Markdown or HTML file's comments that wait on the lemon, and for its body without marj's
markers and section, so adding a comment or replying is never a body edit. A comment
waits on a reader as `marj comments list --unanswered` decides: someone else's comment
with no reply, outside resolved branches; a lemon's reply waits only on the author it
answers, so two lemons answering one person don't wake each other. The wake lists the
waiting ids and how to answer them, and a comment wakes the reader again when it
changes. A threads section marj can't read whole is reported incomplete, so its
comments aren't reported again when it is fixed. Listed before `relay-comments`, marj
hands Relay the body without its comments.

The plugin also answers lemonaid's `comment` request, which adds a person's comment from
somewhere other than an editor, such as a page lemonaid serves in a browser. The request
names the `author`, then either `start` and `end`, character offsets into the text it sent,
for a new thread or `re <key>` for a reply, an optional `at`, and one `body` line per line of
the comment. The key is a thread's from the `threads` answer, and a reply is refused when no
thread in the text has that key, as when someone else replied after it was read. The key covers the thread's comments, with who signed them and whom they mention, and whether it is resolved, not the passage, so a caller that shows the passage checks the text itself. A reply to a resolved thread is refused, saying to start a new thread on the passage, and a new thread can't start below the threads section. marj answers with the whole text with the comment in it, and never writes the
file: lemonaid writes it only if the file still holds the text it sent. The comment isn't
marked as a lemon's, so it waits on the lemon watching the file.

marj signs what the request writes as an editor would in that file, with the first identity it
has in the file's `[identity]` order, and names it (`who`) when it has an id. The request's
`author`, lemonaid's `reader_name`, signs only when that order would come to your login name.
When it signs, marj keeps it in its state directory (`web-name`), in place of the one before, and
a comment signed with that name counts as yours in every editor. As when you change `author` in
marj's config, comments signed with a name you no longer use stop counting as yours.

A request with `resolves <key>` in place of the range and the body resolves that thread, as
`marj comments resolve` does, under the same rules: it is refused when the thread has changed
since it was read, and with `write-comment` it reads the thread for you. `threads` marks each thread it would
resolve `resolvable`: one that isn't resolved and that marj can read whole. While the file holds
a record marj can't read, or two comments with one id, no thread in it can be resolved this way,
since any of them may hold a comment you haven't seen. A record a later marj wrote stops only
the threads whose comments it names.

lemonaid asks first with `write-comment`, the same request under another name, and marj
writes that comment itself, as `marj comments add` and `reply` do: under marj's lock, and only
while the file still holds the text lemonaid sent. The request may also name the file's
`device` and `inode` and a folder it must be `within`, as lemonaid checked them; marj refuses a
file that isn't that one, a path that leads out of that folder, and a link in place of the file.

When an editor's marj server has the file open, saved or not, marj puts the comment into that
buffer as a versioned edit instead of writing the file, and the editor saves it with the rest
of the buffer. A write to disk could be lost when the buffer is saved over it. marj refuses
when the buffer holds text other than what lemonaid sent, or has diverged from the file, when
more than one editor has it open, and
when the editor refuses the edit or doesn't say whether it took it; once it has asked an
editor, it never writes the file itself. It also refuses while an editor's marj server doesn't
answer, since it can't tell what that editor holds. It answers `written`.

## Review guides

marj's `review-guide` skill, from the `[[skills.sources]]` entry in lemonaid's config and optional, so it
installs only when named (`lemonaid skills install review-guide`), has a lemon write a guide
after each round of changes, ordered for reading, open it with `marj editor open`,
and watch it and the changed files. The lemon answers each comment in its thread with `--self`, leaves
resolving and deleting to you, and before a commit strips the threads and checks that none
is staged.
Put your preferences for guides in `~/.lemons/skills/review-guide/overlay.md`.

## Known limits

- The editor `marj editor open` starts beside a lemon is `$EDITOR`, and only nvim and
  emacs, with the client set up, show comments in it. An editor that doesn't take `+<line>` gets it
  anyway. A lemon in cmux or an OpenClaw session
  gets none, since lemonaid records no workspace to open it beside.
- A watched link that is pointed at a file of another kind (`notes.md` from a Markdown
  file to a Python one) keeps being read as the old kind until the text changes:
  lemonaid keeps a plugin's answer for the same path and text.

- A delivery learns a comment is gone only when a file is next reported. One that leaves
  the file another way (a `git checkout` or `stash` with no editor open, an editor without
  the server) stays listed until then, and a file that is deleted stays listed until any
  file is next reported.

- In Markdown, a code span that runs over several lines, one of which is exactly
  `<!-- [marj:threads]`, is read as the threads section, and `strip` removes it. Write
  such an example in a fenced block instead.
