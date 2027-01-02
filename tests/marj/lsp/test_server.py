"""`marj lsp` driven over stdio by a stand-in editor, as nvim would drive it."""

import asyncio
import fcntl
import json
import os
import sqlite3
import sys
import tempfile
import typing as ty
from pathlib import Path
from types import SimpleNamespace as types_namespace

import kint
import pytest
from kint import delivery
from lsprotocol import types
from pygls import uris
from pygls.exceptions import JsonRpcException
from pygls.lsp.client import LanguageClient
from pygls.workspace import TextDocument

from marj import config, doc_plugin_keys, doc_plugin_write, identity
from marj.comments import cli, edits, messages, model, notifications, operations, parse, threads
from marj.lsp import documents, positions, registry, reveal_later, server
from marj.lsp.server import _KINT_POLL_SECONDS

from ..conftest import add_lemonaid_deliveries, inbox_adds, turn_kint_on_early

_WAIT: ty.Final = 10.0
# For an inbox row, which comes at the end of a chain of processes: the server's report to
# kint, then `marj lemonaid-inbox`, then lemonaid, each a Python that starts afresh. Under
# a full parallel run on a CI runner that took more than 10 seconds, though it takes under
# one here; a lost row still fails, later.
_DELIVERED: ty.Final = 30.0
# For the server to shut down and exit. It finishes the reports waiting on kint's deliveries
# first, and a test's slow inbox (`FAKE_INBOX_SLOW`) holds each for seconds: three took 18.
_STOP_LIMIT: ty.Final = 60.0
# How much of the end of the server's stderr we keep, to show when it won't stop.
_STDERR_KEPT: ty.Final = 65536
# For a whole test's talk with its server, start to stop, so a test that would wait forever
# fails instead. The slowest takes about 20 seconds under a full parallel run.
_SESSION_LIMIT: ty.Final = 120.0
_CODE: ty.Final = "def f():\n    return 1\n"


class _Editor:
    """Holds each open document's text, applies the server's edits to it the way nvim
    does, and tells the server about each change. With `skip_edits`, it reports the next
    edits as applied without applying them, as nvim does for an edit whose version is
    older than its buffer."""

    def __init__(self, env: dict[str, str]) -> None:
        self.env = env
        self.client = LanguageClient("stand-in", "v1")
        self.texts: dict[str, str] = {}
        self.versions: dict[str, int] = {}
        self.edits_received = 0
        self.skip_edits = 0
        self.close_on_edit = False
        self.on_skip: ty.Callable[[], None] = lambda: None
        self.threads: list[dict[str, ty.Any]] = []
        self.diagnostics: list[types.PublishDiagnosticsParams] = []
        self.shown: list[types.ShowDocumentParams] = []
        self.messages: list[str] = []
        self.reveals: list[dict[str, ty.Any]] = []
        self.refuse_shows = False
        self.notified = asyncio.Event()
        self.server_stderr = bytearray()  # the end of it: `_STDERR_KEPT`
        self.shut_down = False
        self._reading_stderr: asyncio.Task[None] | None = None

        @self.client.feature("marj/threads")
        def threads(params: ty.Any) -> None:
            self.threads.append(_plain(params))
            self.notified.set()

        @self.client.feature(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)
        def diagnostics(params: types.PublishDiagnosticsParams) -> None:
            self.diagnostics.append(params)

        @self.client.feature(types.WORKSPACE_APPLY_EDIT)
        def apply_edit(params: types.ApplyWorkspaceEditParams) -> types.ApplyWorkspaceEditResult:
            self.edits_received += 1
            if self.close_on_edit:
                for change in params.edit.document_changes or []:
                    assert isinstance(change, types.TextDocumentEdit)
                    self.close(change.text_document.uri)
                return types.ApplyWorkspaceEditResult(applied=False)
            if self.skip_edits:
                self.skip_edits -= 1
                self.on_skip()
                return types.ApplyWorkspaceEditResult(applied=True)
            for change in params.edit.document_changes or []:
                assert isinstance(change, types.TextDocumentEdit)
                self._apply(change)
            return types.ApplyWorkspaceEditResult(applied=True)

        @self.client.feature(types.WINDOW_SHOW_DOCUMENT)
        def show_document(params: types.ShowDocumentParams) -> types.ShowDocumentResult:
            self.shown.append(params)
            return types.ShowDocumentResult(success=not self.refuse_shows)

        @self.client.feature("marj/reveal")
        def reveal(params: ty.Any) -> None:
            self.reveals.append(_plain(params))

        @self.client.feature(types.WINDOW_SHOW_MESSAGE)
        def show_message(params: types.ShowMessageParams) -> None:
            self.messages.append(params.message)

    def _apply(self, change: types.TextDocumentEdit) -> None:
        uri = change.text_document.uri
        text = self.texts[uri]
        codec = positions.Codec(text)
        replaced = sorted(
            (
                codec.offset(positions.Position(e.range.start.line, e.range.start.character)),
                codec.offset(positions.Position(e.range.end.line, e.range.end.character)),
                e.new_text,
            )
            for e in change.edits
            if isinstance(e, types.TextEdit)
        )
        for start, end, new_text in reversed(replaced):
            text = text[:start] + new_text + text[end:]
        self.change(uri, text)

    async def start(self, root: Path, initialization_options: ty.Any = None) -> None:
        await self.client.start_io(sys.executable, "-m", "marj", "lsp", env=self.env)
        self._reading_stderr = asyncio.create_task(self._read_stderr())
        await self.client.initialize_async(
            types.InitializeParams(
                process_id=os.getpid(),  # as nvim and emacs give theirs
                capabilities=types.ClientCapabilities(),
                root_uri=uris.from_fs_path(str(root)),
                workspace_folders=[
                    types.WorkspaceFolder(uri=uris.from_fs_path(str(root)) or "", name="root")
                ],
                initialization_options=initialization_options,
            )
        )
        self.client.initialized(types.InitializedParams())
        await _until(lambda: any((Path(self.env["MARJ_STATE_DIR"]) / "lsp").glob("*.json")))

    async def _read_stderr(self) -> None:
        """pygls gives the server's stderr a pipe and never reads it: once the server logs a
        pipe's worth, its next write waits forever, and so does everything the test asks it."""
        process = self.client._server
        assert process is not None and process.stderr is not None
        while chunk := await process.stderr.read(65536):
            self.server_stderr += chunk
            del self.server_stderr[:-_STDERR_KEPT]

    async def shutdown(self) -> None:
        """Ask the server to shut down, without the `exit` after; `stop` sends that."""
        await self.client.shutdown_async(None)
        self.shut_down = True

    async def stop(self) -> None:
        """Shut the server down as an editor does. One that doesn't answer `shutdown`, or
        doesn't exit after `exit`, within `_STOP_LIMIT` fails the test; the server is always
        ended."""
        process = self.client._server
        if process is None:  # it never started
            return
        try:
            async with asyncio.timeout(_STOP_LIMIT) as limit:
                if not self.shut_down:  # pygls answers no request after the first shutdown
                    await self.shutdown()
                self.client.exit(None)
                await self.client.stop()
        except TimeoutError:
            if not limit.expired():
                raise
            raise AssertionError(
                f"the server didn't shut down in {_STOP_LIMIT:g} s; the end of its stderr:\n"
                + self.server_stderr[-4000:].decode(errors="replace")
            ) from None
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
            if self._reading_stderr is not None:
                await self._reading_stderr

    def open(self, path: Path, text: str | None = None) -> str:
        uri = uris.from_fs_path(str(path)) or ""
        self.texts[uri] = path.read_text() if text is None else text
        self.versions[uri] = 1
        self.client.text_document_did_open(
            types.DidOpenTextDocumentParams(
                text_document=types.TextDocumentItem(
                    uri=uri, language_id="python", version=1, text=self.texts[uri]
                )
            )
        )
        return uri

    def change(self, uri: str, text: str) -> None:
        self.texts[uri] = text
        self.versions[uri] += 1
        self.client.text_document_did_change(
            types.DidChangeTextDocumentParams(
                text_document=types.VersionedTextDocumentIdentifier(
                    uri=uri, version=self.versions[uri]
                ),
                content_changes=[types.TextDocumentContentChangeWholeDocument(text=text)],
            )
        )

    def save(self, uri: str) -> None:
        Path(uris.to_fs_path(uri) or "").write_text(self.texts[uri])
        self.client.text_document_did_save(
            types.DidSaveTextDocumentParams(text_document=types.TextDocumentIdentifier(uri=uri))
        )

    def reload(self, uri: str) -> None:
        """What an editor does with an unchanged buffer when its file changes on disk."""
        self.change(uri, Path(uris.to_fs_path(uri) or "").read_text())

    def close(self, uri: str) -> None:
        self.client.text_document_did_close(
            types.DidCloseTextDocumentParams(text_document=types.TextDocumentIdentifier(uri=uri))
        )

    async def command(self, name: str, argument: dict[str, ty.Any]) -> ty.Any:
        return await self.client.workspace_execute_command_async(
            types.ExecuteCommandParams(command=name, arguments=[argument])
        )

    async def definition(self, uri: str, line: int, character: int) -> ty.Any:
        return await self.client.text_document_definition_async(
            types.DefinitionParams(
                text_document=types.TextDocumentIdentifier(uri=uri),
                position=types.Position(line=line, character=character),
            )
        )

    async def lemonaid(self, *argv: str) -> tuple[int, str, str]:
        """Run a lemonaid command as a lemon would, while this editor keeps answering."""
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "marj",
            *argv,
            env=self.env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await asyncio.wait_for(process.communicate(), _WAIT)
        return ty.cast(int, process.returncode), out.decode(), err.decode()


def _plain(params: ty.Any) -> dict[str, ty.Any]:
    """A custom notification's params arrive as a namespace object; we compare dicts."""
    if isinstance(params, list):
        return [_plain(p) for p in params]  # type: ignore[return-value]
    if hasattr(params, "__dict__") or hasattr(params, "_asdict"):
        items = params._asdict() if hasattr(params, "_asdict") else vars(params)
        return {k: _plain(v) for k, v in items.items()}
    return params


def _latest_unread(editor: _Editor) -> list[str] | None:
    """The unread ids in the newest threads the server sent, or None before it sent any: a
    wait can start before the first arrives."""
    return editor.threads[-1].get("unread") if editor.threads else None


async def _until(condition: ty.Callable[[], bool], seconds: float = _WAIT) -> None:
    deadline = asyncio.get_running_loop().time() + seconds
    while not condition():
        assert asyncio.get_running_loop().time() < deadline, "timed out"
        await asyncio.sleep(0.02)


@pytest.fixture
def env(tmp_path) -> ty.Iterator[dict[str, str]]:
    """The server's state directory is short, since a socket's path must be."""
    with tempfile.TemporaryDirectory(prefix="lma-lsp-", dir="/tmp") as state:
        config = tmp_path / "config.toml"
        config.write_text('author = "Caleb Gregory"\n')
        environ = {**os.environ, "MARJ_STATE_DIR": state, "MARJ_CONFIG": str(config)}
        turn_kint_on_early(Path(state))
        # Outside every terminal, so no test finds the server through the terminal it runs in.
        for name in ("TMUX", "TMUX_PANE", "WEZTERM_PANE", "CMUX_SURFACE_ID"):
            environ.pop(name, None)
        yield environ


def _drive(
    env: dict[str, str],
    root: Path,
    scenario: ty.Callable[[_Editor], ty.Awaitable[None]],
    initialization_options: ty.Any = None,
):
    async def main() -> None:
        editor = _Editor(env)
        try:
            await editor.start(root, initialization_options)
            await scenario(editor)
        finally:
            await editor.stop()

    _run(main())


def _run(session: ty.Coroutine[ty.Any, ty.Any, None]) -> None:
    """Run a test's *session* with its server, failing it once it runs past
    `_SESSION_LIMIT`. The session must stop its server however it ends."""

    async def limited() -> None:
        try:
            async with asyncio.timeout(_SESSION_LIMIT) as limit:
                await session
        except TimeoutError:
            if not limit.expired():
                raise
            raise AssertionError(f"the test ran past {_SESSION_LIMIT:g} s") from None

    asyncio.run(limited())


def test_opening_a_document_sends_its_threads_and_a_hint_at_each_anchor(env, tmp_path) -> None:
    code = tmp_path / "code.py"
    code.write_text(
        "# [marj:SleepRib]\n"
        "x = 1\n"
        "\n"
        "# [marj:threads]\n"
        '# {"id": "SleepRib", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "why?"}\n'
        '# {"id": "TinOwl", "re": "SleepRib", "author": "BraveFig (Author)", "at": "2026-11-19T19:41:00Z", "body": "because"}\n'
    )

    async def scenario(editor: _Editor) -> None:
        editor.open(code)
        await _until(lambda: bool(editor.threads) and bool(editor.diagnostics))

        [threads] = editor.threads
        assert threads["version"] == 1
        assert [
            (c["id"], c["depth"], c["author"]) for t in threads["threads"] for c in t["comments"]
        ] == [("SleepRib", 0, "Caleb Gregory"), ("TinOwl", 1, "BraveFig (Author)")]
        assert threads["threads"][0]["anchor"]["start"] == {"line": 1, "character": 0}
        [hint] = editor.diagnostics[-1].diagnostics
        assert hint.message == "Caleb Gregory: why? (1 reply)"
        assert hint.severity == types.DiagnosticSeverity.Hint

    _drive(env, tmp_path, scenario)


def test_an_editor_comments_on_an_html_page(env, tmp_path) -> None:
    page = tmp_path / "page.html"
    page.write_text("<html>\n<body>\n<p>Some <b>bold</b> words.</p>\n</body>\n</html>\n")

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(page)
        await _until(lambda: len(editor.threads) == 1)
        reply = await editor.command(
            "marj.comment",
            {
                "uri": uri,
                "range": {
                    "start": {"line": 2, "character": 8},
                    "end": {"line": 2, "character": 17},
                },
                "body": "why bold?",
            },
        )
        await _until(lambda: len(editor.threads) == 2)

        doc = parse.parse(editor.texts[uri], "html")
        anchor = doc.anchor(reply["id"])
        assert anchor is not None
        assert editor.texts[uri][anchor.start : anchor.end] == "<b>bold</b>"
        [thread] = editor.threads[-1]["threads"]
        assert thread["comments"][0]["body"] == "why bold?"
        assert [m["text"] for m in thread["markers"]] == [
            f"<!--[marj:{reply['id']}]-->",
            f"<!--[/marj:{reply['id']}]-->",
        ]

    _drive(env, tmp_path, scenario)


def test_threads_are_sent_again_only_when_comments_change(env, tmp_path) -> None:
    code = tmp_path / "code.py"
    code.write_text(_CODE)

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(code)
        await _until(lambda: len(editor.threads) == 1)

        editor.change(uri, "# a line above\n" + _CODE)
        await _until(lambda: len(editor.diagnostics) >= 2)
        threads_before_the_comment = len(editor.threads)
        reply = await editor.command(
            "marj.comment",
            {
                "uri": uri,
                "range": {"start": {"line": 1, "character": 0}, "end": {"line": 1, "character": 0}},
                "body": "rename f",
            },
        )
        await _until(lambda: len(editor.threads) == 2)

        assert threads_before_the_comment == 1
        assert reply["id"] in editor.texts[uri]
        assert editor.threads[-1]["threads"][0]["comments"][0]["author"] == "Caleb Gregory"

    _drive(env, tmp_path, scenario)


def test_the_editor_commands_reply_and_resolve_in_your_name(env, tmp_path) -> None:
    code = tmp_path / "code.py"
    code.write_text(
        "# [marj:SleepRib]\n"
        "x = 1\n"
        "\n"
        "# [marj:threads]\n"
        '# {"id": "SleepRib", "author": "BraveFig (Author)", "at": "2026-11-19T19:40:00Z", "body": "a draft comment"}\n'
    )

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(code)
        answer = await editor.command(
            "marj.reply", {"uri": uri, "re": "SleepRib", "span": [2, 7], "body": "ok"}
        )
        await editor.command("marj.resolve", {"uri": uri, "id": "SleepRib"})

        doc = parse.parse(editor.texts[uri], "python")
        reply = doc.comment(answer["id"])
        assert reply is not None
        assert (reply.re, reply.span, reply.author) == ("SleepRib", (2, 7), "Caleb Gregory")
        assert [(r.resolves, r.author) for r in doc.resolutions] == [("SleepRib", "Caleb Gregory")]

    _drive(env, tmp_path, scenario)


def test_the_editor_deletes_a_comment_and_its_replies(env, tmp_path) -> None:
    code = tmp_path / "code.py"
    code.write_text(
        "# [marj:SleepRib]\n"
        "x = 1\n"
        "# [/marj:SleepRib]\n"
        "\n"
        "# [marj:threads]\n"
        '# {"id": "SleepRib", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "q"}\n'
        '# {"id": "TinOwl", "re": "SleepRib", "author": "A (Author)", "at": "2026-11-19T19:41:00Z", "body": "a", "by": "lemon"}\n'
        '# {"id": "MossCap", "re": "SleepRib", "author": "B (Reviewer)", "at": "2026-11-19T19:42:00Z", "body": "same", "by": "lemon"}\n'
    )

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(code)
        await editor.command("marj.delete", {"uri": uri, "id": "MossCap"})
        after_reply = [c.id for c in parse.parse(editor.texts[uri], "python").comments]
        await editor.command("marj.delete", {"uri": uri, "id": "SleepRib"})

        assert after_reply == ["SleepRib", "TinOwl"]
        assert editor.texts[uri] == "x = 1\n"

    _drive(env, tmp_path, scenario)


def test_refresh_sends_the_threads_again_when_nothing_changed(env, tmp_path) -> None:
    code = tmp_path / "code.py"
    code.write_text(_CODE)

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(code)
        await _until(lambda: bool(editor.threads))
        sent = len(editor.threads)

        await editor.command("marj.refresh", {"uri": uri})

        await _until(lambda: len(editor.threads) == sent + 1)

    _drive(env, tmp_path, scenario)


def test_a_lemon_reply_goes_into_a_buffer_with_unsaved_changes(env, tmp_path) -> None:
    code = tmp_path / "code.py"
    code.write_text(_CODE)
    unsaved = "# typed, not saved\n" + _CODE

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(code, unsaved)
        status, out, err = await editor.lemonaid(
            "comments", "add", str(code), "--lines", "2", "--as", "BraveFig (Author)", "a note"
        )
        assert (status, err) == (0, "")
        comment_id = out.strip()

        status, listed, _ = await editor.lemonaid("comments", "list", str(code))

        assert status == 0
        assert code.read_text() == _CODE
        assert editor.texts[uri].startswith("# typed, not saved\n")
        assert parse.parse(editor.texts[uri], "python").comment(comment_id) is not None
        assert "a note" in listed

    _drive(env, tmp_path, scenario)


def test_a_lemon_s_identity_reaches_a_buffer_with_unsaved_changes(env, tmp_path) -> None:
    code = tmp_path / "code.py"
    code.write_text(_CODE)
    hilly = {
        "FAKE_SIGNATURE": "HillyHad (Author)",
        "FAKE_CHANNEL": "claude:hilly",
        "FAKE_LEMON_ID": "HillyHad.review",
    }

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(code, "# typed, not saved\n" + _CODE)
        added = await editor.lemonaid("comments", "add", str(code), "--lines", "2", "--self", "hi")
        resolved = await editor.lemonaid(
            "comments", "resolve", str(code), added[1].strip(), "--self"
        )

        assert (added[0], added[2], resolved[0], resolved[2]) == (0, "", 0, "")
        doc = parse.parse(editor.texts[uri], "python")
        who = model.IdentityKey("lemonaid", "HillyHad.review")
        assert [r.who for r in (*doc.comments, *doc.resolutions)] == [who, who]
        assert doc.identities == ()
        assert editor.edits_received == 2

    _drive(env | hilly, tmp_path, scenario)


def test_a_lemon_reply_to_a_saved_buffer_writes_the_file(env, tmp_path) -> None:
    code = tmp_path / "code.py"
    code.write_text(_CODE)

    async def scenario(editor: _Editor) -> None:
        editor.open(code)
        status, out, _ = await editor.lemonaid(
            "comments", "add", str(code), "--lines", "2", "--as", "BraveFig (Author)", "a note"
        )

        assert status == 0
        assert editor.edits_received == 0
        assert out.strip() in code.read_text()

    _drive(env, tmp_path, scenario)


def test_an_edit_the_editor_skips_is_sent_again_once(env, tmp_path) -> None:
    code = tmp_path / "code.py"
    code.write_text(
        "# [marj:SleepRib]\n"
        "x = 1\n"
        "\n"
        "# [marj:threads]\n"
        '# {"id": "SleepRib", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "why?"}\n'
    )

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(code, "# unsaved\n" + code.read_text())
        editor.skip_edits = 1
        status, out, err = await editor.lemonaid(
            "comments", "reply", str(code), "--re", "SleepRib", "--as", "BraveFig (Author)", "hi"
        )

        assert (status, err) == (0, "")
        assert editor.edits_received == 2
        doc = parse.parse(editor.texts[uri], "python")
        assert [c.id for c in doc.comments] == ["SleepRib", out.strip()]

    _drive(env, tmp_path, scenario)


def test_an_add_the_editor_skips_is_refused(env, tmp_path) -> None:
    code = tmp_path / "code.py"
    code.write_text(_CODE)

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(code, "# unsaved\n" + _CODE)
        editor.skip_edits = 1
        status, _, err = await editor.lemonaid(
            "comments", "add", str(code), "--lines", "2", "--as", "BraveFig (Author)", "a note"
        )

        assert status == 2
        assert "check them and try again" in err
        assert "[marj:" not in editor.texts[uri]

    _drive(env, tmp_path, scenario)


def test_editor_open_shows_the_file_at_a_line(env, tmp_path) -> None:
    code = tmp_path / "code.py"
    code.write_text(_CODE)

    async def scenario(editor: _Editor) -> None:
        status, _, err = await editor.lemonaid("editor", "open", str(code), "--line", "2")
        assert (status, err) == (0, "")
        await editor.lemonaid("editor", "notify", "review guide ready")

        [shown] = editor.shown
        assert shown.uri == uris.from_fs_path(str(code.resolve()))
        assert shown.selection is not None and shown.selection.start.line == 1
        assert not shown.take_focus
        assert editor.messages == ["review guide ready"]

    _drive(env, tmp_path, scenario)


def test_editor_open_refuses_a_file_outside_every_workspace(env, tmp_path) -> None:
    async def scenario(editor: _Editor) -> None:
        status, _, err = await editor.lemonaid("editor", "open", "/etc/hosts")

        assert status == 1
        assert "no editor server has a workspace that holds" in err
        assert editor.shown == []

    _drive(env, tmp_path, scenario)


@pytest.mark.parametrize(
    ("answers", "holds"),
    [(True, True), (False, False), (None, False), ("late", None)],
    ids=["the editor has it", "it hasn't", "it can't say", "it doesn't answer in time"],
)
def test_holds_asks_the_editor_about_a_file_the_server_wasn_t_given(
    env, tmp_path, monkeypatch, answers, holds
) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", env["MARJ_STATE_DIR"])
    sample = tmp_path / "sample.txt"
    sample.write_text("not Python or Markdown\n")

    async def main() -> None:
        editor = _Editor(env)
        asked: list[str] = []
        answered = asyncio.Event()  # stopping the client mid-answer fails in pygls
        if answers is None:
            answered.set()
        else:

            @editor.client.feature("marj/holds")
            async def holds_request(params: ty.Any) -> dict[str, bool]:
                asked.append(_plain(params)["uri"])
                if answers == "late":
                    await asyncio.sleep(1)
                answered.set()
                return {"holds": answers is True}

        try:
            await editor.start(tmp_path)
            [server] = registry.live()
            answer = await asyncio.to_thread(
                registry.request, server, {"op": "holds", "path": str(sample)}
            )
            assert answer == {"holds": holds}
            assert asked == ([uris.from_fs_path(str(sample))] if answers is not None else [])
        finally:
            try:
                await asyncio.wait_for(answered.wait(), _WAIT)
            finally:
                await editor.stop()

    _run(main())


def test_holds_is_true_for_a_document_the_server_has_open(env, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", env["MARJ_STATE_DIR"])
    code = tmp_path / "code.py"
    code.write_text(_CODE)

    async def scenario(editor: _Editor) -> None:
        editor.open(code)
        await _until(lambda: bool(editor.diagnostics))
        [server] = registry.live()

        answer = await asyncio.to_thread(
            registry.request, server, {"op": "holds", "path": str(code)}
        )

        assert answer == {"holds": True, "open": True}

    _drive(env, tmp_path, scenario)


def test_a_lemon_s_request_that_arrives_after_shutdown_is_refused(
    env, tmp_path, monkeypatch
) -> None:
    """A lemon's connection made before the editor shut the server down can finish its
    request after; the lemon hears it was refused, and the editor hears nothing."""
    monkeypatch.setenv("MARJ_STATE_DIR", env["MARJ_STATE_DIR"])

    async def scenario(editor: _Editor) -> None:
        [server] = registry.live()
        reader, writer = await asyncio.open_unix_connection(server.socket)
        writer.write(b'{"op": "message", ')
        await writer.drain()
        await editor.shutdown()
        writer.write(b'"text": "late"}\n')
        await writer.drain()
        answer = json.loads(await asyncio.wait_for(reader.readline(), _WAIT))
        writer.close()
        await asyncio.sleep(0.5)  # for a message the server would send at once

        assert answer == {"error": "the editor is shutting down its marj server"}
        assert editor.messages == []

    _drive(env, tmp_path, scenario)


def test_after_shutdown_the_server_asks_the_editor_nothing() -> None:
    ls = server.build()
    writes: list[bytes] = []
    ls.protocol.set_writer(types_namespace(write=writes.append, close=lambda: None))
    ls.shut_down = True

    asked = ls.protocol.send_request(types.WORKSPACE_APPLY_EDIT, None)

    with pytest.raises(documents.Refused, match="shutting down"):
        asked.result(timeout=0)
    assert writes == []


def test_the_server_removes_its_record_when_it_shuts_down(env, tmp_path) -> None:
    async def main() -> None:
        editor = _Editor(env)
        try:
            await editor.start(tmp_path)
        finally:
            await editor.stop()

    _run(main())

    assert list((Path(env["MARJ_STATE_DIR"]) / "lsp").iterdir()) == []


def _add(path: Path, line: str, body: str = "a note") -> tuple[str, ...]:
    return ("comments", "add", str(path), "--lines", line, "--as", "BraveFig (Author)", body)


def test_writes_before_the_editor_reloads_all_go_to_the_file(env, tmp_path) -> None:
    code = tmp_path / "code.py"
    code.write_text(_CODE)

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(code)
        first = await editor.lemonaid(*_add(code, "1"))
        second = await editor.lemonaid(*_add(code, "2"))
        editor.reload(uri)
        await _until(lambda: "marj:" in editor.texts[uri])
        third = await editor.lemonaid(*_add(code, "2", "after the reload"))

        assert [status for status, _, _ in (first, second, third)] == [0, 0, 0]
        assert editor.edits_received == 0
        on_disk = parse.parse(code.read_text(), "python")
        assert all(on_disk.comment(out.strip()) for _, out, _ in (first, second, third))

    _drive(env, tmp_path, scenario)


def test_after_you_save_a_lemon_writes_the_file_again(env, tmp_path) -> None:
    code = tmp_path / "code.py"
    code.write_text(_CODE)

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(code)
        editor.change(uri, "# typed\n" + _CODE)
        await editor.lemonaid(*_add(code, "2"))
        editor.save(uri)
        await asyncio.sleep(0.2)
        _, out, _ = await editor.lemonaid(*_add(code, "3", "on disk"))

        assert editor.edits_received == 1
        assert parse.parse(code.read_text(), "python").comment(out.strip()) is not None

    _drive(env, tmp_path, scenario)


def test_an_add_computed_from_a_buffer_that_has_since_changed_is_refused(
    env, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", env["MARJ_STATE_DIR"])
    code = tmp_path / "code.py"
    code.write_text(_CODE)

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(code, "# unsaved\n" + _CODE)
        await _until(lambda: bool(editor.diagnostics))
        [server] = registry.live()
        answer = await asyncio.to_thread(
            registry.request,
            server,
            {
                "op": "apply",
                "path": str(code),
                "operation": operations.to_json(operations.Add("1", "BraveFig (Author)", "x")),
                "observed": registry.text_digest("an older buffer"),
            },
        )

        assert "check them and try again" in answer["error"]
        assert "[marj:" not in editor.texts[uri]

    _drive(env, tmp_path, scenario)


@pytest.mark.parametrize("name", ["review notes.md", "review%20notes.md"])
def test_a_file_whose_name_needs_escaping_is_still_found(env, tmp_path, name) -> None:
    notes = tmp_path / name
    notes.write_text("# Notes\n\nsome text\n")

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(notes, "# Notes\n\nsome text, unsaved\n")
        answer = await editor.command(
            "marj.comment",
            {
                "uri": uri,
                "range": {"start": {"line": 2, "character": 0}, "end": {"line": 2, "character": 4}},
                "body": "from the editor",
            },
        )
        status, out, err = await editor.lemonaid(*_add(notes, "1", "from a lemon"))

        assert (status, err) == (0, "")
        assert answer["id"] in editor.texts[uri]
        assert out.strip() in editor.texts[uri]
        assert "marj:" not in notes.read_text()

    _drive(env, tmp_path, scenario)


def test_a_reply_stops_when_the_editor_closes_the_file(env, tmp_path) -> None:
    code = tmp_path / "code.py"
    code.write_text(
        "# [marj:SleepRib]\n"
        "x = 1\n"
        "\n"
        "# [marj:threads]\n"
        '# {"id": "SleepRib", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "why?"}\n'
    )
    on_disk = code.read_text()

    async def scenario(editor: _Editor) -> None:
        editor.open(code, "# unsaved\n" + on_disk)
        editor.close_on_edit = True
        status, _, err = await editor.lemonaid(
            "comments", "reply", str(code), "--re", "SleepRib", "--as", "BraveFig (Author)", "hi"
        )

        assert status == 2
        assert "closed the file" in err
        assert editor.edits_received == 1
        assert code.read_text() == on_disk

    _drive(env, tmp_path, scenario)


def test_a_long_comment_reaches_an_unsaved_buffer(env, tmp_path) -> None:
    code = tmp_path / "code.py"
    code.write_text(_CODE)
    body = "x" * 66_000

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(code, "# unsaved\n" + _CODE)
        status, out, err = await editor.lemonaid(*_add(code, "2", body))

        assert (status, err) == (0, "")
        comment = parse.parse(editor.texts[uri], "python").comment(out.strip())
        assert comment is not None and comment.body == body

    _drive(env, tmp_path, scenario)


def test_a_write_is_refused_while_buffer_and_file_have_both_changed(env, tmp_path) -> None:
    code = tmp_path / "code.py"
    code.write_text(_CODE)

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(code)
        first = await editor.lemonaid(*_add(code, "1"))
        editor.change(uri, "# typed before the reload\n" + _CODE)
        await _until(lambda: len(editor.diagnostics) >= 2)
        status, _, err = await editor.lemonaid(*_add(code, "2"))

        assert first[0] == 0
        assert status == 2
        assert "save or reload" in err
        assert "marj:" not in editor.texts[uri]
        assert parse.parse(code.read_text(), "python").comment(first[1].strip()) is not None
        assert editor.edits_received == 0

    _drive(env, tmp_path, scenario)


def test_an_add_whose_unsaved_buffer_was_reverted_is_refused(env, tmp_path, monkeypatch) -> None:
    """The CLI saw unsaved changes, then the buffer went back to the file's text before
    the server wrote: the same line numbers in the file name other text."""
    monkeypatch.setenv("MARJ_STATE_DIR", env["MARJ_STATE_DIR"])
    code = tmp_path / "code.py"
    code.write_text(_CODE)

    async def scenario(editor: _Editor) -> None:
        editor.open(code)
        await _until(lambda: bool(editor.diagnostics))
        [server] = registry.live()
        seen = [cli._Buffer(server, "# unsaved\n" + _CODE, "unsaved")]
        monkeypatch.setattr(cli, "_open_buffers", lambda _: seen)

        with pytest.raises(cli._Refused, match="line numbers may name other code"):
            await asyncio.to_thread(
                cli._carry_out, code, operations.Add("1", "BraveFig (Author)", "x"), retry=False
            )

        assert code.read_text() == _CODE

    _drive(env, tmp_path, scenario)


def test_an_editor_comment_is_refused_while_buffer_and_file_have_both_changed(
    env, tmp_path
) -> None:
    code = tmp_path / "code.py"
    code.write_text(_CODE)

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(code)
        await editor.lemonaid(*_add(code, "1"))
        editor.change(uri, "# typed before the reload\n" + _CODE)
        await _until(lambda: len(editor.diagnostics) >= 2)

        with pytest.raises(Exception, match="save or reload"):
            await editor.command(
                "marj.comment",
                {
                    "uri": uri,
                    "range": {
                        "start": {"line": 1, "character": 0},
                        "end": {"line": 1, "character": 0},
                    },
                    "body": "stale",
                },
            )

        assert editor.edits_received == 0

    _drive(env, tmp_path, scenario)


def test_a_retry_is_refused_once_the_file_changes_under_an_unsaved_buffer(env, tmp_path) -> None:
    code = tmp_path / "code.py"
    code.write_text(
        "# [marj:SleepRib]\n"
        "x = 1\n"
        "\n"
        "# [marj:threads]\n"
        '# {"id": "SleepRib", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "why?"}\n'
    )

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(code)
        editor.change(uri, "# unsaved\n" + code.read_text())
        await _until(lambda: len(editor.diagnostics) >= 2)
        editor.skip_edits = 1
        editor.on_skip = lambda: code.write_text(code.read_text() + "# changed on disk\n")
        status, _, err = await editor.lemonaid(
            "comments", "reply", str(code), "--re", "SleepRib", "--as", "BraveFig (Author)", "hi"
        )

        assert status == 2
        assert "save or reload" in err
        assert editor.edits_received == 1

    _drive(env, tmp_path, scenario)


def test_an_editor_comment_waits_for_the_reload_after_a_lemon_writes_the_file(
    env, tmp_path
) -> None:
    code = tmp_path / "code.py"
    code.write_text(_CODE)

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(code)
        await editor.lemonaid(*_add(code, "1"))
        await _until(lambda: bool(editor.diagnostics))

        with pytest.raises(Exception, match="save or reload") as refusal:
            await editor.command(
                "marj.comment",
                {
                    "uri": uri,
                    "range": {
                        "start": {"line": 1, "character": 0},
                        "end": {"line": 1, "character": 0},
                    },
                    "body": "before the reload",
                },
            )
        assert refusal.value.data == {"reason": "diverged"}
        editor.reload(uri)
        await _until(lambda: "marj:" in editor.texts[uri])
        answer = await editor.command(
            "marj.comment",
            {
                "uri": uri,
                "range": {"start": {"line": 3, "character": 0}, "end": {"line": 3, "character": 0}},
                "body": "after the reload",
            },
        )

        assert answer["id"] in editor.texts[uri]
        assert editor.edits_received == 1

    _drive(env, tmp_path, scenario)


def test_a_buffer_unsaved_when_it_opens_notices_the_file_changing(env, tmp_path) -> None:
    notes = tmp_path / "notes.md"
    notes.write_text("# Notes\n\nsaved text\n")

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(notes, "# Notes\n\nunsaved text\n")
        await _until(lambda: bool(editor.diagnostics))
        notes.write_text("# Notes\n\nsaved text, changed elsewhere\n")
        status, _, err = await editor.lemonaid(*_add(notes, "3"))

        assert status == 2
        assert "save or reload" in err
        assert "marj:" not in editor.texts[uri]
        assert "marj:" not in notes.read_text()

    _drive(env, tmp_path, scenario)


def test_an_editor_comment_the_editor_skips_is_refused_as_moved(env, tmp_path) -> None:
    code = tmp_path / "code.py"
    code.write_text(_CODE)

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(code)
        await _until(lambda: bool(editor.threads))
        editor.skip_edits = 1

        with pytest.raises(Exception, match="check them") as refusal:
            await editor.command(
                "marj.comment",
                {
                    "uri": uri,
                    "range": {
                        "start": {"line": 1, "character": 0},
                        "end": {"line": 1, "character": 0},
                    },
                    "body": "why?",
                },
            )

        assert refusal.value.data == {"reason": "moved"}
        assert str(refusal.value).startswith("your buffer changed")

    _drive(env, tmp_path, scenario)


def test_a_reply_refused_after_its_edit_went_out_is_not_marked_for_a_resend(env, tmp_path) -> None:
    code = tmp_path / "code.py"
    code.write_text(
        "# [marj:SleepRib]\n"
        "x = 1\n"
        "\n"
        "# [marj:threads]\n"
        '# {"id": "SleepRib", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "why?"}\n'
    )

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(code)
        await _until(lambda: bool(editor.threads))
        editor.skip_edits = 1
        editor.on_skip = lambda: code.write_text(code.read_text() + "# changed on disk\n")

        with pytest.raises(Exception, match="save or reload") as refusal:
            await editor.command("marj.reply", {"uri": uri, "re": "SleepRib", "body": "hi"})

        assert editor.edits_received == 1
        assert refusal.value.data == {"reason": None}

    _drive(env, tmp_path, scenario)


@pytest.mark.parametrize(("quote", "written"), [("world", True), ("there", False)])
def test_a_reply_about_part_of_a_comment_checks_it_still_says_that(
    env, tmp_path, quote, written
) -> None:
    code = tmp_path / "code.py"
    code.write_text(
        "# [marj:SleepRib]\n"
        "x = 1\n"
        "\n"
        "# [marj:threads]\n"
        '# {"id": "SleepRib", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "hello world"}\n'
    )
    argument = {"re": "SleepRib", "body": "about it", "span": [6, 11], "quote": quote}

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(code)
        await _until(lambda: bool(editor.threads))

        if written:
            await editor.command("marj.reply", {"uri": uri, **argument})
        else:
            with pytest.raises(Exception, match="no longer says") as refusal:
                await editor.command("marj.reply", {"uri": uri, **argument})
            assert refusal.value.data == {"reason": "moved"}

        assert ("about it" in editor.texts[uri]) is written

    _drive(env, tmp_path, scenario)


def test_a_reply_removed_from_the_buffer_is_no_longer_unread(env, tmp_path) -> None:
    """kint counts what is unread from the text it is given, so a reply stripped or deleted in
    the buffer leaves the count at once, saved or not."""
    code = tmp_path / "code.py"
    root = '# {"id": "Root", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "why?"}\n'
    reply = '# {"id": "Ans", "re": "Root", "author": "A (Author)", "at": "2026-11-19T19:41:00Z", "body": "one", "by": "lemon"}\n'
    code.write_text("# [marj:Root]\nx = 1\n\n# [marj:threads]\n" + root + reply)

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(code)
        await _until(lambda: _latest_unread(editor) == ["Ans"])

        editor.change(uri, "# [marj:Root]\nx = 1\n\n# [marj:threads]\n" + root)

        await _until(lambda: _latest_unread(editor) == [])

    _drive(env, tmp_path, scenario)


def test_a_closing_marker_added_to_a_point_sends_the_threads_again(env, tmp_path) -> None:
    notes = tmp_path / "notes.md"
    section = (
        '\n<!-- [marj:threads]\n{"id": "Point", "author": "A", "at": "2026-11-19T19:40:00Z",'
        ' "body": "b"}\n-->\n'
    )
    notes.write_text("<!--[marj:Point]-->some words\nmore\n" + section)

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(notes)
        await _until(lambda: len(editor.threads) == 1)
        editor.change(uri, "<!--[marj:Point]-->some words\nmore<!--[/marj:Point]-->\n" + section)
        await _until(lambda: len(editor.threads) == 2)

        [thread] = editor.threads[-1]["threads"]
        [hint] = editor.diagnostics[-1].diagnostics
        assert thread["anchor"]["end"]["line"] == hint.range.end.line == 1
        assert len(thread["markers"]) == 2

    _drive(env, tmp_path, scenario)


def test_a_slow_inbox_holds_up_neither_the_editor_nor_the_lemons_writing_through_it(
    env, tmp_path, monkeypatch
) -> None:
    """Reading a reply updates its inbox row through lemonaid, which can take a while; the
    server answers the editor and the socket meanwhile, so a lemon's write still finds the
    unsaved buffer."""
    add_lemonaid_deliveries(env)
    code = tmp_path / "code.py"
    code.write_text(
        "# [marj:Root]\n"
        "x = 1\n"
        "\n"
        "# [marj:threads]\n"
        '# {"id": "Root", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "why?"}\n'
        '# {"id": "Ans", "re": "Root", "author": "A (Author)", "at": "2026-11-19T19:41:00Z", "body": "one", "by": "lemon"}\n'
    )
    env["FAKE_INBOX_SLOW"] = "6"

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(code)
        await _until(lambda: bool(editor.threads))
        started = asyncio.get_running_loop().time()
        await editor.command("marj.seen", {"uri": uri, "ids": ["Ans"]})
        editor.change(uri, "import os\n" + editor.texts[uri])  # unsaved
        status, _, err = await editor.lemonaid(
            "comments", "reply", str(code), "--re", "Ans", "--as", "B (Author)", "because"
        )
        took = asyncio.get_running_loop().time() - started

        assert status == 0, err
        assert took < 4
        assert "because" in editor.texts[uri] and "because" not in code.read_text()

    _drive(env, tmp_path, scenario)


def _lemon_replies(count: int) -> str:
    """A note with Caleb Gregory's thread and *count* replies to it from a lemon."""
    records = [
        '{"id": "k7q", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "why?"}',
        *(
            f'{{"id": "r{n:02}", "re": "k7q", "author": "A (Author)",'
            f' "at": "2026-11-19T19:{41 + n:02}:00Z", "body": "answer {n}", "by": "lemon"}}'
            for n in range(count)
        ),
    ]
    body = "Scale <!--[marj:k7q]-->the flour<!--[/marj:k7q]-->.\n\n<!-- [marj:threads]\n"
    return body + "\n".join(records) + "\n-->\n"


def test_reports_waiting_behind_a_slow_inbox_give_way_to_the_newest(env, tmp_path) -> None:
    """Each report counts from the whole text, so of the changes that queue up while the
    inbox is slow, only the newest is reported."""
    add_lemonaid_deliveries(env)
    note = tmp_path / "plan.md"
    note.write_text(_lemon_replies(1))
    env["FAKE_INBOX_SLOW"] = "2"

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(note)
        await _until(lambda: bool(editor.threads))
        for count in (2, 3, 4):  # while the first report waits on the slow inbox
            editor.change(uri, _lemon_replies(count))

        await _until(lambda: _latest_unread(editor) == ["r00", "r01", "r02", "r03"])

    _drive(env, tmp_path, scenario)

    adds = inbox_adds()
    assert [message for _, message in adds][-1:] == ["A (Author): answer 3"]
    assert len(adds) == 2


def test_editor_open_finds_an_unsaved_reply_in_the_buffer(env, tmp_path, monkeypatch) -> None:
    saved = (
        "# [marj:SleepRib]\n"
        "x = 1\n"
        "\n"
        "# [marj:threads]\n"
        '# {"id": "SleepRib", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "why?"}\n'
    )
    reply = '# {"id": "TinOwl", "re": "SleepRib", "author": "BraveFig (Author)", "at": "2026-11-19T19:41:00Z", "body": "because", "by": "lemon"}\n'
    code = tmp_path / "code.py"
    code.write_text(saved)
    monkeypatch.setenv("MARJ_STATE_DIR", env["MARJ_STATE_DIR"])

    async def scenario(editor: _Editor) -> None:
        # unsaved: a line above the anchor, and the reply, which only the buffer has yet
        editor.open(code, "import os\n" + saved + reply)

        status, _, err = await editor.lemonaid(
            "editor", "open", str(code)
        )  # its reply is claude:abc's

        assert (status, err) == (0, "")
        [shown] = editor.shown
        assert shown.selection is not None and shown.selection.start.line == 2  # x = 1, line 3

    _drive(env, tmp_path, scenario)


def test_a_change_that_brings_two_comments_with_one_id_gives_the_later_a_new_id(
    env, tmp_path
) -> None:
    mine = '{"id": "abc", "author": "A", "at": "2026-12-11T16:00:00Z", "body": "mine"}'
    theirs = '{"id": "abc", "author": "B", "at": "2026-12-11T16:00:30Z", "body": "theirs"}'
    reply = '{"id": "r02", "re": "abc", "author": "B", "at": "2026-12-11T16:01:00Z", "body": "B"}'
    notes = tmp_path / "notes.md"
    notes.write_text(
        f"One <!--[marj:abc]-->a<!--[/marj:abc]-->.\nTwo b.\n\n<!-- [marj:threads]\n{mine}\n-->\n"
    )
    synced = (
        "One <!--[marj:abc]-->a<!--[/marj:abc]-->.\nTwo <!--[marj:abc]-->b<!--[/marj:abc]-->.\n"
        f"\n<!-- [marj:threads]\n{mine}\n{theirs}\n{reply}\n-->\n"
    )

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(notes)
        await _until(lambda: bool(editor.threads))
        editor.change(uri, synced)
        await _until(lambda: editor.texts[uri] != synced)

        doc = parse.parse(editor.texts[uri], "markdown")
        new_id = next(c.id for c in doc.comments if c.body == "theirs")
        assert doc.errors == ()
        assert [(c.id, c.re) for c in doc.comments] == [
            ("abc", None),
            (new_id, None),
            ("r02", new_id),
        ]
        assert f"Two <!--[marj:{new_id}]-->b<!--[/marj:{new_id}]-->" in editor.texts[uri]

    _drive(env, tmp_path, scenario)


def test_a_document_that_opens_with_two_comments_with_one_id_keeps_its_error(env, tmp_path) -> None:
    mine = '{"id": "abc", "author": "A", "at": "2026-12-11T16:00:00Z", "body": "mine"}'
    theirs = '{"id": "abc", "author": "B", "at": "2026-12-11T16:00:30Z", "body": "theirs"}'
    notes = tmp_path / "notes.md"
    text = f"Text.\n\n<!-- [marj:threads]\n{mine}\n{theirs}\n-->\n"
    notes.write_text(text)

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(notes)
        await _until(lambda: bool(editor.diagnostics))
        await asyncio.sleep(0.3)

        assert editor.texts[uri] == text
        messages = [d.message for d in editor.diagnostics[-1].diagnostics]
        assert any("used twice" in m for m in messages)

    _drive(env, tmp_path, scenario)


def _talk(*replies: str) -> str:
    """A note with a thread Caleb Gregory started, and a reply from Peter for each id."""
    records = [
        '{"id": "k7q", "author": "Caleb Gregory", "at": "2026-12-16T10:00:00Z", "body": "grams?"}',
        *(
            f'{{"id": "{rid}", "re": "k7q", "author": "Peter", "at": "2026-12-16T10:0{n + 1}:00Z",'
            f' "body": "yes"}}'
            for n, rid in enumerate(replies)
        ),
    ]
    body = "Scale <!--[marj:k7q]-->the flour<!--[/marj:k7q]-->.\n\n<!-- [marj:threads]\n"
    return body + "\n".join(records) + "\n-->\n"


def test_a_reply_that_arrives_in_an_open_note_is_sent_unread(env, tmp_path) -> None:
    add_lemonaid_deliveries(env)
    note = tmp_path / "plan.md"
    note.write_text(_talk())

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(note)
        await _until(lambda: bool(editor.threads))

        editor.change(uri, _talk("p1a"))

        await _until(lambda: _latest_unread(editor) == ["p1a"])

    _drive(env, tmp_path, scenario)
    from ..conftest import inbox_rows

    assert inbox_rows()[delivery.channel(note.resolve())]["under"] == ""


def test_a_resolution_alone_that_arrives_or_leaves_in_an_open_note_is_reported(
    env, tmp_path
) -> None:
    """A resolution changes no comment, so the report must compare resolutions too: its
    inbox row comes, and goes, with it."""
    add_lemonaid_deliveries(env)
    from ..conftest import inbox_rows

    note = tmp_path / "plan.md"
    row = delivery.channel(note.resolve())
    note.write_text(_talk())
    resolution = '{"resolves": "k7q", "author": "Peter", "at": "2026-12-16T11:00:00Z"}\n-->'
    resolved = _talk().replace("\n-->", "\n" + resolution)

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(note)
        await _until(lambda: bool(editor.threads))

        editor.change(uri, resolved)
        await _until(lambda: inbox_rows().get(row, {}).get("status") == "unread", _DELIVERED)
        shown = inbox_rows()[row]["message"]
        editor.change(uri, _talk())
        await _until(lambda: inbox_rows()[row]["status"] == "read", _DELIVERED)

        assert shown == "Peter resolved: grams?"

    _drive(env, tmp_path, scenario)


def _resolved(text: str, comment_id: str) -> str:
    """*text*, a `_talk` note, with Peter's resolution of *comment_id*."""
    resolution = f'{{"resolves": "{comment_id}", "author": "Peter", "at": "2026-12-16T11:00:00Z"}}'
    return text.replace("\n-->", f"\n{resolution}\n-->")


def test_a_comment_read_while_another_record_is_broken_is_recorded_read(env, tmp_path) -> None:
    """The broken record doesn't change which comment an id names, so reading it counts, and
    once the text is mended, as it was, nothing is unread and the row is read."""
    add_lemonaid_deliveries(env)
    from ..conftest import inbox_rows

    note = tmp_path / "plan.md"
    row = delivery.channel(note.resolve())
    note.write_text(_talk("p1a"))
    broken = _talk("p1a").replace("\n-->", '\n{"id": \n-->')

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(note)
        await _until(lambda: _latest_unread(editor) == ["p1a"])
        # the row shows first: the server reports only the newest text of a note waiting to be
        # reported, so a report thread slow to start skips the opening text, and a reply read
        # before any row showed it has no row to clear
        await _until(lambda: inbox_rows().get(row, {}).get("status") == "unread", _DELIVERED)
        editor.change(uri, broken)

        await editor.command("marj.seen", {"uri": uri, "ids": ["p1a"]})
        editor.change(uri, _talk("p1a"))

        await _until(lambda: inbox_rows().get(row, {}).get("status") == "read", _DELIVERED)

    _drive(env, tmp_path, scenario)


def test_a_report_that_ends_after_shutdown_sends_nothing(env, tmp_path, monkeypatch) -> None:
    """A report to kint can end after `shutdown`, even after `exit` closed stdout, where a send
    fails. We hold the report back until the server has shut down, by holding the lock of
    kint's deliveries, and read the comment meanwhile, so its answer differs from what the
    threads last showed."""
    monkeypatch.setenv("MARJ_STATE_DIR", env["MARJ_STATE_DIR"])
    monkeypatch.setenv("MARJ_CONFIG", env["MARJ_CONFIG"])
    note = tmp_path / "plan.md"
    note.write_text(_talk("p1a"))
    kint_dir = Path(env["MARJ_STATE_DIR"]) / "kint"

    async def scenario(editor: _Editor) -> None:
        with (kint_dir / "deliveries.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            editor.open(note)
            await _until(lambda: _latest_unread(editor) == ["p1a"])
            await editor.shutdown()
            doc = parse.parse(note.read_text(), "markdown")
            notifications.mark_seen(note, doc, ["p1a"], server._mine())
            threads_sent = len(editor.threads)
        # the report writes the unread file just before it answers, and the server would
        # send the threads at once after
        await _until(lambda: (kint_dir / "unread.md").exists())
        await asyncio.sleep(1)

        assert len(editor.threads) == threads_sent

    _drive(env, tmp_path, scenario)


def test_a_send_that_fails_is_shown_to_the_editor_once() -> None:
    """After `exit` closes stdout every send fails, and pygls shows the editor a failed send
    by sending it a message."""
    ls = server.build()
    writes: list[bytes] = []

    class _ClosedStdout:
        def write(self, data: bytes) -> None:
            writes.append(data)
            raise ValueError("write to closed file")

        def close(self) -> None:
            pass

    ls.protocol.set_writer(_ClosedStdout())

    ls.window_show_message(types.ShowMessageParams(type=types.MessageType.Info, message="hi"))

    assert len(writes) == 2  # the message, then the error sending it


def test_unread_resolutions_say_who_resolved_what(env, tmp_path) -> None:
    note = tmp_path / "plan.md"
    note.write_text(_resolved(_talk(), "k7q"))

    async def scenario(editor: _Editor) -> None:
        editor.open(note)

        await _until(lambda: _latest_unread(editor) == ["k7q"])
        assert editor.threads[-1]["unread_resolutions"] == [
            {"resolves": "k7q", "author": "Peter", "by": "person"}
        ]

    _drive(env, tmp_path, scenario)


def test_a_resolution_just_after_you_read_its_comment_shows_unread(env, tmp_path) -> None:
    """An editor keeps a comment it reported read unmarked until threads no longer list it,
    so the server must send such threads before the resolution lists the comment again,
    however slow the inbox makes the background report."""
    add_lemonaid_deliveries(env)
    note = tmp_path / "plan.md"
    note.write_text(_talk("p1a"))
    env["FAKE_INBOX_SLOW"] = "2"

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(note)
        await _until(lambda: _latest_unread(editor) == ["p1a"])
        before = len(editor.threads)

        await editor.command("marj.seen", {"uri": uri, "ids": ["p1a"]})
        editor.change(uri, _resolved(_talk("p1a"), "p1a"))

        await _until(lambda: _latest_unread(editor) == ["p1a"] and len(editor.threads) > before + 1)
        assert [] in [n.get("unread") for n in editor.threads[before:]]

    _drive(env, tmp_path, scenario)


def test_threads_that_can_t_be_read_whole_keep_the_unread_they_had(env, tmp_path) -> None:
    """They say nothing of what was read, and an editor takes `unread` as the whole truth,
    so a reply it was already told of would come back as new."""
    note = tmp_path / "plan.md"
    note.write_text(_talk("p1a"))
    # a sync brings in someone's comment with an id the file already has, until the server
    # gives it another
    theirs = '{"id": "p1a", "re": "k7q", "author": "Don", "at": "2026-12-16T10:05:00Z", "body": "me too"}'
    shared_id = _talk("p1a").replace("\n-->", f"\n{theirs}\n-->")

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(note)
        await _until(lambda: _latest_unread(editor) == ["p1a"])
        before = len(editor.threads)

        editor.change(uri, shared_id)

        await _until(lambda: len(_latest_unread(editor)) == 2)
        assert all("p1a" in (n.get("unread") or []) for n in editor.threads[before:])

    _drive(env, tmp_path, scenario)


def _unread_file_text(env: dict[str, str]) -> str:
    listed = Path(env["MARJ_STATE_DIR"]) / "kint" / "unread.md"
    return listed.read_text() if listed.exists() else ""


def _unread_file_lists(env: dict[str, str], note: Path) -> bool:
    return f"](<{note.resolve()}:" in _unread_file_text(env)


def _with_a_late_reply(text: str) -> str:
    """*text* with Peter's reply written before Caleb Gregory resolved, synced in after."""
    late = '{"id": "p1z", "re": "k7q", "author": "Peter", "at": "2026-12-16T10:30:00Z", "body": "late"}'
    return text.replace("\n-->", f"\n{late}\n-->")


def test_resolving_a_thread_in_the_editor_reads_its_replies_and_clears_the_unread_file(
    env, tmp_path
) -> None:
    """The report of the resolved text may run before the resolve command returns, so the
    replies are read before the edit goes out, and a reply synced in later stays unread."""
    note = tmp_path / "plan.md"
    note.write_text(_talk("p1a"))

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(note)
        await _until(lambda: _latest_unread(editor) == ["p1a"])
        await _until(lambda: _unread_file_lists(env, note))

        await editor.command("marj.resolve", {"uri": uri, "id": "k7q"})

        await _until(lambda: _latest_unread(editor) == [])
        await _until(lambda: not _unread_file_lists(env, note))
        editor.change(uri, _with_a_late_reply(editor.texts[uri]))
        await _until(lambda: _latest_unread(editor) == ["p1z"])

    _drive(env, tmp_path, scenario)


def test_a_resolve_the_editor_refuses_reads_nothing(env, tmp_path) -> None:
    note = tmp_path / "plan.md"
    note.write_text(_talk("p1a"))

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(note)
        await _until(lambda: _latest_unread(editor) == ["p1a"])
        await _until(lambda: _unread_file_lists(env, note))
        editor.skip_edits = 10  # every attempt

        with pytest.raises(Exception, match="didn't take the edit"):
            await editor.command("marj.resolve", {"uri": uri, "id": "k7q"})
        before = len(editor.threads)
        await editor.command("marj.refresh", {"uri": uri})

        await _until(lambda: len(editor.threads) > before)
        assert _latest_unread(editor) == ["p1a"]
        assert _unread_file_lists(env, note)

    _drive(env, tmp_path, scenario)


@pytest.mark.parametrize(("resolver", "reads"), [("Caleb Gregory", True), ("Don", False)])
def test_resolving_through_an_unsaved_buffer_reads_the_replies_only_for_the_reader(
    env, tmp_path, resolver, reads
) -> None:
    note = tmp_path / "plan.md"
    note.write_text(_talk("p1a"))

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(note)
        await _until(lambda: _latest_unread(editor) == ["p1a"])
        editor.change(uri, "Unsaved.\n" + editor.texts[uri])

        status, _, err = await editor.lemonaid(
            "comments", "resolve", str(note), "k7q", "--as", resolver
        )

        assert status == 0, err
        await _until(lambda: "resolves" in editor.texts[uri] and bool(editor.threads))
        if reads:
            await _until(lambda: _latest_unread(editor) == [])
            await _until(lambda: not _unread_file_lists(env, note))
            editor.change(uri, _with_a_late_reply(editor.texts[uri]))
            await _until(lambda: _latest_unread(editor) == ["p1z"])
        else:  # once the resolved text is reported, Don's resolution is new to the reader
            await _until(lambda: _latest_unread(editor) == ["p1a", "k7q"])
            await _until(lambda: "[Don](" in _unread_file_text(env))
            assert "#marj:p1a>): yes" in _unread_file_text(env)

    _drive(env, tmp_path, scenario)


def test_scan_tells_of_a_reply_written_to_a_file_no_editor_has_open(
    env, tmp_path, monkeypatch
) -> None:
    add_lemonaid_deliveries(env)
    note = tmp_path / "plan.md"
    note.write_text(_talk())
    monkeypatch.setenv("MARJ_STATE_DIR", env["MARJ_STATE_DIR"])
    uri = uris.from_fs_path(str(note)) or ""

    async def scenario(editor: _Editor) -> None:
        await editor.command("marj.scan", {"uri": uri})
        await _until(lambda: _seen(note))  # the scan answers before it reads the file
        note.write_text(_talk("p1a"))

        await editor.command("marj.scan", {"uri": uri})

        await _until(lambda: delivery.channel(note.resolve()) in _rows())

    from ..conftest import inbox_rows as _rows

    _drive(env, tmp_path, scenario)

    assert _rows()[delivery.channel(note.resolve())]["message"] == "Peter: yes"


def test_a_reply_that_arrived_while_the_threads_were_broken_is_sent_unread_once_whole(
    env, tmp_path
) -> None:
    note = tmp_path / "plan.md"
    note.write_text(_talk())
    whole = _talk("p1a")
    broken = whole.replace("\n-->", '\n{"id": \n-->')

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(note)
        await _until(lambda: bool(editor.threads))
        editor.change(uri, broken)
        await asyncio.sleep(0.3)

        editor.change(uri, whole)

        await _until(lambda: _latest_unread(editor) == ["p1a"])

    _drive(env, tmp_path, scenario)


def test_a_reply_another_server_recorded_first_is_still_sent_unread(
    env, tmp_path, monkeypatch
) -> None:
    """Another editor's server (or Obsidian's scan) may record a reply before this server sees
    it: this server must still send it as unread."""
    note = tmp_path / "plan.md"
    note.write_text(_talk())
    monkeypatch.setenv("MARJ_STATE_DIR", env["MARJ_STATE_DIR"])

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(note)
        await _until(lambda: _seen(note))
        store = kint.open_local_store(Path(env["MARJ_STATE_DIR"]) / "kint" / "kint.db")
        doc = parse.parse(_talk("p1a"), "markdown")
        kint.list_unread(
            store,
            str(note.resolve()),
            messages.messages(doc),
            notifications.reader(frozenset({"Caleb Gregory"})),
        )

        editor.change(uri, _talk("p1a"))

        await _until(lambda: _latest_unread(editor) == ["p1a"])

    _drive(env, tmp_path, scenario)


def _seen(path: Path) -> bool:
    """Whether kint has recorded any message of *path*."""
    database = Path(os.environ["MARJ_STATE_DIR"]) / "kint" / "kint.db"
    with sqlite3.connect(database) as conn:
        found = conn.execute(
            "SELECT 1 FROM messages WHERE document_key = ?", (str(path.resolve()),)
        ).fetchone()
    return found is not None


def test_a_new_reply_that_reuses_a_read_reply_s_id_in_an_open_note_is_sent_unread(
    env, tmp_path, monkeypatch
) -> None:
    note = tmp_path / "plan.md"
    note.write_text(_talk())
    monkeypatch.setenv("MARJ_STATE_DIR", env["MARJ_STATE_DIR"])
    later = _talk("p1a").replace("10:01:00Z", "11:30:00Z").replace('"body": "yes"', '"body": "no"')

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(note)
        await _until(lambda: _seen(note))
        editor.change(uri, _talk("p1a"))
        await _until(lambda: _latest_unread(editor) == ["p1a"])
        await editor.command("marj.seen", {"uri": uri, "ids": ["p1a"]})
        await _until(lambda: _latest_unread(editor) == [])
        editor.change(uri, later)  # one sync swaps the read reply for a new one with its id

        await _until(lambda: _latest_unread(editor) == ["p1a"])

    _drive(env, tmp_path, scenario)


def _person_comment(path: Path, text: str) -> str:
    return doc_plugin_write.written(
        str(path),
        text,
        [("author", "Ada"), ("start", "8"), ("end", "15"), ("body", "Which Friday?")],
    )


def test_a_person_s_comment_goes_into_a_saved_buffer_that_holds_the_file(
    env, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", env["MARJ_STATE_DIR"])
    notes = tmp_path / "plan.md"
    text = "# Plan\n\nShip it on Friday.\n"
    notes.write_text(text)
    Path(env["MARJ_CONFIG"]).write_text('[identity]\nprefer = ["relay"]\n')
    given = {"identity": {"source": "relay", "id": "u123", "name": "Caleb Gregory"}}

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(notes)
        await _until(lambda: bool(editor.diagnostics))

        assert await asyncio.to_thread(_person_comment, notes, text) == "written"
        [comment] = parse.parse(editor.texts[uri], "markdown").comments
        relay_key = model.IdentityKey("relay", "u123")
        assert (comment.author, comment.who) == ("Caleb Gregory", relay_key)
        assert comment.body == "Which Friday?"
        assert notes.read_text() == text  # the editor saves it, with the rest of the buffer

    _drive(env, tmp_path, scenario, given)


def test_a_person_resolving_a_thread_reaches_a_buffer_that_holds_the_file(
    env, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", env["MARJ_STATE_DIR"])
    notes = tmp_path / "plan.md"
    notes.write_text("# Plan\n\nShip it on Friday.\n")
    _person_comment(notes, notes.read_text())
    text = notes.read_text()
    [thread] = threads.threads(parse.parse(text, "markdown"))
    fields = [("author", "Bo"), ("resolves", doc_plugin_keys.key(thread))]
    Path(env["MARJ_CONFIG"]).write_text(
        'author = "caleb"\n[identity]\nprefer = ["relay", "config"]\n'
    )
    given = {"identity": {"source": "relay", "id": "u123", "name": "Caleb Gregory"}}

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(notes)
        await _until(lambda: bool(editor.diagnostics))

        written = await asyncio.to_thread(doc_plugin_write.written, str(notes), text, fields)
        assert written == "written"
        [resolution] = parse.parse(editor.texts[uri], "markdown").resolutions
        assert resolution.resolves == thread.root.comment.id
        relay_key = model.IdentityKey("relay", "u123")
        assert (resolution.author, resolution.who) == ("Caleb Gregory", relay_key)
        assert notes.read_text() == text

    _drive(env, tmp_path, scenario, given)


def test_resolving_a_thread_from_lemonaid_in_an_open_file_reads_its_replies(
    env, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", env["MARJ_STATE_DIR"])
    note = tmp_path / "plan.md"
    note.write_text(_talk("p1a"))
    text = note.read_text()
    [thread] = threads.threads(parse.parse(text, "markdown"))
    fields = [("author", "Caleb at home"), ("resolves", doc_plugin_keys.key(thread))]

    async def scenario(editor: _Editor) -> None:
        editor.open(note)
        await _until(lambda: _latest_unread(editor) == ["p1a"])
        await _until(lambda: _unread_file_lists(env, note))

        await asyncio.to_thread(doc_plugin_write.written, str(note), text, fields)

        await _until(lambda: _latest_unread(editor) == [])
        await _until(lambda: not _unread_file_lists(env, note))

    _drive(env, tmp_path, scenario)


def test_another_person_s_resolution_in_the_buffer_isn_t_taken_for_the_reader_s(
    env, tmp_path, monkeypatch
) -> None:
    for name in ("MARJ_STATE_DIR", "MARJ_CONFIG"):
        monkeypatch.setenv(name, env[name])
    note = tmp_path / "plan.md"
    note.write_text(_talk("p1a"))
    text = note.read_text()
    [thread] = threads.threads(parse.parse(text, "markdown"))
    fields = [("author", "Caleb Gregory"), ("resolves", doc_plugin_keys.key(thread))]
    resolved_by_don = edits.apply(text, [edits.resolve(text, "markdown", "k7q", author="Don")])

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(note)
        await _until(lambda: _latest_unread(editor) == ["p1a"])
        editor.skip_edits = 1
        editor.on_skip = lambda: editor.change(uri, resolved_by_don)

        with pytest.raises(ValueError, match="the editor refused the comment"):
            await asyncio.to_thread(doc_plugin_write.written, str(note), text, fields)

        assert editor.texts[uri] == resolved_by_don
        doc = parse.parse(resolved_by_don, "markdown")
        unread = notifications.unread(note, doc, identity.mine(config.load()))
        assert unread is not None and "p1a" in unread.comment_ids

    _drive(env, tmp_path, scenario)


def test_a_person_s_comment_is_refused_by_a_buffer_holding_other_text(
    env, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", env["MARJ_STATE_DIR"])
    notes = tmp_path / "plan.md"
    text = "# Plan\n\nShip it on Friday.\n"
    notes.write_text(text)

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(notes, "# Plan\n\nShip it on Monday.\n")
        await _until(lambda: bool(editor.diagnostics))

        with pytest.raises(ValueError, match="text other than what you read"):
            await asyncio.to_thread(_person_comment, notes, text)
        assert "marj:" not in editor.texts[uri]
        assert notes.read_text() == text

    _drive(env, tmp_path, scenario)


def test_a_comment_is_signed_with_the_identity_the_editor_gave_when_the_order_lists_it(
    env, tmp_path
) -> None:
    Path(env["MARJ_CONFIG"]).write_text(
        'author = "caleb"\n[identity]\nprefer = ["relay", "config"]\n'
    )
    note = tmp_path / "plan.md"
    note.write_text("Scale the flour.\n")
    given = {
        "identity": {
            "source": "relay",
            "id": "u123",
            "name": "Caleb Gregory",
            "email": "c@example.com",
        }
    }

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(note)
        await _until(lambda: bool(editor.threads))
        answer = await editor.command(
            "marj.comment",
            {
                "uri": uri,
                "range": {"start": {"line": 0, "character": 6}, "end": {"line": 0, "character": 9}},
                "body": "grams?",
            },
        )

        doc = parse.parse(editor.texts[uri], "markdown")
        comment = doc.comment(answer["id"])
        relay_key = model.IdentityKey("relay", "u123")
        assert comment is not None
        assert (comment.author, comment.who) == ("Caleb Gregory", relay_key)
        assert [(i.key, i.name, i.email) for i in doc.identities] == [
            (relay_key, "Caleb Gregory", "c@example.com")
        ]

    _drive(env, tmp_path, scenario, given)


def test_a_resolution_in_the_editor_is_signed_with_the_identity_and_isn_t_a_lemon_s(
    env, tmp_path
) -> None:
    Path(env["MARJ_CONFIG"]).write_text(
        'author = "caleb"\n[identity]\nprefer = ["relay", "config"]\n'
    )
    note = tmp_path / "plan.md"
    note.write_text("Scale the flour.\n")
    given = {"identity": {"source": "relay", "id": "u123", "name": "Caleb Gregory"}}

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(note)
        await _until(lambda: bool(editor.threads))
        answer = await editor.command(
            "marj.comment",
            {
                "uri": uri,
                "range": {"start": {"line": 0, "character": 6}, "end": {"line": 0, "character": 9}},
                "body": "grams?",
            },
        )
        await editor.command("marj.resolve", {"uri": uri, "id": answer["id"]})

        [resolution] = parse.parse(editor.texts[uri], "markdown").resolutions
        assert (resolution.author, resolution.who, resolution.by_lemon) == (
            "Caleb Gregory",
            model.IdentityKey("relay", "u123"),
            False,
        )

    _drive(env, tmp_path, scenario, given)


_EVERYONE = {
    "source": "relay",
    "identities": [
        {"id": "u123", "name": "Caleb Gregory", "handle": "caleb.gregory"},
        {"id": "u9", "name": "Sam Lee", "handle": "sam", "email": "sam@example.com"},
        {"name": "No id"},
    ],
}


def test_a_comment_in_the_editor_mentions_people_from_the_list_a_client_gave(env, tmp_path) -> None:
    Path(env["MARJ_CONFIG"]).write_text('author = "caleb"\n[identity]\nprefer = ["relay"]\n')
    note = tmp_path / "plan.md"
    note.write_text("Scale the flour.\n")

    async def scenario(editor: _Editor) -> None:
        kept = await editor.command("marj.identities", _EVERYONE)
        uri = editor.open(note)
        await _until(lambda: bool(editor.threads))
        at = {"start": {"line": 0, "character": 6}, "end": {"line": 0, "character": 9}}
        root = await editor.command("marj.comment", {"uri": uri, "range": at, "body": "@sam?"})
        warned_after_the_comment = list(editor.messages)
        reply = await editor.command(
            "marj.reply", {"uri": uri, "re": root["id"], "body": "or @caleb.gregory, or @pat"}
        )
        await _until(lambda: bool(editor.messages))

        doc = parse.parse(editor.texts[uri], "markdown")
        sam, caleb = (model.IdentityKey("relay", id_) for id_ in ("u9", "u123"))
        assert _plain(kept) == {"kept": 2, "skipped": 1}
        assert doc.comment(root["id"]).mentions == {"sam": sam}  # type: ignore[union-attr]
        assert doc.comment(reply["id"]).mentions == {  # type: ignore[union-attr]
            "caleb.gregory": caleb
        }
        assert {(i.key, i.name, i.email) for i in doc.identities} == {
            (sam, "Sam Lee", None),
            (caleb, "Caleb Gregory", None),
        }
        assert warned_after_the_comment == []
        assert editor.messages == ["@pat mentions nobody: marj knows no one by that handle"]

    _drive(env, tmp_path, scenario)


def test_people_are_offered_for_what_was_typed(env, tmp_path) -> None:
    Path(env["MARJ_CONFIG"]).write_text(
        f'[[identity.roots]]\npath = "{tmp_path / "notes"}"\nprefer = ["relay"]\n'
    )

    async def scenario(editor: _Editor) -> None:
        await editor.command("marj.identities", _EVERYONE)
        in_notes = uris.from_fs_path(str(tmp_path / "notes" / "plan.md"))
        elsewhere = uris.from_fs_path(str(tmp_path / "code.py"))

        offered = await editor.command("marj.people", {"uri": in_notes, "before": "hi @Le"})
        bare = await editor.command("marj.people", {"uri": in_notes, "before": "hi @"})
        in_code = await editor.command(
            "marj.people", {"uri": elsewhere, "before": "hi @Le", "after": ""}
        )

        sam = {"handle": "sam", "name": "Sam Lee", "shared": False}
        assert _plain(offered) == {"typed": "Le", "people": [sam]}
        assert _plain(bare) == {"typed": "", "people": []}
        assert _plain(in_code) == {"typed": "Le", "people": []}

    _drive(env, tmp_path, scenario)


def test_a_list_that_isn_t_one_is_refused_and_the_last_one_kept(env, tmp_path) -> None:
    async def scenario(editor: _Editor) -> None:
        await editor.command("marj.identities", _EVERYONE)
        for bad in ({"source": "relay"}, {"source": "../x", "identities": []},
                    {"source": "relay", "identities": [{"uid": "u9"}]}):  # fmt: skip
            with pytest.raises(JsonRpcException):
                await editor.command("marj.identities", bad)

        kept = Path(env["MARJ_STATE_DIR"]) / "identities" / "relay.everyone.json"
        assert "Sam Lee" in kept.read_text()
        assert kept.stat().st_mode & 0o777 == 0o600

    _drive(env, tmp_path, scenario)


def test_a_lemon_s_mention_reaches_a_buffer_with_unsaved_changes(env, tmp_path) -> None:
    Path(env["MARJ_CONFIG"]).write_text('author = "caleb"\n[identity]\nprefer = ["relay"]\n')
    code = tmp_path / "code.py"
    code.write_text(_CODE)

    async def scenario(editor: _Editor) -> None:
        await editor.command("marj.identities", _EVERYONE)
        uri = editor.open(code, "# typed, not saved\n" + _CODE)

        added = await editor.lemonaid(
            "comments", "add", str(code), "--lines", "2", "--as", "BraveFig (Author)", "@sam why?"
        )

        doc = parse.parse(editor.texts[uri], "python")
        assert (added[0], added[2]) == (0, "")
        assert doc.comments[0].mentions == {"sam": model.IdentityKey("relay", "u9")}
        assert [(i.name, i.email) for i in doc.identities] == [("Sam Lee", None)]

    _drive(env, tmp_path, scenario)


def test_without_relay_in_the_order_a_given_identity_is_kept_but_doesnt_sign(env, tmp_path) -> None:
    note = tmp_path / "plan.md"
    note.write_text("Scale the flour.\n")
    given = {"identity": {"source": "relay", "id": "u123", "name": "Caleb Gregory"}}

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(note)
        await _until(lambda: bool(editor.threads))
        answer = await editor.command(
            "marj.comment",
            {
                "uri": uri,
                "range": {"start": {"line": 0, "character": 6}, "end": {"line": 0, "character": 9}},
                "body": "grams?",
            },
        )

        comment = parse.parse(editor.texts[uri], "markdown").comment(answer["id"])
        assert comment is not None
        assert (comment.author, comment.who) == ("Caleb Gregory", None)
        assert (Path(env["MARJ_STATE_DIR"]) / "identities" / "relay.json").exists()

    _drive(env, tmp_path, scenario, given)


def test_the_relay_identity_signs_in_a_root_that_lists_it_and_nowhere_else(env, tmp_path) -> None:
    vault, repo = tmp_path / "vault", tmp_path / "repo"
    vault.mkdir()
    repo.mkdir()
    Path(env["MARJ_CONFIG"]).write_text(
        f'author = "caleb"\n[[identity.roots]]\npath = "{vault}"\nprefer = ["relay", "config"]\n'
    )
    (vault / "plan.md").write_text("Scale the flour.\n")
    (repo / "notes.md").write_text("Scale the flour.\n")
    given = {
        "identity": {
            "source": "relay",
            "id": "u123",
            "name": "Caleb Gregory",
            "email": "c@example.com",
        }
    }
    signed: dict[str, str] = {}

    async def scenario(editor: _Editor) -> None:
        for name, note in (("vault", vault / "plan.md"), ("repo", repo / "notes.md")):
            uri = editor.open(note)
            await _until(lambda uri=uri: any(t.get("uri") == uri for t in editor.threads))
            answer = await editor.command(
                "marj.comment",
                {
                    "uri": uri,
                    "range": {
                        "start": {"line": 0, "character": 6},
                        "end": {"line": 0, "character": 9},
                    },
                    "body": "grams?",
                },
            )
            comment = parse.parse(editor.texts[uri], "markdown").comment(answer["id"])
            assert comment is not None
            signed[name] = comment.author
            assert (comment.who is not None) == (name == "vault")

    _drive(env, tmp_path, scenario, given)

    assert signed == {"vault": "Caleb Gregory", "repo": "caleb"}


def _unread_line(note: Path, comment_id: str, line: int = 1) -> str:
    return f"- [Peter](<{note.resolve()}:{line}#marj:{comment_id}>): yes\n"


@pytest.mark.parametrize(
    ("comment_id", "reveal"),
    [
        ("p1b", {"thread": "k7q", "comment": "k7q"}),  # a reply: the cursor on its parent
        ("k7q", {"thread": "k7q", "comment": None}),  # a first comment: stay in the file
    ],
)
def test_go_to_definition_on_a_link_lands_at_the_thread_and_reveals_the_panel(
    env, tmp_path, comment_id, reveal
) -> None:
    note = tmp_path / "plan.md"
    note.write_text("Edited above.\n" + _talk("p1a", "p1b"))
    listing = tmp_path / "unread.md"
    listing.write_text("## plan.md\n\n" + _unread_line(note, comment_id))

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(listing)

        result = await editor.definition(uri, 2, 4)

        anchor = {"line": 1, "character": len("Scale <!--[marj:k7q]-->")}
        assert [(r.uri, r.range.start.line, r.range.start.character) for r in result] == [
            (uris.from_fs_path(str(note.resolve())), anchor["line"], anchor["character"])
        ]
        await _until(lambda: bool(editor.reveals))
        # with where the jump puts the cursor, so the editor reveals only once it has jumped
        assert editor.reveals == [
            {"uri": uris.from_fs_path(str(note.resolve())), **reveal, "focus": True, "at": anchor}
        ]

    _drive(env, tmp_path, scenario)


def test_the_reveal_waiting_for_a_new_editor_reaches_it_once_it_holds_the_file(
    env, tmp_path, monkeypatch
) -> None:
    """What `marj editor open` hands the editor it started: the panel at the comment."""
    note = tmp_path / "plan.md"
    note.write_text(_talk("p1a", "p1b"))
    monkeypatch.setenv("MARJ_STATE_DIR", env["MARJ_STATE_DIR"])

    async def scenario(editor: _Editor) -> None:
        editor.open(note)

        shown = await asyncio.to_thread(
            reveal_later.when_shown, note, "p1b", focus=True, started_after=0.0
        )

        await _until(lambda: bool(editor.reveals))
        assert shown is True
        assert editor.reveals == [
            {
                "uri": uris.from_fs_path(str(note.resolve())),
                "thread": "k7q",
                "comment": "k7q",
                "focus": True,
            }
        ]

    _drive(env, tmp_path, scenario)


def test_a_link_to_a_comment_that_is_gone_goes_to_its_line_and_says_so(env, tmp_path) -> None:
    note = tmp_path / "plan.md"
    note.write_text(_talk("p1a"))
    listing = tmp_path / "unread.md"
    listing.write_text(_unread_line(note, "gone", line=3))

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(listing)

        result = await editor.definition(uri, 0, 4)

        assert [r.range.start.line for r in result] == [2]
        await _until(lambda: bool(editor.messages))
        assert "the comment gone is gone from plan.md" in editor.messages[-1]
        assert editor.reveals == []

    _drive(env, tmp_path, scenario)


def test_go_to_definition_on_anything_else_answers_nothing(env, tmp_path) -> None:
    listing = tmp_path / "notes.md"
    listing.write_text("- [a page](<https://example.com/>)\n")

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(listing)

        result = await editor.definition(uri, 0, 4)

        assert result is None

    _drive(env, tmp_path, scenario)


def test_editor_open_at_a_comment_shows_its_thread_and_reveals_the_panel(env, tmp_path) -> None:
    note = tmp_path / "plan.md"
    note.write_text("Edited above.\n" + _talk("p1a"))

    async def scenario(editor: _Editor) -> None:
        editor.open(note)
        await _until(lambda: bool(editor.threads))

        status, _, err = await editor.lemonaid("editor", "open", str(note), "--comment", "p1a")

        assert (status, err) == (0, "")
        [shown] = editor.shown
        assert shown.selection is not None and shown.selection.start.line == 1
        assert editor.reveals == [
            {"uri": uris.from_fs_path(str(note)), "thread": "k7q", "comment": "k7q", "focus": False}
        ]

    _drive(env, tmp_path, scenario)


def test_editor_open_takes_a_line_or_a_comment_not_both(env, tmp_path) -> None:
    note = tmp_path / "plan.md"
    note.write_text(_talk("p1a"))

    async def scenario(editor: _Editor) -> None:
        editor.open(note)

        status, _, err = await editor.lemonaid(
            "editor", "open", str(note), "--line", "1", "--comment", "p1a"
        )

        assert status != 0 and "--line or --comment, not both" in err

    _drive(env, tmp_path, scenario)


@pytest.mark.parametrize(
    ("toml", "answer"),
    [
        ("", "default"),
        (
            '[[notifications.deliveries]]\nname = "x"\nshow = "true"\n',
            {
                "path": None,
                "why": "[[notifications.deliveries]] in marj's config lists no unread_file",
            },
        ),
        (
            "[notifications]\nenabled = false\n",
            {
                "path": None,
                "why": "notifications are off: [notifications] enabled = false in marj's config",
            },
        ),
    ],
)
def test_the_unread_file_an_editor_opens_is_the_configured_one_or_none(
    env, tmp_path, toml, answer
) -> None:
    config = Path(env["MARJ_CONFIG"])
    config.write_text(config.read_text() + toml)

    async def scenario(editor: _Editor) -> None:
        result = await editor.command("marj.unread_file", {})

        default = {"path": str(Path(env["MARJ_STATE_DIR"]) / "kint" / "unread.md")}
        assert _plain(result) == (default if answer == "default" else answer)

    _drive(env, tmp_path, scenario)


def test_a_comment_another_editor_reads_stops_showing_unread_here(env, tmp_path) -> None:
    """Two editors' servers, one note: the reader sees a reply in one, and the other, which
    neither changed nor read anything, stops showing it unread."""
    note = tmp_path / "plan.md"
    note.write_text(_talk("p1a"))

    async def scenario(editor: _Editor) -> None:
        other = _Editor(env)
        try:
            await other.start(tmp_path)
            editor.open(note)
            other_uri = other.open(note)
            await _until(lambda: _latest_unread(editor) == _latest_unread(other) == ["p1a"])

            await other.command("marj.seen", {"uri": other_uri, "ids": ["p1a"]})

            await _until(lambda: _latest_unread(editor) == [])
        finally:
            await other.stop()

    _drive(env, tmp_path, scenario)


def test_a_comment_another_process_marks_read_stops_showing_unread(
    env, tmp_path, monkeypatch
) -> None:
    """As when a lemonaid inbox row is cleared, or Obsidian's server reads it."""
    note = tmp_path / "plan.md"
    note.write_text(_talk("p1a"))
    monkeypatch.setenv("MARJ_STATE_DIR", env["MARJ_STATE_DIR"])
    monkeypatch.setenv("MARJ_CONFIG", env["MARJ_CONFIG"])

    async def scenario(editor: _Editor) -> None:
        editor.open(note)
        await _until(lambda: _latest_unread(editor) == ["p1a"])

        notifications.mark_seen(
            note, parse.parse(_talk("p1a"), "markdown"), ["p1a"], frozenset({"Caleb Gregory"})
        )

        await _until(lambda: _latest_unread(editor) == [])

    _drive(env, tmp_path, scenario)


def test_servers_with_nothing_new_neither_change_kint_nor_send_threads(env, tmp_path) -> None:
    """Each server asks kint again when another changes it, so one that commits a change
    each time it asks would wake the other forever."""
    note = tmp_path / "plan.md"
    note.write_text(_talk("p1a"))

    async def scenario(editor: _Editor) -> None:
        other = _Editor(env)
        try:
            await other.start(tmp_path)
            editor.open(note)
            other.open(note)
            await _until(lambda: _latest_unread(editor) == _latest_unread(other) == ["p1a"])
            await asyncio.sleep(2.5)  # what the openings committed reaches both servers
            sent = len(editor.threads), len(other.threads)
            store = kint.open_local_store(Path(env["MARJ_STATE_DIR"]) / "kint" / "kint.db")
            changes = kint.watch_changes(store)

            await asyncio.sleep(3.5)

            assert (changes.changed(), (len(editor.threads), len(other.threads))) == (False, sent)
            changes.close()
        finally:
            await other.stop()

    _drive(env, tmp_path, scenario)


def test_a_turn_that_can_t_ask_kint_asks_again_at_the_next_without_another_change(
    env, tmp_path, monkeypatch
) -> None:
    """A change the watch reported is asked about until kint answers, even if no one changes
    kint again."""
    monkeypatch.setenv("MARJ_STATE_DIR", env["MARJ_STATE_DIR"])
    monkeypatch.setenv("MARJ_CONFIG", env["MARJ_CONFIG"])
    note = tmp_path / "plan.md"
    note.write_text(_talk("p1a"))
    uri = uris.from_fs_path(str(note)) or ""
    document = TextDocument(uri, _talk("p1a"), version=1)
    open_now = [server._Open(document, 1, 0, note, "markdown", _talk("p1a"))]
    first = server._ask_kint(None, True, open_now, frozenset())
    notifications.mark_seen(
        note, parse.parse(_talk("p1a"), "markdown"), ["p1a"], frozenset({"Caleb Gregory"})
    )
    answer = notifications.unread
    failures = iter([OSError("database is locked")])

    def unread_failing_once(*arguments: ty.Any) -> notifications.Unread | None:
        if (failure := next(failures, None)) is not None:
            raise failure
        return answer(*arguments)

    monkeypatch.setattr(notifications, "unread", unread_failing_once)

    failed = server._ask_kint(first.changes, True, open_now, frozenset())
    asked_again = server._ask_kint(failed.changes, True, open_now, frozenset())

    assert (failed.unread, asked_again.unread[uri].comment_ids) == ({}, [])
    assert asked_again.changes is not None
    asked_again.changes.close()


def test_the_server_answers_while_another_writer_holds_kint(env, tmp_path, monkeypatch) -> None:
    """Asking kint after a change waits on a writer's lock, and the editor's requests must
    not wait with it."""
    note = tmp_path / "plan.md"
    note.write_text(_talk("p1a"))
    monkeypatch.setenv("MARJ_STATE_DIR", env["MARJ_STATE_DIR"])
    monkeypatch.setenv("MARJ_CONFIG", env["MARJ_CONFIG"])
    database = Path(env["MARJ_STATE_DIR"]) / "kint" / "kint.db"

    async def scenario(editor: _Editor) -> None:
        editor.open(note)
        await _until(lambda: _latest_unread(editor) == ["p1a"])
        writer = _read_then_hold_kint(database, "p1a")
        try:
            await asyncio.sleep(_KINT_POLL_SECONDS * 1.5)
            started = asyncio.get_running_loop().time()

            await editor.command("marj.unread_file", {})

            waited = asyncio.get_running_loop().time() - started
            assert (waited < 0.5, _latest_unread(editor)) == (True, ["p1a"])
        finally:
            writer.execute("ROLLBACK")
            writer.close()
        await _until(lambda: _latest_unread(editor) == [])

    _drive(env, tmp_path, scenario)


def test_turning_notifications_off_clears_unread_once_and_on_brings_it_back(env, tmp_path) -> None:
    note = tmp_path / "plan.md"
    note.write_text(_talk("p1a"))
    config = Path(env["MARJ_CONFIG"])
    turned_on = config.read_text()

    async def scenario(editor: _Editor) -> None:
        editor.open(note)
        await _until(lambda: _latest_unread(editor) == ["p1a"])

        config.write_text(turned_on + "[notifications]\nenabled = false\n")
        await _until(lambda: _latest_unread(editor) == [])
        sent_while_off = len(editor.threads)
        await asyncio.sleep(_KINT_POLL_SECONDS * 2.5)
        quiet_while_off = len(editor.threads) == sent_while_off
        config.write_text(turned_on)

        await _until(lambda: _latest_unread(editor) == ["p1a"])
        assert quiet_while_off

    _drive(env, tmp_path, scenario)


def _read_then_hold_kint(database: Path, comment_id: str) -> sqlite3.Connection:
    """Mark *comment_id* read in kint at *database*, as another process would, then hold
    kint's write lock, so a server asking after the change waits until the caller rolls
    back."""
    writer = sqlite3.connect(database, isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")
    writer.execute("UPDATE messages SET unread = 0 WHERE key LIKE ?", (f"{comment_id}@%",))
    writer.execute("COMMIT")
    writer.execute("BEGIN IMMEDIATE")
    return writer


def test_a_read_elsewhere_reaches_a_document_edited_while_the_server_asked_after_it(
    env, tmp_path
) -> None:
    """An edit to prose sends no threads, so an answer the edit made out of date is asked
    for again, though kint doesn't change again."""
    note = tmp_path / "plan.md"
    note.write_text(_talk("p1a"))
    database = Path(env["MARJ_STATE_DIR"]) / "kint" / "kint.db"

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(note)
        await _until(lambda: _latest_unread(editor) == ["p1a"])
        writer = _read_then_hold_kint(database, "p1a")
        try:
            await asyncio.sleep(_KINT_POLL_SECONDS * 1.5)  # a turn is waiting on the lock
            editor.change(uri, "New prose. " + _talk("p1a"))
            await asyncio.sleep(0.2)
        finally:
            writer.execute("ROLLBACK")
            writer.close()

        await _until(lambda: _latest_unread(editor) == [])

    _drive(env, tmp_path, scenario)


def test_an_answer_for_a_document_closed_and_opened_again_is_not_shown_in_it(env, tmp_path) -> None:
    """The new document can repeat the old one's version, and holds another reply."""
    note = tmp_path / "plan.md"
    note.write_text(_talk("p1a"))
    database = Path(env["MARJ_STATE_DIR"]) / "kint" / "kint.db"

    async def scenario(editor: _Editor) -> None:
        uri = editor.open(note)
        await _until(lambda: _latest_unread(editor) == ["p1a"])
        writer = _read_then_hold_kint(database, "p1a")
        try:
            await asyncio.sleep(_KINT_POLL_SECONDS * 1.5)  # a turn is waiting on the lock
            editor.close(uri)
            reopened_at = len(editor.threads)
            editor.open(note, _talk("p1a", "p1b"))
            await asyncio.sleep(0.2)
        finally:
            writer.execute("ROLLBACK")
            writer.close()
        await _until(lambda: _latest_unread(editor) == ["p1b"])

        await asyncio.sleep(_KINT_POLL_SECONDS * 2.5)

        sent_since = [sent.get("unread") for sent in editor.threads[reopened_at:]]
        assert sent_since and all(unread == ["p1b"] for unread in sent_since), sent_since

    _drive(env, tmp_path, scenario)


def test_an_answer_asked_before_the_threads_last_carried_unread_is_asked_for_again(
    tmp_path,
) -> None:
    """As when the reader marks a comment seen in this editor while the turn waits on kint:
    the threads that sent carry what the turn's answer may not know."""
    note = tmp_path / "plan.md"
    uri = uris.from_fs_path(str(note)) or ""
    document = TextDocument(uri, _talk("p1a"), version=1)
    asked_about = server._Open(document, 1, 0, note, "markdown", _talk("p1a"))
    ls = types_namespace(
        workspace=types_namespace(text_documents={uri: document}),
        unread_publications={uri: 1},
        sent_unread={uri: notifications.NOTHING_UNREAD},
    )

    sent = server._send_again_with(
        ty.cast(server.CommentsServer, ls), asked_about, notifications.Unread(["p1a"], [])
    )

    assert sent is False


def test_an_answer_for_a_document_since_opened_again_at_its_version_is_asked_for_again(
    tmp_path,
) -> None:
    note = tmp_path / "plan.md"
    uri = uris.from_fs_path(str(note)) or ""
    closed = TextDocument(uri, _talk("p1a"), version=1)
    opened_again = TextDocument(uri, _talk("p1a", "p1b"), version=1)
    asked_about = server._Open(closed, 1, 0, note, "markdown", _talk("p1a"))
    ls = types_namespace(
        workspace=types_namespace(text_documents={uri: opened_again}),
        unread_publications={},
        sent_unread={uri: notifications.Unread(["p1b"], [])},
    )

    sent = server._send_again_with(
        ty.cast(server.CommentsServer, ls), asked_about, notifications.NOTHING_UNREAD
    )

    assert sent is False


def test_the_server_s_record_names_its_editor_and_says_when_it_has_a_file_open_itself(
    env, tmp_path, monkeypatch
) -> None:
    """An editor may run several servers, each saying it holds what the editor holds:
    `marj editor open` counts them as one editor by the record's `editor`, and prefers the
    one with the file open itself."""
    monkeypatch.setenv("MARJ_STATE_DIR", env["MARJ_STATE_DIR"])
    opened, only_in_the_editor = tmp_path / "code.py", tmp_path / "other.py"
    opened.write_text(_CODE)
    only_in_the_editor.write_text(_CODE)

    async def scenario(editor: _Editor) -> None:
        @editor.client.feature("marj/holds")
        def holds(params: ty.Any) -> dict[str, bool]:
            return {"holds": True}

        editor.open(opened)
        await _until(lambda: bool(editor.threads))
        (record,) = registry.live()

        answers = await asyncio.gather(
            asyncio.to_thread(registry.request, record, {"op": "holds", "path": str(opened)}),
            asyncio.to_thread(
                registry.request, record, {"op": "holds", "path": str(only_in_the_editor)}
            ),
        )

        assert (record.editor, answers) == (
            os.getpid(),
            [{"holds": True, "open": True}, {"holds": True}],
        )

    _drive(env, tmp_path, scenario)


def test_a_comment_the_editor_refused_to_show_is_not_revealed(env, tmp_path) -> None:
    """The reveal goes after the show, and only once the editor showed the file: a reveal
    without the file would open the panel on a file you can't see."""
    note = tmp_path / "plan.md"
    note.write_text(_talk("p1a", "p1b"))

    async def scenario(editor: _Editor) -> None:
        editor.open(note)
        await _until(lambda: bool(editor.threads))
        editor.refuse_shows = True

        status, _, err = await editor.lemonaid(
            "editor", "open", str(note), "--comment", "p1b", "--focus"
        )

        assert (status, len(editor.shown), editor.reveals) == (1, 1, []), err

    _drive(env, tmp_path, scenario)
