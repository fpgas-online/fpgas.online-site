"""pip reads pyproject.toml, not uv.lock, and takes the newest release that each entry allows (issue #210)."""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).parent.parent
OURS = ("rpi-hwid", "fpgas-online-poe")  # the project's own packages: the newest is the one to have


def numbers(version):
    return tuple(int(part) for part in re.findall(r"\d+", version.split("+")[0])[:3])


def test_every_dependency_stops_at_the_version_that_the_tests_ran_on():
    """`<5` with 4.3.2 in uv.lock, which the tests install; `<6.2` with 6.1.4. Neither `<99` nor no limit at all."""
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    entries = pyproject["project"]["dependencies"] + pyproject["dependency-groups"]["gateway"]
    tested = {}
    for package in tomllib.loads((ROOT / "uv.lock").read_text())["package"]:
        name = package["name"]
        tested[name] = max(tested.get(name, (0,)), numbers(package.get("version", "0")))
    others = [entry for entry in entries if not entry.startswith(OURS)]
    assert len(entries) == len(others) + len(OURS)
    for entry in others:
        name = re.match(r"[\w-]+", entry)[0].lower()
        limit = re.search(r"<(\d+(?:\.\d+)*)$", entry)
        assert limit, f"{entry}: no upper limit"
        *same, last = numbers(limit[1])
        assert tested[name][:len(same) + 1] == (*same, last - 1), f"{entry}: the tests ran on {tested[name]}"
