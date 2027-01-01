import argparse
import io
import json
import os
import subprocess
import sys
import threading
import time
import typing as ty

import pytest

from marj import config, identity, location
from marj.comments import cli, edits, model, parse
from marj.lsp import registry


def _run(*argv: str, stdin: str = "") -> int:
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser.add_subparsers(dest="command"))
    args = parser.parse_args(["comments", *argv])
    with pytest.raises(SystemExit) as exited, pytest.MonkeyPatch.context() as mp:
        mp.setattr("sys.stdin", io.StringIO(stdin))
        args.func(args)
    return exited.value.code


@pytest.fixture
def code(tmp_path):
    path = tmp_path / "a.py"
    path.write_bytes(b"import os\r\n\r\n\r\ndef f(x):\r\n    return x + 1\r\n")
    return path


def test_add_anchors_the_lines_and_keeps_the_file_s_line_endings(code, capsys) -> None:
    assert _run("add", str(code), "--lines", "4-5", "--as", "caleb.gregory", "why +1?") == 0

    comment_id = capsys.readouterr().out.strip()
    text = code.read_bytes().decode()
    doc = parse.parse(text, "python")
    assert [c.id for c in doc.comments] == [comment_id]
    assert text[doc.anchors[0].start : doc.anchors[0].end] == "def f(x):\r\n    return x + 1\r\n"
    assert "\n" not in text.replace("\r\n", "")


def test_reply_resolve_and_strip_give_back_the_original_file(code, capsys) -> None:
    original = code.read_bytes()
    _run("add", str(code), "--lines", "4", "--as", "caleb.gregory", "why?")
    root = capsys.readouterr().out.strip()

    assert (
        _run("reply", str(code), "--re", root, "--as", "HillyHad (Author)", "-", stdin="because\n")
        == 0
    )
    assert _run("resolve", str(code), root, "--as", "caleb.gregory") == 0
    assert parse.parse(code.read_bytes().decode(), "python").resolutions[0].resolves == root
    assert _run("strip", str(code)) == 0
    assert code.read_bytes() == original


def test_list_unanswered_needs_a_name(code, capsys) -> None:
    assert _run("list", str(code), "--unanswered") == 2
    assert "--unanswered needs --me" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["add", "{path}", "--lines", "99", "--as", "a", "hi"],
        ["add", "{path}", "--lines", "4", "--as", "a", "  "],
        ["reply", "{path}", "--re", "Gone", "--as", "a", "hi"],
    ],
)
def test_a_refused_write_leaves_the_file_alone(code, capsys, argv) -> None:
    original = code.read_bytes()

    exit_code = _run(*(arg.format(path=code) for arg in argv))

    assert exit_code == 2
    assert capsys.readouterr().err.startswith(f"{code}: ")
    assert code.read_bytes() == original


def test_a_file_that_can_t_hold_comments_is_refused(tmp_path, capsys) -> None:
    path = tmp_path / "notes.txt"
    path.write_text("hello\n")

    assert _run("list", str(path)) == 2
    assert "only in Python (.py), Markdown (.md) and HTML (.html) files" in capsys.readouterr().err


def test_add_through_a_symlink_changes_the_file_and_keeps_the_link(code, tmp_path, capsys) -> None:
    alias = tmp_path / "alias.py"
    alias.symlink_to(code)

    assert _run("add", str(alias), "--lines", "4", "--as", "a", "hi") == 0

    assert alias.is_symlink()
    assert "# [marj:" in code.read_text()


def test_a_save_made_while_we_compute_is_kept(code) -> None:
    saved = "import os\r\nimport sys\r\n"

    def change(text: str) -> tuple[str, int]:
        if "sys" not in text:
            code.write_bytes(saved.encode())  # an editor saves while we compute
        return text + "# end\r\n", len(text)

    result = cli._rewrite(code, change)

    assert code.read_bytes().decode() == saved + "# end\r\n"
    assert result == len(saved)


def test_a_file_that_never_settles_is_refused_and_left_alone(code) -> None:
    def change(text: str) -> tuple[str, None]:
        code.write_bytes(text.encode() + b"#\r\n")
        return "replaced", None

    with pytest.raises(cli._Refused, match="kept changing"):
        cli._rewrite(code, change)

    assert code.read_bytes().endswith(b"#\r\n#\r\n#\r\n")


def test_a_link_with_another_extension_is_read_as_the_file_it_names(code, tmp_path, capsys) -> None:
    alias = tmp_path / "alias.md"
    alias.symlink_to(code)

    assert _run("add", str(alias), "--lines", "4", "--as", "a", "hi") == 0

    assert "# [marj:" in code.read_text() and "<!--" not in code.read_text()


def test_an_add_whose_file_changes_meanwhile_is_refused_not_moved(code) -> None:
    saved = "z = 0\r\n" + code.read_bytes().decode()

    def change(text: str) -> tuple[str, None]:
        code.write_bytes(saved.encode())  # an editor saves a line above the selection
        return "anchored on the old line 1", None

    with pytest.raises(cli._Refused, match="line numbers may name other code"):
        cli._rewrite(code, change, retry=False)

    assert code.read_bytes().decode() == saved


def test_writes_are_utf_8_whatever_the_locale(code) -> None:
    code.write_bytes("# café\r\n".encode())
    script = (
        "import pathlib, sys; from marj.comments import cli;"
        " cli._rewrite(pathlib.Path(sys.argv[1]), lambda t: (t + '# th\\u00e9\\r\\n', None))"
    )  # ASCII only: under the C locale, a non-ASCII command line arrives as surrogates
    env = {**os.environ, "LC_ALL": "C", "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0"}

    subprocess.run([sys.executable, "-c", script, str(code)], env=env, check=True)

    assert code.read_bytes().decode() == "# café\r\n# thé\r\n"


def test_two_replies_written_at_once_both_survive(code, capsys, monkeypatch) -> None:
    """Without the lock, both writers pass their check before either renames, and the
    second rename drops the first reply."""
    _run("add", str(code), "--lines", "4", "--as", "caleb.gregory", "why?")
    root = capsys.readouterr().out.strip()
    real_replace = os.replace
    renames: list[str] = []
    second_at_rename = threading.Event()

    def rename_after_the_other_writer_checks(src: str, dst: str) -> None:
        renames.append(src)
        if len(renames) == 1:
            second_at_rename.wait(timeout=1)  # the lock keeps the second writer from coming
        else:
            second_at_rename.set()
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", rename_after_the_other_writer_checks)

    def reply(body: str) -> None:
        def change(text: str) -> tuple[str, None]:
            added = edits.reply(text, "python", root, author="A (Author)", body=body)
            return edits.apply(text, added.edits), None

        cli._rewrite(code, change)

    writers = [threading.Thread(target=reply, args=(body,)) for body in ("first", "second")]
    for writer in writers:
        writer.start()
        time.sleep(0.1)
    for writer in writers:
        writer.join(timeout=10)

    bodies = {c.body for c in parse.parse(code.read_bytes().decode(), "python").comments}
    assert {"first", "second"} <= bodies


def test_a_link_retargeted_during_add_changes_only_the_file_it_first_named(
    tmp_path, monkeypatch
) -> None:
    first, second = tmp_path / "first.md", tmp_path / "second.py"
    first.write_text("hello\n")
    second.write_text("x = 1\n")
    alias = tmp_path / "alias.md"
    alias.symlink_to(first)
    real_body = cli._body

    def body_then_retarget(given: str) -> str:
        alias.unlink()
        alias.symlink_to(second)
        return real_body(given)

    monkeypatch.setattr(cli, "_body", body_then_retarget)

    assert _run("add", str(alias), "--lines", "1", "--as", "a", "hi") == 0

    assert "<!-- [marj:" in first.read_text()
    assert second.read_text() == "x = 1\n"


def test_self_signs_with_the_name_lemonaid_gives_for_the_file(code, monkeypatch, capsys) -> None:
    """lemonaid decides the name a lemon's own waiter counts as its own
    (`lemonaid watch doc --signature`), so a reply signed with it never wakes that waiter."""
    monkeypatch.setenv("FAKE_SIGNATURE", "HillyHad (Reviewer)")
    _run("add", str(code), "--lines", "4", "--as", "caleb.gregory", "why?")
    root = capsys.readouterr().out.strip()

    assert _run("reply", str(code), "--re", root, "--self", "because") == 0

    reply = parse.parse(code.read_text(), "python").comment(capsys.readouterr().out.strip())
    assert (reply.author, reply.by_lemon) == ("HillyHad (Reviewer)", True)


def test_self_is_refused_with_lemonaid_s_reason_when_there_is_no_signature(code, capsys) -> None:
    refused = _run("add", str(code), "--lines", "4", "--self", "why?")

    assert refused == 2 and "no signature: no brief" in capsys.readouterr().err
    assert "marj:" not in code.read_text()


_HILLY: ty.Final = model.IdentityKey("lemonaid", "HillyHad.review-comments")


def _be_hilly(monkeypatch) -> None:
    monkeypatch.setenv("FAKE_SIGNATURE", "HillyHad (Author)")
    monkeypatch.setenv("FAKE_CHANNEL", "claude:hilly")
    monkeypatch.setenv("FAKE_LEMON_ID", _HILLY.id)


def test_self_names_the_lemon_by_its_lemon_id_with_no_identity_record(
    code, monkeypatch, capsys
) -> None:
    _be_hilly(monkeypatch)

    _run("add", str(code), "--lines", "4", "--self", "a note")
    root = capsys.readouterr().out.strip()
    _run("reply", str(code), "--re", root, "--self", "more")
    _run("resolve", str(code), root, "--self")

    doc = parse.parse(code.read_bytes().decode(), "python")
    assert [(c.author, c.who, c.by_lemon) for c in doc.comments] == [
        ("HillyHad (Author)", _HILLY, True),
        ("HillyHad (Author)", _HILLY, True),
    ]
    assert [(r.author, r.who, r.by_lemon) for r in doc.resolutions] == [
        ("HillyHad (Author)", _HILLY, True)
    ]
    assert doc.identities == ()


def test_a_lemon_adds_no_identity_record_beside_a_person_s(code, monkeypatch, capsys) -> None:
    """marj 0.5.0 and earlier take an identity record for an error; a lemon's comments and
    resolutions name it by `who` alone, which they read."""
    person = model.IdentityKey("relay", "u123")
    code.write_text(
        "x = 1  # [marj:Root]\n\n# [marj:threads]\n"
        '# {"kind": "identity", "key": "relay:u123", "name": "Caleb", "at": "2026-12-22T10:00:00Z"}\n'
        '# {"kind": "comment", "id": "Root", "author": "Caleb", "who": "relay:u123", "at": "2026-12-22T10:00:00Z", "body": "q"}\n'
    )
    _be_hilly(monkeypatch)

    _run("add", str(code), "--lines", "1", "--self", "a note")
    _run("reply", str(code), "--re", "Root", "--self", "an answer")
    _run("resolve", str(code), "Root", "--self")

    doc = parse.parse(code.read_text(), "python")
    assert [i.key for i in doc.identities] == [person]
    assert [c.who for c in doc.comments] == [person, _HILLY, _HILLY]
    assert [r.who for r in doc.resolutions] == [_HILLY]


def test_as_signs_by_name_only_even_for_a_lemon_with_a_lemon_id(code, monkeypatch, capsys) -> None:
    _be_hilly(monkeypatch)

    _run("add", str(code), "--lines", "4", "--as", "HillyHad (Author)", "a note")
    root = capsys.readouterr().out.strip()
    _run("reply", str(code), "--re", root, "--as", "HillyHad (Author)", "more")
    _run("resolve", str(code), root, "--as", "HillyHad (Author)")

    doc = parse.parse(code.read_bytes().decode(), "python")
    assert [c.who for c in doc.comments] == [None, None]
    assert [r.who for r in doc.resolutions] == [None]
    assert doc.identities == ()


@pytest.mark.parametrize(
    "lemonaid_says",
    [
        {"FAKE_LEMON_ID": ""},  # a lemon with no Lemon-ID
        {"FAKE_CHANNEL": ""},  # no brief at all
        {"FAKE_BRIEF_DOWN": "1"},  # lemonaid can't be reached for it
    ],
)
def test_self_without_a_lemon_id_still_writes_the_comment_signed_by_name_only(
    code, monkeypatch, capsys, lemonaid_says
) -> None:
    _be_hilly(monkeypatch)
    for name, value in lemonaid_says.items():
        monkeypatch.setenv(name, value)

    status = _run("add", str(code), "--lines", "4", "--self", "a note")

    doc = parse.parse(code.read_bytes().decode(), "python")
    written = doc.comment(capsys.readouterr().out.strip())
    assert status == 0
    assert (written.author, written.who, written.by_lemon) == ("HillyHad (Author)", None, True)
    assert doc.identities == ()


def test_a_lemon_that_signs_is_not_remembered_among_the_person_s_identities(
    code, monkeypatch
) -> None:
    settings = config.Config(author="Caleb G", identity_prefer=("lemonaid", "config"))
    before = identity.mine(settings)
    _be_hilly(monkeypatch)

    _run("add", str(code), "--lines", "4", "--self", "a note")

    assert parse.parse(code.read_bytes().decode(), "python").comments[0].who == _HILLY
    assert not identity._directory().exists()
    assert identity.mine(settings) == before


@pytest.mark.parametrize("command", ["add", "reply", "resolve"])
def test_self_remembers_the_lemon_as_yours_before_it_writes(
    code, monkeypatch, capsys, command
) -> None:
    _run("add", str(code), "--lines", "4", "--as", "Caleb", "why?")
    root = capsys.readouterr().out.strip()
    _be_hilly(monkeypatch)
    written = getattr(cli, f"_{command}")
    remembered_when_written = []

    def write(a: argparse.Namespace) -> int:
        remembered_when_written.append(identity.my_lemons())
        return written(a)

    monkeypatch.setattr(cli, f"_{command}", write)
    argv = {
        "add": ("add", str(code), "--lines", "4", "--self", "a note"),
        "reply": ("reply", str(code), "--re", root, "--self", "more"),
        "resolve": ("resolve", str(code), root, "--self"),
    }[command]

    assert _run(*argv) == 0

    assert remembered_when_written == [{_HILLY}]


def test_as_remembers_no_lemon(code, monkeypatch) -> None:
    _be_hilly(monkeypatch)

    _run("add", str(code), "--lines", "4", "--as", "HillyHad (Author)", "a note")

    assert identity.my_lemons() == frozenset()


def _a_directory_where_the_file_goes(monkeypatch) -> None:
    identity._my_lemons_path().mkdir(parents=True)


def _a_write_cut_short(monkeypatch) -> None:
    write = os.write
    monkeypatch.setattr(os, "write", lambda fd, data: write(fd, data[:4]))


@pytest.mark.parametrize(
    "failure",
    [_a_directory_where_the_file_goes, _a_write_cut_short],
    ids=["unreadable", "cut short"],
)
def test_a_lemon_that_can_t_be_remembered_still_writes_and_says_so(
    code, monkeypatch, capsys, failure
) -> None:
    _be_hilly(monkeypatch)
    failure(monkeypatch)

    status = _run("add", str(code), "--lines", "4", "--self", "a note")

    said = capsys.readouterr()
    assert status == 0
    assert parse.parse(code.read_bytes().decode(), "python").comment(said.out.strip()).who == _HILLY
    assert f"couldn't keep {_HILLY.text()} among your own lemons" in said.err


@pytest.mark.parametrize("command", ["add", "reply", "resolve"])
def test_a_remembered_lemons_file_that_isn_t_utf_8_doesn_t_stop_a_signed_write(
    code, monkeypatch, capsys, command
) -> None:
    _run("add", str(code), "--lines", "4", "--as", "Caleb", "why?")
    root = capsys.readouterr().out.strip()
    _be_hilly(monkeypatch)
    identity._my_lemons_path().parent.mkdir(parents=True, exist_ok=True)
    identity._my_lemons_path().write_bytes(b"\xff\n")
    argv = {
        "add": ("add", str(code), "--lines", "4", "--self", "a note"),
        "reply": ("reply", str(code), "--re", root, "--self", "more"),
        "resolve": ("resolve", str(code), root, "--self"),
    }[command]

    status = _run(*argv)

    assert (status, capsys.readouterr().err) == (0, "")
    assert _HILLY in identity.my_lemons()


def test_a_second_reply_must_name_the_newest_reply_it_read(code, capsys) -> None:
    _run("add", str(code), "--lines", "4", "--as", "caleb.gregory", "why?")
    root = capsys.readouterr().out.strip()
    _run("reply", str(code), "--re", root, "--as", "RoastJet (Reviewer)", "because")
    theirs = capsys.readouterr().out.strip()

    refused = _run("reply", str(code), "--re", root, "--as", "HillyHad (Author)", "also because")
    said = capsys.readouterr().err
    written = _run(
        "reply", str(code), "--re", root, "--after", theirs, "--as", "HillyHad (Author)", "and"
    )

    assert refused == 2
    assert f"--after {theirs}" in said and "RoastJet (Reviewer)" in said and "because" in said
    assert written == 0
    assert len(parse.parse(code.read_text(), "python").comments) == 3


def test_a_reply_after_an_older_reply_is_refused_and_shows_the_newer_one(code, capsys) -> None:
    _run("add", str(code), "--lines", "4", "--as", "caleb.gregory", "why?")
    root = capsys.readouterr().out.strip()
    _run("reply", str(code), "--re", root, "--as", "RoastJet (Reviewer)", "first")
    first = capsys.readouterr().out.strip()
    _run("reply", str(code), "--re", root, "--after", first, "--as", "Sam", "second")
    capsys.readouterr()

    refused = _run(
        "reply", str(code), "--re", root, "--after", first, "--as", "HillyHad (Author)", "x"
    )

    said = capsys.readouterr().err
    assert refused == 2 and "second" in said and "first" not in said.split("\n", 2)[-1]


def test_quote_anchors_a_phrase_in_markdown(tmp_path, capsys) -> None:
    doc = tmp_path / "review.md"
    doc.write_text("# Review\n\nThe pre-commit hook is missing.\n")

    assert (
        _run("add", str(doc), "--lines", "3", "--quote", "pre-commit hook", "--as", "Sam", "v3")
        == 0
    )

    text = doc.read_text()
    anchor = parse.parse(text, "markdown").anchors[0]
    assert text[anchor.start : anchor.end] == "pre-commit hook"


@pytest.mark.parametrize("quote", [[], ["--quote", "threads"]], ids=["lines", "quote"])
def test_a_second_comment_on_an_html_page_s_last_line_leaves_out_the_section(
    tmp_path, capsys, quote
) -> None:
    """Our HTML section starts right after the page's last character, on its last line when
    the page doesn't end with a line ending."""
    page = tmp_path / "one.html"
    page.write_text("<p>threads</p>")
    assert _run("add", str(page), "--lines", "1", "--as", "Sam", "first") == 0
    capsys.readouterr()

    added = _run("add", str(page), "--lines", "1", *quote, "--as", "Sam", "second")

    text = page.read_text()
    doc = parse.parse(text, "html")
    assert (added, capsys.readouterr().err) == (0, "")
    assert [c.body for c in doc.comments] == ["first", "second"]
    second = doc.anchor(doc.comments[1].id)
    assert second is not None and second.end <= doc.section.start
    if quote:
        assert text[second.start : second.end] == "threads"


@pytest.mark.parametrize(
    ("name", "content", "lines", "message"),
    [
        ("compare.md", "hello\n", "1-3", "not in the file's body"),
        ("page.html", "<p>x</p>\n", "2", "reaches into the threads section"),
    ],
    ids=["markdown range past the body", "html header line"],
)
def test_lines_that_reach_into_the_section_are_refused_not_cut_short(
    tmp_path, capsys, name, content, lines, message
) -> None:
    path = tmp_path / name
    path.write_text(content)
    assert _run("add", str(path), "--lines", "1", "--as", "Sam", "first") == 0
    capsys.readouterr()
    before = path.read_text()

    refused = _run("add", str(path), "--lines", lines, "--as", "Sam", "second")

    assert refused == 2 and message in capsys.readouterr().err
    assert path.read_text() == before


def test_a_markdown_quote_narrows_a_range_that_runs_past_the_body(tmp_path, capsys) -> None:
    path = tmp_path / "quoted.md"
    path.write_text("hello\n")
    assert _run("add", str(path), "--lines", "1", "--as", "Sam", "first") == 0

    added = _run("add", str(path), "--lines", "1-3", "--quote", "hello", "--as", "Sam", "second")

    assert added == 0


def test_an_html_page_takes_a_comment_a_reply_and_a_strip(tmp_path, capsys) -> None:
    page = tmp_path / "notes.html"
    original = "<html>\n<body>\n<p>The pre-commit hook is <em>missing</em>.</p>\n</body>\n</html>\n"
    page.write_text(original)

    assert (
        _run(
            "add", str(page), "--lines", "3", "--quote", "hook is <em>missing", "--as", "Sam", "v3"
        )
        == 0
    )
    root = capsys.readouterr().out.strip()
    assert _run("reply", str(page), "--re", root, "--as", "HillyHad (Author)", "fixed") == 0
    commented = page.read_text()
    assert _run("strip", str(page)) == 0

    doc = parse.parse(commented, "html")
    anchor = doc.anchors[0]
    assert commented[anchor.start : anchor.end] == "hook is <em>missing"
    assert [c.body for c in doc.comments] == ["v3", "fixed"]
    assert commented.index("</html>") < commented.index("[marj:threads]")
    assert page.read_text() == original


def test_quote_is_refused_in_python(code, capsys) -> None:
    refused = _run("add", str(code), "--lines", "4", "--quote", "def", "--as", "Sam", "x")

    assert refused == 2 and "Python can't" in capsys.readouterr().err


def test_after_compares_replies_in_file_order_not_by_their_times(code, capsys) -> None:
    _run("add", str(code), "--lines", "4", "--as", "caleb.gregory", "why?")
    root = capsys.readouterr().out.strip()
    text = code.read_text()
    known = f'# {{"id": "Known", "re": "{root}", "author": "A", "at": "2026-11-20T15:02:00Z", "body": "k"}}\n'
    unread = f'# {{"id": "Unread", "re": "{root}", "author": "B", "at": "2026-11-20T15:01:00Z", "body": "u"}}\n'
    code.write_text(text + known + unread)

    refused = _run("reply", str(code), "--re", root, "--after", "Known", "--as", "C", "me too")

    assert refused == 2 and "Unread" in capsys.readouterr().err


def _locked_with_events(events: list[str]):
    import contextlib

    from marj import file

    real_locked = file.locked

    @contextlib.contextmanager
    def locked(path, **kwargs):
        with real_locked(path, **kwargs):
            events.append("locked")
            yield
            events.append("released")

    return locked


def _run_migrate(*argv: str) -> int:
    parser = argparse.ArgumentParser()
    cli.setup_migrate_parser(parser.add_subparsers(dest="command"))
    args = parser.parse_args(["migrate", *argv])
    with pytest.raises(SystemExit) as exited:
        args.func(args)
    return exited.value.code


_OLD_NOTES: ty.Final = (
    "We <!-- [lma:SleepRib] -->drop<!-- [/lma:SleepRib] --> it.\n"
    "\n<!-- [lma:threads]\n"
    '{"id": "SleepRib", "author": "c", "at": "2026-12-11T16:11:36Z", "body": "why?"}\n'
    '{"id": "GroupHad", "re": "SleepRib", "author": "HillyHad (Author)",'
    ' "at": "2026-12-11T16:12:36Z", "body": "because", "by": "lemon"}\n'
    "-->\n"
)
_OLD_CODE: ty.Final = (
    "# [lma:SleepRib]\nx = 1\n\n# [lma:threads]\n"
    '# {"id": "SleepRib", "author": "c", "at": "2026-12-11T16:11:36Z", "body": "why?"}\n'
)


def test_migrate_rewrites_the_files_below_a_directory_and_skips_hidden_ones(
    tmp_path, capsys
) -> None:
    notes, code, hidden, plain = (
        tmp_path / "notes.md",
        tmp_path / "pkg" / "code.py",
        tmp_path / ".git" / "old.md",
        tmp_path / "plain.md",
    )
    for path, text in ((notes, _OLD_NOTES), (code, _OLD_CODE), (hidden, _OLD_NOTES)):
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)
    plain.write_text("No comments.\n")

    status = _run_migrate(str(tmp_path))

    out = capsys.readouterr().out
    assert status == 0
    assert "lma:" not in notes.read_text() and "lma:" not in code.read_text()
    assert parse.parse(notes.read_text(), "markdown").errors == ()
    assert [c.id for c in parse.parse(code.read_text(), "python").comments] != ["SleepRib"]
    assert hidden.read_text() == _OLD_NOTES and plain.read_text() == "No comments.\n"
    assert sorted(line.split(":")[0] for line in out.splitlines()) == sorted(
        [str(code.resolve()), str(notes.resolve())]
    )


def test_migrate_with_dry_run_names_the_files_and_changes_none(tmp_path, capsys) -> None:
    notes = tmp_path / "notes.md"
    notes.write_text(_OLD_NOTES)

    status = _run_migrate("--dry-run", str(notes))

    assert status == 0
    assert capsys.readouterr().out == f"{notes.resolve()}: would migrate\n"
    assert notes.read_text() == _OLD_NOTES


def test_migrate_refuses_a_path_that_doesn_t_exist(tmp_path, capsys) -> None:
    assert _run_migrate(str(tmp_path / "missing")) == 2
    assert "no such file or directory" in capsys.readouterr().err


def test_list_json_reads_notes_from_stdin_and_answers_each(capsys) -> None:
    note = "One <!--[marj:k7q]-->two<!--[/marj:k7q]-->.\n\n<!-- [marj:threads]\n" + (
        '{"kind": "comment", "id": "k7q", "author": "Sam", "at": "2026-12-22T10:00:00Z", "body": "?"}\n-->\n'
    )
    lines = [
        json.dumps({"path": "plan.md", "text": note}),
        json.dumps({"path": "plan.txt", "text": "x"}),
        "not json",
    ]

    exit_code = _run("list", "-", "--json", stdin="\n".join(lines) + "\n")

    answers = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert exit_code == 0
    assert answers[0]["path"] == "plan.md"
    assert answers[0]["text"] == "One two.\n"
    assert [m["key"] for m in answers[0]["messages"]] == ["k7q@2026-12-22T10:00:00Z"]
    assert answers[1] == {"path": "plan.txt", "error": "not a Python, Markdown or HTML file"}
    assert answers[2]["path"] is None and "not a request" in answers[2]["error"]


def test_every_stdin_line_gets_an_answer_and_a_bad_one_doesn_t_stop_the_next(capsys) -> None:
    note = json.dumps({"path": "plan.md", "text": "One.\n"})
    lone_surrogate = '{"path": "plan.md", "text": "\\ud800"}'

    exit_code = _run("list", "-", "--json", stdin="\n".join([lone_surrogate, "", note]) + "\n")

    answers = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert exit_code == 0
    assert [("error" in answer) for answer in answers] == [True, True, False]
    assert answers[2]["text"] == "One.\n"


def test_a_path_that_isn_t_a_string_is_answered_as_null(capsys) -> None:
    requests = ['{"path": 1e999, "text": "hi"}', '{"path": {"a": [1]}, "text": "hi"}']

    _run("list", "-", "--json", stdin="\n".join(requests) + "\n")

    lines = capsys.readouterr().out.splitlines()
    assert [json.loads(line)["path"] for line in lines] == [None, None]
    assert not any("Infinity" in line for line in lines)


@pytest.fixture
def reader_caleb(tmp_path, monkeypatch) -> None:
    """The reader is Caleb, by marj's config, so a thread he writes in is one he takes part in."""
    settings = tmp_path / "marj.toml"
    settings.write_text('author = "Caleb"\n[identity]\nprefer = ["config"]\n')
    monkeypatch.setenv("MARJ_CONFIG", str(settings))


def _unread(path) -> list[str]:
    from marj import config, identity
    from marj.comments import notifications

    text = path.read_text()
    return notifications.observe(
        path, text, parse.parse(text, "python"), identity.mine(config.load())
    ).comment_ids


def test_a_lemon_s_reply_in_the_reader_s_thread_shows_in_the_inbox_until_it_is_seen(
    code, reader_caleb, monkeypatch, capsys
) -> None:
    from kint import delivery

    from marj import config, identity
    from marj.comments import notifications

    from ..conftest import add_lemonaid_deliveries, inbox_rows

    add_lemonaid_deliveries()
    monkeypatch.setenv("FAKE_SIGNATURE", "HillyHad (Author)")
    row = delivery.channel(code.resolve())
    _run("add", str(code), "--lines", "4", "--as", "Caleb", "why?")
    root = capsys.readouterr().out.strip()
    after_the_reader_s_comment = inbox_rows().get(row)

    _run("reply", str(code), "--re", root, "--self", "because\nmore")
    first = capsys.readouterr().out.strip()
    shown = inbox_rows()[row]
    second_status = _run("reply", str(code), "--re", first, "--self", "and another thing")
    said = capsys.readouterr()
    second = said.out.strip()
    assert second_status == 0, said.err
    mine = identity.mine(config.load())
    text = code.read_text()
    doc = parse.parse(text, "python")
    notifications.mark_seen(code, doc, [first], mine)
    unseen_after_one = notifications.observe(code, text, doc, mine).comment_ids
    after_seeing_one = inbox_rows()[row]
    notifications.mark_seen(code, doc, [second], mine)
    notifications.observe(code, text, doc, mine)
    after_seeing_both = inbox_rows()[row]

    assert after_the_reader_s_comment is None
    assert {k: shown[k] for k in ("message", "name", "under", "hide_when_read", "status")} == {
        "message": "HillyHad (Author): because",
        "name": "↳ 💬 a.py · 1 unread",
        "under": "",
        "hide_when_read": True,
        "status": "unread",
    }
    assert shown["metadata"] == {
        "opener": "editor",
        "path": str(code.resolve()),
        "open_uri": code.resolve().as_uri(),
    }
    assert (after_seeing_one["name"], after_seeing_one["status"]) == (
        "↳ 💬 a.py · 1 unread",
        "unread",
    )
    assert unseen_after_one == [second]
    assert after_seeing_both["status"] == "read"


@pytest.mark.parametrize(
    ("resolver", "reply_read"), [(["--as", "Caleb"], True), (["--as", "HillyHad (Author)"], False)]
)
def test_resolving_reads_the_branch_only_when_the_reader_resolves(
    code, reader_caleb, monkeypatch, capsys, resolver, reply_read
) -> None:
    _run("add", str(code), "--lines", "4", "--as", "Caleb", "why?")
    root = capsys.readouterr().out.strip()
    _run("reply", str(code), "--re", root, "--as", "Peter", "because")
    reply = capsys.readouterr().out.strip()
    unread_before = _unread(code)

    _run("resolve", str(code), root, *resolver)

    assert unread_before == [reply]
    assert (reply not in _unread(code)) == reply_read


def test_strip_clears_the_file_s_unread_replies_since_they_can_no_longer_be_read(
    code, reader_caleb, monkeypatch, capsys
) -> None:
    monkeypatch.setenv("FAKE_SIGNATURE", "HillyHad (Author)")
    _run("add", str(code), "--lines", "4", "--as", "Caleb", "why?")
    root = capsys.readouterr().out.strip()
    _run("reply", str(code), "--re", root, "--self", "because")
    unread_before = _unread(code)

    _run("strip", str(code))

    assert unread_before != [] and _unread(code) == []


def test_strip_says_so_when_kint_can_t_be_told(code, monkeypatch, capsys) -> None:
    from marj.comments import notifications

    def unreachable(*args):
        raise OSError("unable to open database file")

    monkeypatch.setattr(notifications, "observe", unreachable)
    _run("add", str(code), "--lines", "4", "--as", "Sam", "why?")
    capsys.readouterr()

    status = _run("strip", str(code))

    assert status == 0 and "marj:" not in code.read_text()
    assert "kint wasn't told" in capsys.readouterr().err


def test_a_comment_reaches_kint_while_the_file_is_still_locked(code, monkeypatch, capsys) -> None:
    """Reported after the lock, a strip could take the comment out first, and the late report
    would count it as unread with nothing left to read."""
    from marj import file
    from marj.comments import notifications

    events: list[str] = []
    monkeypatch.setattr(file, "locked", _locked_with_events(events))
    real_observe = notifications.observe
    monkeypatch.setattr(
        notifications,
        "observe",
        lambda *args, **kw: (events.append("reported"), real_observe(*args, **kw))[1],
    )

    _run("add", str(code), "--lines", "4", "--as", "Sam", "why?")

    assert events == ["locked", "reported", "released"]


def test_strip_clears_the_comments_it_removed_including_one_written_just_before(
    code, reader_caleb, monkeypatch, capsys
) -> None:
    """What kint hears is the text the strip changed, under the lock, not a read before it."""
    import contextlib

    from marj import file

    monkeypatch.setenv("FAKE_SIGNATURE", "HillyHad (Author)")
    _run("add", str(code), "--lines", "4", "--as", "Caleb", "first")
    root = capsys.readouterr().out.strip()
    real_locked = file.locked
    written_late = []

    @contextlib.contextmanager
    def a_lemon_replies_first(path, **kwargs):
        if not written_late:  # the lemon's reply, which takes the lock before the strip
            written_late.append(True)
            _run("reply", str(code), "--re", root, "--self", "second")
        with real_locked(path, **kwargs):
            yield

    monkeypatch.setattr(file, "locked", a_lemon_replies_first)
    capsys.readouterr()

    _run("strip", str(code))

    assert "marj:" not in code.read_text() and _unread(code) == []


def test_a_comment_written_while_kint_is_unreachable_still_succeeds(
    code, monkeypatch, capsys
) -> None:
    """Failing after the write would have a lemon that retries write the comment twice."""
    from marj.comments import notifications

    def unreachable(*args, **kwargs):
        raise OSError("unable to open database file")

    monkeypatch.setattr(notifications, "observe", unreachable)
    monkeypatch.setenv("FAKE_SIGNATURE", "HillyHad (Author)")

    status = _run("add", str(code), "--lines", "4", "--self", "why?")

    assert status == 0 and "kint wasn't told" in capsys.readouterr().err


def test_a_comment_written_while_kint_s_store_is_broken_still_succeeds(code, capsys) -> None:
    from ..conftest import break_kint

    break_kint()

    status = _run("add", str(code), "--lines", "4", "--as", "Sam", "why?")

    assert status == 0 and "why?" in code.read_text()
    assert "kint wasn't told" in capsys.readouterr().err


@pytest.fixture
def _relay_listed(monkeypatch, tmp_path) -> None:
    settings = tmp_path / "relay.toml"
    settings.write_text('[identity]\nprefer = ["relay", "config", "system"]\n')
    monkeypatch.setenv("MARJ_CONFIG", str(settings))
    sam = {"id": "u9", "name": "Sam Lee", "handle": "sam", "email": "sam@example.com"}
    identity.remember_everyone("relay", [sam])


@pytest.mark.usefixtures("_relay_listed")
def test_a_lemon_s_add_and_reply_mention_whom_their_handles_name(code, capsys) -> None:
    _run("add", str(code), "--lines", "4", "--as", "HillyHad (Author)", "@sam why?")
    root = capsys.readouterr().out.strip()

    status = _run("reply", str(code), "--re", root, "--as", "HillyHad (Author)", "@Sam and @pat?")

    said = capsys.readouterr()
    text = code.read_bytes().decode()
    doc = parse.parse(text, "python")
    sam = model.IdentityKey("relay", "u9")
    assert [c.mentions for c in doc.comments] == [{"sam": sam}, {"Sam": sam}]
    assert [(i.key, i.name, i.email) for i in doc.identities] == [(sam, "Sam Lee", None)]
    assert status == 0 and said.out.strip() == doc.comments[1].id
    assert said.err == "@pat mentions nobody: marj knows no one by that handle\n"


@pytest.mark.usefixtures("_relay_listed")
def test_a_refused_comment_says_nothing_of_its_mentions(code, capsys) -> None:
    status = _run("reply", str(code), "--re", "Gone", "--as", "HillyHad (Author)", "@pat?")

    assert status == 2
    assert "@pat" not in capsys.readouterr().err


@pytest.mark.usefixtures("_relay_listed")
@pytest.mark.parametrize("answers_mentions", [True, False], ids=["this marj", "an older marj"])
def test_a_lemon_is_told_when_an_older_editor_server_wrote_no_mentions(
    code, monkeypatch, capsys, answers_mentions
) -> None:
    server = registry.Record(1, "", (), location.Location(front_end="plain"), 0.0)
    monkeypatch.setattr(cli, "_open_buffers", lambda _: [cli._Buffer(server, "", "unsaved")])
    requests = []

    def request(_: registry.Record, asked: dict[str, ty.Any]) -> dict[str, ty.Any]:
        requests.append(asked)
        answer = {"open": True, "state": "unsaved", "result": "k7q"}
        return answer | {"mentions": True} if answers_mentions else answer

    monkeypatch.setattr(registry, "request", request)

    status = _run("add", str(code), "--lines", "4", "--as", "HillyHad (Author)", "@sam why?")

    said = capsys.readouterr()
    assert (status, said.out) == (0, "k7q\n")
    assert requests[0]["mentions"] == {"sam": {"key": "relay:u9", "name": "Sam Lee"}}
    assert ("@sam isn't mentioned" in said.err) is not answers_mentions
