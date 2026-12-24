"""A stand-in for the lemonaid inbox commands kint runs. Its rows are a JSON file,
`FAKE_LEMONAID_STATE`, by channel; with `FAKE_INBOX_DOWN` set, every command fails, and with
`FAKE_INBOX_GET_DOWN` set, `inbox get` does."""

import argparse
import json
import os
import pathlib
import sys


def _rows() -> dict:
    path = pathlib.Path(os.environ["FAKE_LEMONAID_STATE"])
    return json.loads(path.read_text()) if path.exists() else {}


def _save(rows: dict) -> None:
    pathlib.Path(os.environ["FAKE_LEMONAID_STATE"]).write_text(json.dumps(rows))


def main() -> int:
    if os.environ.get("FAKE_INBOX_DOWN"):
        print("lemonaid: the inbox is down", file=sys.stderr)
        return 1
    args = sys.argv[1:]
    rows = _rows()
    if args[:2] == ["inbox", "add"]:
        parser = argparse.ArgumentParser()
        parser.add_argument("channel")
        parser.add_argument("message")
        parser.add_argument("-n")
        parser.add_argument("--under")
        parser.add_argument("--hide-when-read", action="store_true")
        parser.add_argument("--metadata")
        a = parser.parse_args(args[2:])
        row_id = rows.get(a.channel, {}).get("id") or len(rows) + 1
        rows[a.channel] = {
            "id": row_id,
            "status": "unread",
            "name": a.n,
            "message": a.message,
            "metadata": {**json.loads(a.metadata), "under": a.under},
        }
        _save(rows)
        print(f"Added notification {row_id}")
        return 0
    if args[:2] == ["inbox", "get"] and os.environ.get("FAKE_INBOX_GET_DOWN"):
        print("lemonaid: can't read the inbox", file=sys.stderr)
        return 1
    if args[:2] == ["inbox", "get"]:
        found = next((row for row in rows.values() if row["id"] == int(args[2])), {})
        print(json.dumps(found))
        return 0
    if args[:2] == ["inbox", "read"]:
        channel = args[args.index("--channel") + 1]
        if channel not in rows:
            print(f"No notification on {channel}", file=sys.stderr)
            return 1
        rows[channel]["status"] = "read"
        _save(rows)
        return 0
    print(f"fake lemonaid: unknown command {args}", file=sys.stderr)
    return 2


sys.exit(main())
