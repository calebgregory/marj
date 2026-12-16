# Patch

#### Fixed

- **`marj editor open` opens a file whose latest unread reply is from a lemon that has ended.** It used to fail. Now it opens beside the latest replier still running, else beside the lemon that ran the command, and still at the unread reply's line.
- **The emacs client compiles on emacs 31 without warnings.** It used `when-let`, which emacs 31 marks obsolete, and its faces named no customization group; they are now in `marj`'s.
