"""pip on the gateway reads pyproject.toml, not uv.lock, and takes the newest release each entry allows (issue #210)."""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).parent.parent
OURS = ("rpi-hwid", "fpgas-online-poe")  # each version of these is released for this site: the newest is the right one


def test_every_dependency_stops_at_a_version_that_the_tests_ran_on():
    entries = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    others = [entry for entry in entries if not entry.startswith(OURS)]
    assert len(entries) == len(others) + len(OURS)
    assert [entry for entry in others if not re.search(r"<\d", entry)] == []
