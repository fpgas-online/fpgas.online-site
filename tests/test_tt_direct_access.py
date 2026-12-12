"""The Tiny Tapeout board page says how to reach the board without the page, and has a Ping button (issues #17, #18)."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from django.test import Client

from tests.test_tt_by_report import DIP, FPGA4, REAL_FPGA, checked_pi

REAL_POPEN = subprocess.Popen
JS_TEST = Path(__file__).parent / "js" / "tt-board.test.mjs"


def direct(html):
    return html.split('id="tt-direct"')[1].split("</section>")[0]


@pytest.fixture
def c(settings):
    settings.DOMAIN_NAME = "welland.fpgas.online"
    settings.TTSITE_COMMANDER_VERSION = "0.2.0"
    return Client(HTTP_HOST="tinytapeout.fpgas.online")


def test_ping_button_behaviour():
    node = shutil.which("node")
    if node is None:
        if os.environ.get("CI"):
            pytest.fail("node is not installed on this CI runner")
        pytest.skip("node is not installed")
    done = subprocess.run([node, "--test", str(JS_TEST)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.django_db
@pytest.mark.parametrize("chip, designs", [("fpga", True), ("asic", False)])
def test_an_offered_board_shows_its_camera_and_ssh_commands(c, chip, designs):
    checked_pi("pi-sw2-p35", ("tt", "tt-fpga", {**REAL_FPGA, "chip": chip}), "pass")
    html = c.get(f"/board/tt-{FPGA4}/").content.decode()
    section = direct(html)
    assert '<pre class="copy">vlc https://tinytapeout.fpgas.online/live/pi-sw2-p35.m3u8</pre>' in section
    assert '<pre class="copy">ssh -p 23522 pi@welland.fpgas.online</pre>' in section
    assert '<code id="ssh-password">password</code>' in section and "/dev/ttboard" in section
    assert ("or the designs" in section) is designs
    curl = f'<pre class="copy">curl https://tinytapeout.fpgas.online/api/board/tt-{FPGA4}/designs</pre>'
    assert (curl in section) is designs
    useful = html.split("<h2>Useful links</h2>")[1].split("</ul>")[0]
    assert "fpgas-online/tt-commander-app" in useful and "/specs/pinouts/" in useful
    assert ("fpgas-online/tinytapeout-fpga-demos" in useful and "tt-fpga-compiler" in useful) is designs
    assert 'id="tt-ping"' in html and 'data-host="pi-sw2-p35"' in html
    assert 'js/copy-command.js"' in html


@pytest.mark.django_db
@pytest.mark.parametrize("chip", ["fpga", "asic"])
@pytest.mark.parametrize("version", ["0.2.0", ""])
def test_an_offered_board_has_a_linux_shell_beside_the_commander_which_is_shown_first(c, settings, chip, version):
    """Issue #16. The frame is made by board.js when its tab is opened: a page view starts no ssh session."""
    settings.TTSITE_COMMANDER_VERSION = version
    settings.PI_PW = "cGEmcyt3Pz8="  # base64 of pa&s+w??, with a "=" to write as %3D
    checked_pi("pi-sw2-p35", ("tt", "tt-fpga", {**REAL_FPGA, "chip": chip}), "pass")
    html = c.get(f"/board/tt-{FPGA4}/").content.decode()
    assert 'id="tt-show-commander" class="tt-tab" aria-pressed="true">Commander<' in html
    assert 'id="tt-show-shell" class="tt-tab" aria-pressed="false">Linux shell<' in html
    assert ('data-src="https://welland.fpgas.online/wssh/?hostname=10.21.2.35&amp;username=pi&amp;title=pi-sw2-p35&amp;'
            'password=cGEmcyt3Pz8%3D" hidden>') in html
    assert "<iframe" not in html
    assert "Do not open the board's serial port here" in html and 'comes back with "Power-cycle board"' in html
    assert ('id="tt-commander"' in html) is bool(version)


@pytest.mark.django_db
def test_a_board_not_offered_shows_its_camera_only(c):
    """As on the /fpgas/ pages: a Pi whose check did not pass is not offered, so neither is its ssh or its ping."""
    checked_pi("pi-sw2-p35", ("tt", "tt-fpga", REAL_FPGA), "fail", DIP)
    html = c.get(f"/board/tt-{FPGA4}/").content.decode()
    assert "vlc https://" in direct(html) and "ssh " not in direct(html) and "password" not in direct(html)
    assert 'id="tt-ping"' not in html
    assert "/wssh/" not in html and "Linux shell" not in html


@pytest.mark.django_db
@pytest.mark.parametrize("result, status", [("pass", 200), ("fail", 404)])
def test_ping_on_this_host_reaches_a_chip_boards_pi_only_when_it_is_offered(c, monkeypatch, result, status):
    checked_pi("pi-sw2-p7", ("tt", "tt-fpga", {**REAL_FPGA, "chip": "asic"}), result)
    asked = []

    def popen(cmd, **kwargs):
        asked.append(cmd[-1])
        return REAL_POPEN(["echo", "3 packets transmitted"], **kwargs)

    monkeypatch.setattr("pistat.views.subprocess.Popen", popen)
    answer = c.post("/pistat/ping/pi-sw2-p7")
    assert answer.status_code == status
    assert asked == (["10.21.2.7"] if status == 200 else [])


@pytest.mark.django_db
def test_a_board_nobody_reports_has_no_direct_access(c):
    from ttsite.models import Board
    Board.objects.create(slug="tt03", kind="asic", title="Tiny Tapeout 3")
    assert 'id="tt-direct"' not in c.get("/board/tt03/").content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize("result", ["pass", "fail"])
def test_the_status_log_is_under_the_camera_and_its_last_line_beside_the_buttons(c, result):
    """Issue #216: the answers of the buttons at the top came at the very bottom of the page."""
    checked_pi("pi-sw2-p35", ("tt", "tt-fpga", REAL_FPGA), result)
    html = c.get(f"/board/tt-{FPGA4}/").content.decode()
    places = [html.index(part) for part in ('id="tt-power"', 'id="tt-last"', 'id="tt-video"', 'id="tt-log"',
                                            "<h2>About this board</h2>")]
    assert places == sorted(places)
    assert '<span id="tt-last" class="tt-last" aria-live="polite"></span>' in html
    if result == "pass":
        assert html.index('id="tt-log"') < html.index('id="tt-gallery"')
