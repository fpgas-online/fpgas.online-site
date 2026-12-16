"""The board pages' copy buttons, and that the pages load nothing from another project's documentation site (#187)."""

import os
import re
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
    ("/fpgas/pi-sw9-p21.html", ("vlc https://site.example/live/pi-sw9-p21.m3u8", "ssh -p 92122 pi@site.example",
                                "scp -P 92122 * pi@site.example:Uploads")),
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


@pytest.mark.django_db
def test_the_camera_and_the_terminal_have_heights_of_their_own():
    """They hung on percentages of a table without a height, which the removed F4PGA style sheet had hidden: 158 px on a
    desktop. A browser measured the sizes; this keeps a percentage from coming back. The camera's height comes from its
    picture's shape (32:27, until js/camera-shape.js reads the picture's own size), not from the terminal's: a box as tall
    as the terminal put black bars above and below the picture (site issue 259). Measured in Chrome: 415x350 next to an
    823x484 terminal at 1280 px wide, 362x305 at 390 px."""
    verified_pi("pi-sw2-p9", ("acorn", "cle-215+"))
    html = Client(HTTP_HOST="welland.fpgas.online").get("/fpgas/pi-sw2-p9.html").content.decode()
    desktop, phone = html.split("@media (max-width: 800px)")
    assert re.search(r"\.camera, #wssh_if \{\s*width: 100%;\s*\}", desktop)
    assert re.search(r"\.camera \{\s*aspect-ratio: 32 / 27;\s*\}", desktop)
    assert re.search(r"#wssh_if \{\s*height: max\(55vh, 480px\);\s*\}", desktop)
    assert re.search(r"td\.camera-cell \{\s*vertical-align: top;\s*\}", desktop)
    assert re.search(r"\.camera \{[^}]*height", html) is None  # a height of its own would bring the bars back
    assert "#wssh_if { height: 60vh; }" in phone
    assert '<script defer src="/js/camera-shape.js"></script>' in html
    assert re.search(r'<td class="camera-cell">\s*<div class="camera">', html)
    assert re.search(r'<iframe id="wssh_if" src="', html)  # no style of its own, which would win
    assert re.search(r"\.camera > \.whep-active \{[^}]*\}", desktop) and ".whep-live {" not in desktop  # else it pushes the player down
    assert re.search(r'<div class="camera">\s*<div class="whep-live"[^>]*></div>\s*<video', html)
