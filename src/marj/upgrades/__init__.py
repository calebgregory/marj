"""One-time upgrades: each moves people from an older marj's state to a newer one's, once, and
can be deleted once everyone has upgraded. Each is a module named for the version it upgrades
to, so they sort in release order, and gives a `Step` that `run_pending` runs (`core`).
"""

from . import run
from .core import NotYetUpgraded, Step, last_upgraded_to, pending, run_pending

__all__ = ["NotYetUpgraded", "Step", "last_upgraded_to", "pending", "run", "run_pending"]
