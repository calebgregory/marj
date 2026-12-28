;;; marj-panel.el --- every thread of a file, beside it  -*- lexical-binding: t; -*-

;;; Commentary:

;; The panel lists the threads of the buffer you are in, in the order their
;; anchors appear, orphans (threads whose anchor is gone) last.  A resolved
;; thread is one line.  It follows the buffer you are in, and stays on the
;; last one with threads when you move elsewhere.  Each comment is a header
;; (author and time) and its body.  A thread reads as one flat conversation
;; until a comment has several replies; each of those starts a branch, one
;; `level' deeper:
;;
;;   L6  y = 3
;;     Caleb Gregory · 11-19 14:40
;;     │ why 3?
;;     ├ ● BraveFig (Author) · 11-19 14:41
;;     │   on "why": because
;;     │ Caleb Gregory · 11-19 14:43
;;     │   fair
;;     └ TinOwl (Reviewer) · 11-19 14:42
;;         it was 2
;;
;; Each line carries a `marj-row' text property: (:thread :comment
;; :body-start :prefix), `body-start' the character offset into the body at
;; which a body line starts and `prefix' the columns before that, so a
;; selection there turns into a reply's `span'.
;;
;; The panel is where you read: a comment is read when point moves onto it
;; here.  The unread filter, one switch for the whole emacs, shows only
;; threads with a comment you haven't read; a thread you read while it is on
;; stays until you turn it off.

;;; Code:

(require 'cl-lib)
(require 'subr-x)
(require 'parse-time)
(require 'marj-buffer)

(defcustom marj-panel-width 50
  "Columns of the thread panel."
  :type 'integer
  :group 'marj)

(defconst marj--panel-name "*marj threads*")

(defvar marj-panel--source nil "The buffer whose threads the panel shows.")
(defvar marj-panel--at nil
  "Point when the panel last counted a visit or redrew; only a move reads.")
(defvar marj-panel--unread-only nil "Non-nil while the unread filter is on.")
(defvar marj-panel--shown (make-hash-table :test #'eq)
  "With the filter on, each source buffer's shown thread root ids: every
thread unread since the filter went on, read since or not.")
(defvar marj-panel--expanded (make-hash-table :test #'eq)
  "Each source buffer's threads drawn with their resolved comments, since one
was unread when drawn; kept after you read it, until the panel closes.")
(defvar marj-panel--focus nil "The overlay lighting up the anchor in the source.")

(defvar marj-panel-visit-function #'ignore
  "Called with the source buffer and a comment when point lands on it.")

(defvar-keymap marj-panel-mode-map
  :doc "Keys in the thread panel."
  "RET" #'marj-panel-jump
  "g" #'marj-panel-redraw
  "q" #'marj-panel-close)

(define-derived-mode marj-panel-mode special-mode "marj threads"
  "The thread panel: every thread of the file beside it."
  (setq-local truncate-lines nil
              word-wrap t
              cursor-in-non-selected-windows nil)
  (font-lock-mode -1)
  (add-hook 'post-command-hook #'marj-panel--after-command nil t)
  (add-hook 'window-size-change-functions #'marj-panel--resized nil t)
  (add-hook 'kill-buffer-hook #'marj-panel--closed nil t))

;;; Rendering

(defun marj--when (at)
  "AT, a UTC time, in local time, month and day first."
  (condition-case nil
      (format-time-string "%m-%d %H:%M" (parse-iso8601-time-string at))
    (error (or at ""))))

(defun marj--one-line (text)
  (string-trim (replace-regexp-in-string "[ \t\n\r]+" " " text)))

(defun marj--insert-line (text row &optional wrapped)
  "Insert TEXT as a line showing ROW; WRAPPED is what goes before each line it
wraps to, where there is room (`marj-panel--fit-wrap-prefixes')."
  (let ((start (point)))
    (insert (propertize text 'marj-row row) (propertize "\n" 'marj-row row))
    (when wrapped (put-text-property start (point) 'marj-wrapped wrapped))))

(defconst marj-panel--min-wrapped 10
  "Columns a wrapped line keeps for its text, however deep its branch.")

(defvar-local marj-panel--drawn-width nil
  "The panel window's columns when it was last drawn.")

(defun marj-panel--width ()
  (let ((window (marj-panel-window)))
    (if window (window-body-width window) marj-panel-width)))

(defun marj-panel--fit-wrap-prefixes ()
  "Set the prefix of each wrapped line, cut to leave room for text in the window.
Only text properties change, so point, the mark and an active region stay."
  (let ((columns (max 0 (- (marj-panel--width) marj-panel--min-wrapped)))
        (deactivate-mark nil))
    (setq marj-panel--drawn-width (marj-panel--width))
    (with-silent-modifications
      (save-excursion
        (goto-char (point-min))
        (while (not (eobp))
          (let ((wrapped (get-text-property (point) 'marj-wrapped)))
            (when wrapped
              (put-text-property (point) (line-beginning-position 2) 'wrap-prefix
                                 (truncate-string-to-width wrapped columns))))
          (forward-line 1))))))

(defun marj--branch-lines (shown)
  "The branch lines before each of the SHOWN comments.
A hash of comment id to (HEADER . BODY): HEADER goes before the comment's
header and BODY before its body lines, each two columns per level and two more
for a body, where the line to a comment's own branches starts.  A branch whose
later siblings are all hidden is drawn as the last one."
  (let ((level-of (make-hash-table :test #'equal))
        (last-reply-to (make-hash-table :test #'equal))
        (branches-below (make-hash-table :test #'equal))
        (lines (make-hash-table :test #'equal))
        ;; what runs down beside the branches being drawn, outermost first
        (beside nil))
    (dolist (comment shown)
      (puthash (marj-comment-id comment) (marj-comment-level comment) level-of)
      (when (marj-comment-re comment)
        (puthash (marj-comment-re comment) (marj-comment-id comment) last-reply-to)
        (puthash (marj-comment-re comment)
                 (> (marj-comment-level comment) (gethash (marj-comment-re comment) level-of))
                 branches-below)))
    (dolist (comment shown lines)
      (let* ((id (marj-comment-id comment))
             (re (marj-comment-re comment))
             (level (marj-comment-level comment))
             (starts-branch (and re (> level (gethash re level-of))))
             (is-last (and starts-branch (equal (gethash re last-reply-to) id)))
             (around (take (if starts-branch (1- level) level) beside)))
        (setq beside (if starts-branch (append around (list (if is-last "  " "│ "))) around))
        (let ((header (if starts-branch
                          (concat (apply #'concat around) (if is-last "└ " "├ "))
                        (apply #'concat around)))
              (body (concat (apply #'concat beside) (if (gethash id branches-below) "│ " "  "))))
          (puthash id (cons (propertize header 'face 'shadow) (propertize body 'face 'shadow))
                   lines))))))

(defun marj--insert-thread (thread indent with-resolved unread-p)
  "Insert THREAD's comments, indented by INDENT.
WITH-RESOLVED nil leaves resolved comments out; UNREAD-P marks comments
with a dot."
  (let* ((by-id (make-hash-table :test #'equal))
         (body-lines (make-hash-table :test #'equal))
         (margin (make-string indent ?\s))
         (shown (cl-remove-if (lambda (comment)
                                (and (marj-comment-resolved comment) (not with-resolved)))
                              (marj-thread-comments thread)))
         (branches-of (marj--branch-lines shown)))
    (dolist (comment (marj-thread-comments thread))
      (puthash (marj-comment-id comment) comment by-id))
    (dolist (comment shown)
      (let* ((resolved (marj-comment-resolved comment))
             (branches (gethash (marj-comment-id comment) branches-of))
             (dot (if (funcall unread-p comment) (propertize "● " 'face 'marj-unread) ""))
             (author (propertize (marj-comment-author comment)
                                 'face (if resolved 'marj-resolved 'marj-author)))
             (stamp (propertize (concat " · " (marj--when (marj-comment-at comment))
                                        (if resolved " · resolved" ""))
                                'face 'shadow))
             (row (list :thread thread :comment comment))
             (body-pad (concat margin (cdr branches)))
             (wrapped (concat body-pad "  "))
             (parent (and (marj-comment-re comment)
                          (gethash (marj-comment-re comment) by-id)))
             (span (marj-comment-span comment))
             (about (if (and span parent)
                        (let ((body (marj-comment-body parent)))
                          (propertize (format "on \"%s\": "
                                              (marj--one-line
                                               (substring body (min (nth 0 span) (length body))
                                                          (min (nth 1 span) (length body)))))
                                      'face 'marj-hint))
                      "")))
        (marj--insert-line (concat margin (car branches) dot author stamp) row wrapped)
        (let ((start 0) (lines nil))
          (dolist (line (split-string (marj-comment-body comment) "\n"))
            (let ((line-start (point))
                  (before (if (= start 0) (concat body-pad about) body-pad)))
              (marj--insert-line
               (if (string-empty-p line) (string-trim-right before)
                 (concat before (if resolved (propertize line 'face 'marj-resolved) line)))
               (list :thread thread :comment comment :body-start start
                     :prefix (length before))
               wrapped)
              (push (list line-start start line) lines))
            (setq start (+ start (length line) 1)))
          (puthash (marj-comment-id comment) (nreverse lines) body-lines))))
    ;; a reply about part of its parent lights that part up
    (dolist (comment (marj-thread-comments thread))
      (let ((span (marj-comment-span comment))
            (lines (and (marj-comment-re comment)
                        (gethash (marj-comment-re comment) body-lines))))
        (when (and span lines (or with-resolved (not (marj-comment-resolved comment))))
          (dolist (entry lines)
            (pcase-let ((`(,line-start ,start ,text) entry))
              (let ((line-end (+ start (length text))))
                (when (and (< (nth 0 span) line-end) (> (nth 1 span) start))
                  (let ((body-at (+ line-start (plist-get (get-text-property line-start 'marj-row)
                                                          :prefix))))
                    (add-face-text-property
                     (+ body-at (- (max (nth 0 span) start) start))
                     (+ body-at (- (min (nth 1 span) line-end) start))
                     'marj-anchor)))))))))))

;;; The panel

(defun marj-panel-buffer ()
  (get-buffer marj--panel-name))

(defun marj-panel-window ()
  (when-let* ((buffer (marj-panel-buffer)))
    (get-buffer-window buffer t)))

(defun marj-panel-open-p ()
  (and (marj-panel-window) t))

(defun marj-panel-source ()
  (and (buffer-live-p marj-panel--source) marj-panel--source))

(defun marj-panel--threads-shown (source threads)
  (if (not marj-panel--unread-only)
      threads
    (let ((shown (or (gethash source marj-panel--shown)
                     (puthash source (make-hash-table :test #'equal) marj-panel--shown))))
      (dolist (thread threads)
        (when (marj-thread-unread-p thread source)
          (puthash (marj-comment-id (marj-thread-root thread)) t shown)))
      (cl-remove-if-not (lambda (thread) (gethash (marj-comment-id (marj-thread-root thread)) shown))
                        threads))))

(defun marj-panel--row-key (row)
  (when row
    (list (marj-comment-id (marj-thread-root (plist-get row :thread)))
          (and (plist-get row :comment) (marj-comment-id (plist-get row :comment)))
          (plist-get row :body-start))))

(defun marj-panel--row (&optional point)
  (get-text-property (or point (point)) 'marj-row))

(defun marj-panel--keep-point-on (before line column)
  "After a redraw, put point back on what it was on: the same line of the same
comment, or else the same thread.  On a line that shows none, point stays
on LINE."
  (let ((wanted (marj-panel--row-key before))
        (thread-line nil))
    (unless wanted
      (goto-char (point-min))
      (forward-line (1- line))
      (move-to-column column))
    (when wanted
      (goto-char (point-min))
      (catch 'found
        (while (not (eobp))
          (let ((row (marj-panel--row)))
            (when (equal (marj-panel--row-key row) wanted)
              (move-to-column column)
              (throw 'found t))
            (when (and row (not thread-line)
                       (equal (marj-comment-id (marj-thread-root (plist-get row :thread)))
                              (car wanted)))
              (setq thread-line (point))))
          (forward-line 1))
        (goto-char (or thread-line (point-min)))))))

(defun marj-panel-draw ()
  "Draw the panel again from its source's threads, keeping point on what it was on."
  (when-let* ((buffer (marj-panel-buffer)))
    (let* ((source (marj-panel-source))
           (window (get-buffer-window buffer t))
           (all (and source (buffer-local-value 'marj--threads source)))
           (threads (marj-panel--threads-shown source all))
           (expanded (and source (or (gethash source marj-panel--expanded)
                                     (puthash source (make-hash-table :test #'equal)
                                              marj-panel--expanded))))
           (unread-p (lambda (comment)
                       (marj-comment-unread-p (marj-comment-id comment) source))))
      (with-current-buffer buffer
        (let* ((point (if window (window-point window) (point)))
               (before (marj-panel--row point))
               (line (line-number-at-pos point))
               (column (save-excursion (goto-char point) (current-column)))
               (inhibit-read-only t))
          (erase-buffer)
          (when marj-panel--unread-only
            (insert (propertize (if threads
                                    (format "Unread only (%d of %d threads)" (length threads) (length all))
                                  (format "No unread comments (%d threads)" (length all)))
                                'face 'marj-unread)
                    "\n\n"))
          (dolist (thread threads)
            (let* ((root (marj-thread-root thread))
                   (root-id (marj-comment-id root))
                   (range (marj-anchor-range thread))
                   (label (if range
                              (format "L%d" (with-current-buffer source
                                              (save-restriction
                                                (widen)
                                                (line-number-at-pos (car range) t))))
                            "orphaned")))
              (dolist (comment (marj-thread-comments thread))
                (when (and (marj-comment-resolved comment) (funcall unread-p comment))
                  (puthash root-id t expanded)))
              (if (and (marj-comment-resolved root) (not (gethash root-id expanded)))
                  (marj--insert-line
                   (propertize (format "%s  ✓ %s: %s" label (marj-comment-author root)
                                       (marj--one-line (marj-comment-body root)))
                               'face 'marj-resolved)
                   (list :thread thread :comment root))
                (marj--insert-line
                 (concat (propertize label 'face 'line-number) "  "
                         (propertize (if range
                                         (with-current-buffer source
                                           (save-restriction
                                             (widen)
                                             (marj--one-line (buffer-substring-no-properties
                                                              (car range) (cdr range)))))
                                       "")
                                     'face 'marj-anchor))
                 (list :thread thread))
                (marj--insert-thread thread 2 (gethash root-id expanded) unread-p)
                (insert "\n"))))
          (when (= (buffer-size) 0) (insert "No comments in this buffer.\n"))
          (marj-panel--fit-wrap-prefixes)
          (marj-panel--keep-point-on before line column)
          (when window (set-window-point window (point)))
          (setq marj-panel--at (point)))))))

(defun marj-panel--resized (_window)
  "The panel's window changed size: how far its wrapped lines go in may change."
  (unless (eql marj-panel--drawn-width (marj-panel--width)) (marj-panel--fit-wrap-prefixes)))

(defun marj-panel-redraw ()
  (interactive)
  (marj-panel-draw))

(defun marj-panel--clear-focus ()
  (when (overlayp marj-panel--focus) (delete-overlay marj-panel--focus))
  (setq marj-panel--focus nil))

(defun marj-panel--after-command ()
  "Point moved in the panel: read the comment it is on, and light up its anchor."
  (let ((moved (not (eql (point) marj-panel--at)))
        (row (marj-panel--row))
        (source (marj-panel-source)))
    (setq marj-panel--at (point))
    (when (and moved source)
      (when (plist-get row :comment)
        (funcall marj-panel-visit-function source (plist-get row :comment)))
      (marj-panel--focus-on (plist-get row :thread)))))

(defun marj-panel--focus-on (thread)
  (marj-panel--clear-focus)
  (when-let* ((source (marj-panel-source))
              (range (and thread (marj-anchor-range thread))))
    (with-current-buffer source
      (save-restriction
       (widen)
      (let* ((point-anchor (= (car range) (cdr range)))
             (start (if point-anchor (save-excursion (goto-char (car range)) (line-beginning-position))
                      (car range)))
             (end (if point-anchor (save-excursion (goto-char (car range)) (line-end-position))
                    (marj--visible-end (car range) (cdr range)))))
        (setq marj-panel--focus (make-overlay start end))
        (overlay-put marj-panel--focus 'face 'marj-focus)
        (overlay-put marj-panel--focus 'priority 200)
        ;; scrolling a window moves its point in emacs, so we move it only when
        ;; the anchor is out of view
        (dolist (window (get-buffer-window-list source nil t))
          (unless (pos-visible-in-window-p start window)
            (set-window-point window start)
            (with-selected-window window (recenter (/ (window-body-height) 3))))))))))

(defun marj-panel-jump ()
  "Go to the anchor of the thread under point."
  (interactive)
  (let* ((row (marj-panel--row))
         (source (marj-panel-source))
         (range (and row (marj-anchor-range (plist-get row :thread))))
         (window (and source (get-buffer-window source))))
    (when (and range window)
      (select-window window)
      (goto-char (car range)))))

(defun marj-panel-close ()
  (interactive)
  (when-let* ((window (marj-panel-window)))
    (delete-window window))
  (when-let* ((buffer (marj-panel-buffer)))
    (kill-buffer buffer)))

(defun marj-panel--closed ()
  (marj-panel--clear-focus)
  (clrhash marj-panel--expanded))

(defun marj-panel--open (source)
  (setq marj-panel--source source)
  (let ((buffer (get-buffer-create marj--panel-name)))
    (with-current-buffer buffer
      (unless (derived-mode-p 'marj-panel-mode) (marj-panel-mode)))
    (display-buffer-in-side-window
     buffer `((side . right) (slot . 0) (window-width . ,marj-panel-width)
              (preserve-size . (t . nil))
              (window-parameters . ((no-delete-other-windows . t)))))
    (marj-panel-draw)))

(defun marj-panel-toggle (source)
  (if (marj-panel-open-p) (marj-panel-close) (marj-panel--open source)))

(defun marj-panel-toggle-unread (source)
  "Turn the unread filter on or off, opening the panel if it is closed."
  (setq marj-panel--unread-only (not marj-panel--unread-only))
  (clrhash marj-panel--shown)
  (if (marj-panel-open-p) (marj-panel-draw) (marj-panel--open source)))

(defun marj-panel-unread-only-p ()
  marj-panel--unread-only)

(defun marj-panel-follow (buffer)
  "The panel follows you to BUFFER when it has threads."
  (when (and (marj-panel-open-p) (not (eq buffer marj-panel--source))
             (buffer-local-value 'marj--received buffer))
    (marj-panel--clear-focus)
    (setq marj-panel--source buffer)
    (marj-panel-draw)))

;;; Moving to unread comments

(defun marj-panel--unread-lines ()
  "The start of the first line of each unread comment the panel shows, in order."
  (let ((seen (make-hash-table :test #'equal))
        (source (marj-panel-source))
        (found nil))
    (with-current-buffer (marj-panel-buffer)
      (save-excursion
        (goto-char (point-min))
        (while (not (eobp))
          (let ((comment (plist-get (marj-panel--row) :comment)))
            (when (and comment (not (gethash (marj-comment-id comment) seen)))
              (puthash (marj-comment-id comment) t seen)
              (when (marj-comment-unread-p (marj-comment-id comment) source)
                (push (point) found))))
          (forward-line 1))))
    (nreverse found)))

(defun marj-panel--land (point)
  "Move the panel's point to POINT and read the comment there, even when point
is there already."
  (let ((window (marj-panel-window)))
    (with-current-buffer (marj-panel-buffer)
      (goto-char point)
      (when window (set-window-point window point))
      (setq marj-panel--at point)
      (let ((row (marj-panel--row)))
        (when (plist-get row :comment)
          (funcall marj-panel-visit-function (marj-panel-source) (plist-get row :comment)))
        (marj-panel--focus-on (plist-get row :thread))))))

(defun marj-panel-visit-unread (step)
  "Move to the next (STEP 1) or previous (-1) unread comment, wrapping around,
and read it.  Nil when the panel shows none."
  (when (marj-panel-open-p)
    (let ((lines (marj-panel--unread-lines))
          (here (with-current-buffer (marj-panel-buffer)
                  (window-point (marj-panel-window)))))
      (when lines
        (marj-panel--land
         (if (> step 0)
             (or (cl-find-if (lambda (line) (> line here)) lines) (car lines))
           (or (cl-find-if (lambda (line) (< line (with-current-buffer (marj-panel-buffer)
                                                    (save-excursion (goto-char here)
                                                                    (line-beginning-position)))))
                           lines :from-end t)
               (car (last lines)))))
        t))))

(defun marj-panel-show-thread (source thread)
  "Move into the panel onto THREAD's first unread comment, else its first line,
opening the panel if it is closed.  The filter, if on, takes the thread in."
  (unless (marj-panel-open-p) (marj-panel--open source))
  (unless (eq marj-panel--source source)
    (marj-panel--clear-focus)
    (setq marj-panel--source source))
  (when marj-panel--unread-only
    (puthash (marj-comment-id (marj-thread-root thread)) t
             (or (gethash source marj-panel--shown)
                 (puthash source (make-hash-table :test #'equal) marj-panel--shown))))
  (marj-panel-draw)
  (let* ((root-id (marj-comment-id (marj-thread-root thread)))
         (in-thread (lambda (point)
                      (let ((row (with-current-buffer (marj-panel-buffer) (marj-panel--row point))))
                        (and row (equal (marj-comment-id (marj-thread-root (plist-get row :thread)))
                                        root-id)))))
         (line (or (cl-find-if in-thread (marj-panel--unread-lines))
                   (with-current-buffer (marj-panel-buffer)
                     (save-excursion
                       (goto-char (point-min))
                       (catch 'found
                         (while (not (eobp))
                           (when (funcall in-thread (point)) (throw 'found (point)))
                           (forward-line 1))))))))
    (when line
      (select-window (marj-panel-window))
      (marj-panel--land line)
      (recenter))))

(defun marj-panel-reveal (source thread comment-id &optional focus)
  "Open the panel at THREAD, from following a link to a comment.
With COMMENT-ID, put the panel's point on that comment, and with FOCUS,
select the panel; otherwise leave point where it is.  Nothing is read: point
is placed, not moved, so the comment under it is no visit, even when it is
unread."
  (unless (marj-panel-open-p) (marj-panel--open source))
  (unless (eq marj-panel--source source)
    (marj-panel--clear-focus)
    (setq marj-panel--source source))
  (when marj-panel--unread-only
    (puthash (marj-comment-id (marj-thread-root thread)) t
             (or (gethash source marj-panel--shown)
                 (puthash source (make-hash-table :test #'equal) marj-panel--shown))))
  (marj-panel-draw)
  (let* ((root-id (marj-comment-id (marj-thread-root thread)))
         (line (with-current-buffer (marj-panel-buffer)
                 (save-excursion
                   (goto-char (point-min))
                   (catch 'found
                     (while (not (eobp))
                       (let* ((row (marj-panel--row))
                              (comment (plist-get row :comment)))
                         (when (and row
                                    (equal (marj-comment-id (marj-thread-root (plist-get row :thread)))
                                           root-id)
                                    (or (null comment-id)
                                        (and comment (equal (marj-comment-id comment) comment-id))))
                           (throw 'found (point))))
                       (forward-line 1)))))))
    (when line
      (with-current-buffer (marj-panel-buffer)
        (goto-char line)
        (setq marj-panel--at line))
      (set-window-point (marj-panel-window) line)
      (with-selected-window (marj-panel-window) (recenter))
      (when (and comment-id focus) (select-window (marj-panel-window))))))

(defun marj-panel-span (start end)
  "The comment the panel's region START..END lies in, and the span of its body
it covers, as (COMMENT (S E)); nil when it leaves the comment's body."
  (let* ((first (marj-panel--row start))
         ;; a region that ends at the start of a line ends with the line before it
         (end-at-bol (and (> end start)
                          (= end (save-excursion (goto-char end) (line-beginning-position)))))
         (last-point (if end-at-bol (1- end) end))
         (last (marj-panel--row last-point)))
    (when (and first last (plist-get first :body-start) (plist-get last :body-start)
               (eq (plist-get first :comment) (plist-get last :comment)))
      (let* ((comment (plist-get first :comment))
             (body-length (length (marj-comment-body comment)))
             (offset (lambda (row point)
                       (let* ((bol (save-excursion (goto-char point) (line-beginning-position)))
                              (eol (save-excursion (goto-char point) (line-end-position)))
                              (in-line (- (min point eol) bol)))
                         (+ (plist-get row :body-start)
                            (max 0 (min (- in-line (plist-get row :prefix))
                                        (- (- eol bol) (plist-get row :prefix))))))))
             (s (funcall offset first start))
             (e (min body-length
                     (if end-at-bol
                         (1+ (funcall offset last (save-excursion (goto-char last-point)
                                                                  (line-end-position))))
                       (funcall offset last end)))))
        (when (> e s) (list comment (list s e)))))))

(provide 'marj-panel)
;;; marj-panel.el ends here
