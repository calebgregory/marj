# Minor

#### Added

- **marj reads and writes comments in HTML files (`.html`, `.htm`).** Markers are Markdown's inline HTML comments, `<!--[marj:k7q]-->`, and the threads section is one HTML comment at the end of the file, after `</html>`, so a browser shows the page as it was. A selection inside a tag, a comment, or a `<script>`, `<style>`, `<textarea>` or `<title>` grows to cover it. The CLI, the language server, the nvim client (filetype `html`), the emacs client and `marj doc-plugin` all take HTML files.
