"""The login name on this machine, which is always known. It has no key."""

import getpass

from ..identity import Identity


def who_am_i(_: None = None, /) -> Identity:
    return Identity(getpass.getuser())
