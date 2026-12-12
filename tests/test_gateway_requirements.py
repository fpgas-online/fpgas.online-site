"""gateway-requirements.txt, which the gateways install: what uv.lock says, and nothing left for pip to choose (issue #235)."""

import json
import re
import tomllib
from importlib.metadata import distribution

from packaging.requirements import Requirement

from scripts.gateway_requirements import FILE, made_from_the_lock

GATEWAY = {"python_version": "3.13", "python_full_version": "3.13.5", "sys_platform": "linux", "platform_machine": "x86_64",
           "implementation_name": "cpython", "platform_python_implementation": "CPython"}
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
    """Both gateways are x86_64 with Python 3.13. The role compiles nothing: it stops at a package without a wheel."""
    lock = tomllib.loads((FILE.parent / "uv.lock").read_text())["package"]
    wheels = {(p["name"], p.get("version")): [wheel["url"].rsplit("/", 1)[1] for wheel in p.get("wheels", [])] for p in lock}
    fits = re.compile(r"-(py3-none|cp313-cp313|cp3\d+-abi3)-(any|\S*manylinux\S*x86_64\S*)\.whl$|-py2\.py3-none-any\.whl$")
    for req in map(Requirement, LINES):
        if not req.url and (req.marker is None or req.marker.evaluate(GATEWAY)):
            (only,) = req.specifier
            assert any(map(fits.search, wheels[req.name, only.version])), f"{req.name} {only.version}"
