;;; echo-area.el --- what the echo area shows once a comment is saved  -*- lexical-binding: t; -*-

;; Run in a terminal, since `emacs --batch' has no echo area.  It opens $NOTE and sends one
;; comment for each line of $COMMENTS.  Once each is saved, it writes what the echo area
;; shows to $RESULTS, one line per comment, and exits whatever happens.

(require 'marj)

(defun echo-area--wait (done)
  "Let emacs run until DONE returns non-nil, or fail."
  (let ((deadline (+ (float-time) 15)))
    (while (not (funcall done))
      (when (> (float-time) deadline) (error "Timed out"))
      (accept-process-output nil 0.05))))

(defun echo-area--after-comment (body)
  "Comment BODY on the note's first line; what the echo area shows once it is saved."
  (goto-char (point-min))
  (let ((note (current-buffer)))
    (marj-comment)
    (insert body)
    (execute-kbd-macro (kbd "C-c C-c"))
    (echo-area--wait
     (lambda ()
       (with-temp-buffer
         (insert-file-contents (buffer-file-name note))
         (search-forward body nil t))))
    (prog1 (current-message)
      (switch-to-buffer note))))

(let ((shown
       (condition-case oops
           (progn
             (marj-setup)
             (find-file (getenv "NOTE"))
             (echo-area--wait (lambda () marj--received))
             (mapcar #'echo-area--after-comment (split-string (getenv "COMMENTS") "\n")))
         (error (list (format "error: %s" (error-message-string oops)))))))
  (with-temp-file (getenv "RESULTS")
    (insert (mapconcat (lambda (each) (or each "nothing")) shown "\n") "\n"))
  (set-buffer-modified-p nil)
  (kill-emacs 0))
