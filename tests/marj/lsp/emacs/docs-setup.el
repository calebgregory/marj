;;; docs-setup.el --- emacs set up as the README says, opened on a note  -*- lexical-binding: t; -*-

;; `marj-setup' as the README has it, started in a directory outside the note's root, then
;; the note opened, as `marj editor open' starts emacs on it, so it runs two marj servers:
;; one for its directory and one for the note's root.  It waits for the comments panel to
;; show, as the reveal the launch hands over shows it, writes what it found and how many
;; servers registered to $RESULTS once $ANSWERED exists, and exits whatever happens.

(require 'marj)

(let ((found
       (condition-case oops
           (progn
             (marj-setup)
             (find-file (getenv "NOTE"))
             (let ((deadline (+ (float-time) 20)))
               (while (and (< (float-time) deadline)
                           (not (and (marj-panel-buffer) (get-buffer-window (marj-panel-buffer)))))
                 (accept-process-output nil 0.05)))
             (prog1
               (list (if (and (marj-panel-buffer) (get-buffer-window (marj-panel-buffer)))
                         "revealed" "not revealed")
                   (format "servers %d"
                           (length (directory-files
                                    (expand-file-name "lsp" (getenv "MARJ_STATE_DIR"))
                                    nil "\\.json\\'"))))
               ;; the reveal comes before the answer to the show it goes with: exiting at
               ;; once would stop the server before it answers
               (let ((deadline (+ (float-time) 20)))
                 (while (and (< (float-time) deadline)
                             (not (file-exists-p (getenv "ANSWERED"))))
                   (accept-process-output nil 0.05)))))
         (error (list (format "error: %s" (error-message-string oops)))))))
  (with-temp-file (getenv "RESULTS")
    (insert (string-join found "\n") "\n"))
  (kill-emacs 0))
