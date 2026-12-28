import json
import os
import pathlib


def record(**fields: str) -> str:
    return json.dumps(fields)


def note(
    *records: str, text: str = "# Plan\n\nScale <!--[marj:k7q]-->the flour<!--[/marj:k7q]-->.\n"
) -> str:
    """A note whose thread `k7q` is anchored on line 3, with *records* in its threads section."""
    return f"{text}\n<!-- [marj:threads]\n" + "\n".join(records) + "\n-->\n"


CALEBS_ROOT = record(id="k7q", author="Caleb", at="2026-12-16T10:00:00Z", body="grams?\nor cups")


def peters_reply(reply_id: str, *, re: str = "k7q", at: str = "2026-12-16T10:01:00Z") -> str:
    return record(id=reply_id, re=re, author="Peter", at=at, body="yes")


def unread_file() -> str:
    return (pathlib.Path(os.environ["MARJ_STATE_DIR"]) / "kint" / "unread.md").read_text()
