;;; marj-buffer.el --- each buffer's threads, as the server sent them  -*- lexical-binding: t; -*-

;;; Commentary:

;; The server sends threads (`marj/threads') only when the comments change,
;; not when text moves, so we put an overlay on each anchor when they arrive
;; and let emacs carry it as you edit.  The overlay lights up the text, puts
;; the thread's mark in the left margin (a terminal frame has no fringe) and
;; the thread's first line after its anchor's last line.
;;
;; Each thread's own markers are hidden with an `invisible' overlay, while the
;; buffer still holds the marker's text there; one that no longer does shows,
;; and we ask the server for threads again, once for it.
;;
;; A comment is unread exactly when the server's latest notification lists
;; it, except one you have just read in the panel: it stays hidden until a
;; notification no longer lists it, and is then forgotten, so a later listing
;; (a new resolution of it) marks it again.

;;; Code:

(require 'cl-lib)
(require 'subr-x)
(require 'marj-connection)

(defface marj-anchor '((t :inherit lazy-highlight))
  "The text a thread is about, and in the panel the part of a comment a reply
is about."
  :group 'marj)
(defface marj-sign '((t :inherit success))
  "The margin mark of a thread."
  :group 'marj)
(defface marj-unread '((t :inherit warning))
  "The mark of a thread with a comment you haven't read, and the unread dot."
  :group 'marj)
(defface marj-resolved '((t :inherit shadow))
  "A resolved thread or comment."
  :group 'marj)
(defface marj-author '((t :inherit (shadow bold)))
  "A comment's author in the panel, quieter than its text."
  :group 'marj)
(defface marj-hint '((t :inherit font-lock-comment-face))
  "A thread's first line, after its anchor."
  :group 'marj)
(defface marj-focus '((t :inherit isearch))
  "The anchor of the thread under the panel's cursor."
  :group 'marj)

(defconst marj--hint-length 60)
(defconst marj--recheck-delay 0.1)

(cl-defstruct (marj-comment (:constructor marj--make-comment) (:copier nil))
  id re span author by at body resolved depth level branch-ends)

(cl-defstruct (marj-thread (:constructor marj--make-thread) (:copier nil))
  anchor markers comments root overlay highlight hint)

(defvar marj-show-markers nil
  "Non-nil shows the comment markers as written, for editing near them.")

(defvar marj-stale-function #'ignore
  "Called with the buffer when its threads no longer match it.")

(defvar-local marj--threads nil "The threads the server last sent, in its order.")
(defvar-local marj--received nil "Non-nil once the server has sent threads.")
(defvar-local marj--unread nil "The ids of comments you haven't read.")
(defvar-local marj--listed nil "The ids the server's latest notification said are unread.")
(defvar-local marj--hidden nil
  "The ids of comments you have read that the server still lists as unread.")
(defvar-local marj--arrived-resolvers nil
  "By id, who resolved each comment the latest notification
brought as a resolution.")
(defvar-local marj--markers nil
  "Each of the threads' markers: (OVERLAY TEXT ASKED HIDER).  OVERLAY tracks
the marker, TEXT is what it should hold, ASKED says we asked the server
about it once, and HIDER is the overlay hiding it, while it is hidden.")
(defvar-local marj--marker-timer nil)
(defvar-local marj--margin-before nil "`left-margin-width' before we widened it.")

(dolist (variable '(marj--threads marj--received marj--unread marj--listed marj--hidden
                    marj--arrived-resolvers marj--markers
                    marj--margin-before))
  (put variable 'permanent-local t))

;;; Reading what the server sent

(defun marj--comment-from (raw)
  (let ((span (plist-get raw :span)))
    (marj--make-comment
     :id (plist-get raw :id) :re (plist-get raw :re)
     :span (and span (list (aref span 0) (aref span 1)))
     :author (plist-get raw :author) :by (plist-get raw :by) :at (plist-get raw :at)
     :body (plist-get raw :body) :resolved (eq (plist-get raw :resolved) t)
     :depth (plist-get raw :depth) :level (plist-get raw :level)
     :branch-ends (append (plist-get raw :branch_ends) nil))))

(defun marj--thread-from (raw)
  (let ((comments (mapcar #'marj--comment-from (plist-get raw :comments))))
    (marj--make-thread
     :anchor (plist-get raw :anchor)
     :markers (append (plist-get raw :markers) nil)
     :comments comments
     :root (car comments))))

;;; Where a comment is in its thread

(defun marj-comments-below (thread comment)
  "Every comment below COMMENT in THREAD, in tree order."
  (cl-loop for below in (cdr (memq comment (marj-thread-comments thread)))
           while (> (marj-comment-depth below) (marj-comment-depth comment))
           collect below))

;;; Unread

(defun marj-comment-unread-p (id &optional buffer)
  (with-current-buffer (or buffer (current-buffer))
    (and marj--unread (gethash id marj--unread) t)))

(defun marj-thread-unread-p (thread &optional buffer)
  (with-current-buffer (or buffer (current-buffer))
    (cl-some (lambda (comment) (marj-comment-unread-p (marj-comment-id comment)))
             (marj-thread-comments thread))))

(defun marj-unread-count (&optional buffer)
  (with-current-buffer (or buffer (current-buffer))
    (if marj--unread (hash-table-count marj--unread) 0)))

(defun marj-mark-seen (buffer comment)
  "You have read COMMENT in BUFFER.  Its id in a list when it was unread."
  (with-current-buffer buffer
    (when (and comment marj--unread (gethash (marj-comment-id comment) marj--unread))
      (remhash (marj-comment-id comment) marj--unread)
      (puthash (marj-comment-id comment) t marj--hidden)
      (marj-redraw)
      (list (marj-comment-id comment)))))

;;; Anchors

(defun marj-anchor-range (thread)
  "Where THREAD's anchor is now, (START . END), or nil."
  (let ((overlay (marj-thread-overlay thread)))
    (when (and overlay (overlay-buffer overlay))
      (cons (overlay-start overlay) (overlay-end overlay)))))

(defun marj--visible-end (start end)
  "END, or for a range that ends at the start of a line, the end of the line
before: a face on a line break paints a cell after the line's text."
  (if (and (> end start)
           (= end (save-excursion (goto-char end) (line-beginning-position))))
      (1- end)
    end))

(defun marj--first-line (body)
  (let ((line (car (split-string body "\n"))))
    (if (> (length line) marj--hint-length)
        (concat (substring line 0 (1- marj--hint-length)) "…")
      line)))

(defun marj--would-wrap (point text)
  "Whether TEXT after POINT's line runs past the edge of a window showing it."
  (let ((width (+ (string-width (buffer-substring-no-properties
                                 (save-excursion (goto-char point) (line-beginning-position))
                                 (save-excursion (goto-char point) (line-end-position))))
                  (string-width text))))
    (cl-some (lambda (window)
               (and (not truncate-lines)
                    (> width (window-max-chars-per-line window))))
             (get-buffer-window-list nil nil t))))

(defun marj--margin-mark (thread)
  (let* ((unread (marj-thread-unread-p thread))
         (resolved (marj-comment-resolved (marj-thread-root thread)))
         (mark (cond (unread "●") (resolved "✓") (t "┃")))
         (face (cond (unread 'marj-unread) (resolved 'marj-resolved) (t 'marj-sign))))
    (propertize " " 'display `((margin left-margin) ,(propertize mark 'face face)))))

(defun marj--decorate (thread)
  "Draw THREAD's margin mark and hint where its anchor is now."
  (let* ((overlay (marj-thread-overlay thread))
         (root (marj-thread-root thread))
         (resolved (marj-comment-resolved root))
         (start (overlay-start overlay))
         (end (overlay-end overlay)))
    (when (marj-thread-hint thread) (delete-overlay (marj-thread-hint thread)))
    (when (marj-thread-highlight thread) (delete-overlay (marj-thread-highlight thread)))
    (overlay-put overlay 'before-string (marj--margin-mark thread))
    (setf (marj-thread-hint thread) nil
          (marj-thread-highlight thread) nil)
    (unless resolved
      ;; the anchor tracks its line break, and the highlight stops before it
      (let ((highlight (make-overlay start (marj--visible-end start end) nil nil t)))
        (overlay-put highlight 'marj t)
        (overlay-put highlight 'face 'marj-anchor)
        (overlay-put highlight 'priority 100)
        (setf (marj-thread-highlight thread) highlight)))
    (unless resolved
      (let* ((replies (1- (length (marj-thread-comments thread))))
             (hint (format "%s: %s%s" (marj-comment-author root)
                           (marj--first-line (marj-comment-body root))
                           (if (> replies 0) (format " (+%d)" replies) "")))
             (last (marj--visible-end start end))
             ;; past a hidden marker there, since nothing shows inside one
             (eol (marj--past-hiders (save-excursion (goto-char last) (line-end-position))))
             (hint-overlay (make-overlay eol eol nil t t)))
        (overlay-put hint-overlay 'marj t)
        (overlay-put hint-overlay 'after-string
                     ;; on a line that wraps, the end has no room: a line of its own
                     (if (marj--would-wrap last (concat "  " hint))
                         (concat "\n" (propertize (concat "  ┃ " hint) 'face 'marj-hint))
                       (propertize (concat "  " hint) 'face 'marj-hint)))
        (setf (marj-thread-hint thread) hint-overlay)))))

(defun marj--past-hiders (point)
  "POINT, or the end of the hidden markers that start there."
  (let ((moved t))
    (while moved
      (setq moved nil)
      (dolist (marker marj--markers)
        (let ((hider (nth 3 marker)))
          (when (and hider (= (overlay-start hider) point) (> (overlay-end hider) point))
            (setq point (overlay-end hider) moved t))))))
  point)

(defun marj--draw-anchor (thread)
  (let* ((anchor (marj-thread-anchor thread))
         (start (marj--point-at (plist-get anchor :start)))
         (end (marj--point-at (plist-get anchor :end)))
         ;; text typed at either edge joins the anchor
         (overlay (make-overlay start end nil nil t)))
    (overlay-put overlay 'marj t)
    (overlay-put overlay 'marj-thread thread)
    (overlay-put overlay 'priority 100)
    (setf (marj-thread-overlay thread) overlay)
    (marj--decorate thread)))

(defun marj--show-margin ()
  "Widen the left margin to hold the marks, in this buffer's windows too."
  (unless marj--margin-before
    (setq marj--margin-before (list (or left-margin-width 0))))
  (setq-local left-margin-width (max 1 (car marj--margin-before)))
  (dolist (window (get-buffer-window-list nil nil t))
    (when (< (or (car (window-margins window)) 0) left-margin-width)
      (set-window-margins window left-margin-width (cdr (window-margins window))))))

(defun marj-redraw ()
  "Draw the anchors again where emacs has carried them, as after a read."
  (save-restriction
    (widen)
    (dolist (thread marj--threads)
      (when (marj-anchor-range thread) (marj--decorate thread))))
  (when marj--threads (marj--show-margin)))

;;; Hidden markers

(defun marj--place-markers ()
  "An overlay on each marker the buffer still holds where the notification put it.
So text that only looks like a marker is never hidden, and neither is
anything where the buffer no longer holds the marker's text."
  (marj--clear-markers)
  (dolist (thread marj--threads)
    (dolist (marker (marj-thread-markers thread))
      (let* ((range (plist-get marker :range))
             (start (marj--point-at (plist-get range :start)))
             (end (marj--point-at (plist-get range :end)))
             (expected (string-replace "\r" "" (plist-get marker :text))))
        (when (equal (buffer-substring-no-properties start end) expected)
          ;; text typed just before or after a marker stays outside it
          (let ((overlay (make-overlay start end nil t nil)))
            (overlay-put overlay 'marj t)
            (push (list overlay expected nil nil) marj--markers))))))
  (setq marj--markers (nreverse marj--markers)))

(defun marj--clear-markers ()
  (dolist (marker marj--markers)
    (delete-overlay (nth 0 marker))
    (when (nth 3 marker) (delete-overlay (nth 3 marker))))
  (setq marj--markers nil))

(defun marj--hide (overlay)
  "An overlay hiding the marker OVERLAY tracks.
A marker on a line of its own is hidden from the line break before it to
its own line's end: emacs numbers a screen line by the buffer line it
starts in, so a hidden line that started one would lend it its number."
  (let* ((start (overlay-start overlay))
         (end (overlay-end overlay))
         (whole-line (and (> start (point-min))
                          (= (char-before end) ?\n)
                          (= start (save-excursion (goto-char start) (line-beginning-position)))))
         ;; text typed at the end of the line before stays outside it
         (hider (if whole-line
                    (make-overlay (1- start) (1- end) nil t nil)
                  (make-overlay start end nil t nil))))
    (overlay-put hider 'marj t)
    (overlay-put hider 'invisible 'marj-marker)
    hider))

(defun marj--marker-in-place (overlay text)
  (let ((start (overlay-start overlay))
        (end (overlay-end overlay)))
    (and start
         (equal (buffer-substring-no-properties start end) text)
         ;; a whole-line marker must still start its line: text typed at its start
         ;; sits inside the line, and hiding the line would hide that text
         (or (not (string-suffix-p "\n" text))
             (= start (save-excursion (goto-char start) (line-beginning-position)))))))

(defun marj-check-markers (&optional buffer)
  "Hide each marker still in place.
Ask for threads again, once, for one that isn't."
  (with-current-buffer (or buffer (current-buffer))
    (let ((newly-off nil))
      (dolist (marker marj--markers)
        (let ((overlay (nth 0 marker))
              (in-place (marj--marker-in-place (nth 0 marker) (nth 1 marker))))
          (when (nth 3 marker)
            (delete-overlay (nth 3 marker))
            (setf (nth 3 marker) nil))
          (when (and in-place (not marj-show-markers))
            (setf (nth 3 marker) (marj--hide overlay)))
          (unless (or in-place (nth 2 marker))
            (setf (nth 2 marker) t)
            (setq newly-off t))))
      ;; the hints sit past the hidden markers, which may have changed
      (marj-redraw)
      (when newly-off (funcall marj-stale-function (current-buffer))))))

(defun marj--recheck-markers (&rest _)
  (when marj--markers
    (when (timerp marj--marker-timer) (cancel-timer marj--marker-timer))
    (setq marj--marker-timer
          (run-with-timer marj--recheck-delay nil
                          (lambda (buffer)
                            (when (buffer-live-p buffer) (marj-check-markers buffer)))
                          (current-buffer)))))
(put 'marj--recheck-markers 'permanent-local-hook t)

(defun marj--resized (window)
  "A window showing the buffer changed size: a hint may wrap now, or no longer."
  (with-current-buffer (window-buffer window) (marj-redraw)))
(put 'marj--resized 'permanent-local-hook t)

;;; Setting the threads

(defun marj-forget ()
  "Drop the buffer's threads and what draws them."
  (remove-overlays nil nil 'marj t)
  (setq marj--threads nil marj--received nil marj--markers nil
        marj--unread nil marj--listed nil marj--hidden nil marj--arrived-resolvers nil)
  (when marj--margin-before
    (setq-local left-margin-width (car marj--margin-before))
    (setq marj--margin-before nil)
    (dolist (window (get-buffer-window-list nil nil t))
      (set-window-margins window left-margin-width (cdr (window-margins window)))))
  (remove-hook 'after-change-functions #'marj--recheck-markers t)
  (remove-hook 'window-size-change-functions #'marj--resized t))

(defun marj-set-threads (raw-threads unread-ids &optional unread-resolutions)
  "Install RAW-THREADS, from a notification, in the current buffer.
UNREAD-IDS are the comments the server says you haven't read, and
UNREAD-RESOLUTIONS the unread resolutions among them, each a plist
\(:resolves :author :by).  Returns the comments unread now that it didn't
list before, for announcing; `marj-arrival-resolver' says which of them
arrived as a resolution.  A comment the buffer didn't have before arrives
as a reply."
  (let* ((threads (mapcar #'marj--thread-from raw-threads))
         (previous marj--received)
         (known (make-hash-table :test #'equal))
         (resolver (make-hash-table :test #'equal))
         (resolvers (make-hash-table :test #'equal))
         (listed (make-hash-table :test #'equal))
         (listed-before (or marj--listed (make-hash-table :test #'equal)))
         (hidden (make-hash-table :test #'equal))
         (unread (make-hash-table :test #'equal))
         (arrived nil))
    (mapc (lambda (id) (puthash id t listed)) unread-ids)
    (dolist (thread marj--threads)
      (dolist (comment (marj-thread-comments thread))
        (puthash (marj-comment-id comment) t known)))
    (dolist (resolution unread-resolutions)
      (unless (gethash (plist-get resolution :resolves) resolver)
        (puthash (plist-get resolution :resolves) (plist-get resolution :author) resolver)))
    (when marj--hidden
      (maphash (lambda (id _) (when (gethash id listed) (puthash id t hidden))) marj--hidden))
    (dolist (thread threads)
      (dolist (comment (marj-thread-comments thread))
        (let ((id (marj-comment-id comment)))
          (when (and (gethash id listed) (not (gethash id hidden)))
            (puthash id t unread)
            (unless (gethash id listed-before)
              (push comment arrived)
              (when (and (gethash id resolver) (or (not previous) (gethash id known)))
                (puthash id (gethash id resolver) resolvers)))))))
    (remove-overlays nil nil 'marj t)
    (setq marj--threads threads marj--received t marj--unread unread marj--listed listed
          marj--hidden hidden marj--arrived-resolvers resolvers
          marj--markers nil)
    (save-restriction
      (widen)
      (dolist (thread threads)
        (when (marj-thread-anchor thread) (marj--draw-anchor thread)))
      (marj--place-markers))
    (add-to-invisibility-spec 'marj-marker)
    (add-hook 'after-change-functions #'marj--recheck-markers nil t)
    (add-hook 'window-size-change-functions #'marj--resized nil t)
    (if threads (marj--show-margin) (marj-forget-margin))
    (marj-check-markers)
    ;; a marker already out of place (the threads describe an older text) can't
    ;; be followed; ask for threads that match the buffer now
    (when (< (length marj--markers)
             (apply #'+ (mapcar (lambda (thread) (length (marj-thread-markers thread))) threads)))
      (funcall marj-stale-function (current-buffer)))
    (nreverse arrived)))

(defun marj-forget-margin ()
  (when marj--margin-before
    (setq-local left-margin-width (car marj--margin-before))
    (setq marj--margin-before nil)))

;;; Finding threads

(defun marj--past-hidden-markers (point)
  "POINT, or the end of the hidden markers it is in or before.
A Markdown anchor starts after its hidden opening marker, which may start
the line, where C-a leaves point."
  (let ((moved t))
    (while moved
      (setq moved nil)
      (dolist (marker marj--markers)
        (let ((overlay (car marker)))
          (when (and (nth 3 marker)
                     (<= (overlay-start overlay) point)
                     (< point (overlay-end overlay))
                     (not (string-suffix-p "\n" (nth 1 marker))))
            (setq point (overlay-end overlay) moved t))))))
  point)

(defun marj-thread-at (point)
  "The innermost unresolved thread whose anchor holds POINT, else the innermost
resolved one.  An empty anchor holds its whole line, and a hidden marker
counts as the text after it."
  (save-restriction
    (widen)
    (marj--thread-at point)))

(defun marj--thread-at (point)
  (let* ((best nil) (best-size nil)
         (point (marj--past-hidden-markers point))
         (line (line-number-at-pos point t)))
    (dolist (thread marj--threads)
      (when-let* ((range (marj-anchor-range thread)))
        (let* ((start (car range)) (end (cdr range))
               (holds (if (= start end)
                          (= line (line-number-at-pos start t))
                        (and (>= point start) (< point end))))
               (size (+ (- end start)
                        (if (marj-comment-resolved (marj-thread-root thread))
                            most-positive-fixnum 0))))
          (when (and holds (or (null best-size) (< size best-size)))
            (setq best thread best-size size)))))
    best))

(defun marj-unread-thread (point step)
  "The next (STEP 1) or previous (-1) thread from POINT with an unread comment,
by where its anchor is now, wrapping around; nil when none is."
  (let ((found (sort (cl-loop for thread in marj--threads
                              for range = (marj-anchor-range thread)
                              when (and range (marj-thread-unread-p thread))
                              collect (cons (car range) thread))
                     (lambda (a b) (< (car a) (car b))))))
    (when found
      (if (> step 0)
          (cdr (or (cl-find-if (lambda (x) (> (car x) point)) found) (car found)))
        (cdr (or (cl-find-if (lambda (x) (< (car x) point)) found :from-end t)
                 (car (last found))))))))

(defun marj-arrival-resolver (id &optional buffer)
  "Who resolved comment ID in BUFFER, when the latest notification
brought it as a resolution."
  (with-current-buffer (or buffer (current-buffer))
    (and marj--arrived-resolvers (gethash id marj--arrived-resolvers))))

(defun marj-find-comment (id)
  "The thread holding comment ID, and the comment, as (THREAD . COMMENT)."
  (cl-loop for thread in marj--threads
           for comment = (cl-find id (marj-thread-comments thread)
                                  :key #'marj-comment-id :test #'equal)
           when comment return (cons thread comment)))

(provide 'marj-buffer)
;;; marj-buffer.el ends here
