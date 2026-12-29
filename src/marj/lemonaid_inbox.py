"""`marj lemonaid-inbox show|clear <path>`: lemonaid's inbox rows for a file's unread comments,
one under each lemon that wrote some, and one under no lemon for everyone else's. kint runs it
as a delivery (docs/marj.md, Notifications), with the file's unread messages on stdin, each
with the line the unread file shows for it.

    [[notifications.deliveries]]
    name = "lemonaid"
    show = "marj lemonaid-inbox show {path}"
    clear = "marj lemonaid-inbox clear {path}"

A row is shown again only when its own messages change, so a row the reader dismissed stays
dismissed while another lemon's changes. lemonaid lists only unread rows, so it can't say what
was dismissed: a state file in marj's state directory (`lemonaid-inbox.json`) keeps, for each
file and row, the keys last shown, and each lemon's channel once found, so a lemon that ends
keeps its row. It has no lock of its own: kint runs one delivery command at a time.
`marj editor open --lemon <channel>` reads it to open at the newest comment that lemon's row
showed.
"""

import argparse
import datetime as dt
import json
import os
import pathlib
import sys
import tempfile
import typing as ty
from collections import abc, defaultdict

import kint
from kint import delivery
from kint.delivery import unread_file
from kint.message import written_at

from . import host, identity
from .comments import messages, model

_PREFIX: ty.Final = "marj:"
_EARLIEST: ty.Final = dt.datetime.min.replace(tzinfo=dt.UTC)


class State(ty.NamedTuple):
    shown: dict[str, dict[str, list[str]]]  # {path: {row channel: keys last shown}}
    channels: dict[str, str]  # {Lemon-ID: channel}, each lemon's once found


_NOTHING_YET: ty.Final = State({}, {})


def row_channel(path: pathlib.Path, lemon: str = "") -> str:
    """The row for the comments *lemon* (its channel, "" for none) wrote in *path*. A lemon's
    channel has no `|` and a path starts with `/`, so no two rows share one; the row under no
    lemon is kint's own `{channel}`."""
    return f"{_PREFIX}{lemon}|{path}"


class Row(ty.NamedTuple):
    channel: str
    under: str  # the lemon's channel, or "" for none
    keys: frozenset[str]
    summary: str
    title: str


class Plan(ty.NamedTuple):
    to_show: list[Row]
    to_clear: list[str]  # row channels


def rows(
    path: pathlib.Path,
    unread: abc.Sequence[delivery.Entry],
    channel_by_lemon_id: abc.Mapping[str, str],
) -> list[Row]:
    """The rows for *unread*, what kint lists unread in *path*: one under each lemon whose
    channel is known (*channel_by_lemon_id*) that wrote some, and one under no lemon for the
    rest, a comment signed by name alone included. A row's summary is what its newest message
    says."""
    by_under: dict[str, list[delivery.Entry]] = defaultdict(list)
    for entry in unread:
        by_under[_under(entry["message"], channel_by_lemon_id)].append(entry)
    name = unread_file.one_line(path.name)
    return [
        Row(
            channel=row_channel(path, under),
            under=under,
            keys=frozenset(entry["message"]["key"] for entry in its),
            summary=max(its, key=_written)["said"],
            title=f"↳ 💬 {name} · {len(its)} unread",
        )
        for under, its in by_under.items()
    ]


def plan(last_shown: abc.Mapping[str, abc.Collection[str]], now: abc.Sequence[Row]) -> Plan:
    """Show each row whose keys differ from what it last showed, and clear each row shown
    before that has none now."""
    now_channels = {row.channel for row in now}
    return Plan(
        to_show=[
            row
            for row in now
            if (last := last_shown.get(row.channel)) is None or frozenset(last) != row.keys
        ],
        to_clear=[channel for channel in last_shown if channel not in now_channels],
    )


def newest_shown(path: pathlib.Path, lemon: str, doc: model.Document) -> str | None:
    """The id of the comment to open at for *lemon*'s row of *path*: the newest *doc* holds of
    what the row last showed, or the comment a resolution there resolves."""
    keys = set(_load().shown.get(str(path), {}).get(row_channel(path, lemon), []))
    written = [
        *((c.at, c.id) for c in doc.comments if messages.key(c.id, c.at) in keys),
        *((r.at, r.resolves) for r in doc.resolutions if messages.resolution_key(r) in keys),
    ]
    newest = max(written, key=lambda each: model.instant(each[0]) or _EARLIEST, default=None)
    return newest[1] if newest is not None else None


def _under(message: kint.Message, channel_by_lemon_id: abc.Mapping[str, str]) -> str:
    source, _, lemon_id = message["author"].get("identity", "").partition(":")
    if source != identity.LEMONS:
        return ""
    return channel_by_lemon_id.get(lemon_id, "")


def _written(entry: delivery.Entry) -> dt.datetime:
    return written_at(entry["message"]) or _EARLIEST


def _state_path() -> pathlib.Path:
    state = os.environ.get("MARJ_STATE_DIR") or "~/.local/state/marj"
    return pathlib.Path(state).expanduser() / "lemonaid-inbox.json"


def _load() -> State:
    """What each row last showed, and the lemons' channels. A state file that can't be read as
    one is taken as empty, so every row is shown again rather than none ever again."""
    try:
        loaded = json.loads(_state_path().read_bytes())
    except FileNotFoundError:
        return _NOTHING_YET
    except ValueError as error:
        print(
            f"marj: {_state_path()} isn't what marj wrote; starting over: {error}", file=sys.stderr
        )
        return _NOTHING_YET
    if not isinstance(loaded, dict):
        return _NOTHING_YET
    shown, channels = loaded.get("shown"), loaded.get("channels")
    return State(
        shown={
            path: {
                channel: [key for key in keys if isinstance(key, str)]
                for channel, keys in by_row.items()
                if isinstance(channel, str) and isinstance(keys, list)
            }
            for path, by_row in (shown.items() if isinstance(shown, dict) else ())
            if isinstance(path, str) and isinstance(by_row, dict)
        },
        channels={
            lemon_id: channel
            for lemon_id, channel in (channels.items() if isinstance(channels, dict) else ())
            if isinstance(lemon_id, str) and isinstance(channel, str)
        },
    )


def _save(state: State) -> None:
    """Written whole or not at all."""
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".lemonaid-inbox.", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(state._asdict(), out)
        os.replace(temp, path)
    except BaseException:
        pathlib.Path(temp).unlink(missing_ok=True)
        raise


def _channels(remembered: abc.Mapping[str, str]) -> dict[str, str] | None:
    """Each lemon's channel: those running now, as lemonaid lists them, over those *remembered*,
    so a lemon that has ended keeps its row. With a lemonaid too old to list them, the
    remembered ones. None when lemonaid can't say, so the rows wait for the next time rather
    than moving under no lemon."""
    try:
        running = host.lemon_channels()
    except host.TooOld as error:
        print(f"marj: {error}; lemons' comments go in the row under no lemon", file=sys.stderr)
        return dict(remembered)
    except host.Unavailable as error:
        print(f"couldn't find the lemons' channels: {error}", file=sys.stderr)
        return None
    return {**remembered, **running}


def _bring_in_line(
    path: pathlib.Path, loaded: State, channels: dict[str, str], now: abc.Sequence[Row]
) -> int:
    """Carry out the plan for *path*, from the state as *loaded*, recording each row as it is
    shown or cleared, so a run stopped partway keeps what it did, and *channels*, the lemons'
    channels to remember; 1 when a row couldn't be shown or cleared, or lemonaid
    couldn't say which rows are showing, so kint runs the command again."""
    try:
        last_shown = _last_shown(path, loaded)
    except host.Unavailable as error:
        print(f"couldn't list the inbox's rows: {error}", file=sys.stderr)
        return 1
    to_do = plan(last_shown, now)
    metadata = json.dumps({"opener": "editor", "path": str(path), "open_uri": path.as_uri()})
    kept = dict(last_shown)
    failed = False

    def now_state() -> State:
        shown = {other: by_row for other, by_row in loaded.shown.items() if other != str(path)}
        if kept:
            shown[str(path)] = dict(kept)
        return State(shown, channels)

    def record() -> None:
        _save(now_state())

    for channel in to_do.to_clear:
        try:
            host.read_row(channel)
        except host.Unavailable as error:
            print(f"couldn't clear {channel}: {error}", file=sys.stderr)
            failed = True
            continue
        del kept[channel]
        record()
    for row in to_do.to_show:
        try:
            host.show_row(row.channel, row.summary, row.title, row.under, metadata)
        except host.Unavailable as error:
            print(f"couldn't show {row.channel}: {error}", file=sys.stderr)
            failed = True
            continue
        kept[row.channel] = sorted(row.keys)
        record()
    if now_state() != loaded:  # channels found, or rows recovered, with nothing else done
        record()
    return 1 if failed else 0


def _last_shown(path: pathlib.Path, state: State) -> dict[str, list[str]]:
    """What each row of *path* last showed. With no record of *path*, as after the state file
    was lost, the rows lemonaid shows unread for it, as having shown nothing, so each is
    shown again or cleared."""
    recorded = state.shown.get(str(path))
    if recorded is not None:
        return recorded
    return {channel: [] for channel in rows_of(path, host.unread_rows())}


def rows_of(path: pathlib.Path, channels: abc.Iterable[str]) -> list[str]:
    """Those of *channels* that are rows of *path*, under a lemon or none."""
    suffix = f"|{path}"
    return [
        channel
        for channel in channels
        if channel.startswith(_PREFIX)
        and channel.endswith(suffix)
        and "|" not in channel[len(_PREFIX) : -len(suffix)]
    ]


def _show(a: argparse.Namespace) -> int:
    path = a.path.resolve()
    unread: list[delivery.Entry] = json.load(sys.stdin)
    state = _load()
    channels = _channels(state.channels)
    if channels is None:
        return 1
    found = rows(path, unread, channels)
    return _bring_in_line(path, state, _remembered(state.channels, channels, found), found)


def _remembered(
    remembered: abc.Mapping[str, str], channels: abc.Mapping[str, str], found: abc.Sequence[Row]
) -> dict[str, str]:
    """*remembered*, and the channel of each lemon that has a row now."""
    unders = {row.under for row in found if row.under}
    return {
        **remembered,
        **{lemon_id: channel for lemon_id, channel in channels.items() if channel in unders},
    }


def _clear(a: argparse.Namespace) -> int:
    state = _load()
    return _bring_in_line(a.path.resolve(), state, state.channels, [])


def setup_parser(subparsers: argparse._SubParsersAction) -> None:
    ap = subparsers.add_parser(
        "lemonaid-inbox",
        help="show a file's unread comments in lemonaid's inbox, a row under each lemon",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = ap.add_subparsers(dest="lemonaid_inbox_command", required=True)
    show = sub.add_parser("show", help="bring the file's rows in line with the entries on stdin")
    show.add_argument("path", type=pathlib.Path)
    show.set_defaults(func=_show)
    clear = sub.add_parser("clear", help="mark every row of the file read")
    clear.add_argument("path", type=pathlib.Path)
    clear.set_defaults(func=_clear)
