"""Write gateway-requirements.txt from uv.lock: every package that a gateway installs for this site, each at the exact version,
or commit, that the tests run with. Run it after every change of uv.lock: `uv run python scripts/gateway_requirements.py`.

fpgas.online-infra's `site` role installs that file, and then this package, with `pip install --no-deps`.
"""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "gateway-requirements.txt"
HEADER = """\
# Made from uv.lock by scripts/gateway_requirements.py; do not edit it by hand. The gateways install exactly this, with
# `pip install --no-deps` (issue #235): how to take a newer package is in docs/webapp/deploy.md.
"""


def made_from_the_lock():
    """No hashes: with one hash in the file pip wants one for every package, and a git commit cannot have one."""
    command = ["uv", "export", "--locked", "--no-default-groups", "--group", "gateway", "--no-emit-project", "--no-hashes"]
    command += ["--no-annotate", "--no-header", "--quiet"]
    return HEADER + subprocess.run(command, cwd=ROOT, check=True, stdout=subprocess.PIPE, text=True).stdout


if __name__ == "__main__":
    FILE.write_text(made_from_the_lock())
