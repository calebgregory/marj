"""`marj comments`: read and write the comment threads kept in a Python, Markdown or HTML file.

The CLI makes each comment's id and timestamp and encodes its body, so a lemon never writes
the JSON itself. Commands that write refuse what the model refuses (see `edits`) and
leave the file as it was.

When an editor's `marj lsp` has the file open with unsaved changes, a command that
writes sends its change to that server, which applies it to the buffer, and `list` reads
the buffer. Otherwise the command reads and writes the file.

    marj comments list <path> [--unanswered --me <name>] [--resolved]
    marj comments list <path | -> --json
    marj comments add <path> --lines <a>[-<b>] --as <name> <body | ->
    marj comments reply <path> --re <id> --as <name> <body | ->
    marj comments resolve <path> <id> --as <name>
    marj comments strip <path>

`marj migrate <paths>` rewrites files an earlier marj or pith wrote in today's spelling.
"""

import argparse
import functools
import json
import os
import pathlib
import re
import sqlite3
import sys
import typing as ty
from collections import abc

from .. import config, file, host, identity, location, mentions, signature
from ..lsp import registry
from . import edits, listing, messages, model, notifications, operations, parse

_ATTEMPTS: ty.Final = 3
_T = ty.TypeVar("_T")


class _Refused(Exception):
    pass


def _kind(target: pathlib.Path) -> model.FileKind:
    """The kind of `target`, a resolved path, so a link `notes.md` to `code.py` is Python."""
    kind = model.file_kind(str(target))
    if kind is None:
        raise _Refused("comments live only in Python (.py), Markdown (.md) and HTML (.html) files")
    return kind


def _read(path: pathlib.Path) -> str:
    """The file's text with its line endings as they are, which edits must keep."""
    try:
        return path.read_bytes().decode()
    except FileNotFoundError:
        raise _Refused("no such file") from None
    except UnicodeDecodeError:
        raise _Refused("not UTF-8 text") from None


def _rewrite(
    target: pathlib.Path,
    change: ty.Callable[[str], tuple[str, _T]],
    *,
    retry: bool = True,
    replaced: "_Replaced | None" = None,
) -> _T:
    """Apply `change` to the file, which returns the new text and what the command prints,
    and replace the file in one step, so an editor watching it never reads half of it.

    `target` is the resolved path: the command resolves a symlink once, so the link stays a
    link, the file it named changes, and the kind, the lock and the write all agree even if
    the link is retargeted meanwhile. If the
    file changes while we compute (an editor saves it), we don't overwrite that save: with
    `retry`, we start again from what the file holds now; without it, we refuse, for a
    change whose meaning the save may have moved. lemonaid's own writers take turns
    (`file.locked`), so they never lose each other's change. An editor that saves in the instant
    between our last check and the replace can still lose its save; the editor then holds
    it unsaved. *replaced* runs once the file is replaced, while we still hold the lock,
    with the text we changed and the text we wrote.
    """
    try:
        with file.locked(target):
            for _ in range(_ATTEMPTS):
                before = _read(target)
                after, result = change(before)
                if after == before:
                    return result
                if file.replace(
                    target, after, unless_changed_from=before, encoding="utf-8", newline=""
                ):
                    if replaced is not None:
                        replaced(before, after, result)
                    return result
                if not retry:
                    raise _Refused(
                        "the file changed while we wrote the comment, so its line numbers may"
                        " name other code now; check them and run the command again"
                    )
    except file.Busy as busy:
        raise _Refused(f"{busy}; try again in a moment") from None
    raise _Refused(f"the file kept changing while we wrote it; tried {_ATTEMPTS} times")


# what to do once a write replaced the file: given the text before, the text after, and the
# command's result
_Replaced = ty.Callable[[str, str, ty.Any], None]


def _body(given: str) -> str:
    body = sys.stdin.read() if given == "-" else given
    if not body.strip():
        raise _Refused("the comment is empty")
    return body.rstrip("\n")


def _list(a: argparse.Namespace) -> int:
    unsaved = [buffer for buffer in _open_buffers(a.target) if buffer.state == "unsaved"]
    text = unsaved[0].text if unsaved else _read(a.target)
    if a.json:
        print(json.dumps({"path": str(a.path), **messages.read(text, _kind(a.target))}))
        return 0
    doc = parse.parse(text, _kind(a.target))
    if a.unanswered and not a.me:
        raise _Refused(
            "--unanswered needs --me or --self, the names whose comments count as answers"
        )
    shown = listing.render(
        text,
        doc,
        unanswered_for=signature.forms(a.me) if a.unanswered else None,
        with_resolved=a.resolved,
    )
    if shown:
        print(shown)
    for error in listing.errors_text(text, doc):
        print(f"{a.path}: {error}", file=sys.stderr)
    return 1 if doc.errors else 0


def _list_json_lines() -> int:
    """`list - --json`: for each line of stdin, `{"path": ..., "text": ...}`, one line of the
    same JSON `list --json` prints, read from that text, so a host that holds a note's text
    needn't write it to a file, and one process reads many notes. Every line gets one answer
    line, in order: one marj can't read gets `{"path": ..., "error": ...}`, and the next
    line is read as before."""
    for line in sys.stdin:
        print(json.dumps(_json_answer(line)), flush=True)
    return 0


def _json_answer(line: str) -> dict[str, ty.Any]:
    path: str | None = None
    try:
        given = json.loads(line)
        given_path = given.get("path") if isinstance(given, dict) else None
        text = given.get("text") if isinstance(given, dict) else None
        # only a string is echoed back: anything else may not even serialize as JSON
        path = given_path if isinstance(given_path, str) else None
        if path is None or not isinstance(text, str):
            return {"path": path, "error": "not a request: give `path` and `text` as strings"}
        if _SURROGATE.search(text) or _SURROGATE.search(path):
            return {"path": None, "error": "not a request: the text isn't valid Unicode"}
        kind = model.file_kind(path)
        if kind is None:
            return {"path": path, "error": "not a Python, Markdown or HTML file"}
        return {"path": path, **messages.read(text, kind)}
    except (ValueError, RecursionError) as error:
        return {"path": path, "error": f"not a request: {error}"}
    except Exception as error:  # one note marj fails on mustn't end the others' answers
        return {"path": path, "error": f"marj couldn't read it: {type(error).__name__}"}


_SURROGATE: ty.Final = re.compile("[\ud800-\udfff]")


def _add(a: argparse.Namespace) -> int:
    body = _body(a.body)
    mentioned = mentions.mentions_in(body, config.load(), a.target, by_lemon=True)
    comment_id = _carry_out(
        a.target,
        operations.Add(a.lines, a.author, body, a.quote or ""),
        who=a.who,
        mentioned=mentioned,
        retry=False,
        replaced=_report_to_kint(a.target),
    )
    print(comment_id)
    return 0


def _reply(a: argparse.Namespace) -> int:
    body = _body(a.body)
    mentioned = mentions.mentions_in(body, config.load(), a.target, by_lemon=True)
    comment_id = _carry_out(
        a.target,
        operations.Reply(a.re, a.author, body, a.after or ""),
        who=a.who,
        mentioned=mentioned,
        replaced=_report_to_kint(a.target),
    )
    print(comment_id)
    return 0


def _report_to_kint(target: pathlib.Path, *, resolving: str | None = None) -> "_Replaced":
    """Report the text a write left in *target* to kint (`notifications.observe`), while we
    hold the file's lock, so a strip can't change the file between the write and the report.
    Outside the vault nothing else watches the file for the reader, so this is how they
    hear of a lemon's reply. A write sent to an editor's buffer is reported by the editor's
    server instead. *resolving* is a comment the reader resolves, whose branch they read as
    the text held it before (`notifications.read_branch`); a resolution sent to an editor's
    buffer reads it there (`lsp.editing.read_resolved`)."""

    def report(before: str, after: str, _result: object) -> None:
        try:
            mine = identity.mine(config.load())
            doc = parse.parse(after, _kind(target))
            if resolving is not None:
                notifications.read_branch(
                    target, parse.parse(before, _kind(target)), resolving, mine
                )
            notifications.observe(target, after, doc, mine)
        except (OSError, ValueError, sqlite3.Error) as error:
            # the comment is written, so the command succeeds: failing here would have a
            # lemon that retries write it twice
            print(f"{target} is written, but kint wasn't told: {error}", file=sys.stderr)

    return report


def own_signature(target: pathlib.Path) -> str:
    """The signature the calling lemon's own doc waiter counts as its own for `target`, which
    lemonaid reads from its brief, so a lemon that signs with it can't drift from it."""
    try:
        return host.signature(target)
    except host.Unavailable as error:
        raise _Refused(f"--self: {error}") from None


def _resolve(a: argparse.Namespace) -> int:
    _carry_out(
        a.target,
        operations.Resolve(a.id, a.author),
        who=a.who,
        replaced=_report_to_kint(
            a.target,
            resolving=a.id
            if notifications.is_the_readers(a.author, a.who, identity.mine(config.load()))
            else None,
        ),
    )
    return 0


def _strip(a: argparse.Namespace) -> int:
    """The comments the strip took out of the file can't be read any more: reporting what
    the file holds now leaves them out of kint's deliveries."""
    _carry_out(a.target, operations.Strip(), replaced=_report_to_kint(a.target))
    return 0


def _carry_out(
    target: pathlib.Path,
    operation: operations.Operation,
    *,
    who: model.IdentityKey | None = None,
    mentioned: mentions.Mentions = mentions.NOBODY,
    retry: bool = True,
    replaced: _Replaced | None = None,
) -> str | None:
    """Send `operation` to an editor whose buffer of the file has unsaved changes, or else
    write it to the file.

    A buffer without unsaved changes is left to the editor to reload, which it does without
    asking. We refuse while a buffer and the file have both changed since they last
    matched, since either write would leave them with different comments. An `add` that
    chose its lines from an unsaved buffer refuses if that buffer is saved, reverted or
    closed before the server writes, rather than anchor the same line numbers in the file.
    The server learns of your typing a moment after you type, so a write in that moment
    can still meet a buffer you have just changed; the editor then asks which version to
    keep.
    """
    kind = _kind(target)
    for buffer in _open_buffers(target):
        if buffer.state == "diverged":
            raise _Refused(_DIVERGED)
        if buffer.state != "unsaved":
            continue
        request: dict[str, ty.Any] = {
            "op": "apply",
            "path": str(target),
            "operation": operations.to_json(operation),
        }
        if who is not None:
            # beside the operation, not in it: a server an older marj started refuses an
            # operation with a field it doesn't know, and ignores this
            request["who"] = who.text()
        if mentioned.by_handle:
            request["mentions"] = operations.mentions_to_json(mentioned.by_handle)
        line_based = isinstance(operation, operations.Add)
        if line_based:
            request["observed"] = registry.text_digest(buffer.text)
        answer = registry.request(buffer.server, request)
        if "error" in answer:
            raise _Refused(answer["error"])
        if answer.get("open") and answer.get("state") == "unsaved":
            wrote_mentions = answer.get("mentions") is True or not mentioned.by_handle
            _tell_unmatched(mentioned if wrote_mentions else _by_an_older_server(mentioned))
            return answer.get("result")
        if line_based:
            raise _Refused(_MOVED)

    def change(text: str) -> tuple[str, str | None]:
        planned, result = operations.edits_for(
            operation, text, kind, who=who, mentions=mentioned.by_handle
        )
        return edits.apply(text, planned), result

    result = _rewrite(target, change, retry=retry, replaced=replaced)
    _tell_unmatched(mentioned)
    return result


def _tell_unmatched(mentioned: mentions.Mentions) -> None:
    """Once the comment is written, so the lemon knows whom it didn't reach."""
    for each in mentioned.unmatched:
        print(each, file=sys.stderr)


def _by_an_older_server(mentioned: mentions.Mentions) -> mentions.Mentions:
    """An older marj's server wrote the comment into its editor's buffer without its
    mentions."""
    unwritten = [
        f"@{handle} isn't mentioned: the editor that has this file open runs an older marj;"
        " restart it"
        for handle in mentioned.by_handle
    ]
    return mentions.Mentions({}, [*mentioned.unmatched, *unwritten])


_DIVERGED: ty.Final = (
    "the file changed on disk since the editor's buffer last matched it; ask the user"
    " to save or reload the file, then try again"
)
_MOVED: ty.Final = (
    "the editor's buffer changed while we wrote the comment, so its line numbers may name"
    " other code now; check them and run the command again"
)


class _Buffer(ty.NamedTuple):
    server: registry.Record
    text: str
    state: str  # `clean`, `unsaved` or `diverged`, see the server's `_state`


def _open_buffers(target: pathlib.Path) -> list[_Buffer]:
    """The editor buffers that hold the file, those that have diverged from it or have
    unsaved changes first. A server that doesn't answer is passed over."""
    buffers = []
    for server in registry.by_preference(registry.live(), location.here()):
        try:
            answer = registry.request(server, {"op": "buffer", "path": str(target)})
        except registry.Unreachable:
            continue
        text, state = answer.get("text"), answer.get("state")
        if answer.get("open") and isinstance(text, str) and isinstance(state, str):
            buffers.append(_Buffer(server, text, state))
    order = {"diverged": 0, "unsaved": 1}
    return sorted(buffers, key=lambda b: order.get(b.state, 2))


# directories `marj migrate` doesn't walk into below a path it was given
_NOT_WALKED: ty.Final = frozenset({"node_modules", "__pycache__"})


def _yield_migratable(paths: list[pathlib.Path]) -> abc.Iterator[pathlib.Path]:
    """Each Python, Markdown and HTML file a path names or holds, resolved, once. Below a
    directory we skip hidden directories (`.git`, `.venv`) and `_NOT_WALKED`."""
    seen: set[pathlib.Path] = set()
    for path in paths:
        for candidate in _yield_files_below(path) if path.is_dir() else [path]:
            target = candidate.resolve()
            if model.file_kind(str(target)) is not None and target not in seen:
                seen.add(target)
                yield target


def _yield_files_below(directory: pathlib.Path) -> abc.Iterator[pathlib.Path]:
    for root, dirs, names in os.walk(directory):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in _NOT_WALKED)
        for name in sorted(names):
            yield pathlib.Path(root) / name


def _migrate(a: argparse.Namespace) -> int:
    """Rewrite each file in today's spelling, under the file's lock. A file open in an
    editor with unsaved changes is skipped: the editor would keep its own copy, with the
    old ids. An editor with the file open and saved reloads it."""
    missing = [p for p in a.paths if not p.exists()]
    if missing:
        raise _Refused(f"no such file or directory: {', '.join(map(str, missing))}")
    code = 0
    for target in _yield_migratable(a.paths):
        try:
            text = _read(target)
            if edits.migrate(text, _kind(target)).text == text:
                continue
            if any(b.state != "clean" for b in _open_buffers(target)):
                raise _Refused("an editor has unsaved changes to it; save them, then migrate it")
            if a.dry_run:
                print(f"{target}: would migrate")
                continue

            # comments that get new ids were written before kint, so they count as read
            migrated = _rewrite(target, functools.partial(_migrated, kind=_kind(target)))
            print(f"{target}: migrated, {len(migrated.new_by_old)} id(s) renamed")
        except (_Refused, ValueError, registry.Unreachable) as refusal:
            print(f"{target}: {refusal}", file=sys.stderr)
            code = 2
    return code


def _migrated(text: str, *, kind: model.FileKind) -> tuple[str, edits.Migrated]:
    migrated = edits.migrate(text, kind)
    return migrated.text, migrated


def _run_migrate(a: argparse.Namespace) -> ty.NoReturn:
    try:
        code = _migrate(a)
    except _Refused as refusal:
        print(refusal, file=sys.stderr)
        code = 2
    sys.exit(code)


def setup_migrate_parser(subparsers: argparse._SubParsersAction) -> None:
    ap = subparsers.add_parser(
        "migrate",
        help="rewrite files an earlier marj or pith wrote in today's markers and ids",
        description="Rewrite each Python, Markdown and HTML file the paths name or hold: `[lma:…]`"
        " markers become `[marj:…]` ones, ids become three lowercase letters and digits, and"
        " the threads section's header becomes `[marj:threads]`. Files already migrated, and"
        " files without comments, stay as they are.",
    )
    ap.add_argument("paths", nargs="+", type=pathlib.Path, help="files, or directories to walk")
    ap.add_argument(
        "--dry-run", action="store_true", help="print the files that would change; change none"
    )
    ap.set_defaults(func=_run_migrate)


def _remember_my_lemon(lemon: model.IdentityKey) -> None:
    """Before the comment is written, since kint decides whose lemon wrote a comment once, when
    it first sees it, and an editor may see it before this command reports it. A lemon that
    can't be remembered still writes, and its comment tells the reader only in threads they
    take part in."""
    try:
        identity.remember_my_lemon(lemon)
    except OSError as error:
        print(f"couldn't keep {lemon.text()} among your own lemons: {error}", file=sys.stderr)


def _run(a: argparse.Namespace) -> ty.NoReturn:
    if a.comments_func is _list and a.path == pathlib.Path("-"):
        if not a.json:
            print("-: reading notes from stdin needs --json", file=sys.stderr)
            sys.exit(2)
        sys.exit(_list_json_lines())
    try:
        a.target = a.path.resolve()
        a.who = None
        if getattr(a, "use_self", False):
            signed = own_signature(a.target)
            if a.comments_func is _list:
                a.me = [*a.me, signed]
            else:
                a.author = signed
                a.who = identity.calling_lemon()
                if a.who is not None:
                    _remember_my_lemon(a.who)
        code = a.comments_func(a)
    except (_Refused, ValueError, registry.Unreachable) as refusal:
        print(f"{a.path}: {refusal}", file=sys.stderr)
        code = 2
    sys.exit(code)


def setup_parser(subparsers: argparse._SubParsersAction) -> None:
    ap = subparsers.add_parser(
        "comments",
        help="read and write the comment threads kept in a Python, Markdown or HTML file",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = ap.add_subparsers(dest="comments_command", required=True)

    listing_parser = sub.add_parser("list", help="print the file's threads with their code")
    listing_parser.add_argument("path", type=pathlib.Path)
    listing_parser.add_argument(
        "--unanswered", action="store_true", help="only threads with a comment waiting on --me"
    )
    listing_parser.add_argument(
        "--me", action="append", default=[], help="your name or signature; repeat for old names"
    )
    listing_parser.add_argument(
        "--resolved", action="store_true", help="include resolved threads and branches"
    )
    listing_parser.add_argument(
        "--json",
        action="store_true",
        help="print the comments as messages, and the text without them, as JSON; with -"
        " as the path, read lines of {path, text} from stdin and answer each",
    )
    listing_parser.set_defaults(comments_func=_list)

    add = sub.add_parser("add", help="anchor a new thread on lines and write its first comment")
    add.add_argument("path", type=pathlib.Path)
    add.add_argument("--lines", required=True, help="<a>-<b> or <a>, 1-based and inclusive")
    add.set_defaults(comments_func=_add)

    reply = sub.add_parser("reply", help="answer a comment")
    reply.add_argument("path", type=pathlib.Path)
    reply.add_argument("--re", required=True, help="the id of the comment you answer")
    reply.set_defaults(comments_func=_reply)

    resolve = sub.add_parser("resolve", help="resolve a comment and every reply below it")
    resolve.add_argument("path", type=pathlib.Path)
    resolve.add_argument("id")
    resolve.set_defaults(comments_func=_resolve)

    strip = sub.add_parser("strip", help="remove every comment from the file")
    strip.add_argument("path", type=pathlib.Path)
    strip.set_defaults(comments_func=_strip)

    add.add_argument(
        "--quote",
        help="anchor on this text within the lines (Markdown and HTML only), not the whole lines",
    )
    reply.add_argument(
        "--after",
        help="the newest reply to --re you have read; needed once it has replies, so you don't"
        " repeat an answer someone just gave",
    )
    listing_parser.add_argument(
        "--self",
        dest="use_self",
        action="store_true",
        help="count the signature your watcher uses for this file as yours",
    )
    for parser in (add, reply):
        parser.add_argument("body", help="Markdown; - reads it from stdin")
    for parser in (add, reply, resolve):
        who = parser.add_mutually_exclusive_group(required=True)
        who.add_argument(
            "--as", dest="author", help="your signature, as in Relay: `SleepRib (Author)`"
        )
        who.add_argument(
            "--self",
            dest="use_self",
            action="store_true",
            help="sign with the signature your watcher uses for this file",
        )
    ap.set_defaults(func=_run)
