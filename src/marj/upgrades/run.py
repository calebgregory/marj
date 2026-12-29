"""Which upgrades run, and before what. Each list names the steps that must have run before
marj opens the thing they guard; a new upgrade adds its step to the list it belongs to, and
deleting an upgrade removes its step here."""

import pathlib
import typing as ty
from collections import abc

import kint
from kint import delivery

from ..comments import model
from . import core, v0_6_0_unread_db_to_kint


class KintLink(ty.NamedTuple):
    """What marj's link to kint (`comments.notifications`) lends the upgrades that run before
    kint opens: its parts that open kint without passing the gate."""

    kint_dir: pathlib.Path  # kint's state, in marj's state directory
    open_store: abc.Callable[[], kint.LocalStore]
    reader: abc.Callable[[], kint.Reader]
    configs: abc.Callable[[], tuple[delivery.Delivery, ...]]
    report: abc.Callable[[pathlib.Path, str, model.Document], object]


def before_kint_opens(link: KintLink) -> None:
    """Run the upgrades kint's state needs, which raise `core.NotYetUpgraded` until they
    succeed, so kint stays closed meanwhile."""
    core.run_pending(
        link.kint_dir.parent,
        [
            v0_6_0_unread_db_to_kint.step(
                link.kint_dir,
                lambda: v0_6_0_unread_db_to_kint.Kint(
                    link.open_store(), link.reader(), link.configs()
                ),
                link.report,
            ),
        ],
    )
