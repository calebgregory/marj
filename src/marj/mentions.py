"""Whom a new comment mentions: the `@handle`s in its body, matched against the people the
file's identity sources know (`identity.sources_for`), so a file mentions people from
`relay` only where its folder lists `relay`.

A handle that names nobody, or two people, stays plain text, and we say so, since its writer
would otherwise think somebody was told. Where the file's sources know only the user (`config`
and `system`), as by default, we say so only of a handle that would name somebody elsewhere:
an `@dataclass` in a comment on code isn't a try at naming anyone.
"""

import pathlib
import re
import typing as ty
from collections import abc

import peop
from peop import handle

from . import config, identity
from .comments.kinds import markdown

# An `@` straight after a character a handle can hold may be an email address's
# (`foo_@sam.lee`), and a backslash before it makes it plain text in Markdown.
_AT: ty.Final = re.compile("(?<![\\w.+'\\u2019@\\\\-])@")
# The lookbehind keeps a long word from being tried again from each of its letters.
_URL: ty.Final = re.compile(r"(?<![a-z0-9+.-])[a-z][a-z0-9+.-]*://[^\s<>]*", re.IGNORECASE)
# After these a run may end in more than the handle: `ask @sam.`, `@sam's draft`.
_ENDINGS: ty.Final = ".-'\u2019"
_POSSESSIVE: ty.Final = re.compile("['\u2019]s\\Z", re.IGNORECASE)


class Mentions(ty.NamedTuple):
    by_handle: dict[str, peop.Identity]  # whom each handle, as the body spells it, names
    unmatched: list[str]  # what to tell the writer of the handles that name nobody


NOBODY: ty.Final = Mentions({}, [])


def mentions_in(
    body: str, settings: config.Config, path: pathlib.Path | None, *, by_lemon: bool
) -> Mentions:
    """Whom *body*, a comment for the file at *path*, mentions. A lemon's comment mentions
    nobody when `[mentions] by_lemons` is off."""
    runs = _runs(body)
    if not runs:
        return NOBODY
    people = _people_in(identity.sources_for(settings, path))
    everyone: _People | None = None  # whom every source given knows, once a run needs it
    may_mention_people = bool({*config.identity_prefer_for(settings, path)} - {"config", "system"})
    by_handle: dict[str, peop.Identity] = {}
    unmatched: dict[str, str] = {}  # what to say of each, by its folded handle, so once
    for run in runs:
        written, found = _first_match(people, run)
        folded = handle.folded(written)
        if len(found) == 1 and by_lemon and not settings.mentions_by_lemons:
            unmatched[folded] = f"@{written} isn't mentioned: [mentions] by_lemons is off"
        elif len(found) == 1:
            if folded not in {handle.folded(each) for each in by_handle}:
                by_handle[written] = found[0]
        elif found:
            names = " and ".join(_described(each) for each in found)
            unmatched[folded] = f"@{written} mentions nobody, since it could be {names}"
        elif may_mention_people:
            unmatched[folded] = f"@{written} mentions nobody: marj knows no one by that handle"
        else:
            everyone = everyone or _people_in(identity.every_source_given())
            elsewhere, known = _first_match(everyone, run)
            if known and known[0].key is not None:
                unmatched[folded] = (
                    f"@{elsewhere} mentions nobody here: [identity] in marj's config doesn't"
                    f" list {known[0].key.source} for this file"
                )
    return Mentions(by_handle, list(unmatched.values()))


class _People(ty.NamedTuple):
    by_handle: dict[str, list[peop.Identity]]
    most_endings: int  # the most characters of `_ENDINGS` any of their handles ends in


def _people_in(sources: list[peop.Source[ty.Any]]) -> _People:
    by_handle = peop.by_handle(sources)
    return _People(by_handle, max((_endings(each) for each in by_handle), default=0))


def _first_match(people: _People, run: str) -> tuple[str, list[peop.Identity]]:
    """The handle at the start of *run* that names anyone in *people*, and whom; else the
    shortest it may be, and nobody. We never guess a shorter one than `_yield_spellings`
    gives, since a wrong guess tells the wrong person."""
    spelling = run
    for spelling in _yield_spellings(run, people.most_endings):
        if found := people.by_handle.get(handle.folded(spelling)):
            return spelling, found
    return spelling, []


def _endings(run: str) -> int:
    return len(run) - len(run.rstrip(_ENDINGS))


def _yield_spellings(run: str, most_endings: int) -> abc.Iterator[str]:
    """What *run* may name: all of it, then less each ending that prose may have added, one
    at a time, then less a possessive `'s`. We pass over spellings that end in more of them
    than *most_endings*, which nobody's handle does."""
    shortest = len(run) - _endings(run)
    for length in range(min(len(run), shortest + most_endings), shortest - 1, -1):
        yield run[:length]
    if _POSSESSIVE.search(run, 0, shortest):
        yield run[: shortest - 2]


def _described(identity: peop.Identity) -> str:
    return f"{identity.name} ({identity.email})" if identity.email else identity.name


def _runs(body: str) -> list[str]:
    """The longest run of a handle's characters, each once, after an `@` in the prose of *body*
    (`markdown.prose`) that may start a mention: not in an email address, a path, a URL or a
    package's name (`@sam/node`). `@sam/@pat` names two people."""
    if "@" not in body:
        return []
    prose = _URL.sub(" ", markdown.prose(body))
    found: list[str] = []
    end_of_last = None
    for at in _AT.finditer(prose):
        run = handle.RUN.match(prose, at.end())
        if run is None or not handle.may_hold_a_handle(run.group()):
            continue
        joined_to_last = end_of_last == at.start() - 1
        in_a_path = prose.endswith("/", 0, at.start()) and not joined_to_last
        names_a_package = prose.startswith("/", run.end()) and not prose.startswith("/@", run.end())
        if in_a_path or names_a_package:
            continue
        end_of_last = run.end()
        found.append(run.group())
    return list(dict.fromkeys(found))
