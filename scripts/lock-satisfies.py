#!/usr/bin/env python3
"""Check that a compiled requirements.lock satisfies requirements.txt.

    python3 scripts/lock-satisfies.py [DIR ...]

An image installs ``requirements.lock``, compiled from ``requirements.txt``.
An automated dependency update rewrites only ``requirements.txt``, so its pull
request can pass every check while asking for a version the image never runs:
the lock still pins the older release. This compares each range against the
pin and reports the pair that disagree. It never relocks and diffs the result,
which would go red on every upstream release rather than on a disagreement.

Each DIR defaults to the current directory and must hold both files. Exit 0
when every requirement is satisfied, 1 when a requirement is unsatisfied or a
file cannot be read, and 2 when a DIR lacks one of the files.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

try:
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name
    from packaging.version import InvalidVersion, Version
except ImportError:  # a runner's system python carries pip but not always packaging
    from pip._vendor.packaging.requirements import Requirement
    from pip._vendor.packaging.utils import canonicalize_name
    from pip._vendor.packaging.version import InvalidVersion, Version


def _logical_lines(path: Path):
    """Yield ``(line number, text)`` with backslash continuations joined."""
    with path.open(encoding="utf-8") as stream:
        raw = stream.read().splitlines()

    result = []
    buffer = None
    start = 0
    for number, line in enumerate(raw, 1):
        if buffer is None:
            buffer = ""
            start = number
        if line.endswith("\\"):
            buffer += line[:-1]
            continue
        buffer += line
        result.append((start, buffer))
        buffer = None
    if buffer is not None:
        result.append((start, buffer))
    return result


def _strip_comment(text: str):
    """Drop a full-line comment and an inline `` #`` comment."""
    if text.strip().startswith("#"):
        return None
    marker = text.find(" #")
    if marker != -1:
        text = text[:marker]
    text = text.strip()
    return text or None


def _requirement_lines(path: Path):
    lines = []
    for number, raw in _logical_lines(path):
        text = _strip_comment(raw)
        if text is not None:
            lines.append((number, text))
    return lines


def _lock_lines(path: Path):
    lines = []
    for number, raw in _logical_lines(path):
        text = _strip_comment(raw)
        if text is None or text.startswith("-"):
            continue
        text = re.sub(r"--hash=\S+", "", text).strip()
        if text:
            lines.append((number, text))
    return lines


def _read_lock(path: Path):
    """Return the versions and URLs the lock records, plus unreadable lines."""
    versions: dict[str, list[Version]] = {}
    urls: dict[str, list[str]] = {}
    problems = []

    for number, text in _lock_lines(path):
        try:
            requirement = Requirement(text)
        except Exception:
            problems.append(f"{path} line {number} ({text}) cannot be read")
            continue

        name = canonicalize_name(requirement.name)
        if requirement.url:
            urls.setdefault(name, []).append(requirement.url)
            continue

        specs = list(requirement.specifier)
        if (
            len(specs) == 1
            and specs[0].operator in ("==", "===")
            and "*" not in specs[0].version
        ):
            try:
                versions.setdefault(name, []).append(Version(specs[0].version))
            except InvalidVersion:
                problems.append(f"{path} line {number} ({text}) cannot be read")
        else:
            problems.append(f"{path} line {number} ({text}) is not an exact pin")

    return versions, urls, problems


def _check(directory: Path):
    """Print the verdict for one DIR and return whether it is good."""
    requirements = directory / "requirements.txt"
    lock = directory / "requirements.lock"

    try:
        versions, urls, failures = _read_lock(lock)
    except OSError as exc:
        versions, urls = {}, {}
        failures = [f"{lock}: cannot be read: {exc}"]

    try:
        requirement_lines = _requirement_lines(requirements)
    except OSError as exc:
        requirement_lines = []
        failures.append(f"{requirements}: cannot be read: {exc}")

    count = 0
    for number, text in requirement_lines:
        if text.startswith("-"):
            failures.append(f"{requirements} line {number} ({text}) cannot be compared")
            continue
        try:
            requirement = Requirement(text)
        except Exception:
            failures.append(f"{requirements} line {number} ({text}) cannot be read")
            continue

        count += 1
        name = canonicalize_name(requirement.name)

        if requirement.url:
            if requirement.url not in urls.get(name, []):
                failures.append(
                    f"{requirements} asks for {text}; "
                    f"requirements.lock does not pin {name}"
                )
            continue

        recorded = versions.get(name)
        if not recorded:
            failures.append(
                f"{requirements} asks for {text}; "
                f"requirements.lock does not pin {name}"
            )
            continue

        for version in recorded:
            if not requirement.specifier.contains(version, prereleases=True):
                failures.append(
                    f"{requirements} asks for {text}; "
                    f"requirements.lock pins {name}=={version}"
                )
                break

    if failures:
        github = os.environ.get("GITHUB_ACTIONS") == "true"
        for message in failures:
            print(f"✗ {message}")
            if github:
                print(f"::error file={requirements}::{message}")
        return False

    print(
        f"✓ {directory}: requirements.lock satisfies the {count} "
        f"requirements in requirements.txt"
    )
    return True


def main(argv=None) -> int:
    directories = list(sys.argv[1:] if argv is None else argv) or ["."]

    missing = False
    failed = False
    for raw in directories:
        directory = Path(raw)
        requirements = directory / "requirements.txt"
        lock = directory / "requirements.lock"

        absent = [path for path in (requirements, lock) if not path.is_file()]
        if absent:
            missing = True
            for path in absent:
                print(f"lock-satisfies: {path}: no such file", file=sys.stderr)
            continue

        if not _check(directory):
            failed = True

    if missing:
        return 2
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
