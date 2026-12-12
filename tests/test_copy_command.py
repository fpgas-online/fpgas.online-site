"""The board pages' copy buttons, and that the pages load nothing from another project's documentation site (#187)."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from django.test import Client

from tests.fleet_pis import verified_pi

TEST_FILE = Path(__file__).parent / "js" / "copy-command.test.mjs"


def test_copy_command_js_behaviour():
    node = shutil.which("node")
    if node is None:
        # GitHub's ubuntu runners ship node, so CI must never skip this.
        if os.environ.get("CI"):
            pytest.fail("node is not installed on this CI runner")
        pytest.skip("node is not installed")
    proc = subprocess.run([node, "--test", str(TEST_FILE)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.mark.django_db
@pytest.mark.parametrize("path, commands", [
    ("/fpgas/pi-sw9-p21.html", ("vlc https://site.example/live/pi-sw9-p21.m3u8", "ssh -4 -p 29121 pi@site.example",
                                "scp -4 -P 29121 * pi@site.example:Uploads")),
    ("/fpgas/tt.html", ("ssh -4 -p 29121 pi@site.example",)),
])
def test_each_command_is_a_copyable_line_and_no_page_borrows_f4pgas_files(settings, path, commands):
    settings.DOMAIN_NAME = "site.example"
    settings.PI_PW = "cGFzc3dvcmQ="
    pi = verified_pi("pi-sw9-p21", ("tt", "tt-fpga"))
    assert pi.hostname == "pi-sw9-p21"
    html = Client(HTTP_HOST="site.example").get(path).content.decode()
    assert "f4pga-examples" not in html and "jquery" not in html.lower()
    assert '<script defer src="/js/copy-command.js"></script>' in html
    assert [part.split("</pre>")[0] for part in html.split('<pre class="copy">')[1:]] == list(commands)
