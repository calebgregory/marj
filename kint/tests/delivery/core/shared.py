import pathlib

from kint.delivery import core

from ...shared import message


def listed(document_key: str, *comment_ids: str) -> core._Listed:
    """*document_key*, at a path of the same name, with an unread message for each id."""
    return core._Listed(
        document_key,
        pathlib.Path(f"/notes/{document_key}"),
        [
            core._Unread(message=message(comment_id=each), link=None, about=None)
            for each in comment_ids
        ],
    )


def keys(document: core._Listed) -> frozenset[str]:
    return frozenset(u["message"]["key"] for u in document.unread)
