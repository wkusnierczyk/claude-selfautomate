#!/usr/bin/env python3
"""Command line of the selfautomate core."""
import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import auto, draft, ingest, library, match, predict, replay, snapshot, upkeep, verify  # noqa: E402, after the path above
from core.store import NewerStore, data_dir  # noqa: E402


def version():
    manifest = ROOT / ".claude-plugin" / "plugin.json"
    return json.loads(manifest.read_text(encoding="utf-8"))["version"]  # aloud, where `config.version` says "?"


def build_parser():
    parser = argparse.ArgumentParser(prog="selfautomate", description=__doc__)
    parser.add_argument("--version", action="version", version=version())
    sub = parser.add_subparsers(dest="verb", metavar="<verb>")
    for module in (replay, ingest, draft, library, snapshot, match, predict, auto, verify, upkeep):
        module.add_arguments(sub)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.verb:
        parser.print_help()
        return 2
    try:
        return args.run(args) or 0
    except Exception as e:  # noqa: BLE001, whatever it is, it is written down and said in one line
        ingest.log_failure(e, args.verb)
        print(f"selfautomate {args.verb} failed: {in_words(e)}", file=sys.stderr)
        return 1


def in_words(error):
    """One line for the person. Never the error's own text, which could quote a prompt, unless it is one of ours."""
    if isinstance(error, NewerStore):
        return str(error)
    if isinstance(error, sqlite3.OperationalError) and "locked" in str(error):
        return "the store is in use by another session. Try again."
    if isinstance(error, sqlite3.DatabaseError):
        return f"the store in {data_dir()} cannot be read ({type(error).__name__}). Move store.sqlite3 away to start anew."
    return f"{type(error).__name__}. errors.log in {data_dir()} says where."


if __name__ == "__main__":
    sys.exit(main())
