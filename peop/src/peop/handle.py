"""A handle, which somebody types after an `@` to name an identity: `caleb.gregory`. It is made
only of letters and digits, in any script, and `.` `_` `-` `+` `'`, so a reader of text can
find where it ends. It has at least one letter or digit, and doesn't end in a `.`, which may
end a sentence. Its letters' case
doesn't matter, nor whether its apostrophe is straight or curly.
"""

import re
import typing as ty

# The longest run of what a handle may hold, for finding one in text: it may end in more than
# the handle, such as the sentence's `.`.
RUN: ty.Final = re.compile("[\\w.+'\\u2019-]+")


_LETTER_OR_DIGIT: ty.Final = re.compile(r"[^\W_]")


def may_hold_a_handle(run: str) -> bool:
    return _LETTER_OR_DIGIT.search(run) is not None


def is_handle(text: str) -> bool:
    return RUN.fullmatch(text) is not None and may_hold_a_handle(text) and not text.endswith(".")


def folded(handle: str) -> str:
    """*handle* in the one spelling that every way to write it shares, to compare by."""
    return handle.casefold().replace("\u2019", "'")
