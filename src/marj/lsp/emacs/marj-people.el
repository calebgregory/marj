;;; marj-people.el --- offers people to mention in a comment  -*- lexical-binding: t; -*-

;;; Commentary:

;; Once you type a character after an `@' in the buffer you write a comment in,
;; emacs's own completion lists whom the server offers (`marj.people').  It is an
;; ordinary `completion-at-point' function, so a completion package you use
;; shows the same people its own way.  The server decides whether a handle is
;; being typed and whom the commented file may mention.

;;; Code:

(require 'cl-lib)
(require 'marj-connection)

(defcustom marj-people-list-height 10
  "Most lines of the list of people, unless `completions-max-height' is set."
  :type 'integer
  :group 'marj)

(defvar-local marj-people--source nil "The buffer the comment here is about.")
(defvar-local marj-people--answer nil
  "The last answer, ((BEFORE . AFTER) . PEOPLE), for the text around point.")
(defvar-local marj-people--listed nil "Whether the list on screen is one we opened.")

(defconst marj-people--typing
  '(self-insert-command delete-backward-char backward-delete-char-untabify
    evil-delete-backward-char evil-delete-backward-char-and-join)
  "The commands after which the list appears by itself.")

(defun marj-people--around-point ()
  (cons (buffer-substring-no-properties (point-min) (point))
        (buffer-substring-no-properties (point) (point-max))))

(defun marj-people--start ()
  "Where the handle before point would start, after its `@', or nil."
  (save-excursion
    (let ((end (point)))
      (skip-chars-backward "[:alnum:]._+'’-")
      (and (< (point) end) (eq (char-before) ?@) (point)))))

(defun marj-people--request (around)
  "The parameters that ask the server about AROUND, a (BEFORE . AFTER)."
  (list :command "marj.people"
        :arguments (vector (list :uri (buffer-local-value 'marj--uri marj-people--source)
                                 :before (car around) :after (cdr around)))))

(defun marj-people--connection ()
  (let ((connection (and (buffer-live-p marj-people--source)
                         (buffer-local-value 'marj--connection marj-people--source))))
    (and connection (jsonrpc-running-p connection) connection)))

(defun marj-people--keep (around answer)
  (setq marj-people--answer (cons around (append (plist-get answer :people) nil)))
  (cdr marj-people--answer))

(defun marj-people--offered ()
  "The people the server offers at point, asked unless we have its answer."
  (let ((around (marj-people--around-point))
        (connection (marj-people--connection)))
    (cond ((equal around (car marj-people--answer)) (cdr marj-people--answer))
          (connection
           ;; an older server doesn't know the command, and typing on cancels it
           (when-let* ((answer (ignore-errors
                                 (jsonrpc-request connection :workspace/executeCommand
                                                  (marj-people--request around)
                                                  :timeout 2 :cancel-on-input t))))
             (marj-people--keep around answer))))))

(defun marj-people--describe (person)
  (concat "  " (plist-get person :name)
          (when (eq (plist-get person :shared) t) " (handle shared, so it mentions nobody)")))

;; The server matched the people already, by a name as well as by the handle's start, so
;; this style takes them as they come, in place of the styles that match text.

(defun marj-people--all (_string table predicate _point)
  (all-completions "" table predicate))

(defun marj-people--try (string table predicate point)
  (let ((handles (delete-dups (all-completions "" table predicate))))
    (cond ((null handles) nil)
          ((cdr handles) (cons string point))
          ((equal (car handles) string) t)
          (t (cons (car handles) (length (car handles)))))))

(add-to-list 'completion-styles-alist
             '(marj-people marj-people--try marj-people--all "The people marj's server offers."))

(defun marj-people-at-point ()
  "For `completion-at-point-functions': the people to mention at point.
It is exclusive, emacs's default: emacs checks one that isn't by the text
typed alone, and would drop a handle found by a name."
  (when-let* ((start (marj-people--start)))
    (let ((buffer (current-buffer)) people)
      (list start (point)
            (lambda (string predicate action)
              (if (eq action 'metadata)
                  '(metadata (category . marj-person)
                             (display-sort-function . identity)
                             (cycle-sort-function . identity))
                (setq people (with-current-buffer buffer (marj-people--offered)))
                (complete-with-action
                 action
                 ;; one candidate for a handle two people share: picking either is the same
                 (delete-dups (mapcar (lambda (person) (plist-get person :handle)) people))
                 string predicate)))
            :annotation-function
            (lambda (handle)
              (mapconcat #'marj-people--describe
                         (cl-remove-if-not (lambda (person) (equal (plist-get person :handle) handle))
                                           people)
                         ","))))))

(defun marj-people--other-popup-p ()
  "Whether a completion package here opens a list by itself."
  (or (bound-and-true-p company-mode)
      (and (bound-and-true-p corfu-mode) (bound-and-true-p corfu-auto))))

(defun marj-people--completing-here-p ()
  "Whether the completion going on, if any, is in this buffer."
  (let ((start (car completion-in-region--data)))
    (and completion-in-region-mode (markerp start) (eq (marker-buffer start) (current-buffer)))))

(defun marj-people--hide ()
  "Close the list we opened for this buffer, also as the buffer is killed.
By then it has left its window, and emacs 31's `minibuffer-hide-completions'
closes only a list that belongs to the selected window's buffer.  A list
since opened for another buffer stays."
  (when marj-people--listed
    (setq marj-people--listed nil)
    (when (marj-people--completing-here-p) (completion-in-region-mode -1))
    (when-let* ((window (get-buffer-window "*Completions*" 0))
                ((eq (buffer-local-value 'completion-reference-buffer (window-buffer window))
                     (current-buffer))))
      (with-selected-window window (bury-buffer)))))

(defun marj-people--show (around)
  "List the people offered, if point still has AROUND around it."
  (when (equal around (marj-people--around-point))
    (let* ((people (cdr marj-people--answer))
           (handles (delete-dups (mapcar (lambda (person) (plist-get person :handle)) people)))
           (typed (buffer-substring-no-properties (or (marj-people--start) (point)) (point))))
      (if (or (null handles) (equal handles (list typed)))
          (marj-people--hide)
        (setq marj-people--listed t)
        ;; lists them without changing what you typed, which `completion-at-point' may
        (let ((completion-at-point-functions '(marj-people-at-point))
              (completions-max-height (or completions-max-height marj-people-list-height)))
          (save-selected-window (completion-help-at-point)))))))

(defun marj-people--after-command ()
  (when (and (memq this-command marj-people--typing) (not (marj-people--other-popup-p)))
    (let ((around (marj-people--around-point)) (buffer (current-buffer))
          (connection (marj-people--connection)))
      (if (not (and connection (marj-people--start)))
          (marj-people--hide)
        (jsonrpc-async-request
         connection :workspace/executeCommand (marj-people--request around)
         :timeout 5
         :success-fn (lambda (answer)
                       (when (and (buffer-live-p buffer) (eq (window-buffer) buffer))
                         (with-current-buffer buffer
                           (marj-people--keep around answer)
                           (marj-people--show around))))
         ;; an older server doesn't know the command
         :error-fn #'ignore
         :timeout-fn #'ignore)))))

(defun marj-people-complete-here (source)
  "Offer people in this buffer, where a comment on the buffer SOURCE is written."
  (setq marj-people--source source)
  ;; an override of this buffer's own, since a user may clear `completion-category-defaults'
  (unless (assq 'marj-person completion-category-overrides)
    (setq-local completion-category-overrides
                (cons '(marj-person (styles marj-people)) completion-category-overrides)))
  (add-hook 'completion-at-point-functions #'marj-people-at-point nil t)
  (add-hook 'post-command-hook #'marj-people--after-command nil t)
  (add-hook 'kill-buffer-hook #'marj-people--hide nil t))

(provide 'marj-people)
;;; marj-people.el ends here
