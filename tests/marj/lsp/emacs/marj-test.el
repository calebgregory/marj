;;; marj-test.el --- marj's emacs client against a real `marj lsp'  -*- lexical-binding: t; -*-

;; test_emacs_client.py runs these in `emacs --batch' with the client (and
;; evil, when it is installed) on `load-path', `marj' on PATH, and WORK a
;; scratch directory holding a .git, so the server's workspace is WORK.  Each
;; test writes its own files under WORK and kills its buffers when it ends;
;; the server keeps running between tests, as it would in an editor.

;;; Code:

(require 'ert)
(require 'cl-lib)
(require 'marj)

(defvar marj-test--work (file-truename (file-name-as-directory (getenv "WORK"))))
(setq default-directory marj-test--work)
(setq auto-revert-use-notify nil auto-revert-interval 0.2)
(transient-mark-mode 1)  ; on in every interactive emacs, off in batch
(global-marj-mode 1)

;;; Helpers

(defun marj-test--wait (seconds predicate)
  "Run timers and process output until PREDICATE holds or SECONDS pass."
  (let ((deadline (+ (float-time) seconds)))
    (while (and (not (funcall predicate)) (< (float-time) deadline))
      (accept-process-output nil 0.02))
    (funcall predicate)))

(defun marj-test--settle (&optional seconds)
  (marj-test--wait (or seconds 0.3) #'ignore))

(defvar marj-test--counter 0)
(defvar-local marj-test--before nil)

(defun marj-test--file (name lines)
  "Write LINES to a fresh file called NAME under WORK; its path."
  (let* ((directory (expand-file-name (format "t%d/" (cl-incf marj-test--counter)) marj-test--work))
         (path (expand-file-name name directory)))
    (make-directory directory t)
    (with-temp-file path (insert (mapconcat #'identity lines "\n") "\n"))
    path))

(defun marj-test--visit (path)
  "Visit PATH in the selected window and wait for its threads."
  (find-file path)
  (should (marj-test--wait 10 (lambda () marj--received)))
  (current-buffer))

(defun marj-test--text (&optional buffer)
  (with-current-buffer (or buffer (current-buffer))
    (buffer-substring-no-properties (point-min) (point-max))))

(defun marj-test--has (text &optional buffer)
  (string-search text (marj-test--text buffer)))

(defun marj-test--keys (keys)
  (execute-kbd-macro (kbd keys)))

(defun marj-test--goto-line (line &optional column)
  (goto-char (point-min))
  (forward-line (1- line))
  (forward-char (or column 0)))

(defun marj-test--marj (&rest arguments)
  "Run `marj' with ARGUMENTS; (EXIT-CODE . OUTPUT)."
  (with-temp-buffer
    (let ((code (apply #'call-process "marj" nil t nil arguments)))
      (cons code (string-trim (buffer-string))))))

(defun marj-test--lemon-reply (path re body)
  "A lemon's reply to RE in PATH, written through `marj comments'; its id."
  (let ((result (marj-test--marj "comments" "reply" path "--re" re "--as" "BraveFig (Author)" body)))
    (should (= (car result) 0))
    (cdr result)))

(defvar marj-test--messages nil "What marj said, newest first.")

(defun marj-test--said (text)
  (cl-some (lambda (said) (string-search text said)) marj-test--messages))

(advice-add 'message :before
            (lambda (format-string &rest arguments)
              (when format-string
                (push (apply #'format-message format-string arguments) marj-test--messages))))

(defconst marj-test--seconds 60
  "How long one test may take.  A Lisp loop that lets emacs run timers (one that
waits for output, as `marj-test--wait' does) fails the test then; a loop that
never yields, or one inside emacs's C code, runs on until test_emacs_client.py
kills the run.")

(defmacro marj-test--with-work (&rest body)
  "Run BODY with drafts of its own, and kill every buffer it visited after.
BODY fails after `marj-test--seconds' if it lets emacs run timers by then."
  (declare (indent 0))
  `(let ((marj-drafts-directory (make-temp-file "marj-drafts-" t))
         (before (buffer-list))
         (marj-autosave nil)
         (marj-test--messages nil))
     (unwind-protect
         (with-timeout (marj-test--seconds
                        (ert-fail (format "the test ran past %d s" marj-test--seconds)))
           (delete-other-windows)
           ,@body)
       (marj-panel-close)
       (when marj-panel--unread-only (setq marj-panel--unread-only nil))
       (delete-other-windows)
       ;; the files it visited and what marj opened, not the server's own buffers
       (dolist (buffer (buffer-list))
         (unless (or (memq buffer before)
                     (not (or (buffer-file-name buffer)
                              (string-prefix-p "*marj " (buffer-name buffer)))))
           (with-current-buffer buffer (set-buffer-modified-p nil))
           (kill-buffer buffer))))))

(defun marj-test--python-file ()
  (marj-test--file
   "code.py"
   '("def f():"
     "    return 1"
     ""
     "x = 2"
     "# [marj:SleepRib]"
     "y = 3"
     "# [/marj:SleepRib]"
     ""
     "# [marj:threads]"
     "# {\"id\": \"SleepRib\", \"author\": \"Caleb Gregory\", \"at\": \"2026-11-19T19:40:00Z\", \"body\": \"why 3?\\nsecond line\"}"
     "# {\"id\": \"TinOwl\", \"re\": \"SleepRib\", \"span\": [0, 3], \"author\": \"BraveFig (Author)\", \"at\": \"2026-11-19T19:41:00Z\", \"body\": \"because\"}")))

(defun marj-test--anchored-text (thread)
  (let ((range (marj-anchor-range thread)))
    (and range (buffer-substring-no-properties (car range) (cdr range)))))

(defun marj-test--hidden-lines ()
  "The lines a marker overlay hides now."
  (let (lines)
    (dolist (marker marj--markers)
      (when (nth 3 marker)
        (push (line-number-at-pos (overlay-start (car marker))) lines)))
    (sort lines #'<)))

(defvar marj-test--sent nil
  "Each command the client sent, newest first: (COMMAND ARGUMENT TEXT), TEXT the
buffer's text in the argument's range when it went.")

(advice-add 'jsonrpc-async-request :before
            (lambda (_connection method params &rest _)
              (when (eq method :workspace/executeCommand)
                (let* ((argument (aref (plist-get params :arguments) 0))
                       (range (plist-get argument :range))
                       (buffer (marj--buffer-for-uri (plist-get argument :uri))))
                  (push (list (plist-get params :command) argument
                              (and range buffer
                                   (with-current-buffer buffer
                                     (buffer-substring-no-properties
                                      (marj--point-at (plist-get range :start))
                                      (marj--point-at (plist-get range :end))))))
                        marj-test--sent)))))

(defun marj-test--comment (keys body)
  "Press KEYS, which open a compose buffer, write BODY, and send it."
  (marj-test--keys keys)
  (should (derived-mode-p 'marj-compose-mode))
  (insert body)
  (marj-test--keys "C-c C-c"))

;;; Seeing comments

(ert-deftest marj-test-threads-arrive-and-draw ()
  (marj-test--with-work
    (marj-test--visit (marj-test--python-file))
    (should (= (length marj--threads) 1))
    (let ((thread (car marj--threads)))
      (should (= (length (marj-thread-comments thread)) 2))
      (should (equal (marj-test--anchored-text thread) "y = 3\n"))
      (should (eq (marj-thread-at (progn (marj-test--goto-line 6 2) (point))) thread))
      (should-not (marj-thread-at (progn (marj-test--goto-line 4) (point))))
      ;; the margin mark and the hint
      (should (string-search "┃" (format "%S" (overlay-get (marj-thread-overlay thread) 'before-string))))
      (should (string-search "Caleb Gregory: why 3? (+1)"
                             (overlay-get (marj-thread-hint thread) 'after-string))))
    (should (equal (marj-test--hidden-lines) '(5 7)))
    (should (>= left-margin-width 1))))

(ert-deftest marj-test-a-hidden-marker-line-lends-no-line-its-number ()
  (marj-test--with-work
    (marj-test--visit (marj-test--python-file))
    ;; hidden from the line break before it, so line 6 starts its own screen line
    (let ((hider (nth 3 (car marj--markers))))
      (should (= (overlay-start hider) (save-excursion (marj-test--goto-line 4) (line-end-position))))
      (should (= (overlay-end hider) (save-excursion (marj-test--goto-line 5) (line-end-position)))))
    ;; the hint shows past the closing marker's hidden range, where nothing shows inside
    (let ((hint (marj-thread-hint (car marj--threads))))
      (should (= (overlay-start hint) (save-excursion (marj-test--goto-line 7) (line-end-position))))
      (should-not (invisible-p (overlay-start hint))))
    ;; a resized window draws the hint again, on a line of its own when it would wrap
    (split-window-right 30)
    (marj--resized (selected-window))
    (should (string-prefix-p "\n" (overlay-get (marj-thread-hint (car marj--threads)) 'after-string)))
    (delete-other-windows)
    ;; text typed at the end of the line before shows
    (marj-test--goto-line 4)
    (end-of-line)
    (insert " # typed")
    (marj-check-markers)
    (should-not (invisible-p (1- (point))))))

(ert-deftest marj-test-the-anchor-highlight-stops-before-the-line-break ()
  (marj-test--with-work
    (marj-test--visit (marj-test--python-file))
    (let ((thread (car marj--threads)))
      (should (equal (marj-test--anchored-text thread) "y = 3\n"))
      (let ((highlight (marj-thread-highlight thread)))
        (should (equal (buffer-substring-no-properties (overlay-start highlight) (overlay-end highlight))
                       "y = 3"))))
    (marj-test--keys "C-c ; p")
    (select-window (marj-panel-window))
    (goto-char (point-min))
    (marj-test--keys "C-n")
    (should (equal (with-current-buffer (overlay-buffer marj-panel--focus)
                     (buffer-substring-no-properties (overlay-start marj-panel--focus)
                                                     (overlay-end marj-panel--focus)))
                   "y = 3"))))

(ert-deftest marj-test-markers-show-on-request-and-text-stays ()
  (marj-test--with-work
    (marj-test--visit (marj-test--python-file))
    (let ((text (marj-test--text)))
      (marj-toggle-markers)
      (should (equal (marj-test--hidden-lines) nil))
      (marj-toggle-markers)
      (should (equal (marj-test--hidden-lines) '(5 7)))
      (should (equal (marj-test--text) text))
      (should-not (buffer-modified-p)))))

;;; Writing comments

(ert-deftest marj-test-comment-on-the-line ()
  (marj-test--with-work
    (marj-test--visit (marj-test--python-file))
    (marj-test--goto-line 2 4)
    (setq-local marj-test--before (marj-test--text))
    (marj-test--comment "C-c ; c" "why return 1?")
    (should (marj-test--wait 10 (lambda () (marj-test--has "why return 1?"))))
    (should (marj-test--wait 5 (lambda () (= (length marj--threads) 2))))
    ;; a Python comment's markers go on lines of their own, so it takes the whole line
    (should (equal (marj-test--anchored-text (car marj--threads)) "    return 1\n"))
    (should (marj-test--wait 5 (lambda () (null (marj-drafts)))))
    ;; one undo takes the whole comment out
    (marj-test--keys "C-/")
    (should (equal (marj-test--text) marj-test--before))))

(ert-deftest marj-test-comment-on-the-region-is-what-copying-it-takes ()
  (marj-test--with-work
    (marj-test--visit (marj-test--file "notes.md" '("# Notes" "" "some words here" "and more")))
    (dolist (case '((3 5 3 10) (3 0 4 0) (3 5 3 6)))
      (pcase-let ((`(,line ,column ,end-line ,end-column) case))
        (marj-test--goto-line line column)
        (push-mark (point) t t)
        (marj-test--goto-line end-line end-column)
        (let ((copied (progn (kill-ring-save (region-beginning) (region-end) t)
                             (current-kill 0))))
          (push-mark (save-excursion (marj-test--goto-line line column) (point)) t t)
          (let ((count (length marj--threads)))
            (marj-test--comment "C-c ; c" (format "on %S" copied))
            (should (equal (nth 2 (car marj-test--sent)) copied))
            (should (marj-test--wait 10 (lambda () (= (length marj--threads) (1+ count)))))))))))

;; HTML has inline markers, as Markdown does; nothing about it is special to the client
(ert-deftest marj-test-an-html-page-shows-its-threads-and-takes-a-comment ()
  (marj-test--with-work
    (marj-test--visit
     (marj-test--file
      "page.html"
      '("<html>"
        "<body>"
        "<p>some <!--[marj:k7q]--><b>bold</b><!--[/marj:k7q]--> words</p>"
        "<p>more words here</p>"
        "</body>"
        "</html>"
        ""
        "<!-- [marj:threads]"
        "{\"id\": \"k7q\", \"author\": \"Caleb Gregory\", \"at\": \"2026-11-19T19:40:00Z\", \"body\": \"why bold?\"}"
        "-->")))
    (should marj-mode)
    (should (= (length marj--threads) 1))
    (should (equal (marj-test--anchored-text (car marj--threads)) "<b>bold</b>"))
    (marj-test--goto-line 4 8)
    (push-mark (point) t t)
    (marj-test--goto-line 4 13)
    (marj-test--comment "C-c ; c" "which words?")
    (should (marj-test--wait 10 (lambda () (= (length marj--threads) 2))))
    (should (marj-test--has "<p>more <!--["))
    (should (member "words" (mapcar #'marj-test--anchored-text marj--threads)))))

(ert-deftest marj-test-reply-in-the-panel-about-part-of-a-comment ()
  (marj-test--with-work
    (let ((buffer (marj-test--visit (marj-test--python-file))))
      (marj-test--keys "C-c ; p")
      (should (marj-panel-open-p))
      (select-window (marj-panel-window))
      (goto-char (point-min))
      (search-forward "why 3?")
      (goto-char (match-beginning 0))
      (push-mark (point) t t)
      (forward-char 3)
      (marj-test--comment "C-c ; c" "about why")
      (should (marj-test--wait 10 (lambda ()
                                    (with-current-buffer buffer
                                      (save-excursion
                                        (goto-char (point-min))
                                        (re-search-forward
                                         "\"span\": \\[0, 3\\][^\n]*\"body\": \"about why\"" nil t)))))))))

(ert-deftest marj-test-resolve-the-thread-here ()
  (marj-test--with-work
    (marj-test--visit (marj-test--python-file))
    (marj-test--goto-line 6)
    (marj-test--keys "C-c ; r")
    (should (marj-test--wait 10 (lambda () (marj-test--has "\"resolves\": \"SleepRib\""))))
    (should (marj-test--wait 5 (lambda () (marj-comment-resolved (marj-thread-root (car marj--threads))))))
    (should (string-search "✓" (format "%S" (overlay-get (marj-thread-overlay (car marj--threads))
                                                          'before-string))))))

(ert-deftest marj-test-delete-the-thread-here-after-asking ()
  (marj-test--with-work
    (marj-test--visit (marj-test--python-file))
    (marj-test--goto-line 6)
    (cl-letf (((symbol-function 'yes-or-no-p) (lambda (_) nil)))
      (marj-test--keys "C-c ; x"))
    (marj-test--settle)
    (should (marj-test--has "SleepRib"))
    (let (asked)
      (cl-letf (((symbol-function 'yes-or-no-p) (lambda (question) (setq asked question) t)))
        (marj-test--keys "C-c ; x"))
      (should (equal asked "Delete this thread and 1 reply below it? ")))
    (should (marj-test--wait 10 (lambda () (not (marj-test--has "SleepRib")))))))


;;; A lemon writes the file

(ert-deftest marj-test-a-lemons-write-reloads-an-unmodified-buffer ()
  (marj-test--with-work
    (let ((path (marj-test--python-file)))
      (marj-test--visit path)
      (marj-test--lemon-reply path "TinOwl" "lemon reply")
      (should (marj-test--wait 10 (lambda () (marj-test--has "lemon reply"))))
      (should-not (buffer-modified-p)))))

(ert-deftest marj-test-a-comment-sent-before-the-reload-is-reloaded-and-sent-again ()
  (marj-test--with-work
    (let ((path (marj-test--python-file)))
      (marj-test--visit path)
      (let ((auto-revert-interval 3600))  ; emacs doesn't notice the write by itself
        (auto-revert-set-timer)
        (unwind-protect
            (progn
              (marj-test--lemon-reply path "TinOwl" "second lemon reply")
              (setq marj-test--sent nil)
              (marj-test--goto-line 1)
              (marj-test--comment "C-c ; c" "after a lemon")
              (should (marj-test--wait 10 (lambda () (marj-test--has "after a lemon"))))
              (should (marj-test--has "second lemon reply"))
              ;; sent twice: refused as diverged, then again after the reload
              (should (= (cl-count "marj.comment" marj-test--sent :key #'car :test #'equal) 2)))
          (setq auto-revert-interval 0.2)
          (auto-revert-set-timer))))))

(ert-deftest marj-test-text-that-moved-before-sending-keeps-the-draft ()
  (marj-test--with-work
    (let ((path (marj-test--python-file)))
      (marj-test--visit path)
      (marj-test--goto-line 4)
      (marj-test--keys "C-c ; c")
      (insert "once more")
      (marj-test--marj "comments" "add" path "--lines" "1" "--as" "BraveFig (Author)" "moves")
      (with-current-buffer (find-buffer-visiting path) (revert-buffer t t t))
      (marj-test--keys "C-c C-c")
      (should (marj-test--wait 5 (lambda () (marj-test--said "select it again"))))
      (should (= (length (marj-drafts)) 1))
      (should-not (marj-test--has "once more")))))

(ert-deftest marj-test-markers-moved-by-hand-are-asked-for-again ()
  (marj-test--with-work
    (marj-test--visit (marj-test--file "fresh.md" '("# Fresh" "" "a claim here" "")))
    (marj-test--goto-line 3 2)
    (push-mark (point) t t)
    (forward-char 5)
    (marj-test--comment "C-c ; c" "is this true?")
    (should (marj-test--wait 10 (lambda () (= (length marj--threads) 1))))
    (save-buffer)
    (let* ((id (marj-comment-id (marj-thread-root (car marj--threads))))
           (opening (format "<!--[marj:%s]-->" id)))
      (should (equal (marj-test--anchored-text (car marj--threads)) "claim"))
      (marj-test--goto-line 3)
      (should (search-forward opening (line-end-position) t))
      (replace-match "")
      (beginning-of-line)
      (insert opening)
      ;; the marker shows where it was moved to, until the server's threads hide it
      (should (marj-test--wait 10 (lambda ()
                                    (equal (marj-test--anchored-text (car marj--threads))
                                           "a claim"))))
      (should (= (length (marj-test--hidden-lines)) 2)))))

(ert-deftest marj-test-only-a-threads-own-markers-hide-and-one-edited-into-code-shows ()
  (marj-test--with-work
    (marj-test--visit
     (marj-test--file
      "hidden.py"
      '("EXAMPLE = \"\"\""
        "# [marj:Root]"
        "\"\"\""
        "# [marj:Root]"
        "x = 1"
        "# [/marj:Root]"
        "# [marj:Reply]"
        ""
        "# [marj:threads]"
        "# {\"id\": \"Root\", \"author\": \"Caleb Gregory\", \"at\": \"2026-11-19T19:40:00Z\", \"body\": \"why?\"}"
        "# {\"id\": \"Reply\", \"re\": \"Root\", \"author\": \"BraveFig (Author)\", \"at\": \"2026-11-19T19:41:00Z\", \"body\": \"because\"}")))
    (should (equal (marj-test--hidden-lines) '(4 6)))
    (marj-test--goto-line 4)
    (insert "y = 2 ")
    (marj-check-markers)
    (should (equal (marj-test--hidden-lines) '(6)))
    (marj-test--settle 0.5)
    (should-not (memq 4 (marj-test--hidden-lines)))))

(ert-deftest marj-test-an-older-notification-leaves-the-threads-alone ()
  (marj-test--with-work
    (let* ((buffer (marj-test--visit (marj-test--python-file)))
           (held marj--threads))
      (marj--on-threads (list :uri marj--uri :version -1 :threads []))
      (should (eq marj--threads held))
      (marj-forget)
      (marj--on-threads (list :uri marj--uri :version -1
                              :threads (vector (list :anchor nil :markers [] :comments []))))
      (should-not marj--received)
      ;; it asked for current threads instead
      (should (marj-test--wait 10 (lambda () (buffer-local-value 'marj--received buffer)))))))

;;; Edits from the server

(ert-deftest marj-test-an-edit-that-fails-partway-leaves-the-buffer-as-it-was ()
  (marj-test--with-work
    (marj-test--visit (marj-test--file "partial.md" '("# Partial" "first line" "second line")))
    (let ((before (marj-test--text)))
      ;; the first line can't be edited, and the edit to the second goes in first
      (let ((inhibit-read-only t))
        (put-text-property (point-min) (save-excursion (goto-char (point-min)) (line-end-position))
                           'read-only t))
      (let ((answer (marj--apply-edit
                     (list :edit
                           (list :documentChanges
                                 (vector (list :textDocument (list :uri marj--uri :version marj--version)
                                               :edits (vector
                                                       (list :range '(:start (:line 0 :character 2) :end (:line 0 :character 9))
                                                             :newText "X")
                                                       (list :range '(:start (:line 2 :character 0) :end (:line 2 :character 0))
                                                             :newText "Y")))))))))
        (should (eq (plist-get answer :applied) :json-false))
        (should (equal (marj-test--text) before))))))

(ert-deftest marj-test-a-quit-during-an-edit-leaves-the-buffer-as-it-was ()
  (marj-test--with-work
    (marj-test--visit (marj-test--file "quit.md" '("# Quit" "first line" "second line")))
    (let ((before (marj-test--text))
          (changes 0))
      ;; the second insertion is interrupted
      (let ((after-change-functions
             (cons (lambda (&rest _) (when (= (cl-incf changes) 2) (signal 'quit nil)))
                   after-change-functions)))
        ;; `should-error' doesn't catch a quit
        (should (eq (condition-case nil
                        (marj--apply-text-edits
                         (list (list :range '(:start (:line 1 :character 0) :end (:line 1 :character 0))
                                     :newText "X")
                               (list :range '(:start (:line 2 :character 0) :end (:line 2 :character 0))
                                     :newText "Y")))
                      (quit 'quit))
                    'quit)))
      (should (= changes 2))
      (should (equal (marj-test--text) before)))))

;;; Drafts

(ert-deftest marj-test-a-kept-draft-is-offered-again-and-sent ()
  (marj-test--with-work
    (marj-test--visit (marj-test--python-file))
    (marj-test--goto-line 4)
    (marj-test--keys "C-c ; c")
    (insert "kept for later")
    (marj-test--keys "C-c C-k")
    (should (equal (mapcar (lambda (draft) (plist-get draft :body)) (marj-drafts)) '("kept for later")))
    (let (offered)
      (let ((marj-compose-choose-function
             (lambda (_prompt choices) (setq offered choices) (cdr (nth 1 choices)))))
        (marj-test--keys "C-c ; c"))
      (should (equal (mapcar #'car offered) '("A new comment" "Draft: kept for later"))))
    (should (equal (buffer-substring-no-properties (point-min) (point-max)) "kept for later"))
    (marj-test--keys "C-c C-c")
    (should (marj-test--wait 10 (lambda () (marj-test--has "kept for later"))))
    (should (marj-test--wait 5 (lambda () (null (marj-drafts)))))))

(ert-deftest marj-test-a-draft-is-saved-as-you-type ()
  (marj-test--with-work
    (marj-test--visit (marj-test--python-file))
    (marj-test--keys "C-c ; c")
    (insert "written so far")
    (should (marj-test--wait 3 (lambda () (equal (mapcar (lambda (draft) (plist-get draft :body)) (marj-drafts))
                                                 '("written so far")))))
    ;; held while its buffer is open, so it isn't offered elsewhere
    (should-not (marj-drafts-matching (plist-get (car (marj-drafts)) :path) "comment" nil))
    (erase-buffer)
    (marj-test--keys "C-c C-c")
    (should (null (marj-drafts)))))

(ert-deftest marj-test-text-changed-after-sending-stays-a-draft ()
  (marj-test--with-work
    (let ((draft (marj-draft-new "/x.py" "comment")))
      (should (marj-draft-claim draft))
      (setq draft (marj-draft-save (plist-put draft :body "as sent")))
      (marj-draft-sent draft)
      (marj-draft-save (plist-put (copy-sequence draft) :body "changed while it was sent"))
      (marj-draft-confirmed draft)
      (should (equal (mapcar (lambda (draft) (plist-get draft :body)) (marj-drafts))
                     '("changed while it was sent"))))))

(defun marj-test--other-emacs (draft-id)
  "Another emacs holding DRAFT-ID's lock until it is killed."
  (let ((process (make-process
                  :name "other emacs" :buffer (generate-new-buffer " *other emacs*")
                  :command (list (expand-file-name invocation-name invocation-directory)
                                 "--batch" "-Q" "-L" (file-name-directory (locate-library "marj"))
                                 "--eval"
                                 (format "(progn (require 'marj-drafts) (setq marj-drafts-directory %S) (princ (if (marj-draft-claim (list :id %S)) \"held\\n\" \"refused\\n\")) (sleep-for 60))"
                                         marj-drafts-directory draft-id)))))
    (should (marj-test--wait 10 (lambda () (with-current-buffer (process-buffer process)
                                             (string-search "\n" (buffer-string))))))
    process))

(ert-deftest marj-test-a-draft-another-emacs-holds-isnt-taken-until-it-exits ()
  (marj-test--with-work
    (let* ((draft (marj-draft-save (plist-put (marj-draft-new "/x.py" "comment") :body "shared")))
           (other (marj-test--other-emacs (plist-get draft :id))))
      (should (string-search "held" (with-current-buffer (process-buffer other) (buffer-string))))
      (should-not (marj-drafts-matching "/x.py" "comment" nil))
      (should-not (marj-draft-claim draft))
      ;; killed, not exited: a crashed emacs's lock is free again
      (signal-process other 'SIGKILL)
      (should (marj-test--wait 5 (lambda () (not (process-live-p other)))))
      (should (marj-drafts-matching "/x.py" "comment" nil))
      (should (marj-draft-claim draft)))))

(ert-deftest marj-test-a-draft-that-cant-be-saved-keeps-its-buffer ()
  (marj-test--with-work
    (marj-test--visit (marj-test--python-file))
    (marj-test--keys "C-c ; c")
    (let ((compose (current-buffer)))
      (insert "nowhere to keep this")
      (set-file-modes marj-drafts-directory #o500)
      (unwind-protect
          (progn
            (setq marj-test--sent nil)
            (marj-test--keys "C-c C-c")
            (should (buffer-live-p compose))
            (should-not marj-test--sent)
            (should (marj-test--said "not sent"))
            ;; closing asks before the text goes
            (let (asked)
              (should (eq (window-buffer (selected-window)) compose))
              (cl-letf (((symbol-function 'yes-or-no-p) (lambda (question) (setq asked question) nil)))
                (marj-test--keys "C-c C-k"))
              (should asked)
              (should (buffer-live-p compose))
              (should (eq (window-buffer (selected-window)) compose))))
        (set-file-modes marj-drafts-directory #o700))
      ;; an ordinary exit asks before the unsaved text goes
      (set-file-modes marj-drafts-directory #o500)
      (unwind-protect
          (let (asked)
            (cl-letf (((symbol-function 'yes-or-no-p) (lambda (question) (setq asked question) nil)))
              (should-not (run-hook-with-args-until-failure 'kill-emacs-query-functions)))
            (should asked))
        (set-file-modes marj-drafts-directory #o700))
      ;; once it can be saved, it sends
      (marj-test--keys "C-c C-c")
      (should (marj-test--wait 10 (lambda () (marj-test--has "nowhere to keep this" (other-buffer compose t))))))))

;;; The panel

(defun marj-test--panel-text ()
  (with-current-buffer (marj-panel-buffer) (buffer-substring-no-properties (point-min) (point-max))))

(defun marj-test--panel-row ()
  (with-selected-window (marj-panel-window) (marj-panel--row)))

(ert-deftest marj-test-the-panel-lists-threads-in-order-resolved-ones-short ()
  (marj-test--with-work
    (marj-test--visit
     (marj-test--file
      "order.md"
      '("# Order" "" "<!--[marj:Two]-->second<!--[/marj:Two]--> and <!--[marj:One]-->first<!--[/marj:One]-->"
        ""
        "<!-- [marj:threads]"
        "{\"id\": \"One\", \"author\": \"Caleb Gregory\", \"at\": \"2026-11-19T19:40:00Z\", \"body\": \"later in the record\"}"
        "{\"id\": \"Gone\", \"author\": \"Caleb Gregory\", \"at\": \"2026-11-19T19:40:00Z\", \"body\": \"an orphan\"}"
        "{\"id\": \"Two\", \"author\": \"Caleb Gregory\", \"at\": \"2026-11-19T19:40:00Z\", \"body\": \"done with\"}"
        "{\"resolves\": \"Two\", \"author\": \"Caleb Gregory\", \"at\": \"2026-11-19T19:41:00Z\"}"
        "-->")))
    (marj-test--keys "C-c ; p")
    (let ((text (marj-test--panel-text)))
      (should (string-match-p "\\`L3  ✓ Caleb Gregory: done with\nL3  first\n" text))
      (should (string-search "later in the record" text))
      (should (string-match-p "orphaned  \n  Caleb Gregory · [0-9-]+ [0-9:]+\n    an orphan" text)))
    ;; moving onto a thread lights up its anchor, and RET goes there
    (select-window (marj-panel-window))
    (goto-char (point-min))
    (marj-test--keys "C-n")
    (should (equal (with-current-buffer (overlay-buffer marj-panel--focus)
                     (buffer-substring-no-properties (overlay-start marj-panel--focus)
                                                     (overlay-end marj-panel--focus)))
                   "first"))
    (marj-test--keys "RET")
    (should (equal (buffer-substring-no-properties (point) (+ (point) 5)) "first"))))

(ert-deftest marj-test-a-redraw-keeps-point-on-the-same-comment ()
  (marj-test--with-work
    (let* ((path (marj-test--file "keep.md" '("# Keep" "" "late here" "" "early here" "")))
           (buffer (marj-test--visit path)))
      (marj-test--goto-line 5)
      (marj-test--comment "C-c ; c" "the late one")
      (should (marj-test--wait 10 (lambda () (= (length marj--threads) 1))))
      (save-buffer)
      (marj-test--keys "C-c ; p")
      (select-window (marj-panel-window))
      (goto-char (point-min))
      (search-forward "the late one")
      (let ((before (marj-comment-id (plist-get (marj-test--panel-row) :comment))))
        (select-window (get-buffer-window buffer))
        (marj-test--goto-line 3)
        (marj-test--comment "C-c ; c" "an early one")
        (should (marj-test--wait 10 (lambda () (= (length marj--threads) 2))))
        (should (string-search "an early one" (marj-test--panel-text)))
        (should (equal (marj-comment-id (plist-get (marj-test--panel-row) :comment)) before))))))

(ert-deftest marj-test-the-part-of-a-comment-a-reply-is-about-is-lit-up ()
  (marj-test--with-work
    (marj-test--visit (marj-test--python-file))
    (marj-test--keys "C-c ; p")
    (with-current-buffer (marj-panel-buffer)
      (goto-char (point-min))
      ;; TinOwl's span [0, 3] covers "why" in the body "why 3?"
      (search-forward "why 3?")
      (let ((why (match-beginning 0)))
        (should (memq 'marj-anchor (ensure-list (get-text-property why 'face))))
        (should (memq 'marj-anchor (ensure-list (get-text-property (+ why 2) 'face))))
        (should-not (memq 'marj-anchor (ensure-list (get-text-property (+ why 3) 'face))))))))

(ert-deftest marj-test-the-panel-draws-authors-quieter-than-their-text ()
  (marj-test--with-work
    (marj-test--visit (marj-test--python-file))
    (marj-test--keys "C-c ; p")
    (with-current-buffer (marj-panel-buffer)
      (goto-char (point-min))
      (search-forward "Caleb Gregory ·")
      (should (eq (get-text-property (match-beginning 0) 'face) 'marj-author)))
    (should (equal (face-attribute 'marj-author :inherit) '(shadow bold)))))

(ert-deftest marj-test-a-redraw-keeps-point-in-a-body-line ()
  (marj-test--with-work
    (marj-test--visit (marj-test--python-file))
    (marj-test--keys "C-c ; p")
    (select-window (marj-panel-window))
    (goto-char (point-min))
    (search-forward "on \"why\"")
    (goto-char (+ (line-beginning-position) 6))
    (let ((line (line-number-at-pos)) (column (current-column)))
      (marj-test--keys "g")
      (should (= (line-number-at-pos) line))
      (should (= (current-column) column)))))

;; a file whose threads branch each way the panel draws, and the panel it makes;
;; the nvim client's tests read the same two

(defun marj-test--fixture (name)
  (with-temp-buffer
    (insert-file-contents (expand-file-name name (getenv "BRANCHING")))
    (buffer-string)))

(defun marj-test--visit-branching ()
  "Visit the branching file and select its panel; the file's buffer."
  (let ((buffer (marj-test--visit
                 (marj-test--file "branching.md"
                                  (split-string (string-trim-right (marj-test--fixture "threads.md")) "\n")))))
    (marj-test--keys "C-c ; p")
    (select-window (marj-panel-window))
    buffer))

(defun marj-test--goto-comment (id)
  "Move the panel's point to the header of the comment ID."
  (goto-char (point-min))
  (while (not (equal id (let ((comment (plist-get (marj-panel--row) :comment)))
                          (and comment (marj-comment-id comment)))))
    (should (= (forward-line 1) 0))))

(defun marj-test--reply-sent (keys)
  "Press KEYS in the panel and send a reply; the argument it was sent with.
The server never gets it, so the threads stay as they are."
  (let ((panel (selected-window)) sent)
    (cl-letf (((symbol-function 'marj-run)
               (lambda (buffer command argument done)
                 (when (equal command "marj.reply")
                   (setq sent (with-current-buffer buffer (funcall argument)))
                   (funcall done nil nil)))))
      (marj-test--comment keys "noted"))
    (select-window panel)
    sent))

(defconst marj-test--latest-in-branch
  '(("Flat" . "FlatE") ("FlatC" . "FlatE") ("RootB" . "RootF") ("RootC" . "RootE") ("Root" . "RootF")
    ("MidC" . "MidE") ("MidB" . "MidG") ("NestD" . "NestE") ("NestB" . "NestE"))
  "Comments of the branching file, each with the latest in its branch.")

(defun marj-test--reply-targets (keys)
  "Each comment of `marj-test--latest-in-branch' with the one KEYS on it answers.
Asked which of several, it takes the first."
  (let ((marj-compose-choose-function (lambda (_ choices) (cdar choices))))
    (mapcar (lambda (pair)
              (marj-test--goto-comment (car pair))
              (cons (car pair) (plist-get (marj-test--reply-sent keys) :re)))
            marj-test--latest-in-branch)))

(defconst marj-test--itself
  (mapcar (lambda (pair) (cons (car pair) (car pair))) marj-test--latest-in-branch))

(ert-deftest marj-test-a-thread-is-flat-until-it-branches ()
  (marj-test--with-work
    (marj-test--visit-branching)
    (should (equal (string-trim (replace-regexp-in-string " · [0-9]+-[0-9]+ [0-9:]+" ""
                                                          (marj-test--panel-text)))
                   (string-trim (marj-test--fixture "panel.txt"))))))

(ert-deftest marj-test-a-wrapped-line-keeps-its-branch-lines ()
  (marj-test--with-work
    (marj-test--visit-branching)
    (dolist (case '(("agreed, renamed it" . "  │ │     ") ("or kitchen_fraction" . "  │       ")
                    ("rename this function" . "  │   ")))
      (goto-char (point-min))
      (search-forward (car case))
      (should (equal (substring-no-properties (get-text-property (line-beginning-position) 'wrap-prefix))
                     (cdr case))))
    ;; a header too: its branch goes on below it
    (marj-test--goto-comment "NestC")
    (should (equal (substring-no-properties (get-text-property (point) 'wrap-prefix)) "  │ │     "))))

(ert-deftest marj-test-a-wrapped-line-keeps-room-for-its-text-in-a-narrow-panel ()
  (marj-test--with-work
    (marj-test--visit-branching)
    (cl-flet ((prefix ()
                (goto-char (point-min))
                (search-forward "or kitchen_fraction")
                (substring-no-properties (get-text-property (line-beginning-position) 'wrap-prefix))))
      (cl-letf (((symbol-function 'marj-panel--width) (lambda () 14)))
        (marj-panel--resized (selected-window))
        (should (equal (prefix) "  │ ")))
      ;; and gets it back in a wider one
      (marj-panel--resized (selected-window))
      (should (equal (prefix) "  │       ")))))

(ert-deftest marj-test-a-resize-keeps-the-selection-you-are-replying-about ()
  (marj-test--with-work
    (marj-test--visit-branching)
    (goto-char (point-min))
    (search-forward "or kitchen_fraction")
    (push-mark (match-beginning 0) t t)
    (let ((selected (list (point) (mark))) (width (window-width)))
      (window-resize nil -6 t)
      (should-not (= (window-width) width))
      ;; redisplay runs the hook, and batch emacs has none
      (let ((deactivate-mark nil))
        (marj-panel--resized (selected-window))
        (should-not deactivate-mark))
      (should (equal (list (point) (mark)) selected))
      (should (region-active-p))
      (should (equal (plist-get (marj-test--reply-sent "C-c ; c") :quote) "or kitchen_fraction")))))

(ert-deftest marj-test-a-reply-answers-the-latest-in-the-branch-or-the-comment-at-point ()
  (marj-test--with-work
    (marj-test--visit-branching)
    (should (equal (marj-test--reply-targets "C-c ; c") marj-test--latest-in-branch))
    (should (equal (marj-test--reply-targets "C-c ; C") marj-test--itself))
    (let ((marj-reply-to 'cursor))
      (should (equal (marj-test--reply-targets "C-c ; c") marj-test--itself))
      (should (equal (marj-test--reply-targets "C-c ; C") marj-test--latest-in-branch)))))

(ert-deftest marj-test-a-reply-above-several-open-branches-asks-which ()
  (marj-test--with-work
    (marj-test--visit-branching)
    (let* ((asked nil) (index 1)
           (marj-compose-choose-function (lambda (_ choices) (push choices asked) (cdr (nth index choices))))
           (reply-from (lambda (id keys)
                         (marj-test--goto-comment id)
                         (plist-get (marj-test--reply-sent keys) :re))))
      (should (equal (funcall reply-from "MidB" "C-c ; c") "MidE"))
      (should (equal (mapcar (lambda (choice)
                               (replace-regexp-in-string " · [0-9]+-[0-9]+ [0-9:]+:" ":" (car choice)))
                             (car asked))
                     '("lemon: the 4-piece one: 1, ½, ⅓, ¼" "Caleb: thanks"
                       "This comment: eighths match a standard cup set")))
      (setq index 2)
      (should (equal (funcall reply-from "MidB" "C-c ; c") "MidB"))
      ;; one open branch asks nothing, nor does the other key
      (setq asked nil)
      (should (equal (funcall reply-from "MidC" "C-c ; c") "MidE"))
      (should (equal (funcall reply-from "MidB" "C-c ; C") "MidB"))
      (should-not asked)
      ;; choosing nothing opens nothing
      (setq index 9)
      (marj-test--goto-comment "MidB")
      (marj-test--keys "C-c ; c")
      (should asked)
      (should (marj--in-panel-p)))))

(ert-deftest marj-test-a-choice-made-after-the-thread-changed-is-refused ()
  (marj-test--with-work
    (let* ((buffer (marj-test--visit-branching))
           (resolve-first (lambda (_ choices)
                            (marj-run buffer "marj.resolve" (lambda () (list :uri marj--uri :id "MidF")) #'ignore)
                            (should (marj-test--wait 10 (lambda ()
                                                          (with-current-buffer buffer
                                                            (marj-comment-resolved (cdr (marj-find-comment "MidG")))))))
                            (cdar choices))))
      (marj-test--goto-comment "MidB")
      (let ((marj-compose-choose-function resolve-first)) (marj-test--keys "C-c ; c"))
      (should (marj--in-panel-p))
      (should (marj-test--said "the thread changed while you chose"))
      ;; and when the file closed meanwhile; the comment itself is refused then too
      (marj-test--goto-comment "NestB")
      (setq marj-test--messages nil)
      (let ((marj-compose-choose-function
             (lambda (_ choices)
               (with-current-buffer buffer (set-buffer-modified-p nil))
               (kill-buffer buffer)
               (cdar (last choices)))))
        (marj-test--keys "C-c ; c"))
      (should (marj-test--said "the thread changed while you chose")))))

(ert-deftest marj-test-a-choice-is-refused-once-its-conversation-is-resolved-meanwhile ()
  (marj-test--with-work
    (let* ((buffer (marj-test--visit-branching))
           (comment (lambda (id) (with-current-buffer buffer (cdr (marj-find-comment id)))))
           (open (funcall comment "MidB"))
           (end (funcall comment "MidG")))
      (with-current-buffer buffer
        (marj-run buffer "marj.resolve" (lambda () (list :uri marj--uri :id "MidB")) #'ignore))
      (should (marj-test--wait 10 (lambda () (marj-comment-resolved (funcall comment "MidB")))))
      (should-not (marj--still-open buffer open end))
      (should-not (marj--still-open buffer open open))
      ;; but a reply into a conversation that was resolved before isn't
      (should (eq (marj--still-open buffer (funcall comment "MidB") end) (funcall comment "MidG"))))))

(ert-deftest marj-test-choices-keep-their-order-and-each-can-be-chosen ()
  (let (offered)
    (cl-letf (((symbol-function 'completing-read)
               (lambda (_ table &rest _)
                 (setq offered (all-completions "" table))
                 (should (eq (alist-get 'display-sort-function (cdr (funcall table "" nil 'metadata)))
                             'identity))
                 (nth 2 offered))))
      (should (eq (funcall marj-compose-choose-function "Which? " '(("same (2)" . zero) ("same" . one) ("same" . two) ("same (2)" . three)))
                  'two)))
    (should (equal offered '("same (2)" "same" "same (3)" "same (2) (2)")))))

(ert-deftest marj-test-marjs-config-says-what-a-reply-answers-unless-emacs-does ()
  (marj-test--with-work
    (let ((marj--shared-reply-to 'branch)
          (config (getenv "MARJ_CONFIG"))
          (buffer (marj-test--visit-branching)))
      (unwind-protect
          (progn
            (with-temp-file config (insert "author = \"Caleb Gregory\"\nreply_to = \"cursor\"\n"))
            (marj-run buffer "marj.refresh" (lambda () (list :uri marj--uri)) #'ignore)
            (should (marj-test--wait 10 (lambda () (eq marj--shared-reply-to 'cursor))))
            (should (equal (marj-test--reply-targets "C-c ; c") marj-test--itself))
            (let ((marj-reply-to 'branch))
              (should (equal (marj-test--reply-targets "C-c ; c") marj-test--latest-in-branch))))
        (with-temp-file config (insert "author = \"Caleb Gregory\"\n"))))))

(ert-deftest marj-test-a-selection-beside-branch-lines-is-the-text-selected ()
  (marj-test--with-work
    (marj-test--visit-branching)
    (dolist (case '(("MidC" "⅓ cup" "⅓ cup" [10 15])
                    ("MidF" "which" "which" [0 5])
                    ("RootF" "agreed\n  │\n  │   on" "agreed\n\non" [0 10])))
      (pcase-let ((`(,id ,drawn ,quote ,span) case))
        (marj-test--goto-comment id)
        (search-forward drawn)
        (push-mark (match-beginning 0) t t)
        (let ((sent (marj-test--reply-sent "C-c ; c")))
          (should (equal (list id quote span)
                         (list (plist-get sent :re) (plist-get sent :quote) (plist-get sent :span)))))))))

(defun marj-test--comment-at (id re depth level &optional resolved)
  (marj--make-comment :id id :re re :depth depth :level level :resolved resolved
                      :author id :at (format "2026-11-19T19:0%d:00Z" (aref id 0)) :body "b"))

(ert-deftest marj-test-the-branch-left-by-a-resolved-one-is-drawn-as-the-last ()
  (let* ((root (marj-test--comment-at "A" nil 0 0))
         (thread (marj--make-thread
                  :root root
                  :comments (list root (marj-test--comment-at "B" "A" 1 1)
                                  (marj-test--comment-at "C" "A" 1 1 t)
                                  (marj-test--comment-at "D" "C" 2 1 t)))))
    (with-temp-buffer
      (marj--insert-thread thread 0 nil #'ignore)
      ;; the branch left is drawn as the last one
      (should (equal (replace-regexp-in-string " · .*" "" (buffer-substring-no-properties (point-min) (point-max)))
                     "A\n│ b\n└ B\n    b\n")))))

(ert-deftest marj-test-the-panel-draws-a-narrowed-buffers-threads ()
  (marj-test--with-work
    (marj-test--visit (marj-test--python-file))
    (narrow-to-region (point-min) (save-excursion (marj-test--goto-line 3) (point)))
    (with-timeout (5 (ert-fail "drawing the panel hung"))
      (marj-test--keys "C-c ; p")
      (should (string-search "L6  y = 3" (marj-test--panel-text))))
    (should (= (point-max) (save-excursion (marj-test--goto-line 3) (point))))))

(ert-deftest marj-test-the-panel-follows-you-not-the-server ()
  (marj-test--with-work
    (let* ((one (marj-test--visit (marj-test--python-file)))
           (two-path (marj-test--python-file)))
      (marj-test--keys "C-c ; p")
      (should (eq (marj-panel-source) one))
      (let ((two (marj-test--visit two-path)))
        ;; redisplay runs the window change hooks, and batch emacs has none
        (marj--follow-selected)
        (should (eq (marj-panel-source) two))
        (switch-to-buffer one)
        (marj--follow-selected)
        (should (eq (marj-panel-source) one))
        ;; a reply in the background file leaves the panel where it is
        (marj-test--lemon-reply two-path "TinOwl" "in the background")
        (should (marj-test--wait 10 (lambda () (marj-test--has "in the background" two))))
        (marj-test--settle)
        (should (eq (marj-panel-source) one))))))

;;; Unread

(defun marj-test--commented-file (name)
  "A Markdown file NAME with one comment of yours, saved; its path."
  (let ((path (marj-test--file name '("# Fresh" "" "a claim here" "" "and another" ""))))
    (marj-test--visit path)
    (marj-test--goto-line 3)
    (marj-test--comment "C-c ; c" "is this true?")
    (should (marj-test--wait 10 (lambda () (= (length marj--threads) 1))))
    (save-buffer)
    path))

(ert-deftest marj-test-a-lemons-reply-is-announced-and-unread-until-read-in-the-panel ()
  (marj-test--with-work
    (let* ((path (marj-test--commented-file "fresh.md"))
           (root (marj-comment-id (marj-thread-root (car marj--threads)))))
      (should (= (marj-unread-count) 0))
      (marj-test--lemon-reply path root "yes, it is")
      (should (marj-test--wait 10 (lambda () (marj-test--said "marj: BraveFig (Author) replied: yes, it is · 1 unread in fresh.md"))))
      (should (= (marj-unread-count) 1))
      (should (string-search "●" (format "%S" (overlay-get (marj-thread-overlay (car marj--threads))
                                                            'before-string))))
      ;; the anchor reads nothing; the panel does
      (marj-test--goto-line 3)
      (marj-test--keys "C-c ; t")
      (should (derived-mode-p 'marj-panel-mode))
      (should (= (with-current-buffer (find-buffer-visiting path) (marj-unread-count)) 0))
      (should (marj-test--said "nothing unread in fresh.md")))))

(ert-deftest marj-test-a-reply-written-while-the-file-was-closed-is-unread-on-open ()
  (marj-test--with-work
    (let* ((path (marj-test--commented-file "closed.md"))
           (root (marj-comment-id (marj-thread-root (car marj--threads)))))
      (kill-buffer (current-buffer))
      (should (= 0 (car (marj-test--marj "comments" "reply" path "--re" root "--self" "while you were away"))))
      (marj-test--visit path)
      (should (marj-test--wait 10 (lambda () (= (marj-unread-count) 1))))
      (should (marj-test--said "while you were away"))
      (should (marj-test--unread-file-lists path))
      (marj-test--goto-line 3)
      (marj-test--keys "C-c ; t")
      (should (= (with-current-buffer (find-buffer-visiting path) (marj-unread-count)) 0))
      ;; the server's report takes it out of the unread file
      (should (marj-test--wait 10 (lambda () (not (marj-test--unread-file-lists path)))))
      ;; the count's update stays out of *Messages*; the arrival went in
      (with-current-buffer (messages-buffer)
        (should (string-search "replied: while you were away" (buffer-string)))
        (should-not (string-search "nothing unread in closed.md" (buffer-string)))))))

(defun marj-test--unread-file-lists (path)
  "Whether kint's unread file links to a line of PATH."
  (let ((listed (expand-file-name "kint/unread.md" (getenv "MARJ_STATE_DIR"))))
    (and (file-exists-p listed)
         (with-temp-buffer
           (insert-file-contents listed)
           (string-search (concat "](<" (file-truename path) ":") (buffer-string))))))

(ert-deftest marj-test-unread-jumps-filter-and-dots ()
  (marj-test--with-work
    (let* ((path (marj-test--commented-file "unread.md"))
           (buffer (current-buffer))
           (first-root (marj-comment-id (marj-thread-root (car marj--threads)))))
      (marj-test--goto-line 5)
      (marj-test--comment "C-c ; c" "another?")
      (should (marj-test--wait 10 (lambda () (= (length marj--threads) 2))))
      (save-buffer)
      (let* ((second-root (marj-comment-id (marj-thread-root (cadr marj--threads))))
             (one (marj-test--lemon-reply path first-root "answer one")))
        (should (marj-test--wait 10 (lambda () (= (marj-unread-count) 1))))
        ;; in the file, the jump lands on the thread and reads nothing
        (goto-char (point-max))
        (marj-test--keys "C-c ; n")
        (should (equal (marj-comment-id (marj-thread-root (marj-thread-at (point)))) first-root))
        (should (marj-comment-unread-p one))
        ;; the filter opens the panel on the unread thread alone
        (marj-test--keys "C-c ; u")
        (should (marj-panel-open-p))
        (should (string-search "Unread only (1 of 2 threads)" (marj-test--panel-text)))
        (should-not (string-search "another?" (marj-test--panel-text)))
        (should (string-search "● BraveFig (Author)" (marj-test--panel-text)))
        ;; in the panel, the jump reads the comment it lands on; its thread stays
        (select-window (marj-panel-window))
        (goto-char (point-min))
        (marj-test--keys "C-c ; n")
        (should (equal (marj-comment-id (plist-get (marj-test--panel-row) :comment)) one))
        (should-not (marj-comment-unread-p one buffer))
        (should (string-search "answer one" (marj-test--panel-text)))
        (should-not (string-search "●" (marj-test--panel-text)))
        ;; a reply arriving while the filter is on joins the list
        (marj-test--lemon-reply path second-root "answer two")
        (should (marj-test--wait 10 (lambda () (string-search "Unread only (2 of 2 threads)" (marj-test--panel-text)))))
        ;; off, and on again: what you read is gone
        (marj-test--keys "C-c ; u")
        (should-not (string-search "Unread only" (marj-test--panel-text)))
        (marj-test--keys "C-c ; n")
        (marj-test--keys "C-c ; u")
        (should (string-search "No unread comments (2 threads)" (marj-test--panel-text)))))))

(ert-deftest marj-test-moving-onto-a-comment-reads-it-and-a-redraw-reads-nothing ()
  (marj-test--with-work
    (let* ((path (marj-test--commented-file "moves.md"))
           (buffer (current-buffer))
           (root (marj-comment-id (marj-thread-root (car marj--threads))))
           (one (marj-test--lemon-reply path root "first answer")))
      (should (marj-test--wait 10 (lambda () (marj-comment-unread-p one buffer))))
      (marj-test--keys "C-c ; p")
      (select-window (marj-panel-window))
      (goto-char (point-min))
      ;; the thread's first line reads none of it
      (marj-test--keys "C-a")
      (should (marj-comment-unread-p one buffer))
      (search-forward "first answer")
      (marj-test--keys "C-a")
      (should-not (marj-comment-unread-p one buffer))
      ;; a reply drawn under point, which stays put, stays unread: point on the
      ;; blank line below the thread, where the reply's lines will go
      (goto-char (1- (point-max)))
      (let ((two (marj-test--lemon-reply path one "second answer")))
        (should (marj-test--wait 10 (lambda () (string-search "second answer" (marj-test--panel-text)))))
        (should (equal (marj-comment-id (plist-get (marj-test--panel-row) :comment)) two))
        ;; a command that leaves point where it is reads nothing either
        (marj-test--keys "C-l")
        (should (marj-comment-unread-p two buffer))))))

(ert-deftest marj-test-the-unread-line-counts-and-fits ()
  (marj-test--with-work
    (let* ((path (marj-test--commented-file "count.md"))
           (root (marj-comment-id (marj-thread-root (car marj--threads))))
           (long (mapconcat #'identity (make-list 40 "a long answer") " ")))
      (marj-test--lemon-reply path root long)
      (should (marj-test--wait 10 (lambda () (marj-test--said "1 unread in count.md"))))
      (let ((line (car marj-test--messages)))
        (should (<= (string-width line) (1- (window-width (minibuffer-window)))))
        (should (string-match-p "\\`marj: BraveFig (Author) replied: a long answer.*… · 1 unread in count.md" line))
        (should (eq (get-text-property 0 'face line) 'marj-unread))))))

(ert-deftest marj-test-unread-only-in-an-orphan-says-so ()
  (marj-test--with-work
    (let* ((path (marj-test--file "orphan.md"
                                  '("# Orphan" ""
                                    "<!-- [marj:threads]"
                                    "{\"id\": \"Gone\", \"author\": \"Caleb Gregory\", \"at\": \"2026-11-19T19:40:00Z\", \"body\": \"an orphan\"}"
                                    "-->"))))
      (marj-test--visit path)
      (marj-test--lemon-reply path "Gone" "to the orphan")
      (should (marj-test--wait 10 (lambda () (= (marj-unread-count) 1))))
      (marj-test--keys "C-c ; n")
      (should (marj-test--said "unread only in orphaned threads")))))

(ert-deftest marj-test-a-reply-under-a-resolved-comment-shows-in-full-and-stays ()
  (marj-test--with-work
    (let* ((path (marj-test--commented-file "resolved.md"))
           (buffer (current-buffer))
           (root (marj-comment-id (marj-thread-root (car marj--threads)))))
      (marj-test--goto-line 3)
      (marj-test--keys "C-c ; r")
      (should (marj-test--wait 10 (lambda () (marj-comment-resolved (marj-thread-root (car marj--threads))))))
      (save-buffer)
      (kill-buffer buffer)
      ;; a lemon's reply (--self), listed in the unread file while it was closed
      (let ((late (cdr (marj-test--marj "comments" "reply" path "--re" root "--self" "a late answer"))))
        (setq buffer (marj-test--visit path))
        (should (marj-test--wait 10 (lambda () (marj-comment-unread-p late buffer))))
        (marj-test--keys "C-c ; p")
        (should (string-search "●" (format "%S" (overlay-get (marj-thread-overlay (car marj--threads))
                                                              'before-string))))
        (should (string-search "a late answer" (marj-test--panel-text)))
        (should (string-search "is this true?\n" (marj-test--panel-text)))
        (select-window (marj-panel-window))
        (goto-char (point-min))
        (marj-test--keys "C-c ; n")
        (should-not (marj-comment-unread-p late buffer))
        (should (string-search "a late answer" (marj-test--panel-text)))))))

;;; Saving after each comment

(defun marj-test--config-says-autosave (value buffer)
  "Write VALUE, as TOML, for `autosave_on_comment', and have BUFFER's server send it."
  (with-temp-file (getenv "MARJ_CONFIG")
    (insert "author = \"Caleb Gregory\"\nautosave_on_comment = " value "\n"))
  (let ((refreshed nil))
    ;; the server sends the threads, and the config with them, before it answers
    (marj-run buffer "marj.refresh" (lambda () (list :uri (buffer-local-value 'marj--uri buffer)))
              (lambda (&rest _) (setq refreshed t)))
    (should (marj-test--wait 10 (lambda () refreshed)))))

(defun marj-test--saves-a-comment-p (body)
  "Whether a comment BODY, written now, is saved to the file."
  (let ((buffer (current-buffer)))
    (marj-test--goto-line 4)
    (marj-test--comment "C-c ; c" body)
    ;; the client removes the draft when the server confirms the comment, and saves right after
    (should (marj-test--wait 10 (lambda () (and (marj-test--has body buffer)
                                                (null (marj-drafts))))))
    (prog1 (and (not (buffer-modified-p buffer))
                (with-temp-buffer
                  (insert-file-contents (buffer-file-name buffer))
                  (marj-test--has body)))
      (with-current-buffer buffer (save-buffer)))))

(defmacro marj-test--with-autosave-file (&rest body)
  "Run BODY in a file's buffer, with `marj-autosave' as it is by default."
  (declare (indent 0))
  `(marj-test--with-work
     (let ((marj-autosave (eval (car (get 'marj-autosave 'standard-value)) t))
           (marj--shared-autosave nil))
       (unwind-protect
           (progn
             (marj-test--visit (marj-test--python-file))
             ,@body)
         (with-temp-file (getenv "MARJ_CONFIG") (insert "author = \"Caleb Gregory\"\n"))))))

(ert-deftest marj-test-marjs-config-says-whether-a-comment-is-saved ()
  (marj-test--with-autosave-file
    (should-not (marj-test--saves-a-comment-p "without a setting"))
    (marj-test--config-says-autosave "true" (current-buffer))
    (should (marj-test--saves-a-comment-p "config says true"))
    (marj-test--config-says-autosave "false" (current-buffer))
    (should-not (marj-test--saves-a-comment-p "config says false"))))

(ert-deftest marj-test-emacss-autosave-wins-over-marjs-config ()
  (marj-test--with-autosave-file
    (marj-test--config-says-autosave "true" (current-buffer))
    (let ((marj-autosave nil))
      (should-not (marj-test--saves-a-comment-p "emacs says no")))
    (marj-test--config-says-autosave "false" (current-buffer))
    (let ((marj-autosave t))
      (should (marj-test--saves-a-comment-p "emacs says yes")))))

(ert-deftest marj-test-the-toggle-flips-whether-a-comment-is-saved ()
  (marj-test--with-autosave-file
    (marj-test--config-says-autosave "true" (current-buffer))
    (marj-test--keys "C-c ; w")
    (should (marj-test--said "saving after each comment is off"))
    (should-not (marj-test--saves-a-comment-p "turned off"))
    (marj-test--keys "C-c ; w")
    (should (marj-test--said "saving after each comment is on"))
    (should (marj-test--saves-a-comment-p "turned on again"))))

(ert-deftest marj-test-the-toggle-turns-on-what-marjs-config-leaves-off ()
  (marj-test--with-autosave-file
    (marj-test--keys "C-c ; w")
    (should (marj-test--said "saving after each comment is on"))
    (should (marj-test--saves-a-comment-p "turned on"))))

;;; Moving a thread

(ert-deftest marj-test-move-the-thread-to-the-region ()
  (marj-test--with-work
    (marj-test--commented-file "move.md")
    (marj-test--goto-line 5 4)
    (push-mark (point) t t)
    (forward-char 7)
    (marj-test--keys "C-c ; m")
    (should (marj-test--wait 10 (lambda () (equal (marj-test--anchored-text (car marj--threads)) "another"))))))

;;; Being reached by a lemon

(defun marj-test--editor-open (&rest arguments)
  "Run `marj editor open' with ARGUMENTS, answering the server meanwhile; its exit code.
It runs as from a shell, with no lemon: a lemon's call opens a new editor beside it instead."
  (let* ((process-environment (cons "FAKE_CHANNEL=" process-environment))
         (process (make-process :name "marj editor open" :buffer (generate-new-buffer " *open*")
                               :command (append '("marj" "editor" "open") arguments))))
    (should (marj-test--wait 15 (lambda () (not (process-live-p process)))))
    (process-exit-status process)))

(ert-deftest marj-test-editor-open-splits-and-leaves-point ()
  (marj-test--with-work
    (marj-test--visit (marj-test--python-file))
    (let ((here (selected-window))
          (guide (marj-test--file "guide.md" '("# Guide" "" "line three"))))
      (should (= (marj-test--editor-open guide "--line" "3") 0))
      (let ((window (get-buffer-window (find-buffer-visiting guide))))
        (should window)
        (should (eq (selected-window) here))
        (should (= (with-current-buffer (window-buffer window)
                     (line-number-at-pos (window-point window)))
                   3))))))

(ert-deftest marj-test-editor-open-on-the-file-you-are-in-leaves-point ()
  (marj-test--with-work
    (let ((path (marj-test--python-file)))
      (marj-test--visit path)
      (goto-char (point-min))
      (should (= (marj-test--editor-open path "--line" "6") 0))
      (should (= (point) (point-min)))
      (should (marj-test--said "line 6")))))

(ert-deftest marj-test-editor-open-with-focus-moves-there ()
  (marj-test--with-work
    (marj-test--visit (marj-test--python-file))
    (let ((guide (marj-test--file "guide.md" '("# Guide" "" "line three"))))
      (should (= (marj-test--editor-open guide "--line" "3" "--focus") 0))
      (should (eq (window-buffer (selected-window)) (find-buffer-visiting guide)))
      (should (= (with-current-buffer (window-buffer (selected-window))
                   (line-number-at-pos (window-point)))
                 3)))))

(ert-deftest marj-test-editor-notify-shows-a-message ()
  (marj-test--with-work
    (marj-test--visit (marj-test--python-file))
    (let ((process (make-process :name "notify" :command '("marj" "editor" "notify" "hello from a lemon"))))
      (should (marj-test--wait 10 (lambda () (marj-test--said "marj: hello from a lemon"))))
      (marj-test--wait 5 (lambda () (not (process-live-p process)))))))

(defun marj-test--holds (path)
  "What every server says when asked whether its editor holds PATH: a list of t and nil.
Asked from a process emacs doesn't wait on, so it can answer the server meanwhile."
  (let* ((output (generate-new-buffer " *holds*"))
         (probe "import json, sys
from marj.lsp import registry
print(json.dumps([registry.request(r, {'op': 'holds', 'path': sys.argv[1]}, timeout=5)['holds'] for r in registry.live()]))")
         (process (make-process :name "holds" :buffer output :sentinel #'ignore
                                :command (list "python" "-c" probe path))))
    (should (marj-test--wait 15 (lambda () (not (process-live-p process)))))
    (prog1 (with-current-buffer output
             (append (json-parse-string (string-trim (buffer-string)) :false-object nil) nil))
      (kill-buffer output))))

(ert-deftest marj-test-holds-says-whether-emacs-visits-a-file-the-server-wasnt-given ()
  (marj-test--with-work
    (marj-test--visit (marj-test--python-file))
    (let ((sample (marj-test--file "sample.txt" '("plain text"))))
      (find-file sample)
      (let ((held (marj-test--holds (file-truename sample))))
        (should (and held (cl-every #'identity held))))
      (let ((not-held (marj-test--holds (expand-file-name "never-opened.txt" marj-test--work))))
        (should (and not-held (cl-notany #'identity not-held)))))))

;;; Another comment system's keys

(defvar-keymap marj-test-other-mode-map "C-c ; c" #'marj-test-other-comment)
(define-minor-mode marj-test-other-mode "Another comment system." :keymap marj-test-other-mode-map)
(defvar marj-test--other-pressed nil)
(defun marj-test-other-comment () (interactive) (setq marj-test--other-pressed t))

(ert-deftest marj-test-a-buffer-with-its-own-comments-keeps-its-comment-key ()
  (marj-test--with-work
    (let ((marj-yield-function (lambda (buffer) (buffer-local-value 'marj-test-other-mode buffer)))
          (marj-test--other-pressed nil))
      (find-file (marj-test--file "vault.md" '("# Vault" "" "a {==claim==}{>>really?<<} here")))
      (marj-test-other-mode 1)
      ;; marj's map comes first, as a minor mode turned on later would put it
      (marj-mode -1) (marj-mode 1)
      (should (marj-test--wait 10 (lambda () marj--received)))
      (marj-test--keys "C-c ; c")
      (should marj-test--other-pressed)
      (should-not (get-buffer "*marj comment*")))))

;;; Hints on long lines

(ert-deftest marj-test-on-a-line-that-wraps-the-hint-gets-a-line-of-its-own ()
  (marj-test--with-work
    (marj-test--visit (marj-test--file "long.md" (list "# Long" "" (string-trim (apply #'concat (make-list 30 "word "))) "")))
    (marj-test--goto-line 3)
    (marj-test--comment "C-c ; c" "a hint for a long line")
    (should (marj-test--wait 10 (lambda () (= (length marj--threads) 1))))
    (should (string-prefix-p "\n" (overlay-get (marj-thread-hint (car marj--threads)) 'after-string)))))

;;; evil

(require 'evil nil t)

(defun marj-test--evil-recipe ()
  "The recipe for evil users, as the client's README ships it."
  (with-temp-buffer
    (insert-file-contents (expand-file-name "README.md" (file-name-directory (locate-library "marj"))))
    (goto-char (point-min))
    (search-forward "## For evil users")
    (re-search-forward "^```elisp\n")
    (let ((start (point)))
      (re-search-forward "^```$")
      (car (read-from-string (buffer-substring start (match-beginning 0)))))))

(defmacro marj-test--with-evil (&rest body)
  (declare (indent 0))
  `(progn
     (skip-unless (featurep 'evil))
     (unwind-protect
         (progn
           (evil-mode 1)
           (evil-set-leader '(normal visual motion) (kbd "SPC"))
           (eval (marj-test--evil-recipe) t)
           (marj-test--with-work ,@body))
       (evil-mode -1))))

(defun marj-test--yanked (start keys)
  "What KEYS, a visual selection ending in y, yank from START."
  (goto-char start)
  (evil-normal-state)
  (marj-test--keys keys)
  (substring-no-properties (current-kill 0)))

(defun marj-test--commented-on (start keys)
  "The text a comment made with KEYS from START was sent about."
  (goto-char start)
  (evil-normal-state)
  (setq marj-test--sent nil)
  (marj-test--keys keys)
  (should (derived-mode-p 'marj-compose-mode))
  (should (evil-insert-state-p))
  (insert "on it")
  (marj-test--keys "C-c C-c")
  (nth 2 (car marj-test--sent)))

(ert-deftest marj-test-evil-a-selection-is-commented-on-as-y-yanks-it ()
  (marj-test--with-evil
    (let ((buffer (marj-test--visit (marj-test--file "evil.md" '("# Evil" "" "some words here" "and more" "")))))
      (dolist (selection '("v e" "v" "V" "V j" "v j $"))
        (let* ((start (save-excursion (marj-test--goto-line 3 5) (point)))
               (yanked (marj-test--yanked start (concat selection " y")))
               (count (length marj--threads)))
          (should (equal (list selection (marj-test--commented-on start (concat selection " SPC c c")))
                         (list selection yanked)))
          (should (marj-test--wait 10 (lambda () (= (length (buffer-local-value 'marj--threads buffer))
                                                    (1+ count)))))
          (with-current-buffer buffer (save-buffer)))))))

(ert-deftest marj-test-evil-the-line-the-panel-and-unread-keys ()
  (marj-test--with-evil
    (let* ((path (marj-test--file "evil-panel.md" '("# Evil" "" "a claim" "")))
           (buffer (marj-test--visit path)))
      (marj-test--goto-line 3)
      (should (equal (marj-test--commented-on (point) "SPC c c") "a claim"))
      (should (marj-test--wait 10 (lambda () (= (length (buffer-local-value 'marj--threads buffer)) 1))))
      (with-current-buffer buffer (save-buffer))
      (let ((one (marj-test--lemon-reply path (marj-comment-id (marj-thread-root (car marj--threads)))
                                         "an answer")))
        (should (marj-test--wait 10 (lambda () (marj-comment-unread-p one buffer))))
        (goto-char (point-max))
        (marj-test--keys "] u")
        (should (marj-thread-at (point)))
        (marj-test--keys "SPC c p")
        (should (marj-panel-open-p))
        (select-window (marj-panel-window))
        (should (evil-motion-state-p))
        ;; RET on a thread goes to its text
        (goto-char (point-min))
        (marj-test--keys "RET")
        (should (eq (window-buffer (selected-window)) buffer))
        (should (equal (marj-thread-at (point)) (car marj--threads)))
        (select-window (marj-panel-window))
        (goto-char (point-min))
        (marj-test--keys "] u")
        (should-not (marj-comment-unread-p one buffer))
        ;; a reply about part of the comment, selected in visual state
        (search-forward "an answer")
        (goto-char (match-beginning 0))
        (setq marj-test--sent nil)
        (marj-test--keys "v l SPC c c")
        (should (derived-mode-p 'marj-compose-mode))
        (insert "which one?")
        (marj-test--keys "C-c C-c")
        (let ((argument (nth 1 (car marj-test--sent))))
          (should (equal (plist-get argument :span) [0 2]))
          (should (equal (plist-get argument :quote) "an")))
        (should (marj-test--wait 10 (lambda () (marj-test--has "which one?" buffer))))))))

;;; What the server says is unread

(defun marj-test--server-lists (unread &optional without-reply)
  "Install a thread of a comment and, unless WITHOUT-REPLY, a lemon's reply to
it, with UNREAD the ids the server lists.  The comments announced as new."
  (marj-set-threads
   (vector (list :anchor nil :markers []
                 :comments (vconcat
                            (list (list :id "c1" :author "Caleb Gregory" :body "q?"))
                            (unless without-reply
                              (list (list :id "r1" :re "c1" :author "BraveFig (Author)"
                                          :body "a" :by "lemon"))))))
   unread))

(ert-deftest marj-test-a-comment-is-unread-exactly-when-the-server-lists-it ()
  (with-temp-buffer
    (marj-test--server-lists nil t)
    (marj-test--server-lists nil)
    (should-not (marj-comment-unread-p "r1"))   ; notifications off: a lemon's reply isn't
    (should (equal (mapcar #'marj-comment-id (marj-test--server-lists '("r1"))) '("r1")))
    (should (marj-comment-unread-p "r1"))
    (marj-test--server-lists nil)                       ; read elsewhere
    (should-not (marj-comment-unread-p "r1"))))

(ert-deftest marj-test-a-comment-you-just-read-stays-read-until-the-server-agrees ()
  (with-temp-buffer
    (marj-test--server-lists nil t)
    (marj-test--server-lists '("r1"))
    (should (equal (marj-mark-seen (current-buffer) (cdr (marj-find-comment "r1"))) '("r1")))
    (marj-test--server-lists '("r1"))                   ; late threads, sent before the server heard
    (should-not (marj-comment-unread-p "r1"))
    (marj-test--server-lists nil)
    (should (equal (mapcar #'marj-comment-id (marj-test--server-lists '("c1"))) '("c1")))
    (should (marj-comment-unread-p "c1"))       ; a resolution of a comment you had read
    (marj-test--server-lists '("r1"))
    (should (marj-comment-unread-p "r1"))))

(defun marj-test--announced (comments unread &optional resolutions)
  "Install a thread of COMMENTS, (ID AUTHOR BODY RE) each, with UNREAD and
RESOLUTIONS as the server lists them; what the echo area says of it."
  (let (said)
    (cl-letf (((symbol-function 'message)
               (lambda (format &rest args) (push (apply #'format format args) said))))
      (let ((arrived (marj-set-threads
                      (vector (list :anchor nil :markers []
                                    :comments (vconcat
                                               (mapcar (lambda (c)
                                                         (list :id (nth 0 c) :author (nth 1 c)
                                                               :body (nth 2 c) :re (nth 3 c)))
                                                       comments))))
                      unread resolutions)))
        (when arrived (marj--show-unread-line (current-buffer) arrived))))
    (string-join (nreverse said) "\n")))

(ert-deftest marj-test-an-arrival-is-announced-as-a-reply-or-a-resolution ()
  (with-temp-buffer
    (let ((root '("c1" "Caleb Gregory" "grams?" nil))
          (peters '("r1" "Peter" "about 300" "c1"))
          (by-peter '(:resolves "c1" :author "Peter" :by "person")))
      (marj-test--announced (list root) nil)
      (let ((said (marj-test--announced (list root) '("c1") (list by-peter))))
        (should (string-match-p (regexp-quote "marj: Peter resolved: grams?") said))
        (should-not (string-match-p "Caleb Gregory replied" said)))
      (marj-test--announced (list root) nil)
      (should (string-match-p
               (regexp-quote "marj: Peter replied: about 300")
               (marj-test--announced (list root peters) '("r1")
                                     '((:resolves "r1" :author "Peter" :by "person")))))
      (marj-test--announced (list root peters) nil)
      (should (string-match-p
               (regexp-quote "marj: 2 new · ")
               (marj-test--announced (list root peters) '("c1" "r1")
                                     (list by-peter '(:resolves "r1" :author "Peter" :by "person")))))
      (marj-test--announced (list root) nil)
      (should (string-match-p
               (regexp-quote "marj: 2 new comments · ")
               (marj-test--announced (list root peters '("r2" "Don" "me too" "c1")) '("r1" "r2")))))))

(provide 'marj-test)
;;; marj-test.el ends here

(ert-deftest marj-test-following-a-link-to-a-comment-lands-one-step-before-it ()
  (marj-test--with-work
    (let* ((plan (marj-test--file
                  "followed.md"
                  '("# Plan" "" "Scale <!--[marj:k7q]-->the flour<!--[/marj:k7q]-->." ""
                    "<!-- [marj:threads]"
                    "{\"id\": \"k7q\", \"author\": \"Caleb Gregory\", \"at\": \"2026-12-16T10:00:00Z\", \"body\": \"grams?\"}"
                    "{\"id\": \"p1a\", \"re\": \"k7q\", \"author\": \"Peter\", \"at\": \"2026-12-16T10:01:00Z\", \"body\": \"yes\"}"
                    "{\"id\": \"p1b\", \"re\": \"p1a\", \"author\": \"Peter\", \"at\": \"2026-12-16T10:02:00Z\", \"body\": \"and more\"}"
                    "-->")))
           (true-plan (file-truename plan))
           (listing (marj-test--file
                     "unread-links.md"
                     (list "## followed.md" ""
                           (format "- [Peter](<%s:3#marj:p1b>): and more" true-plan)
                           (format "- [Caleb](<%s:3#marj:k7q>): grams?" true-plan)))))
      (cl-flet ((follow (line)
                  (when (marj-panel-open-p) (marj-panel-close))
                  (marj-test--visit listing)
                  (marj-test--goto-line line 4)
                  (marj-test--keys "M-.")  ; the docs name the key, so press it
                  (prog1 (marj-test--wait 10 (lambda ()
                                               (and (marj-panel-open-p)
                                                    (null marj--pending-reveal))))
                    ;; as the command loop does between commands
                    (set-buffer (window-buffer (selected-window))))))
        (should (follow 3))
        (let ((plan-buffer (find-buffer-visiting plan)))
          ;; the cursor in the panel, on the comment the linked one replies to
          (should (eq (selected-window) (marj-panel-window)))
          (should (equal (marj-comment-id (plist-get (marj-panel--row) :comment)) "p1a"))
          ;; a command that doesn't move point: placing it was no visit
          (marj-test--keys "C-l")
          (should (marj-comment-unread-p "p1a" plan-buffer))
          (should (marj-comment-unread-p "p1b" plan-buffer))
          (while (not (equal (marj-comment-id (plist-get (marj-panel--row) :comment)) "p1b"))
            (marj-test--keys "C-n"))
          (should-not (marj-comment-unread-p "p1b" plan-buffer))
          ;; a thread's first comment: point stays in the file, at the anchor
          (select-window (get-buffer-window plan-buffer))
          (should (follow 4))
          (should (eq (window-buffer (selected-window)) plan-buffer))
          (should (= (line-number-at-pos) 3)))))))

(defun marj-test--settled-on ()
  "Where point is once a reveal and the show or jump that comes with it have both
arrived, and a moment after: the comment it is on in the panel, else the buffer."
  (marj-test--wait 10 (lambda () (and (marj-panel-open-p) (null marj--pending-reveal))))
  (marj-test--settle 0.5)
  (set-buffer (window-buffer (selected-window)))  ; as the command loop does
  (if (eq (selected-window) (marj-panel-window))
      (marj-comment-id (plist-get (marj-panel--row) :comment))
    (buffer-name)))

(ert-deftest marj-test-opened-at-a-reply-point-settles-in-the-panel-on-its-parent ()
  "However the reply is reached, the show or jump that comes with the reveal doesn't take
point back to the file."
  (marj-test--with-work
    (let* ((thread '("<!-- [marj:threads]"
                     "{\"id\": \"k7q\", \"author\": \"Caleb Gregory\", \"at\": \"2026-12-16T10:00:00Z\", \"body\": \"grams?\"}"
                     "{\"id\": \"p1a\", \"re\": \"k7q\", \"author\": \"Peter\", \"at\": \"2026-12-16T10:01:00Z\", \"body\": \"yes\"}"
                     "{\"id\": \"p1b\", \"re\": \"p1a\", \"author\": \"Peter\", \"at\": \"2026-12-16T10:02:00Z\", \"body\": \"and more\"}"
                     "-->"))
           (plan (marj-test--file
                  "settled.md"
                  (append '("# Plan" "" "Scale <!--[marj:k7q]-->the flour<!--[/marj:k7q]-->." "")
                          thread)))
           (listing (marj-test--file
                     "settled-links.md"
                     (list (format "- [Peter](<%s:3#marj:p1b>): and more" (file-truename plan))))))
      (cl-flet ((fresh ()
                  (when (marj-panel-open-p) (marj-panel-close))
                  (delete-other-windows)))
        ;; the file not open
        (fresh)
        (marj-test--visit (marj-test--python-file))
        (should (= (marj-test--editor-open plan "--comment" "p1b" "--focus") 0))
        (should (equal (marj-test--settled-on) "p1a"))
        ;; you in the file's own window
        (fresh)
        (marj-test--visit plan)
        (should (= (marj-test--editor-open plan "--comment" "p1b" "--focus") 0))
        (should (equal (marj-test--settled-on) "p1a"))
        ;; go to definition, the file loaded
        (fresh)
        (marj-test--visit listing)
        (marj-test--goto-line 1 4)
        (marj-test--keys "M-.")
        (should (equal (marj-test--settled-on) "p1a"))
        ;; go to definition on a link in the file itself
        (fresh)
        (let ((linked (marj-test--file "settled-self.md" '("placeholder"))))
          (with-temp-file linked
            (insert (mapconcat #'identity
                               (append (list (format "See [Peter](<%s:3#marj:p1b>)."
                                                     (file-truename linked))
                                             ""
                                             "Scale <!--[marj:k7q]-->the flour<!--[/marj:k7q]-->."
                                             "")
                                       thread)
                               "\n")
                    "\n"))
          (marj-test--visit linked)
          (marj-test--goto-line 1 6)
          (marj-test--keys "M-.")
          (should (equal (marj-test--settled-on) "p1a"))
          ;; the same, with the answer 300 ms late and timers running meanwhile, as a slow
          ;; machine can have it: the reveal comes before xref jumps
          (fresh)
          (marj-test--visit linked)
          (marj-test--goto-line 1 6)
          (cl-letf* ((real (symbol-function 'jsonrpc-request))
                     ((symbol-function 'jsonrpc-request)
                      (lambda (connection method &rest rest)
                        (prog1 (apply real connection method rest)
                          (when (eq method :textDocument/definition)
                            (marj-test--settle 0.3))))))
            (marj-test--keys "M-."))
          (should (equal (marj-test--settled-on) "p1a")))))))

(ert-deftest marj-test-the-unread-file-key-opens-it-once-and-it-stays-current ()
  (marj-test--with-work
    (let* ((path (expand-file-name "kint/unread.md" (getenv "MARJ_STATE_DIR")))
           (tabs (lambda () (length (funcall tab-bar-tabs-function)))))
      (marj-test--visit (marj-test--commented-file "anywhere.md"))
      (when (file-exists-p path) (delete-file path))
      (marj-test--keys "C-c ; U")
      (should (marj-test--said "nothing is unread"))
      (should-not (find-buffer-visiting path))
      (make-directory (file-name-directory path) t)
      (with-temp-file path (insert "## old.md\n"))
      (let ((before (funcall tabs)))
        (marj-test--keys "C-c ; U")
        (should (equal (file-truename (buffer-file-name)) (file-truename path)))
        (should (= (funcall tabs) (1+ before)))
        (tab-bar-switch-to-prev-tab)
        (marj-test--keys "C-c ; U")
        (should (equal (file-truename (buffer-file-name)) (file-truename path)))
        (should (= (funcall tabs) (1+ before))))
      (let ((buffer (current-buffer)))
        ;; kint replaces the file whole
        (with-temp-file (concat path ".tmp") (insert "## new.md\n"))
        (rename-file (concat path ".tmp") path t)
        ;; kint may write it again meanwhile, so the buffer is checked against the file
        (should (marj-test--wait
                 10 (lambda ()
                      (let ((shown (marj-test--text buffer)))
                        (and (not (equal shown "## old.md\n"))
                             (equal shown (with-temp-buffer (insert-file-contents path)
                                                            (buffer-string))))))))
        (tab-bar-close-other-tabs)))))

(ert-deftest marj-test-go-to-definition-is-marjs-only-on-a-link-to-a-comment-in-markdown ()
  (marj-test--with-work
    (let* ((comment-link "[Peter](</n/plan.md:3#marj:p1a>)")
           (line (concat "see [a page](<https://example.com/>) and " comment-link "\n"))
           (fallback (lambda () 'fallback)))
      (marj-test--visit (marj-test--file "links.md" (list "# Links" "" (string-trim-right line))))
      (add-hook 'xref-backend-functions fallback -50 t)
      (marj-test--goto-line 3 (string-search "a page" line))
      (should (eq (xref-find-backend) 'fallback))
      (marj-test--goto-line 3 (+ (string-search "Peter" line)))
      (should (eq (xref-find-backend) 'marj))
      (marj-test--goto-line 3 0)
      (should (eq (xref-find-backend) 'fallback))
      ;; the same text in a Python buffer is a string, not a link
      (marj-test--visit (marj-test--file "links.py" (list (concat "# " comment-link))))
      (add-hook 'xref-backend-functions fallback -50 t)
      (marj-test--goto-line 1 (string-search "Peter" comment-link))
      (should (eq (xref-find-backend) 'fallback)))))

(ert-deftest marj-test-editor-open-at-a-comment-reveals-and-takes-point-only-with-focus ()
  (marj-test--with-work
    (let* ((plan (marj-test--file
                  "revealed.md"
                  '("# Plan" "" "Scale <!--[marj:k7q]-->the flour<!--[/marj:k7q]-->." ""
                    "<!-- [marj:threads]"
                    "{\"id\": \"k7q\", \"author\": \"Caleb Gregory\", \"at\": \"2026-12-16T10:00:00Z\", \"body\": \"grams?\"}"
                    "{\"id\": \"p1a\", \"re\": \"k7q\", \"author\": \"Peter\", \"at\": \"2026-12-16T10:01:00Z\", \"body\": \"yes\"}"
                    "{\"id\": \"p1b\", \"re\": \"p1a\", \"author\": \"Peter\", \"at\": \"2026-12-16T10:02:00Z\", \"body\": \"and more\"}"
                    "-->")))
           (here nil))
      (cl-flet ((open-at-comment (&rest flags)
                  (when (marj-panel-open-p) (marj-panel-close))
                  (delete-other-windows)
                  (marj-test--visit (marj-test--python-file))
                  (setq here (selected-window))
                  ;; the file shown in a window you aren't in
                  (with-selected-window (split-window-right) (marj-test--visit plan))
                  (should (= (apply #'marj-test--editor-open plan "--comment" "p1b" flags) 0))
                  (marj-test--wait 10 (lambda () (and (marj-panel-open-p) (null marj--pending-reveal))))
                  (set-buffer (window-buffer (selected-window)))))
        (open-at-comment)
        (should (marj-panel-open-p))
        (should (eq (selected-window) here))
        (should (equal (with-current-buffer (marj-panel-buffer)
                         (goto-char (window-point (marj-panel-window)))
                         (marj-comment-id (plist-get (marj-panel--row) :comment)))
                       "p1a"))
        (open-at-comment "--focus")
        (should (eq (selected-window) (marj-panel-window)))))))

;;; Mentioning people

(defconst marj-test--people
  [(:id "u1" :name "Caleb Gregory" :handle "caleb.gregory")
   (:id "u2" :name "Sam Lee" :handle "sam")
   (:id "u3" :name "Sam Roe" :handle "sam.roe")
   (:id "u4" :name "Pat One" :handle "pat")
   (:id "u5" :name "Pat Two" :handle "pat")])

(defmacro marj-test--with-people (&rest body)
  "Run BODY in a compose buffer on a note whose folder lists relay; `note' is its buffer."
  (declare (indent 0))
  `(marj-test--with-work
     (let* ((config (getenv "MARJ_CONFIG"))
            (before (with-temp-buffer (insert-file-contents config) (buffer-string))))
       (unwind-protect
           (let ((note (progn
                         (with-temp-file config
                           (insert "author = \"Caleb Gregory\"\n[identity]\nprefer = [\"relay\", \"config\"]\n"))
                         (marj-test--visit (marj-test--file "people.md" '("Scale the flour."))))))
             (jsonrpc-request marj--connection :workspace/executeCommand
                              (list :command "marj.identities"
                                    :arguments (vector (list :source "relay" :identities marj-test--people))))
             (marj-test--keys "C-c ; c")
             (should (derived-mode-p 'marj-compose-mode))
             ,@body
             (ignore note))
         (with-temp-file config (insert before))))))

(defun marj-test--listed ()
  "The handles in the list of completions on screen, in its order."
  (when-let* ((window (get-buffer-window "*Completions*" 0)))
    (with-current-buffer (window-buffer window)
      (save-excursion
        (goto-char (point-min))
        (let (handles match)
          (while (setq match (text-property-search-forward 'completion--string nil nil))
            (let ((candidate (prop-match-value match)))
              (push (substring-no-properties (if (consp candidate) (car candidate) candidate)) handles)))
          (nreverse handles))))))

(defun marj-test--until-listed (handles)
  (marj-test--wait 5 (lambda () (equal (marj-test--listed) handles))))

(ert-deftest marj-test-people-are-listed-as-you-type-a-handle ()
  (marj-test--with-people
    (let ((compose (current-buffer)) (asked 0))
      (cl-letf* ((request (symbol-function 'jsonrpc-async-request))
                 ((symbol-function 'jsonrpc-async-request)
                  (lambda (connection method params &rest rest)
                    (when (equal (plist-get params :command) "marj.people") (cl-incf asked))
                    (apply request connection method params rest))))
        (marj-test--keys "ask SPC @")
        (marj-test--settle)
        (should-not (marj-test--listed))
        (should (= asked 0))
        (marj-test--keys "s")
        (should (marj-test--until-listed '("sam" "sam.roe")))
        ;; what you typed stays as you typed it, and point stays with it
        (should (equal (marj-test--text) "ask @s"))
        (should (eq (window-buffer (selected-window)) compose))
        (marj-test--keys "a")
        (marj-test--settle)
        (should (equal (marj-test--listed) '("sam" "sam.roe")))
        (marj-test--keys "z")
        (should (marj-test--until-listed nil))))))

(ert-deftest marj-test-a-person-chosen-from-the-list-is-mentioned ()
  (marj-test--with-people
    (marj-test--keys "@ g r e g")
    (should (marj-test--until-listed '("caleb.gregory")))
    (marj-test--keys "M-<down> M-RET")
    (should (equal (marj-test--text) "@caleb.gregory"))
    (marj-test--settle)
    (should-not (marj-test--listed))
    (marj-test--keys "SPC a n d SPC @ s a")
    (should (marj-test--until-listed '("sam" "sam.roe")))
    (marj-test--keys "M-<down> M-<down> M-RET")
    (should (equal (marj-test--text) "@caleb.gregory and @sam.roe"))
    (marj-test--keys "C-c C-c")
    (should (marj-test--wait
             10 (lambda ()
                  (marj-test--has
                   "\"mentions\": {\"caleb.gregory\": \"relay:u1\", \"sam.roe\": \"relay:u3\"}" note))))))

(ert-deftest marj-test-completion-at-point-completes-a-handle-by-a-name ()
  (marj-test--with-people
    (insert "@greg")
    (completion-at-point)
    (should (equal (marj-test--text) "@caleb.gregory"))))

(ert-deftest marj-test-a-name-completes-whatever-your-completion-settings ()
  (let ((completion-category-defaults nil) (completion-styles '(basic)))
    (marj-test--with-people
      (marj-test--keys "@ g r e g")
      (should (marj-test--until-listed '("caleb.gregory")))
      (completion-at-point)
      (should (equal (marj-test--text) "@caleb.gregory")))))

(ert-deftest marj-test-a-handle-two-people-share-is-listed-once-and-says-so ()
  (marj-test--with-people
    (marj-test--keys "@ p")
    (should (marj-test--until-listed '("pat")))
    (should (with-current-buffer "*Completions*"
              (marj-test--has "Pat One (handle shared, so it mentions nobody),  Pat Two (handle shared")))))

(ert-deftest marj-test-nobody-is-listed-in-code-or-after-a-word ()
  (marj-test--with-people
    (dolist (keys '("` @ s" "x @ s"))
      (erase-buffer)
      (when (equal keys "` @ s") (save-excursion (insert "`")))
      (marj-test--keys keys)
      (marj-test--settle 0.6)
      (should-not (marj-test--listed)))))

(ert-deftest marj-test-moving-point-off-the-handle-closes-the-list ()
  (marj-test--with-people
    (marj-test--keys "c a t SPC @ s")
    (should (marj-test--until-listed '("sam" "sam.roe")))
    (marj-test--keys "C-a C-f")
    (should-not (marj-test--listed))
    (should-not completion-in-region-mode)
    (should (equal (marj-test--text) "cat @s"))
    ;; within the handle, whoever you choose replaces all of what the list was for
    (marj-test--keys "C-e a")
    (should (marj-test--until-listed '("sam" "sam.roe")))
    (marj-test--keys "C-b M-<down> M-RET")
    (should (equal (marj-test--text) "cat @sam"))))

(ert-deftest marj-test-the-list-goes-with-the-comment ()
  (marj-test--with-people
    (marj-test--keys "@ s")
    (should (marj-test--until-listed '("sam" "sam.roe")))
    (marj-test--keys "C-c C-k")
    (should-not (marj-test--listed))
    (should (eq (window-buffer (selected-window)) note))
    ;; sent, as well as kept
    (let ((marj-compose-choose-function (lambda (_ choices) (cdr (nth 1 choices)))))
      (marj-test--keys "C-c ; c"))
    (marj-test--keys "M-> a")
    (should (marj-test--until-listed '("sam" "sam.roe")))
    (marj-test--keys "C-c C-c")
    (should-not (marj-test--listed))
    (should (eq (window-buffer (selected-window)) note))
    (should (marj-test--wait 10 (lambda () (marj-test--has "@sa" note))))))

(ert-deftest marj-test-closing-a-comment-leaves-another-comments-list ()
  (marj-test--with-people
    (marj-test--keys "@ s")
    (should (marj-test--until-listed '("sam" "sam.roe")))
    (let ((first (current-buffer)) second)
      (select-window (get-buffer-window note))
      (let ((marj-compose-choose-function (lambda (_ choices) (cdar choices))))
        (marj-test--keys "C-c ; c"))
      (setq second (current-buffer))
      (should-not (eq first second))
      (marj-test--keys "@ g r e g")
      (should (marj-test--until-listed '("caleb.gregory")))
      (kill-buffer first)
      (should (equal (marj-test--listed) '("caleb.gregory")))
      (should completion-in-region-mode)
      (select-window (get-buffer-window second))
      (marj-test--keys "M-<down> M-RET")
      (should (equal (marj-test--text second) "@caleb.gregory")))))

(ert-deftest marj-test-a-package-that-opens-its-own-list-is-left-to-it ()
  (marj-test--with-people
    (setq-local company-mode t)
    (marj-test--keys "@ s")
    (marj-test--settle 0.6)
    (should-not (marj-test--listed))
    (should (equal (all-completions "s" (nth 2 (marj-people-at-point))) '("sam" "sam.roe")))))
