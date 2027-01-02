"""The /fpgas/ pages head a board with the name on its label and say when its boot check passed, in one clock."""

import datetime
import json
import re
from pathlib import Path

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from fleet.models import BootEvent

from management import check_docs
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
    # the check runs when the Pi starts, so an old one is of a board that has run since (issue #217)
    assert "Passed its boot check <time datetime=" in html and ">5 h ago</time>, and has been running since</p>" in html
    assert f"<h1>{ACORN}" not in html


@pytest.mark.django_db
def test_the_page_says_the_boards_id_its_host_and_the_checks_result(c):
    acorn(datetime.timedelta(days=2))
    html = c.get(f"/fpgas/{ACORN}.html").content.decode()
    assert f'<h1 data-hostname="{ACORN}">acorn-willow &mdash; Acorn CLE-215+</h1>' in html
    assert f"Board 0x0054b48664b04854, on host {ACORN}" in html
    check = html.split('<p id="boot-check">')[1].split("</p>")[0]
    assert ">2 d ago</time>, and has been running since" in check and "What was tested:" in check
    for test in ("pcie-link", "ddr"):  # each name leads to what the test is
        assert f'<a href="{check_docs.url(test)}">{test}</a>' in check and check_docs.url(test)
    assert 'href="/fleet/10000000abcdef01/"' in check and c.get("/fleet/10000000abcdef01/").status_code == 200
    assert " UTC" in check  # the exact time, in the one clock the page has
    assert "Every clock on this page is UTC" in html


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
def test_each_button_says_what_it_acts_on(c):
    """Issue #217: "Turn it off and on again:" stood before five buttons, and only the first did that. The ids are the
    end-to-end tests' (fpgas.online-e2e-tests) and dcws.js's."""
    verified_pi("pi-sw2-p9", ("acorn", "cle-215+"))
    html = c.get("/fpgas/pi-sw2-p9.html").content.decode()
    groups = {group.split("</legend>")[0]: group.split("</fieldset>")[0] for group in html.split("<legend>")[1:]}
    ids = {name: re.findall(r'<input id="([^"]+)"', group) for name, group in groups.items()}
    assert ids == {"The board": ["reset9"], "Its Raspberry Pi": ["pi-ping"],
                   "Only this page": ["refresh-video-player9", "wssh-connect", "reconnect9"]}
    assert ("cuts its power and restores it: it starts again and is checked before it can be used, in one and a half"
            " to three minutes, by board") in groups["The board"]


@pytest.mark.django_db
def test_the_reset_says_the_board_may_have_changed_since_its_check(c):
    """Site issue 279: the boot check passed when the Pi started, and a visitor may have changed the board since. The
    sentence is in the Reset's group and NOT in the state line (#boot-check): fpgas.online-e2e-tests e2e/pagestate.py
    reads that line with re.fullmatch (PASSED, lines 31-34; read_state_line), so a sentence added there fails the daily
    run's "the board page's state line says the board passed its boot check" (e2e/journeys.py:229). It says the board
    MAY have changed: nothing records that it was used."""
    verified_pi("pi-sw2-p9", ("acorn", "cle-215+"))
    html = c.get("/fpgas/pi-sw2-p9.html").content.decode()
    sentence = "The board may have been changed since its boot check; Reset puts it back."
    board = html.split("<legend>The board</legend>")[1].split("</fieldset>")[0]
    assert "by board. " + sentence in " ".join(board.split())
    line = html.split('<p id="boot-check">')[1].split("</p>")[0]
    assert "may have been changed" not in line and html.count("may have been changed") == 1


@pytest.mark.django_db
def test_the_list_and_the_boards_pages_lead_on(c, settings):
    """Issue #217. The Tiny Tapeout site is named only at a site that has its pages (tests/test_board_away.py: one that
    has none)."""
    verified_pi("pi-sw2-p9", ("acorn", "cle-215+"))
    tt_site = f'<a href="https://{settings.TTSITE_HOST}/">'
    html = c.get("/fpgas/").content.decode()
    assert '<a href="https://fpgas.online/">' in html and tt_site in html
    page = c.get("/fpgas/pi-sw2-p9.html").content.decode()
    assert '<a href="/fpgas/">All boards</a>' in page and '<a href="https://fpgas.online/">' in page
    assert ">Home<" not in page


@pytest.mark.django_db
def test_an_empty_list_says_so(c):
    assert "boot check</a> just now. Boards come back by themselves" in c.get("/fpgas/").content.decode()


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


@pytest.mark.django_db
def test_a_board_with_a_note_shows_it_on_the_list_and_only_under_that_board(c):
    verified_pi("pi-sw2-p9", ("fomu", "evt"))
    verified_pi("pi-sw2-p10", ("acorn", "cle-215+"))
    html = c.get("/fpgas/").content.decode()
    assert html.count("Reset brings the bootloader back") == 1
    assert html.count("the board is ready when the status log says fpga-verified") == 1
    assert "no design can be loaded" not in html


@pytest.mark.django_db
def test_what_a_pi_sends_is_shown_as_text(c):
    verified_pi("pi-sw2-p9", ("tt", "tt-fpga", {"chip": "fpga", "usb_serial": "<script>x</script>"}))
    for path in ("/fpgas/", "/fpgas/pi-sw2-p9.html"):
        html = c.get(path).content.decode()
        assert "<script>x" not in html and "&lt;script&gt;x" in html


@pytest.mark.django_db
def test_the_list_costs_the_same_queries_for_one_board_and_for_ten(c, django_assert_num_queries):
    verified_pi("pi-sw2-p1", ("acorn", "cle-215+"))
    with CaptureQueriesContext(connection) as one:
        c.get("/fpgas/")
    for port in range(2, 11):
        verified_pi(f"pi-sw2-p{port}", ("acorn", "cle-215+"))
    with django_assert_num_queries(len(one)):
        c.get("/fpgas/")
