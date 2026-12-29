"""`marj`: review comments kept in the files they are about.

marj comments …        read and write a file's comment threads
marj migrate <paths>   rewrite files an earlier marj or pith wrote in today's markers and ids
marj lsp               the language server an editor starts
marj editor …          open a file or show a message in that editor
marj doc-plugin        lemonaid's document plugin, which lemonaid starts
marj lemonaid-inbox …  show a file's unread comments in lemonaid's inbox, under each lemon
marj skills-dir        the directory of marj's skills, for lemonaid's [[skills.sources]]
"""

import argparse
import pathlib
import typing as ty

from . import doc_plugin, lemonaid_inbox
from .comments import cli as comments_cli
from .lsp import cli as lsp_cli

_SKILLS: ty.Final = pathlib.Path(__file__).parent / "skills"


def _doc_plugin(_: argparse.Namespace) -> int:
    return doc_plugin.main()


def _skills_dir(_: argparse.Namespace) -> int:
    print(_SKILLS)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="marj", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    comments_cli.setup_parser(subparsers)
    comments_cli.setup_migrate_parser(subparsers)
    lsp_cli.setup_parser(subparsers)
    lemonaid_inbox.setup_parser(subparsers)
    subparsers.add_parser(
        "doc-plugin", help="serve lemonaid's document plugin protocol"
    ).set_defaults(func=_doc_plugin)
    subparsers.add_parser("skills-dir", help="print the directory of marj's skills").set_defaults(
        func=_skills_dir
    )
    args = parser.parse_args(argv)
    return args.func(args) or 0
