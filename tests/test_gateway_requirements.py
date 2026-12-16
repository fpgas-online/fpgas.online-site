"""gateway-requirements.txt, which the gateways install: what uv.lock says, and nothing left for pip to choose (issue #235)."""

import json
import re
import tomllib
from importlib.metadata import distribution

import pytest
from packaging.requirements import Requirement

from scripts.gateway_requirements import FILE, made_from_the_lock

GATEWAY = {
    "python_version": "3.13",
    "python_full_version": "3.13.5",
    "sys_platform": "linux",
    "platform_machine": "x86_64",
    "implementation_name": "cpython",
    "platform_python_implementation": "CPython",
}
LINES = [line for line in FILE.read_text().splitlines() if not line.startswith("#")]
HERE = {req.name: req for req in map(Requirement, LINES) if req.marker is None or req.marker.evaluate()}


def test_it_is_what_the_lock_file_gives():
    assert FILE.read_text() == made_from_the_lock(), "run: uv run python scripts/gateway_requirements.py"


def test_every_package_is_exact():
    """One version, or for what comes from git one commit. `==6.1.*` and `@main` would leave the choice to the converge."""
    for line in LINES:
        assert re.match(r"[\w.-]+(==[\w.+!-]+| @ git\+https://\S+@[0-9a-f]{40})( ; .+)?$", line), line


def test_it_names_what_the_role_starts_and_not_the_site_itself():
    """The site is installed beside the list, at the commit that the list came from."""
    assert {"gunicorn", "uvicorn", "daphne", "channels-redis", "django", "fpgas-online-poe", "rpi-hwid"} <= set(HERE)
    assert "fpgas-online-site" not in HERE


def test_these_tests_run_with_the_versions_it_names():
    for name, req in HERE.items():
        installed = distribution(name)
        if req.url:
            assert json.loads(installed.read_text("direct_url.json"))["vcs_info"]["commit_id"] == req.url.split("@")[-1]
        else:
            assert str(req.specifier) == f"=={installed.version}"


def test_every_package_from_the_index_has_a_wheel_for_the_gateways():
    """Welland's gateway, the one read, is x86_64 with CPython 3.13 on Debian 13. ps1.fpgas.online is in the infra
    inventory too, though infra's docs say its operator runs ps1's own install; it was not read. On another Python or
    machine pip takes that Python's pinned versions, and stops where no wheel fits. The role compiles nothing."""
    lock = tomllib.loads((FILE.parent / "uv.lock").read_text())["package"]
    wheels = {
        (p["name"], p.get("version")): [wheel["url"].rsplit("/", 1)[1] for wheel in p.get("wheels", [])] for p in lock
    }
    for req in map(Requirement, LINES):
        if not req.url and (req.marker is None or req.marker.evaluate(GATEWAY)):
            (only,) = req.specifier
            assert any(map(runs_on_gateway, wheels[req.name, only.version])), f"{req.name} {only.version}"


TRIXIE_GLIBC = 41  # Debian 13's glibc is 2.41
# An abi3 wheel runs on the CPython it names and later ones: cp32 to cp313, not cp314.
WHEEL_TAGS = re.compile(r"-(?:py3-none|py2\.py3-none|cp313-cp313|cp3(?:[2-9]|1[0-3])-abi3)-(\S+)\.whl$")
LEGACY = {"manylinux1_x86_64", "manylinux2010_x86_64", "manylinux2014_x86_64"}


def runs_on_gateway(wheel):
    """Whether a wheel's tags run on welland's gateway: x86_64, CPython 3.13, glibc 2.41."""
    found = WHEEL_TAGS.search(wheel)
    if not found:
        return False
    for platform in found.group(1).split("."):
        glibc = re.fullmatch(r"manylinux_2_(\d+)_x86_64", platform)
        if platform == "any" or platform in LEGACY or (glibc and int(glibc.group(1)) <= TRIXIE_GLIBC):
            return True
    return False


@pytest.mark.parametrize(
    "wheel, runs",
    [
        ("a-1-py3-none-any.whl", True),
        ("a-1-py2.py3-none-any.whl", True),
        ("a-1-cp313-cp313-manylinux_2_17_x86_64.manylinux2014_x86_64.whl", True),
        ("a-1-cp39-abi3-manylinux_2_28_x86_64.whl", True),
        ("a-1-cp314-abi3-manylinux_2_28_x86_64.whl", False),
        ("a-1-cp313-cp313-manylinux_2_42_x86_64.whl", False),
        ("a-1-cp313-cp313-manylinux_2_17_aarch64.whl", False),
        ("a-1-cp313-cp313-musllinux_1_2_x86_64.whl", False),
        ("a-1-cp312-cp312-manylinux_2_17_x86_64.whl", False),
    ],
)
def test_which_wheels_run_on_a_gateway(wheel, runs):
    assert runs_on_gateway(wheel) is runs
