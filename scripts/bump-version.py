#!/usr/bin/env python3
"""Synchronize the release version in the skill and Python package."""

import argparse
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
NUMBER = r"(?:0|[1-9][0-9]*)"
VERSION = rf"{NUMBER}\.{NUMBER}\.{NUMBER}"
VERSION_FIELDS = (("SKILL.md", "  version: "), ("pyproject.toml", "version = "))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", help="Release version in X.Y.Z form")
    parser.add_argument("--check", action="store_true", help="Verify without writing")
    args = parser.parse_args()
    if not re.fullmatch(VERSION, args.version):
        parser.error("expected a numeric X.Y.Z version without a v prefix or leading zeros")

    edits = []
    for name, prefix in VERSION_FIELDS:
        path = ROOT / name
        original = path.read_text(encoding="utf-8")
        field = rf'^{re.escape(prefix)}"(?P<version>{VERSION})"$'
        matches = list(re.finditer(field, original, re.MULTILINE))
        if len(matches) != 1:
            parser.error(f"expected one release version in {name}")
        match = matches[0]
        if match["version"] != args.version:
            if args.check:
                parser.error(f'{name} declares {match["version"]}, expected {args.version}')
            start, end = match.span("version")
            edits.append((path, original[:start] + args.version + original[end:]))

    for path, updated in edits:
        path.write_text(updated, encoding="utf-8")
    print(f"Skill and package version: {args.version}")


if __name__ == "__main__":
    main()
