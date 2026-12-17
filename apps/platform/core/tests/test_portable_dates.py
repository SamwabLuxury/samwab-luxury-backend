"""Dates format the same on Linux (Render, CI) and Windows (the lead's machine).

``%-d`` and its kind (no leading zero) exist only on Linux and macOS; on Windows
``strftime`` raises, and the admin quietly drops what it was showing (build E54 found
it). Write ``f"{when.day} {when:%b}"`` instead.
"""

import re
from pathlib import Path

APPS = Path(__file__).resolve().parents[3]
LINUX_ONLY = re.compile(r"%-[a-zA-Z]")


def test_no_linux_only_date_formats() -> None:
    found = [
        f"{path.relative_to(APPS)}:{number}"
        for path in APPS.rglob("*.py")
        if "tests" not in path.parts
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if "strftime" in line and LINUX_ONLY.search(line)
    ]

    assert found == []
