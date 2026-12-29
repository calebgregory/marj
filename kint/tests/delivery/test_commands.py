import os
import pathlib
import time

import pytest

from kint.delivery import commands


def test_a_template_is_split_into_words_before_values_go_in() -> None:
    result = commands.from_templates("notify", "notify-send {title} '{summary} now'", "true")

    assert result == commands.Commands(
        "notify", ("notify-send", "{title}", "{summary} now"), ("true",)
    )


def test_a_value_is_one_word_however_it_reads() -> None:
    words = commands.from_templates("x", "echo {summary} {title}").show
    values = {"summary": "$(touch /tmp/pwned); {title} 'quote", "title": "t"}

    result = commands.fill(words, values)

    assert result == ["echo", "$(touch /tmp/pwned); {title} 'quote", "t"]


@pytest.mark.parametrize(
    ("show", "complaint"),
    [
        ("echo {nope}", "names nope"),
        ("echo 'unclosed", "No closing quotation"),
        ("", "can't be empty"),
        ("{summary}", "program to run can't be a value"),
        ("/bin/{title} x", "program to run can't be a value"),
    ],
)
def test_a_template_that_can_t_run_is_refused(show: str, complaint: str) -> None:
    with pytest.raises(ValueError, match=complaint):
        commands.from_templates("x", show)


def test_a_command_that_fails_says_why() -> None:
    with pytest.raises(commands.Failed, match="it broke"):
        commands.run(["sh", "-c", "echo it broke >&2; exit 3"], "", timeout=5, holding=0)


def test_a_command_s_output_is_ignored_and_its_errors_read_whatever_their_bytes() -> None:
    with pytest.raises(commands.Failed, match="bad \ufffd byte"):
        commands.run(
            ["sh", "-c", "printf '\\377'; printf 'bad \\377 byte' >&2; exit 1"],
            "", timeout=5, holding=0,
        )  # fmt: skip


def test_a_command_that_can_t_start_fails() -> None:
    with pytest.raises(commands.Failed, match="no-such-command"):
        commands.run(["/no-such-command"], "", timeout=5, holding=0)


def test_a_command_past_its_time_is_stopped_with_what_it_started(tmp_path: pathlib.Path) -> None:
    pid_file = tmp_path / "pid"
    script = f"sleep 30 & echo $! > {pid_file}; wait"
    started = time.monotonic()

    with pytest.raises(commands.Failed, match="ran past"):
        commands.run(["sh", "-c", script], "", timeout=0.5, holding=0)

    assert time.monotonic() - started < 5
    assert _is_gone_within(int(pid_file.read_text()), seconds=5)


def _is_gone_within(pid: int, *, seconds: float) -> bool:
    """Whether process *pid* is gone within *seconds*: a killed process whose parent has gone
    too lingers until the system reaps it."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False
