#!/usr/bin/env python3
"""Command line of the selfautomate core."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import auto, draft, ingest, library, match, predict, replay, snapshot, upkeep, verify  # noqa: E402, after the path above


def version():
    manifest = ROOT / ".claude-plugin" / "plugin.json"
    return json.loads(manifest.read_text(encoding="utf-8"))["version"]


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
    return args.run(args) or 0


if __name__ == "__main__":
    sys.exit(main())
