;;; marj-connection.el --- marj's connection to `marj lsp'  -*- lexical-binding: t; -*-

;;; Commentary:

;; One `marj lsp' per workspace (the directory holding `.git', else the file's
;; own directory), over a `jsonrpc' connection of our own rather than eglot's:
;; eglot attaches one server to a buffer, and a Python buffer's belongs to its
;; type checker.  So we do what an LSP client would: `initialize', the
;; document's text on open and after each change (the server asks for whole
;; documents), `didSave' and `didClose', and the server's
;; `workspace/applyEdit', which we apply to the buffer ourselves.
;;
;; Positions are UTF-32, which the server offers: a character is one unit, as
;; it is in an emacs buffer.

;;; Code:

(require 'cl-lib)
(require 'jsonrpc)
(require 'url-util)

(declare-function marj--on-threads "marj" (params))
(declare-function marj--show-document "marj" (params))

(defgroup marj nil
  "Review comments kept in the file, through `marj lsp'."
  :group 'tools
  :prefix "marj-")

(defcustom marj-server-command '("marj" "lsp")
  "The command that runs marj's server."
  :type '(repeat string))

(defcustom marj-sync-delay 0.1
  "Seconds of quiet after an edit before the buffer's text goes to the server.
A command flushes it at once, so the server always has the text a
command was computed from."
  :type 'number)

(defcustom marj-events-buffer-size 0
  "Characters of the JSON-RPC log kept per server; 0 keeps none, nil all."
  :type '(choice (const :tag "All" nil) integer))

(defvar marj--connections (make-hash-table :test #'equal)
  "Each workspace root's running connection.")

(defvar marj--stopping nil "Non-nil while `marj-shutdown' stops the servers.")

(defvar marj--buffers (make-hash-table :test #'equal)
  "The buffer each open document's uri names, the uri percent-decoded.")

(defvar-local marj--connection nil "The connection this buffer's document is open on.")
(defvar-local marj--uri nil "The uri the server knows this buffer by.")
(defvar-local marj--version 0 "Bumped by every change to the buffer.")
(defvar-local marj--sent-version nil
  "The version the server last had, or nil when the document isn't open there.")
(defvar-local marj--sync-timer nil)

;; A revert that runs the major mode again (`revert-buffer' without
;; preserving modes) kills local variables; the document stays open on the
;; server, so what we know of it stays too.
(dolist (variable '(marj--connection marj--uri marj--version marj--sent-version))
  (put variable 'permanent-local t))

(defconst marj--location-variables
  '("TMUX" "TMUX_PANE" "WEZTERM_PANE" "WEZTERM_UNIX_SOCKET" "CMUX_SURFACE_ID")
  "What `marj lsp' reads to record which terminal workspace its editor is in.")

;;; Paths and positions

(defun marj--uri-of (path)
  (concat "file://" (url-hexify-string path url-path-allowed-chars)))

(defun marj--path-of-uri (uri)
  (when (string-prefix-p "file://" uri)
    (decode-coding-string (url-unhex-string (substring uri (length "file://"))) 'utf-8)))

(defun marj--uri-key (uri)
  (url-unhex-string uri))

(defun marj--buffer-for-uri (uri)
  (let ((buffer (gethash (marj--uri-key uri) marj--buffers)))
    (and (buffer-live-p buffer) buffer)))

(defun marj-kind (path)
  "The kind of file marj reads comments in, by PATH's suffix, or nil."
  (let ((suffix (downcase (or (file-name-extension path) ""))))
    (cond ((equal suffix "py") "python")
          ((member suffix '("md" "markdown")) "markdown"))))

(defun marj--point-at (position)
  "POSITION, an LSP position, as a point in the current buffer.
Past the end of its line is the line's end, and past the last line the
buffer's end, as LSP asks."
  (save-restriction
    (widen)
    (save-excursion
      (goto-char (point-min))
      (if (> (forward-line (plist-get position :line)) 0)
          (point-max)
        (min (+ (point) (plist-get position :character)) (line-end-position))))))

(defun marj--position-at (point)
  "POINT as an LSP position."
  (save-restriction
    (widen)
    (save-excursion
      (goto-char point)
      (list :line (1- (line-number-at-pos point t))
            :character (- point (line-beginning-position))))))

(defun marj--buffer-text ()
  (save-restriction
    (widen)
    (buffer-substring-no-properties (point-min) (point-max))))

;;; The connection

(defun marj--root (directory)
  (file-truename (or (locate-dominating-file directory ".git") directory)))

(defun marj--server-environment ()
  "`process-environment', with the terminal of the selected frame's emacsclient.
A daemon's own environment says where it started, not where you are; a
frame `emacsclient -t' made carries its client's environment."
  (let ((frame-environment (frame-parameter nil 'environment)))
    (if (null frame-environment)
        process-environment
      (append (mapcar (lambda (name)
                        (let ((value (getenv-internal name frame-environment)))
                          (if value (concat name "=" value) name)))
                      marj--location-variables)
              process-environment))))

(defun marj--initialize-params (root)
  (let ((uri (marj--uri-of root)))
    (list :processId (emacs-pid)
          :clientInfo '(:name "marj.el")
          :rootPath root
          :rootUri uri
          :workspaceFolders (vector (list :uri uri :name root))
          :capabilities
          (list :general '(:positionEncodings ["utf-32"])
                :workspace '(:applyEdit t :workspaceEdit (:documentChanges t))
                :window '(:showDocument (:support t))
                :textDocument '(:synchronization (:didSave t))))))

(defun marj-connection (directory)
  "The running connection for DIRECTORY's workspace, started if need be."
  (let* ((root (marj--root directory))
         (running (gethash root marj--connections)))
    (if (and running (jsonrpc-running-p running))
        running
      (marj--start root))))

(defun marj--start (root)
  (let* ((name (format "marj lsp %s" (abbreviate-file-name root)))
         (default-directory root)
         (process-environment (marj--server-environment))
         (connection
          (make-instance
           'jsonrpc-process-connection
           :name name
           :events-buffer-config `(:size ,marj-events-buffer-size)
           :notification-dispatcher #'marj--dispatch-notification
           :request-dispatcher #'marj--dispatch-request
           :on-shutdown #'marj--on-shutdown
           :process (lambda (_)
                      (make-process
                       :name name
                       :command marj-server-command
                       :connection-type 'pipe
                       :coding 'utf-8-emacs-unix
                       :noquery t
                       ;; jsonrpc finds the stderr buffer by this name
                       :stderr (get-buffer-create (format "*%s stderr*" name))
                       :file-handler nil)))))
    (let ((answer (jsonrpc-request connection :initialize (marj--initialize-params root)
                                   :timeout 30)))
      (unless (equal (plist-get (plist-get answer :capabilities) :positionEncoding) "utf-32")
        (message "marj: the server doesn't count in UTF-32; comments near wide characters may be misplaced")))
    (jsonrpc-notify connection :initialized (make-hash-table))
    (puthash root connection marj--connections)
    (add-function :after after-focus-change-function #'marj--report-focus)
    ;; Focus may have come before the hook did, and a new server hears no change while
    ;; you stay in emacs: tell every server, and this one whether emacs has focus now.
    (marj--report-focus)
    (when marj--focused (jsonrpc-notify connection :marj/focus '(:focused t)))
    connection))

(defvar marj--focused nil "Whether the servers last heard that this emacs has focus.")

(defun marj--report-focus ()
  "Tell every server when this emacs gains or loses focus, so `marj editor open'
prefers the editor you were last in.  A terminal frame hears of focus only when
its terminal reports it: in tmux, with `focus-events on'."
  (let ((focused (and (cl-some (lambda (frame) (eq (frame-focus-state frame) t)) (frame-list)) t)))
    (unless (eq focused marj--focused)
      (setq marj--focused focused)
      (dolist (connection (hash-table-values marj--connections))
        (when (jsonrpc-running-p connection)
          (jsonrpc-notify connection :marj/focus (list :focused (if focused t :json-false))))))))

(defun marj--on-shutdown (connection)
  (maphash (lambda (root running)
             (when (eq running connection) (remhash root marj--connections)))
           marj--connections)
  (dolist (buffer (buffer-list))
    (with-current-buffer buffer
      (when (eq marj--connection connection)
        (setq marj--connection nil marj--sent-version nil))))
  (unless marj--stopping
    (message "marj: the server for %s stopped" (jsonrpc-name connection))))

(defun marj-shutdown ()
  "Stop every `marj lsp' this emacs started."
  (interactive)
  (let ((marj--stopping t))
    (dolist (connection (hash-table-values marj--connections))
      (when (jsonrpc-running-p connection)
        (ignore-errors (jsonrpc-request connection :shutdown nil :timeout 3))
        (ignore-errors (jsonrpc-notify connection :exit nil))
        (jsonrpc-shutdown connection t))))
  (clrhash marj--connections))

;;; What the server sends

(defun marj--dispatch-notification (_connection method params)
  (condition-case-unless-debug oops
      (pcase method
        ('marj/threads (marj--on-threads params))
        ('window/showMessage (message "marj: %s" (plist-get params :message)))
        (_ nil))
    (error (message "marj: couldn't handle %s: %s" method (error-message-string oops)))))

(defun marj--dispatch-request (_connection method params)
  (pcase method
    ('workspace/applyEdit (marj--apply-edit params))
    ('window/showDocument (marj--show-document params))
    ;; whether a buffer visits the file, which the server knows of only for the files it
    ;; was given, so `marj editor open' doesn't start a second editor on it
    ('marj/holds
     (list :holds (if (find-buffer-visiting (marj--path-of-uri (plist-get params :uri))) t :json-false)))
    (_ (jsonrpc-error :code -32601 :message (format "marj.el has no %s" method)))))

(defun marj--apply-edit (params)
  "Apply the server's edit to its buffer, in one undo step, or none of it.
We refuse an edit for a version of the buffer the server doesn't have
yet, as the server expects; it computes the edit again."
  (let* ((changes (append (plist-get (plist-get params :edit) :documentChanges) nil))
         (refusal
          (cl-some (lambda (change)
                     (let* ((document (plist-get change :textDocument))
                            (buffer (marj--buffer-for-uri (plist-get document :uri))))
                       (cond ((null buffer) "the buffer is gone")
                             ((with-current-buffer buffer
                                (or buffer-read-only
                                    (not (eql (plist-get document :version) marj--version))))
                              "the buffer has changed since"))))
                   changes)))
    ;; the server sends one document's edits at a time, so a failure partway
    ;; leaves no other document changed
    (dolist (change (and (not refusal) changes))
      (let ((buffer (marj--buffer-for-uri (plist-get (plist-get change :textDocument) :uri))))
        (unless refusal
          (with-current-buffer buffer
            (setq refusal (marj--apply-text-edits (append (plist-get change :edits) nil)))
            (marj--flush buffer)))))
    (if refusal
        (list :applied :json-false :failureReason refusal)
      (list :applied t))))

(defun marj--apply-text-edits (edits)
  "Apply EDITS as one change; on an error, undo what went in and return why.
Any other way out, a quit included, undoes it too."
  (let* ((placed (mapcar (lambda (edit)
                           (let ((range (plist-get edit :range)))
                             (list (marj--point-at (plist-get range :start))
                                   (marj--point-at (plist-get range :end))
                                   (plist-get edit :newText))))
                         edits))
         ;; each range is in the text before any edit, so the last goes first
         (last-first (sort placed (lambda (a b) (> (car a) (car b)))))
         (group (prepare-change-group))
         (done nil)
         (deactivate-mark nil))
    (save-restriction
      (widen)
      (save-excursion
        (activate-change-group group)
        (unwind-protect
            (condition-case oops
                (progn
                  (dolist (edit last-first)
                    (goto-char (nth 0 edit))
                    (delete-region (nth 0 edit) (nth 1 edit))
                    (insert (nth 2 edit)))
                  (accept-change-group group)
                  (undo-amalgamate-change-group group)
                  (setq done t)
                  nil)
              (error (format "couldn't edit the buffer: %s" (error-message-string oops))))
          (unless done (cancel-change-group group)))))))

;;; Documents

(defun marj--after-change (&rest _)
  (cl-incf marj--version)
  (when marj--sent-version
    (when (timerp marj--sync-timer) (cancel-timer marj--sync-timer))
    (setq marj--sync-timer (run-with-timer marj-sync-delay nil #'marj--flush (current-buffer)))))

(defun marj--flush (&optional buffer)
  "Send BUFFER's text to the server if it has changed since it was last sent."
  (let ((buffer (or buffer (current-buffer))))
    (when (buffer-live-p buffer)
      (with-current-buffer buffer
        (when (timerp marj--sync-timer)
          (cancel-timer marj--sync-timer)
          (setq marj--sync-timer nil))
        (when (and marj--sent-version (/= marj--version marj--sent-version)
                   marj--connection (jsonrpc-running-p marj--connection))
          (jsonrpc-notify marj--connection :textDocument/didChange
                          (list :textDocument (list :uri marj--uri :version marj--version)
                                :contentChanges (vector (list :text (marj--buffer-text)))))
          (setq marj--sent-version marj--version))))))

(defun marj--after-save ()
  (when (and marj--sent-version marj--connection (jsonrpc-running-p marj--connection))
    (marj--flush)
    (jsonrpc-notify marj--connection :textDocument/didSave
                    (list :textDocument (list :uri marj--uri)))))

(defun marj--close ()
  "Tell the server the buffer's document is closed."
  (when (and marj--sent-version marj--connection (jsonrpc-running-p marj--connection))
    (jsonrpc-notify marj--connection :textDocument/didClose
                    (list :textDocument (list :uri marj--uri))))
  (when marj--uri (remhash (marj--uri-key marj--uri) marj--buffers))
  (when (timerp marj--sync-timer) (cancel-timer marj--sync-timer))
  (setq marj--sent-version nil marj--sync-timer nil))

(defun marj--renamed ()
  "The buffer visits another file now (`set-visited-file-name')."
  (when marj--sent-version
    (marj--close)
    (marj-open-document)))

(dolist (hook-function '(marj--after-change marj--after-save marj--close marj--renamed))
  (put hook-function 'permanent-local-hook t))

(defun marj-open-document ()
  "Open the current buffer's file on its workspace's server.
Does nothing for a buffer already open there, or one marj doesn't read."
  (let* ((path (and buffer-file-name (file-truename buffer-file-name)))
         (kind (and path (marj-kind path))))
    (when (and kind (not (and marj--sent-version marj--connection
                              (jsonrpc-running-p marj--connection))))
      (setq marj--connection (marj-connection (file-name-directory path))
            marj--uri (marj--uri-of path))
      (puthash (marj--uri-key marj--uri) (current-buffer) marj--buffers)
      (add-hook 'after-change-functions #'marj--after-change nil t)
      (add-hook 'after-save-hook #'marj--after-save nil t)
      (add-hook 'kill-buffer-hook #'marj--close nil t)
      (add-hook 'after-set-visited-file-name-hook #'marj--renamed nil t)
      (cl-incf marj--version)
      (jsonrpc-notify marj--connection :textDocument/didOpen
                      (list :textDocument (list :uri marj--uri :languageId kind
                                                :version marj--version
                                                :text (marj--buffer-text))))
      (setq marj--sent-version marj--version))))

(defun marj-close-document ()
  (marj--close)
  (remove-hook 'after-change-functions #'marj--after-change t)
  (remove-hook 'after-save-hook #'marj--after-save t)
  (remove-hook 'kill-buffer-hook #'marj--close t)
  (remove-hook 'after-set-visited-file-name-hook #'marj--renamed t))

;;; Commands

(defun marj-refusal-reason (error)
  "The `data.reason' of a refusal ERROR: \"diverged\" or \"moved\", else nil."
  (plist-get (plist-get error :data) :reason))

(defun marj-run (buffer command argument done)
  "Run server COMMAND on BUFFER with the argument ARGUMENT returns, then DONE.
ARGUMENT runs in BUFFER, again for a resend, and returns nil to give up,
having said why.  DONE gets the error (a plist with `:message') or nil, and
the result.

After a lemon writes the file, the server refuses an edit until the buffer
holds the file again (\"diverged\").  When the buffer has no changes of its
own we reload it and send once more.  Only after that outright refusal,
never after silence: a command the server may still carry out must not go
twice."
  (let ((connection (buffer-local-value 'marj--connection buffer)))
    (if (not (and connection (jsonrpc-running-p connection)))
        (funcall done '(:message "marj lsp isn't running for this buffer") nil)
      (cl-labels
          ((attempt (retried)
             (let ((argument-value (with-current-buffer buffer (funcall argument))))
               (when argument-value
                 (marj--flush buffer)
                 (jsonrpc-async-request
                  connection :workspace/executeCommand
                  (list :command command :arguments (vector argument-value))
                  :timeout 30
                  :success-fn (lambda (result) (funcall done nil result))
                  :error-fn
                  (lambda (error)
                    (if (and (equal (marj-refusal-reason error) "diverged") (not retried)
                             (buffer-live-p buffer) (not (buffer-modified-p buffer)))
                        (progn
                          (with-current-buffer buffer (revert-buffer t t t))
                          (attempt t))
                      (funcall done error nil)))
                  :timeout-fn
                  (lambda ()
                    (funcall done '(:message "marj lsp didn't answer; check the file before sending again")
                             nil)))))))
        (attempt nil)))))

(provide 'marj-connection)
;;; marj-connection.el ends here
