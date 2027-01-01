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
import secrets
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
_MOST_OFFERED: ty.Final = 50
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
    """Each run of a handle's characters in *body* that may be a mention, once."""
    if "@" not in body:
        return []
    return list(dict.fromkeys(run.group() for run in _yield_runs(_prose_to_search(body))))


def _prose_to_search(body: str) -> str:
    return _URL.sub(" ", markdown.prose(body))


def _yield_runs(prose: str) -> abc.Iterator[re.Match[str]]:
    """The longest run of a handle's characters after each `@` in *prose* (`markdown.prose`)
    that may start a mention: not in an email address, a path, a URL or a package's name
    (`@sam/node`). `@sam/@pat` names two people."""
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
        yield run


class Offered(ty.NamedTuple):
    handle: str
    name: str
    shared: bool  # by two people, so it mentions neither


class Offer(ty.NamedTuple):
    typed: str  # what the writer typed of the handle, which the one they pick replaces
    people: list[Offered]


NO_OFFER: ty.Final = Offer("", [])


def offer(before: str, after: str, settings: config.Config, path: pathlib.Path | None) -> Offer:
    """Whom to offer the writer of a comment for the file at *path*, with *before* and *after*
    on either side of their cursor: the people whose handle, or a word of it or of their name,
    starts with what they typed after the `@`, and whom `mentions_in` would find once that
    handle is in its place. Nobody before they type a letter or a digit."""
    if (around := _run_around_cursor(before, after)) is None:
        return NO_OFFER
    typed, rest = around
    # an `o&#39;b` reads as the handle `o'b`, but a pick couldn't replace it by its length
    if not handle.may_hold_a_handle(typed) or not before.endswith(f"@{typed}"):
        return NO_OFFER
    start = handle.folded(typed)
    people = _people_in(identity.sources_for(settings, path))

    def still_named(folded: str) -> bool:
        """Whether this handle, with the *rest* after it, still names who has it."""
        return handle.folded(_first_match(people, folded + rest)[0]) == folded

    matching = [
        ((folded != start, not folded.startswith(start), each.name.casefold(), folded), each)
        for folded, named in people.by_handle.items()
        for each in named
        if folded.startswith(start) or _a_word_starts_with(start, folded, each.name)
    ]
    offered = [
        Offered(each.handle or folded, each.name, shared=len(people.by_handle[folded]) > 1)
        for (*_, folded), each in sorted(matching, key=lambda found: found[0])
        if still_named(folded)
    ]
    return Offer(typed, offered[:_MOST_OFFERED])


def _run_around_cursor(before: str, after: str) -> tuple[str, str] | None:
    """What stands before and after the cursor of the run it is in, when that run may be a
    mention. We mark the cursor with a word, which every rule for a run reads as part of it:
    a random one, so nothing in the comment spells it, not even in character references."""
    if "@" not in before:
        return None
    mark = f"cursor{secrets.token_hex(16)}"
    for run in _yield_runs(_prose_to_search(f"{before}{mark}{after}")):
        typed, found, rest = run.group().partition(mark)
        if found:
            return typed, rest
    return None


def _a_word_starts_with(start: str, folded_handle: str, name: str) -> bool:
    words = [*re.split(r"[._+-]", folded_handle), *handle.folded(name).split()]
    return any(word.startswith(start) for word in words)
