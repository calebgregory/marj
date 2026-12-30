;;; docs-setup.el --- emacs set up as the README says, opened on a note  -*- lexical-binding: t; -*-

;; `marj-setup' as the README has it, started in a directory outside the note's root, then
;; the note opened, as `marj editor open' starts emacs on it, so it runs two marj servers:
;; one for its directory and one for the note's root.  It waits for the comments panel to
;; show, as the reveal the launch hands over shows it, then for $ANSWERED, which the
;; launch's side writes once it has the show's answer, and a moment more.  It writes to
;; $RESULTS whether the panel showed, how many servers registered, and where the cursor
;; settled, and exits whatever happens.

(require 'marj)

(defun docs-setup--wait (seconds done)
  "Let emacs run for up to SECONDS, until DONE returns non-nil."
  (let ((deadline (+ (float-time) seconds)))
    (while (and (< (float-time) deadline) (not (funcall done)))
      (accept-process-output nil 0.05))))

(defun docs-setup--panel-shows ()
  (and (marj-panel-buffer) (get-buffer-window (marj-panel-buffer))))

(defun docs-setup--cursor ()
  "The comment the cursor is on in the panel, else the buffer it is in."
  (if (eq (selected-window) (marj-panel-window))
      (with-current-buffer (marj-panel-buffer)
        (marj-comment-id (plist-get (marj-panel--row) :comment)))
    (buffer-name (window-buffer (selected-window)))))

(let ((found
       (condition-case oops
           (progn
             (marj-setup)
             (find-file (getenv "NOTE"))
             (docs-setup--wait 20 #'docs-setup--panel-shows)
             (let ((revealed (docs-setup--panel-shows))
                   (servers (length (directory-files
                                     (expand-file-name "lsp" (getenv "MARJ_STATE_DIR"))
                                     nil "\\.json\\'"))))
               ;; exiting before the launch's side has the show's answer would stop the
               ;; server before it answers
               (docs-setup--wait 20 (lambda () (file-exists-p (getenv "ANSWERED"))))
               (docs-setup--wait 0.5 #'ignore)  ; and whatever the show does after
               (list (if revealed "revealed" "not revealed")
                     (format "servers %d" servers)
                     (format "the cursor in the panel on %s" (docs-setup--cursor)))))
         (error (list (format "error: %s" (error-message-string oops)))))))
  (with-temp-file (getenv "RESULTS")
    (insert (string-join found "\n") "\n"))
  (kill-emacs 0))
