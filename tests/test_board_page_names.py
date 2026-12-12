"""The /fpgas/ pages head a board with the name on its label and say when its boot check passed, in one clock."""

import datetime
import json
from pathlib import Path

import pytest
from django.test import Client
from django.utils import timezone
from fleet.models import BootEvent

from tests.fleet_pis import verified_pi

REAL = json.loads((Path(__file__).parent / "data" / "fpga-verified-welland-2026-10-04.json").read_text())
ACORN = "pi-sw2-p46"


@pytest.fixture
def c(settings):
    settings.DOMAIN_NAME = "welland.fpgas.online"
    settings.PI_PW = "cGFzc3dvcmQ="
    return Client(HTTP_HOST="welland.fpgas.online")


def acorn(ago):
    """The Acorn of `REAL` on its Pi, its check's event `ago` before now by the Pi's clock."""
    machine = verified_pi(ACORN, serial="10000000abcdef01")
    BootEvent.objects.filter(machine=machine, stage="fpga-verified").update(
        detail=REAL[ACORN], ts=timezone.now() - ago)


@pytest.mark.django_db
def test_the_list_says_the_boards_name_its_type_and_when_its_check_passed(c):
    acorn(datetime.timedelta(hours=5))
    html = c.get("/fpgas/").content.decode()
    assert "<h1>acorn-willow</h1>" in html and '<p class="type">Acorn CLE-215+</p>' in html
    assert "Boot check passed <time datetime=" in html and ">5 h ago</time>" in html
    assert f"<h1>{ACORN}" not in html


@pytest.mark.django_db
def test_the_page_says_the_boards_id_its_host_and_the_checks_result(c):
    acorn(datetime.timedelta(days=2))
    html = c.get(f"/fpgas/{ACORN}.html").content.decode()
    assert f'<h1 data-hostname="{ACORN}">acorn-willow &mdash; Acorn CLE-215+</h1>' in html
    assert f"Board 0x0054b48664b04854, on host {ACORN}" in html
    check = html.split('<p id="boot-check">')[1].split("</p>")[0]
    assert ">2 d ago</time>" in check and "pcie-link" in check and "ddr" in check
    assert 'href="/fleet/10000000abcdef01/"' in check and c.get("/fleet/10000000abcdef01/").status_code == 200
    assert " UTC" in check  # the exact time, in the one clock the page has


@pytest.mark.django_db
def test_a_pi_whose_clock_is_ahead_is_said_and_the_pages_stand(c):
    acorn(-datetime.timedelta(hours=3, minutes=1))
    for path in ("/fpgas/", f"/fpgas/{ACORN}.html"):
        response = c.get(path)
        assert response.status_code == 200 and "by a clock 3 h ahead" in response.content.decode()


@pytest.mark.django_db
def test_a_pi_that_reported_no_board_is_headed_by_its_host_name(c):
    verified_pi("pi-sw2-p9")
    assert "<h1>pi-sw2-p9</h1>" in c.get("/fpgas/").content.decode()
    assert '<h1 data-hostname="pi-sw2-p9">pi-sw2-p9</h1>' in c.get("/fpgas/pi-sw2-p9.html").content.decode()


@pytest.mark.django_db
def test_an_empty_list_says_so(c):
    assert "No board has passed its check just now" in c.get("/fpgas/").content.decode()


@pytest.mark.django_db
def test_the_pages_link_the_docs_and_not_the_old_wiki(c):
    """Issues #105 and #186."""
    acorn(datetime.timedelta(0))
    for path in ("/fpgas/", f"/fpgas/{ACORN}.html"):
        html = c.get(path).content.decode()
        assert "docs.fpgas.online/en/latest/user/boards/" in html and "CarlFK/pici" not in html


@pytest.mark.parametrize("script", ["pistat/src/pistat/static/dcws.js", "ttsite/src/ttsite/static/ttsite/board.js"])
def test_the_status_logs_are_in_utc_as_the_camera_and_the_terminal_are(script):
    source = (Path(__file__).parents[1] / script).read_text()
    assert "toLocaleTimeString" not in source and "toISOString().slice(11, 19) + ' UTC: '" in source


@pytest.mark.django_db
def test_a_tiny_tapeout_boards_page_leads_to_the_same_board_on_the_tiny_tapeout_site(c, settings):
    """Issue #98. The address works whether or not a catalogue row gives the board another one."""
    serial = "4df39a7a6856f86f"
    verified_pi("pi-sw2-p9", ("tt", "tt-fpga", {"chip": "fpga", "usb_serial": serial}))
    verified_pi(ACORN, ("acorn", "cle-215+"))
    html = c.get("/fpgas/pi-sw2-p9.html").content.decode()
    assert f'href="https://{settings.TTSITE_HOST}/board/tt-{serial}/"' in html
    assert Client(HTTP_HOST=settings.TTSITE_HOST).get(f"/board/tt-{serial}/").status_code == 200
    assert "/board/tt-" not in c.get(f"/fpgas/{ACORN}.html").content.decode()


@pytest.mark.django_db
def test_a_reported_serial_that_is_not_plainly_one_makes_no_link(c):
    verified_pi("pi-sw2-p9", ("tt", "tt-fpga", {"chip": "fpga", "usb_serial": "../../x?y"}))
    html = c.get("/fpgas/pi-sw2-p9.html").content.decode()
    assert "<h1 " in html and "/board/tt-" not in html
