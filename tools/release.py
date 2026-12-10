#!/usr/bin/env python3
"""Checks and packs a release.

  release.py check <tag>      the tag, the manifest's version and the release notes agree
  release.py pack [<folder>]  writes selfautomate-<version>.zip, the plugin without its tests and tools
"""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHIPPED = [".claude-plugin", "core", "hooks", "skills", "types", "docs", "README.md", "DESIGN.md", "LICENSE"]
NOT_SHIPPED = [":(exclude)hooks/*.test.ts", ":(exclude)hooks/*.test.tsx", ":(exclude)hooks/testkit.ts"]


def version(root=ROOT):
    return json.loads((root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]


def problems(tag, root=ROOT):
    """What stops this tag from being released, as a list of sentences."""
    found = []
    if not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
        return [f"{tag} is not v<major>.<minor>.<patch>"]
    if tag[1:] != version(root):
        found.append(f"the tag says {tag[1:]}, .claude-plugin/plugin.json says {version(root)}")
    notes = root / "release-notes" / f"{tag[1:]}.md"
    if not notes.is_file():
        found.append(f"{notes.relative_to(root)} is missing")
    elif not notes.read_text(encoding="utf-8").strip():
        found.append(f"{notes.relative_to(root)} is empty")
    return found


def pack(folder, root=ROOT):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"selfautomate-{version(root)}.zip"
    tracked = subprocess.run(["git", "ls-files", "--", *SHIPPED], cwd=root, check=True, capture_output=True, text=True).stdout
    tops = [p for p in SHIPPED if any(f == p or f.startswith(p + "/") for f in tracked.splitlines())]
    subprocess.run(["git", "archive", "--format=zip", "--prefix=selfautomate/", "-o", str(out.resolve()), "HEAD", "--", *tops, *NOT_SHIPPED],
                   cwd=root, check=True)
    return out


def main(argv):
    if len(argv) == 2 and argv[0] == "check":
        found = problems(argv[1])
        for p in found:
            print(f"::error::{p}", file=sys.stderr)
        return 1 if found else 0
    if argv and argv[0] == "pack" and len(argv) <= 2:
        print(pack(argv[1] if len(argv) == 2 else ROOT / "dist"))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
