"""The login name on this machine, which is always known. It has no key."""

import getpass

from ..identity import Identity


def who_am_i(_: None = None, /) -> Identity:
    return Identity(getpass.getuser())


def list_identities(_: None = None, /) -> list[Identity]:
    return [who_am_i()]
