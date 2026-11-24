"""The app version lives in six files; this keeps them in step.

    python tools/version.py            print the version and fail if the files disagree
    python tools/version.py 0.5.0      set the version in every file

package.json is the reference. Releases are tagged ``v<version>`` and the release workflow refuses a tag that does
not match the files.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEMVER = re.compile(r"\d+\.\d+\.\d+")

# (file, pattern with one group around the version). Each pattern must match exactly once.
PLACES: list[tuple[str, re.Pattern[str]]] = [
    ("package.json", re.compile(r'^  "version": "([^"]+)"', re.M)),
    ("src-tauri/tauri.conf.json", re.compile(r'^  "version": "([^"]+)"', re.M)),
    ("pyproject.toml", re.compile(r'^version = "([^"]+)"', re.M)),
    ("src-tauri/Cargo.toml", re.compile(r'^version = "([^"]+)"', re.M)),
    ("src-tauri/Cargo.lock", re.compile(r'^name = "accounting-intelligence"\r?\nversion = "([^"]+)"', re.M)),
    ("backend/accounting/main.py", re.compile(r'\bversion="([^"]+)"')),
]


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def versions() -> dict[str, str]:
    found = {}
    for relative, pattern in PLACES:
        matches = pattern.findall(_read(relative))
        if len(matches) != 1:
            raise SystemExit(f"{relative}: expected one version, found {len(matches)}")
        found[relative] = matches[0]
    return found


def current() -> str:
    return json.loads(_read("package.json"))["version"]


def set_version(new: str) -> None:
    if not SEMVER.fullmatch(new):
        raise SystemExit(f"not a version: {new!r} (expected MAJOR.MINOR.PATCH)")
    for relative, pattern in PLACES:
        path = ROOT / relative
        text = path.read_bytes().decode("utf-8")
        match = pattern.search(text)
        start, end = match.span(1)
        path.write_bytes((text[:start] + new + text[end:]).encode("utf-8"))


def main(argv: list[str]) -> int:
    if argv:
        set_version(argv[0])
    found = versions()
    distinct = set(found.values())
    if len(distinct) != 1:
        for relative, version in found.items():
            print(f"{version:>10}  {relative}")
        print("versions disagree", file=sys.stderr)
        return 1
    print(distinct.pop())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
