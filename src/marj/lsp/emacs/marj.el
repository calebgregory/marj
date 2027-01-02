;;; marj.el --- review comments kept in the file they are about  -*- lexical-binding: t; -*-

;; Package-Requires: ((emacs "30.1"))

;;; Commentary:

;; marj's emacs client: it draws the threads `marj lsp' sends and writes
;; comments through the server's commands.  The server owns the format: we
;; never write a marker or a record ourselves.
;;
;;   (add-to-list 'load-path <`marj editor emacs-path'>)
;;   (require 'marj)
;;   (marj-setup)
;;
;;   marj-connection  the server, document sync, and the edits it sends
;;   marj-buffer      each buffer's threads, anchors and hidden markers
;;   marj-panel       every thread beside the buffer
;;   marj-compose     the buffer you write a comment in
;;   marj-drafts      what you wrote, until the server confirms it
;;
;; The keys are under C-c ; (`marj-command-map').  C-c ; c comments: on code
;; it anchors a new thread on the region or the line; in the panel it replies
;; to the latest comment in the branch at point, asking which when several
;; are open below it, or when the region is active, to the comment it is in,
;; about that part of it.  C-c ; C there replies to
;; the comment at point, which can start a branch; `marj-reply-to' swaps the
;; two.  A lemon's reply that arrives while you work is announced and
;; marked unread until you read it in the panel.  README.md has the keys and
;; a recipe for evil.

;;; Code:

(require 'cl-lib)
(require 'subr-x)
(require 'autorevert)
(require 'xref)
(require 'marj-connection)
(require 'marj-buffer)
(require 'marj-drafts)
(require 'marj-compose)
(require 'marj-panel)

(defcustom marj-autosave 'config
  "Whether to save the file once the server confirms a change of yours.
That is a comment, reply, resolve, delete or move.  t saves it, so the
lemon hears of it at once; nil leaves a batch of comments to go out on one
save.  `config' takes `autosave_on_comment' from marj's config.toml, which
every editor shares."
  :type '(choice (const :tag "As marj's config.toml says" config)
                 (const :tag "Save after each change" t)
                 (const :tag "Don't save" nil))
  :group 'marj)

(defcustom marj-yield-function #'ignore
  "Called with a buffer that has no threads; non-nil leaves the comment and
panel keys to whatever else binds them there (another comment system)."
  :type 'function
  :group 'marj)

(defcustom marj-reply-to nil
  "Which comment `marj-comment' answers in the panel, with no region active.
`branch' is the latest comment in the branch at point, so a back-and-forth
stays in line, and when several branches are open below it, marj asks
which; `cursor' is the comment at point.  `marj-reply-other' answers the
other one.  Nil takes `reply_to' from marj's config.toml, which every
editor shares."
  :type '(choice (const :tag "As marj's config.toml says" nil)
                 (const :tag "The latest comment in the branch at point" branch)
                 (const :tag "The comment at point" cursor))
  :group 'marj)

(defcustom marj-auto-revert t
  "Non-nil turns on `auto-revert-mode' in marj's buffers when
`global-auto-revert-mode' is off, so a lemon's write reaches an unmodified
buffer."
  :type 'boolean
  :group 'marj)

(defvar marj--shared-reply-to 'branch
  "`reply_to' in marj's config.toml, as the server last sent it.")

(defvar marj--shared-autosave nil
  "`autosave_on_comment' in marj's config.toml, as the server last sent it.")

(defvar marj-mode)
(declare-function evil-visual-state-p "evil-states")
(declare-function evil-visual-type "evil-common")
(declare-function evil-exit-visual-state "evil-states")

(defvar-local marj--asked-at nil "The version we last asked for threads at.")
(put 'marj--asked-at 'permanent-local t)

;;; Keys

(defvar-keymap marj-command-map
  :doc "marj's commands, under C-c ; in `marj-mode' and the panel."
  "c" #'marj-comment
  "C" #'marj-reply-other
  "r" #'marj-resolve
  "x" #'marj-delete
  "m" #'marj-move
  "p" #'marj-toggle-panel
  "t" #'marj-show-thread
  "u" #'marj-toggle-unread
  "U" #'marj-open-unread-file
  "n" #'marj-next-unread
  "N" #'marj-previous-unread
  "w" #'marj-toggle-autosave
  "h" #'marj-toggle-markers
  "d" #'marj-list-drafts)

(defvar-keymap marj-unread-repeat-map
  :doc "Repeat the unread jumps with n and N, under `repeat-mode'."
  :repeat t
  "n" #'marj-next-unread
  "N" #'marj-previous-unread)

(defvar-keymap marj-mode-map
  "C-c ;" marj-command-map)

(keymap-set marj-panel-mode-map "C-c ;" marj-command-map)

;;; Small things

(defun marj--say (format-string &rest arguments)
  (message "marj: %s" (apply #'format format-string arguments)))

(defun marj--key (command)
  "The key that runs COMMAND where you are, as text."
  (with-current-buffer (window-buffer (selected-window))
    (let ((keys (where-is-internal command nil t)))
      (if keys (key-description keys) (format "M-x %s" command)))))

(defun marj--reply-to ()
  (or marj-reply-to marj--shared-reply-to))

(defun marj--autosave-p ()
  (if (eq marj-autosave 'config) marj--shared-autosave marj-autosave))

(defun marj--in-panel-p ()
  (derived-mode-p 'marj-panel-mode))

(defun marj--error-text (error)
  (or (plist-get error :message) (format "%S" error)))

(defun marj--save-if-auto (buffer)
  "Save BUFFER after a confirmed change, when `marj--autosave-p' says to.
A warning about the change shows again after the save, whose own messages
replace it.  (`save-silently' wouldn't keep it: it clears the echo area.)"
  (when (and (marj--autosave-p) (buffer-live-p buffer) (buffer-modified-p buffer))
    (condition-case oops
        (let ((warning (marj--take-warning)))
          (with-current-buffer buffer (save-buffer))
          (when warning
            (let ((message-log-max nil))  ; *Messages* has it already
              (message "%s" warning))))
      (error (marj--say "couldn't save the file, so the lemon won't hear of it until you do: %s"
                        (error-message-string oops))))))

;;; What the server sends

(defun marj--on-stale (buffer)
  "BUFFER's threads no longer match it: ask for them again, once per version."
  (with-current-buffer buffer
    (unless (eql marj--asked-at marj--version)
      (setq marj--asked-at marj--version)
      (marj-run buffer "marj.refresh" (lambda () (list :uri marj--uri)) #'ignore))))

(setq marj-stale-function #'marj--on-stale)

(defun marj--fit (text room)
  "TEXT cut by display width to ROOM columns, with an ellipsis.
Nil if none of it fits."
  (let ((cut (truncate-string-to-width text (max 0 (1- room)))))
    (and (not (string-empty-p cut)) (concat cut "…"))))

(defun marj--show-unread-line (buffer arrived)
  "Say what ARRIVED in BUFFER, if anything, and how many comments you haven't read.
It keeps to one line, so the echo area never grows: the key hint goes
first, then the reply's text shrinks, then only who replied is left.  Only
an arrival goes into *Messages*."
  (let* ((name (file-name-nondirectory (or (buffer-file-name buffer) (buffer-name buffer))))
         (count (marj-unread-count buffer))
         (first (car arrived))
         ;; several say how many, and call none a reply when a resolution is among them
         (news (cond ((null (cdr arrived)) "")
                     ((cl-some (lambda (c) (marj-arrival-resolver (marj-comment-id c) buffer)) arrived)
                      (format "%d new · " (length arrived)))
                     (t (format "%d new comments · " (length arrived)))))
         (left (if (> count 0) (format "%d unread in %s" count name)
                 (format "nothing unread in %s" name)))
         (here (window-buffer (selected-window)))
         (in-front (eq here buffer))
         (in-panel (eq here (marj-panel-buffer)))
         ;; a key only where it reaches this file
         (hint (cond ((= count 0) "")
                     ((and (marj-panel-open-p) (eq (marj-panel-source) buffer) (or in-front in-panel))
                      (format "  (%s for the next)" (marj--key 'marj-next-unread)))
                     ((and in-front (not (marj-panel-open-p)))
                      (format "  (%s to see)" (marj--key 'marj-toggle-panel)))
                     (t "")))
         (room (1- (window-width (minibuffer-window))))
         (width (lambda (&rest parts) (string-width (apply #'concat "marj: " parts)))))
    (when (and first (null (cdr arrived)))
      ;; a resolution says who resolved it and what, from the comment it resolves
      (let* ((resolver (marj-arrival-resolver (marj-comment-id first) buffer))
             (author (or resolver (marj-comment-author first)))
             (did (if resolver "resolved" "replied"))
             (said (car (split-string (marj-comment-body first) "\n"))))
        (setq news (format "%s %s: %s · " author did said))
        (when (> (funcall width news left hint) room) (setq hint ""))
        (let ((spare (- room (funcall width (format "%s %s:  · " author did) left hint))))
          (when (> (string-width said) spare)
            (let ((cut (marj--fit said spare)))
              (setq news (if cut (format "%s %s: %s · " author did cut)
                           (format "%s %s · " author did))))))))
    (when (> (funcall width news left hint) room) (setq hint ""))
    (when (> (funcall width news left hint) room) (setq news ""))
    (let ((message-log-max (and arrived message-log-max)))
      (message "%s" (concat (propertize "marj" 'face (if (> count 0) 'marj-unread 'default))
                            ": " news left hint)))))

(defun marj--on-threads (params)
  (when-let* ((reply-to (plist-get (plist-get params :config) :reply_to)))
    (setq marj--shared-reply-to (intern reply-to)))
  (when-let* ((autosave (plist-get (plist-get params :config) :autosave_on_comment)))
    (setq marj--shared-autosave (eq autosave t))) ; false arrives as `:json-false'
  (let ((buffer (marj--buffer-for-uri (plist-get params :uri))))
    (when buffer
      (with-current-buffer buffer
        (let ((version (plist-get params :version)))
          (if (and version (/= version marj--version))
              ;; threads for an older text would place anchors from text that has
              ;; moved since; keep what we have and ask for threads for it now
              (marj--on-stale buffer)
            (let ((arrived (marj-set-threads (append (plist-get params :threads) nil)
                                             (append (plist-get params :unread) nil)
                                             (append (plist-get params :unread_resolutions) nil))))
              (when arrived (marj--show-unread-line buffer arrived)))
            ;; the panel follows you, not the server
            (when (eq (window-buffer (selected-window)) buffer) (marj-panel-follow buffer))
            (when (eq (marj-panel-source) buffer) (marj-panel-draw))
            (marj--try-reveal)))))))

(defun marj-open-unread-file ()
  "Open the unread file marj's config names, where it is shown, else in a new tab.
kint rewrites it while it is open, and marj's buffers revert by themselves
\(`marj-auto-revert'), so it stays current.  \[xref-find-definitions] on a
line there opens the panel at that comment, reading nothing.  A file that
doesn't exist yet isn't visited, so no empty buffer stands at its path."
  (interactive)
  (let* ((connection (or (cl-find-if #'jsonrpc-running-p
                                     (hash-table-values marj--connections))
                         (marj-connection default-directory)))
         (answer (jsonrpc-request connection :workspace/executeCommand
                                  (list :command "marj.unread_file" :arguments [])
                                  :timeout 10))
         (path (plist-get answer :path))
         (buffer (and (stringp path) (find-buffer-visiting path)))
         (tab (and buffer (fboundp 'tab-bar-get-buffer-tab)
                   (tab-bar-get-buffer-tab buffer t))))
    (cond
     ((not (stringp path)) (marj--say "no unread file: %s" (plist-get answer :why)))
     ((not (file-exists-p path)) (marj--say "nothing is unread"))
     ((and buffer (get-buffer-window buffer)) (select-window (get-buffer-window buffer)))
     (tab
      (tab-bar-select-tab (1+ (alist-get 'index tab)))
      (when-let* ((window (get-buffer-window buffer))) (select-window window)))
     (t
      (when (fboundp 'tab-bar-new-tab) (tab-bar-new-tab))
      ;; a buffer visiting it already reverts by itself; visiting it again would ask
      ;; about a change on disk
      (if buffer (switch-to-buffer buffer) (find-file path))))))

;;; Following a link to a comment

(defvar marj--definition-asked nil
  "Non-nil while our \"go to definition\" waits for its answer.
xref jumps as soon as it has the answer, before any timer runs, so a
reveal held while this is set comes after the jump.")

(defvar marj--pending-reveal nil
  "The server's last `marj/reveal': (PATH THREAD-ID COMMENT-ID FOCUS DEADLINE).
It comes after the show or the `xref-find-definitions' answer that goes with it,
but can still come before emacs has visited the file, had its threads, or
jumped, so we hold it until the selected window shows the file with its
threads, for a few seconds.")

(defvar marj--reveal-timer nil "Tries `marj--pending-reveal' until it is done.")

(defun marj--on-reveal (params)
  (let ((comment (plist-get params :comment)))
    (setq marj--pending-reveal
          (list (marj--path-of-uri (plist-get params :uri)) (plist-get params :thread)
                (and (stringp comment) comment) (eq (plist-get params :focus) t)
                (+ (float-time) 5))))
  ;; the server sends it after the jump or show that goes with it, but the file may still be
  ;; loading or waiting for its threads, so we try until it is done or too old
  (when (timerp marj--reveal-timer) (cancel-timer marj--reveal-timer))
  (setq marj--reveal-timer (run-at-time 0 0.1 #'marj--try-reveal)))

(defun marj--try-reveal ()
  (pcase-let ((`(,path ,thread-id ,comment-id ,focus ,deadline) marj--pending-reveal))
    (cond
     ((null marj--pending-reveal))
     ((> (float-time) deadline) (setq marj--pending-reveal nil))
     (t
      (when-let* ((buffer (find-buffer-visiting path))
                  ;; with focus, once the jump has taken you there; without, once it shows
                  ((if focus (eq (window-buffer (selected-window)) buffer)
                     (get-buffer-window buffer)))
                  ((buffer-local-value 'marj--received buffer))
                  ;; not while our "go to definition" waits for its answer: a link in the
                  ;; file itself is in the buffer already, and the reveal can come first
                  ((not marj--definition-asked))
                  (thread (cl-find-if (lambda (each)
                                        (equal (marj-comment-id (marj-thread-root each)) thread-id))
                                      (buffer-local-value 'marj--threads buffer))))
        (setq marj--pending-reveal nil)
        (marj-panel-reveal buffer thread comment-id focus))))
    (when (and (null marj--pending-reveal) (timerp marj--reveal-timer))
      (cancel-timer marj--reveal-timer)
      (setq marj--reveal-timer nil))))

(defconst marj--markdown-link
  "\\[\\(?:\\\\.\\|[^]\\\\]\\)*\\](\\(?:<\\(\\(?:\\\\.\\|[^>\\\\\n]\\)*\\)>\\|\\([^)[:space:]]+\\)\\))"
  "A whole Markdown link: its label, then its target in angle brackets (group 1)
or bare (group 2), as `marj.comments.links' reads one.")

(defun marj--on-comment-link-p ()
  "Whether point is in a Markdown link to a comment: a file's absolute path, then
`#marj:' and the comment's id."
  (let ((here (point)) (found nil))
    (save-excursion
      (goto-char (line-beginning-position))
      (while (and (not found) (re-search-forward marj--markdown-link (line-end-position) t))
        (when (and (<= (match-beginning 0) here) (< here (match-end 0))
                   (string-match-p "\\`/.*#marj:[^[:space:]#]+\\'"
                                   (or (match-string 1) (match-string 2))))
          (setq found t))))
    found))

(defun marj--xref-backend ()
  "marj answers `xref-find-definitions' on a link to a comment in Markdown.
It leaves everything else to the other backends."
  (when (and marj-mode marj--connection buffer-file-name
             (equal (marj-kind buffer-file-name) "markdown")
             (marj--on-comment-link-p))
    'marj))

(cl-defmethod xref-backend-identifier-at-point ((_backend (eql marj)))
  (propertize "the comment linked here" 'marj-position (marj--position-at (point))))

(cl-defmethod xref-backend-definitions ((_backend (eql marj)) identifier)
  (marj--flush)
  (let ((locations (let ((marj--definition-asked t))
                     (jsonrpc-request
                      marj--connection :textDocument/definition
                      (list :textDocument (list :uri marj--uri)
                            :position (get-text-property 0 'marj-position identifier))
                      :timeout 10))))
    (mapcar (lambda (location)
              (let ((start (plist-get (plist-get location :range) :start)))
                (xref-make "comment"
                           (xref-make-file-location
                            (marj--path-of-uri (plist-get location :uri))
                            (1+ (plist-get start :line)) (plist-get start :character)))))
            (and (sequencep locations) (append locations nil)))))

(defun marj--usable-frame-p (frame)
  (and (frame-live-p frame) (frame-visible-p frame)
       ;; a daemon's own frame has no terminal you can see
       (not (and (daemonp) (equal (terminal-name (frame-terminal frame)) "initial_terminal")))))

(defun marj--frame-beside ()
  "The frame a lemon's `marj editor open' shows a file in: the one you last used."
  (cl-find-if #'marj--usable-frame-p (cons (selected-frame) (frame-list))))

(defun marj--window-to-split (frame)
  (let ((window (frame-selected-window frame)))
    (if (or (window-parameter window 'window-side) (window-minibuffer-p window))
        (get-largest-window frame)
      window)))

(defun marj--show-document (params)
  "`marj editor open': show the file in a window of the frame you last used,
splitting one if none shows it, and leave point where it was unless the
lemon asked for focus."
  (let* ((uri (plist-get params :uri))
         (path (marj--path-of-uri uri))
         (focus (eq (plist-get params :takeFocus) t))
         (selection (plist-get params :selection))
         (frame (marj--frame-beside)))
    (cond
     ((eq (plist-get params :external) t) (browse-url uri) '(:success t))
     ((or (null path) (null frame)) '(:success :json-false))
     (t
      (let* ((buffer (find-file-noselect path))
             (before (frame-selected-window frame))
             (window (or (get-buffer-window buffer frame)
                         (let ((new (split-window (marj--window-to-split frame) nil 'right)))
                           (set-window-buffer new buffer)
                           new))))
        (if (and (eq window before) (not focus))
            ;; you are in that window: moving its point would be taking it, so we
            ;; say where instead
            (when selection
              (marj--say "%s, line %d" (abbreviate-file-name path)
                         (1+ (plist-get (plist-get selection :start) :line))))
          (when selection
            (let ((point (with-current-buffer buffer (marj--point-at (plist-get selection :start)))))
              (set-window-point window point)
              (with-selected-window window (recenter))))
          (when focus
            (select-frame-set-input-focus frame)
            (select-window window)))
        '(:success t))))))

;;; Reading

(defun marj--seen (buffer comment)
  "You read COMMENT of BUFFER in the panel: kint's deliveries drop it."
  (let ((cleared (marj-mark-seen buffer comment)))
    (when cleared
      (when (eq (marj-panel-source) buffer) (marj-panel-draw))
      (marj--show-unread-line buffer nil)
      (marj-run buffer "marj.seen" (lambda () (list :uri marj--uri :ids (vconcat cleared)))
                #'ignore))))

(setq marj-panel-visit-function #'marj--seen)

(defun marj--follow-selected (&optional _frame)
  (let ((buffer (window-buffer (selected-window))))
    (when (buffer-local-value 'marj--received buffer)
      (marj-panel-follow buffer)
      (marj--try-reveal))))

;;; Writing

(defun marj--chosen-range ()
  "The region, or the line, as (START . END); nil, having said why, for a block."
  (cond
   ((or (bound-and-true-p rectangle-mark-mode)
        (and (fboundp 'evil-visual-state-p) (evil-visual-state-p)
             (eq (evil-visual-type) 'block)))
    (marj--say "a block selection can't be commented; select lines or characters")
    nil)
   ((region-active-p) (cons (region-beginning) (region-end)))
   (t (cons (line-beginning-position) (line-end-position)))))

(defun marj--end-selection ()
  (if (and (fboundp 'evil-visual-state-p) (evil-visual-state-p))
      (evil-exit-visual-state)
    (deactivate-mark)))

(defun marj--keep (draft text)
  (marj-draft-returned draft)
  (marj--say "%s Your draft is kept; %s offers it again." text
             ;; a reply's draft is offered on the comment it answers, which may
             ;; not be the latest now
             (if (equal (plist-get draft :kind) "reply")
                 (format "%s on that comment"
                         (marj--key (if (eq (marj--reply-to) 'cursor) 'marj-comment 'marj-reply-other)))
               (marj--key 'marj-comment))))

(defun marj--comment-on-code (buffer range)
  (let* ((start (car range)) (end (cdr range))
         (selected (buffer-substring-no-properties start end))
         (still-selected (lambda ()
                           (with-current-buffer buffer
                             (and (<= end (point-max))
                                  (equal (buffer-substring-no-properties start end) selected))))))
    (marj-compose-open
     :path (file-truename (buffer-file-name buffer)) :source buffer :kind "comment" :title "Comment"
     :on-submit
     (lambda (draft)
       (marj-run
        buffer "marj.comment"
        (lambda ()
          ;; you may have typed, or emacs reloaded the file, since you chose the text
          (if (not (funcall still-selected))
              (progn (marj--keep draft "The text you selected has changed; select it again.") nil)
            (list :uri marj--uri
                  :range (list :start (marj--position-at start) :end (marj--position-at end))
                  :body (plist-get draft :body))))
        (lambda (error _)
          (cond ((null error) (marj-draft-confirmed draft) (marj--save-if-auto buffer))
                ((equal (marj-refusal-reason error) "moved")
                 (marj--keep draft "The buffer changed while the comment was written; select the text again."))
                (t (marj--keep draft (marj--error-text error))))))))))

(defun marj--branch-end (source thread comment)
  "The comment of SOURCE's THREAD a reply to the conversation at COMMENT goes to.
It is the end of COMMENT's branch, or when several branches are open below
it, the one you choose; nil when you choose none, or one that is gone."
  (let ((ends (delq nil (mapcar (lambda (id)
                                  (cl-find id (marj-thread-comments thread)
                                           :key #'marj-comment-id :test #'equal))
                                (marj-comment-branch-ends comment))))
        (first-line (lambda (c) (car (split-string (marj-comment-body c) "\n")))))
    (if (null (cdr ends))
        (or (car ends) comment)
      (marj--still-open
       source comment
       (funcall marj-compose-choose-function "Reply to which comment? "
                (append
                 (mapcar (lambda (end)
                           ;; the time, since two may start with the same words
                           (cons (format "%s · %s: %s" (marj-comment-author end)
                                         (marj--when (marj-comment-at end)) (funcall first-line end))
                                 end))
                         ends)
                 (list (cons (format "This comment: %s" (funcall first-line comment)) comment))))))))

(defun marj--still-open (source comment chosen)
  "CHOSEN as it is now in SOURCE, if a reply at COMMENT can still go there.
The threads can change while you choose, and the file can close; then say so."
  (when chosen
    (let* ((find (lambda (id)
                   (and (buffer-live-p source)
                        (cdr (with-current-buffer source (marj-find-comment id))))))
           (now (funcall find (marj-comment-id comment)))
           (id (marj-comment-id chosen))
           ;; it would hide your reply; resolved before, you replied there knowing
           (resolved-meanwhile (and now (marj-comment-resolved now)
                                    (not (marj-comment-resolved comment)))))
      (if (and now (not resolved-meanwhile)
               (or (equal id (marj-comment-id now)) (member id (marj-comment-branch-ends now))))
          (funcall find id)
        (marj--say "the thread changed while you chose; reply again to choose from it as it is now")
        nil))))

(defun marj--reply (source to)
  "Reply in the panel to the comment TO says, `branch' or `cursor'.
With the region active, reply to the comment it is in, about that part."
  (let (comment span)
    (if (region-active-p)
        (pcase-let ((`(,found ,found-span) (marj-panel-span (region-beginning) (region-end))))
          (setq comment found span found-span)
          (marj--end-selection)
          (unless comment
            (marj--say "select text inside one comment to reply about it")))
      (pcase-let ((`(,_ ,thread ,here) (marj--panel-target)))
        (setq comment (if (and here (eq to 'branch)) (marj--branch-end source thread here) here))))
    (when comment
      (marj-compose-open
       :path (file-truename (buffer-file-name source)) :source source :kind "reply"
       :re (marj-comment-id comment)
       :title (format "Reply to %s" (marj-comment-author comment))
       :span span
       ;; the text the span covers, so we can tell at sending that it still says that
       :quote (and span (substring (marj-comment-body comment) (nth 0 span) (nth 1 span)))
       :on-submit
       (lambda (draft)
         (let ((draft-span (append (plist-get draft :span) nil)))
           (marj-run
            source "marj.reply"
            (lambda ()
              (let* ((parent (cdr (marj-find-comment (plist-get draft :re))))
                     (now (and draft-span parent
                               (ignore-errors (substring (marj-comment-body parent)
                                                         (nth 0 draft-span) (nth 1 draft-span))))))
                (if (and draft-span (not (equal now (plist-get draft :quote))))
                    (progn (marj--keep draft "The comment you replied about no longer says what you selected; select it again.")
                           nil)
                  ;; the server checks the quote too, against the text it edits
                  `(:uri ,marj--uri :re ,(plist-get draft :re) :body ,(plist-get draft :body)
                         ,@(when draft-span
                             (list :span (vconcat draft-span) :quote (plist-get draft :quote)))))))
            (lambda (error _)
              (if error
                  (marj--keep draft (marj--error-text error))
                (marj-draft-confirmed draft)
                (marj--save-if-auto source))))))))))

(defun marj--finish (buffer)
  (lambda (error _)
    (if error
        (marj--say "%s" (marj--error-text error))
      (marj--save-if-auto buffer))))

(defun marj--resolve (source comment)
  (if (marj-comment-resolved comment)
      (marj--say "that comment is resolved already")
    (marj-run source "marj.resolve"
              (lambda () (list :uri marj--uri :id (marj-comment-id comment)))
              (marj--finish source))))

(defun marj--delete (source thread comment)
  "Delete COMMENT of THREAD and every reply below it; the first comment takes
the thread."
  (let* ((below (length (marj-comments-below thread comment)))
         (what (if (eq comment (marj-thread-root thread)) "this thread"
                 (format "%s's comment" (marj-comment-author comment))))
         (question (if (> below 0)
                       (format "Delete %s and %d %s below it? " what below
                               (if (= below 1) "reply" "replies"))
                     (format "Delete %s? " what))))
    (when (yes-or-no-p question)
      (marj-run source "marj.delete"
                (lambda () (list :uri marj--uri :id (marj-comment-id comment)))
                (marj--finish source)))))

(defun marj--panel-target ()
  "The source, thread and comment under point in the panel."
  (let ((row (marj-panel--row)))
    (when row
      (list (marj-panel-source) (plist-get row :thread)
            (or (plist-get row :comment) (marj-thread-root (plist-get row :thread)))))))

(defun marj--yield-p ()
  (and (not marj--threads) (funcall marj-yield-function (current-buffer))))

(defun marj--yield ()
  "Run what the keys that ran this command would run without `marj-mode'."
  (let* ((keys (this-command-keys-vector))
         (other (let ((marj-mode nil)) (key-binding keys t))))
    (if (and other (commandp other) (not (eq other this-command)))
        (call-interactively other)
      (marj--say "nothing else takes %s here" (key-description keys)))))

;;; Commands

(defun marj-comment ()
  "Comment on the region or the line; in the panel, reply.
The reply answers the comment `marj-reply-to' says, or the one the region is in."
  (interactive)
  (cond
   ((marj--in-panel-p)
    (when (marj-panel-source) (marj--reply (marj-panel-source) (marj--reply-to))))
   ((marj--yield-p) (marj--yield))
   ((not marj-mode) (marj--say "this buffer isn't one marj reads"))
   (t (let ((range (marj--chosen-range)))
        (when range
          (marj--end-selection)
          (marj--comment-on-code (current-buffer) range))))))

(defun marj-reply-other ()
  "In the panel, reply to the comment `marj-comment' doesn't: the one at point.
With `marj-reply-to' set to `cursor', it is the latest in the branch at point."
  (interactive)
  (cond
   ((not (marj--in-panel-p)) (marj--say "this replies to a comment in the thread panel"))
   ((marj-panel-source)
    (marj--reply (marj-panel-source) (if (eq (marj--reply-to) 'cursor) 'branch 'cursor)))))

(defun marj-resolve ()
  "Resolve the thread here; in the panel, the comment here and its replies."
  (interactive)
  (if (marj--in-panel-p)
      (pcase-let ((`(,source ,_ ,comment) (marj--panel-target)))
        (when comment (marj--resolve source comment)))
    (let ((thread (marj-thread-at (point))))
      (if thread (marj--resolve (current-buffer) (marj-thread-root thread))
        (marj--say "no thread here")))))

(defun marj-delete ()
  "Delete the thread here; in the panel, the comment here and its replies."
  (interactive)
  (if (marj--in-panel-p)
      (pcase-let ((`(,source ,thread ,comment) (marj--panel-target)))
        (when comment (marj--delete source thread comment)))
    (let ((thread (marj-thread-at (point))))
      (if thread (marj--delete (current-buffer) thread (marj-thread-root thread))
        (marj--say "no thread here")))))

(defun marj-move ()
  "Move a thread's anchor to the region.
Asks which thread when the file has several."
  (interactive)
  (if (not (region-active-p))
      (marj--say "select the text to move a thread to, then %s" (marj--key 'marj-move))
    (let* ((range (marj--chosen-range))
           (buffer (current-buffer))
           (threads marj--threads))
      (when range
        (marj--end-selection)
        (let* ((start (car range)) (end (cdr range))
               (selected (buffer-substring-no-properties start end))
               (thread (cond ((null threads) (marj--say "no thread in this file to move") nil)
                             ((null (cdr threads)) (car threads))
                             (t (funcall marj-compose-choose-function "Move which thread here? "
                                         (mapcar (lambda (thread)
                                                   (let ((root (marj-thread-root thread)))
                                                     (cons (format "%s: %s" (marj-comment-author root)
                                                                   (car (split-string (marj-comment-body root) "\n")))
                                                           thread)))
                                                 threads))))))
          (when thread
            (marj-run
             buffer "marj.reanchor"
             (lambda ()
               ;; the buffer may have changed or reloaded since you selected
               (if (not (and (<= end (point-max))
                             (equal (buffer-substring-no-properties start end) selected)))
                   (progn (marj--say "the text you selected has changed; select it again") nil)
                 (list :uri marj--uri :id (marj-comment-id (marj-thread-root thread))
                       :range (list :start (marj--position-at start) :end (marj--position-at end)))))
             (marj--finish buffer))))))))

(defun marj-toggle-panel ()
  "Show or hide the thread panel."
  (interactive)
  (cond ((marj--in-panel-p) (marj-panel-close))
        ((marj--yield-p) (marj--yield))
        (t (marj-panel-toggle (current-buffer)))))

(defun marj-show-thread ()
  "Move to the thread here in the panel, onto its first unread comment."
  (interactive)
  (let ((thread (and (not (marj--in-panel-p)) (marj-thread-at (point)))))
    (if thread (marj-panel-show-thread (current-buffer) thread)
      (marj--say "no thread here"))))

(defun marj-toggle-unread ()
  "Show only threads with unread comments in the panel, or all of them."
  (interactive)
  (marj-panel-toggle-unread (if (marj--in-panel-p) (marj-panel-source) (current-buffer))))

(defun marj--unread-step (step)
  (if (marj--in-panel-p)
      (unless (marj-panel-visit-unread step) (marj--say "nothing unread"))
    (let ((thread (marj-unread-thread (point) step)))
      (cond (thread (goto-char (car (marj-anchor-range thread))))
            ;; the anchors are where a jump goes, and an orphaned thread has none
            ((> (marj-unread-count) 0)
             (marj--say "unread only in orphaned threads (%s to see)" (marj--key 'marj-toggle-panel)))
            (t (marj--say "nothing unread"))))))

(defun marj-next-unread ()
  "Go to the next unread comment in the panel and read it.\nIn the file, go to the next thread with one, reading nothing."
  (interactive)
  (marj--unread-step 1))

(defun marj-previous-unread ()
  "Go to the previous unread comment in the panel and read it.\nIn the file, go to the previous thread with one, reading nothing."
  (interactive)
  (marj--unread-step -1))

(defun marj-toggle-autosave ()
  "Save the file after each confirmed comment, or stop."
  (interactive)
  (setq marj-autosave (not (marj--autosave-p)))
  (marj--say "saving after each comment is %s" (if marj-autosave "on" "off")))

(defun marj-toggle-markers ()
  "Show or hide the comment markers."
  (interactive)
  (setq marj-show-markers (not marj-show-markers))
  (dolist (buffer (buffer-list))
    (when (buffer-local-value 'marj--markers buffer) (marj-check-markers buffer))))

(define-derived-mode marj-drafts-mode special-mode "marj drafts"
  "The comments you wrote that the server never confirmed.")

(keymap-set marj-drafts-mode-map "RET" #'marj-drafts-visit)

(defun marj-drafts-visit ()
  "Visit the file of the draft on this line."
  (interactive)
  (let ((path (get-text-property (point) 'marj-draft-path)))
    (when path (find-file-other-window path))))

(defun marj-list-drafts ()
  "List the comments you wrote that the server never confirmed."
  (interactive)
  (let ((drafts (marj-drafts)))
    (if (null drafts)
        (marj--say "no drafts")
      (with-current-buffer (get-buffer-create "*marj drafts*")
        (let ((inhibit-read-only t))
          (marj-drafts-mode)
          (erase-buffer)
          (dolist (draft drafts)
            (insert (propertize
                     (format "%s  %s: %s\n" (abbreviate-file-name (plist-get draft :path))
                             (if (equal (plist-get draft :kind) "reply")
                                 (format "reply to %s" (plist-get draft :re))
                               "comment")
                             (car (split-string (plist-get draft :body) "\n")))
                     'marj-draft-path (plist-get draft :path))))
          (goto-char (point-min)))
        (pop-to-buffer (current-buffer))))))

;;; The mode

;;;###autoload
(define-minor-mode marj-mode
  "Review comments kept in the file, through `marj lsp'.

\\{marj-mode-map}"
  :lighter " marj"
  :keymap marj-mode-map
  (if marj-mode
      (progn
        (add-hook 'window-selection-change-functions #'marj--follow-selected)
        (add-hook 'window-buffer-change-functions #'marj--follow-selected)
        (add-hook 'xref-backend-functions #'marj--xref-backend -90 t)
        (when (and marj-auto-revert (not global-auto-revert-mode) (not auto-revert-mode))
          (auto-revert-mode 1))
        (condition-case oops
            (marj-open-document)
          (error (marj--say "couldn't start the server: %s" (error-message-string oops))
                 (setq marj-mode nil))))
    (remove-hook 'xref-backend-functions #'marj--xref-backend t)
    (marj-close-document)
    (marj-forget)))

(defun marj--turn-on ()
  (when (and buffer-file-name (marj-kind buffer-file-name))
    (marj-mode 1)))

;;;###autoload
(define-globalized-minor-mode global-marj-mode marj-mode marj--turn-on
  :group 'marj)

;;;###autoload
(defun marj-setup ()
  "Turn marj on in every Python, Markdown and HTML buffer, and start the server for
the current directory, so a lemon's `marj editor open' reaches this emacs
before you open a file."
  (global-marj-mode 1)
  (add-hook 'kill-emacs-hook #'marj-shutdown)
  (condition-case oops
      (marj-connection default-directory)
    (error (marj--say "couldn't start the server: %s" (error-message-string oops)))))

(provide 'marj)
;;; marj.el ends here
