;;; marj-compose.el --- the buffer you write a comment in  -*- lexical-binding: t; -*-

;;; Commentary:

;; A small buffer in a window at the bottom, as a commit message's is: C-c C-c
;; sends the comment, C-c C-k closes it and keeps a draft (`marj-drafts'),
;; which the next comment on the same thing offers again.  Sending it empty
;; drops it.  It is saved as you type, so nothing you write depends on the
;; buffer staying open.

;;; Code:

(require 'cl-lib)
(require 'marj-drafts)
(require 'marj-people)

(defcustom marj-compose-height 10
  "Lines of the window you write a comment in."
  :type 'integer
  :group 'marj)

(defconst marj--save-delay 0.2)

(defvar-local marj-compose--draft nil)
(defvar-local marj-compose--on-submit nil)
(defvar-local marj-compose--submitted nil)
(defvar-local marj-compose--save-timer nil)

(defvar-keymap marj-compose-mode-map
  :doc "Keys in the buffer you write a comment in."
  "C-c C-c" #'marj-compose-send
  "C-c C-k" #'marj-compose-keep)

(define-derived-mode marj-compose-mode text-mode "marj comment"
  "Writing a review comment: \\[marj-compose-send] sends it, \\[marj-compose-keep] keeps a draft."
  (setq-local word-wrap t)
  (add-hook 'after-change-functions #'marj-compose--changed nil t)
  (add-hook 'kill-buffer-query-functions #'marj-compose--may-kill nil t)
  (add-hook 'kill-buffer-hook #'marj-compose--killed nil t))

(defun marj-compose--text ()
  (string-trim-right (buffer-substring-no-properties (point-min) (point-max))))

(defun marj-compose--keep-draft ()
  "Save the draft as it stands; an empty one has nothing to keep.
Nil when the text couldn't be saved."
  (if (not (and marj-compose--draft (not marj-compose--submitted)))
      t
    (setq marj-compose--draft (plist-put marj-compose--draft :body (marj-compose--text)))
    (if (string-empty-p (plist-get marj-compose--draft :body))
        (progn (marj-draft-remove marj-compose--draft) t)
      (and (marj-draft-save marj-compose--draft) t))))

(defun marj-compose--may-kill ()
  "Kill the buffer only once its text is saved, or you say to lose it."
  (or marj-compose--submitted
      (marj-compose--keep-draft)
      (yes-or-no-p "marj couldn't save this draft; close it and lose the text? ")))

(defun marj-compose--changed (&rest _)
  (when (timerp marj-compose--save-timer) (cancel-timer marj-compose--save-timer))
  (setq marj-compose--save-timer
        (run-with-timer marj--save-delay nil
                        (lambda (buffer)
                          (when (buffer-live-p buffer)
                            (with-current-buffer buffer (marj-compose--keep-draft))))
                        (current-buffer))))

(defun marj-compose--killed ()
  (when (timerp marj-compose--save-timer) (cancel-timer marj-compose--save-timer))
  (unless marj-compose--submitted
    (when marj-compose--draft
      (marj-draft-release marj-compose--draft)
      (unless (string-empty-p (plist-get marj-compose--draft :body))
        (message "marj: kept your draft; %s offers it again, M-x marj-list-drafts lists them"
                 (if (equal (plist-get marj-compose--draft :kind) "reply") "replying to that comment"
                   "the comment key"))))))

(defun marj-compose--save-all ()
  "Emacs is exiting: save every compose buffer's draft.
Nil when one couldn't be saved."
  (let ((all-saved t))
    (dolist (buffer (buffer-list))
      (with-current-buffer buffer
        (when (and (derived-mode-p 'marj-compose-mode) (not (marj-compose--keep-draft)))
          (setq all-saved nil))))
    all-saved))

(defun marj-compose--may-exit ()
  "Let emacs exit once every draft is saved, or you say to lose the rest."
  (or (marj-compose--save-all)
      (yes-or-no-p "marj couldn't save a draft you are writing; exit and lose it? ")))

;; asked on an ordinary exit (C-x C-c), which can still stop; saved on any exit
(add-hook 'kill-emacs-query-functions #'marj-compose--may-exit)
(add-hook 'kill-emacs-hook #'marj-compose--save-all)

(defun marj-compose-send ()
  "Send the comment."
  (interactive)
  (unless marj-compose--submitted
    (let* ((draft (plist-put marj-compose--draft :body (marj-compose--text)))
           (empty (string-empty-p (plist-get draft :body)))
           ;; saved before the buffer goes, so a refusal finds the text to offer again
           (saved (or empty (marj-draft-save draft)))
           (on-submit marj-compose--on-submit)
           (buffer (current-buffer)))
      (when (timerp marj-compose--save-timer) (cancel-timer marj-compose--save-timer))
      (if (not saved)
          (message "marj: not sent, since your draft couldn't be saved; the text stays here")
        (setq marj-compose--submitted t)
        (quit-window t (get-buffer-window buffer))
        (when (buffer-live-p buffer) (kill-buffer buffer))
        (if empty
            (progn (marj-draft-remove draft) (marj-draft-release draft))
          (marj-draft-sent saved)
          (funcall on-submit saved))))))

(defun marj-compose-keep ()
  "Close the buffer, keeping what you wrote as a draft."
  (interactive)
  ;; the window goes only with the buffer, which waits for its text to be saved
  (when (marj-compose--may-kill)
    (quit-window t (get-buffer-window (current-buffer)))))

(defun marj-compose--open-buffer (draft title source on-submit)
  "Open a compose buffer on DRAFT, which must be claimed, about the buffer SOURCE."
  (let ((buffer (generate-new-buffer "*marj comment*")))
    (with-current-buffer buffer
      (marj-compose-mode)
      (insert (plist-get draft :body))
      (setq marj-compose--draft draft
            marj-compose--on-submit on-submit)
      (marj-people-complete-here source)
      (setq header-line-format
            (substitute-command-keys
             (format "%s · \\<marj-compose-mode-map>\\[marj-compose-send] sends it, \\[marj-compose-keep] keeps a draft"
                     title))))
    (select-window
     (display-buffer buffer `((display-buffer-reuse-window display-buffer-at-bottom)
                              (window-height . ,marj-compose-height))))
    buffer))

(defvar marj-compose-choose-function
  (lambda (prompt choices)
    ;; two may read the same, and each must be choosable
    (let* ((seen (make-hash-table :test #'equal))
           (choices (mapcar (lambda (choice)
                              (let ((name (car choice)) (number 1))
                                (while (gethash name seen)
                                  (setq name (format "%s (%d)" (car choice) (cl-incf number))))
                                (puthash name t seen)
                                (cons name (cdr choice))))
                            choices))
           (names (mapcar #'car choices)))
      ;; in their own order, which a completion UI would otherwise sort
      (cdr (assoc (completing-read prompt
                                   (lambda (string predicate action)
                                     (if (eq action 'metadata)
                                         '(metadata (display-sort-function . identity))
                                       (complete-with-action action names string predicate)))
                                   nil t nil nil (car names))
                  choices))))
  "Asks which of CHOICES, an alist of (NAME . VALUE), to take; returns its VALUE.")

(cl-defun marj-compose-open (&key path source kind re span quote title on-submit)
  "Open a compose buffer for a comment of KIND (\"comment\" or \"reply\") on PATH,
which the buffer SOURCE visits.
A reply names the comment it answers (RE) and may carry a SPAN and the QUOTE
it covers.  When drafts of the same kind are waiting, asks which to continue.
ON-SUBMIT gets the draft to send; its caller tells `marj-drafts' whether the
server wrote it."
  (let ((waiting (marj-drafts-matching path kind re)))
    (if (null waiting)
        (let ((draft (marj-draft-new path kind re span quote)))
          (marj-draft-claim draft)
          (marj-compose--open-buffer draft title source on-submit))
      (let ((choice (funcall marj-compose-choose-function "Drafts waiting here: "
                             (cons (cons "A new comment" 'new)
                                   (mapcar (lambda (draft)
                                             (cons (format "Draft: %s"
                                                           (car (split-string (plist-get draft :body) "\n")))
                                                   draft))
                                           waiting)))))
        (when choice
          (let ((draft nil))
            (if (eq choice 'new)
                (progn (setq draft (marj-draft-new path kind re span quote))
                       (marj-draft-claim draft))
              (pcase-let ((`(,saved ,why) (marj-draft-claim-saved choice)))
                (if saved (setq draft saved) (message "marj: %s" why))))
            (when draft
              ;; a new selection replaces the draft's; without one it keeps its own,
              ;; which is checked against its parent's text when it is sent
              (when span
                (setq draft (plist-put (plist-put draft :span span) :quote quote)))
              (marj-compose--open-buffer draft title source on-submit))))))))

(provide 'marj-compose)
;;; marj-compose.el ends here
