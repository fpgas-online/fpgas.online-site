"""Run the node behaviour tests for pibfpgas' mediamtx-reader.js (tests/js/mediamtx-reader.test.mjs): the vendored
WHEP reader's local changes, held by behaviour so that a pristine upstream copy fails them (site issue 343)."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

TEST_FILE = Path(__file__).parent / "js" / "mediamtx-reader.test.mjs"


def test_mediamtx_reader_js_behaviour():
    node = shutil.which("node")
    if node is None:
        # GitHub's ubuntu runners ship node, so CI must never skip this.
        if os.environ.get("CI"):
            pytest.fail("node is not installed on this CI runner")
        pytest.skip("node is not installed")
    proc = subprocess.run([node, "--test", str(TEST_FILE)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
