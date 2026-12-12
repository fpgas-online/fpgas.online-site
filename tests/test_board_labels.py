"""The board named on /fpgas/ and on each board page is the one the Pi on that
port reported this boot: the boards in fpgas-verify's `fpga-verified` event,
never a hand-typed label (docs/verify-events.md). `fpga-board-found` is still
stored, for the /fleet/ pages."""

import datetime
import pathlib

import pytest
from django.test import Client
from django.utils import timezone
from fleet.models import BootEvent, Machine
from fleet.services import found_boards
from pibfpgas.pis import board_title

from tests.fleet_pis import verified_pi

T0 = timezone.now()


def machine(serial, hostname="", boot_id="b2", minutes=0):
    return Machine.objects.create(serial=serial, site="welland", hostname=hostname, online=True,
                                  last_seen=timezone.now() + datetime.timedelta(minutes=minutes),
                                  last_boot_id=boot_id)


def found(m, board, variant, where="1-1.4", boot_id="b2"):
    BootEvent.objects.create(machine=m, boot_id=boot_id, stage="fpga-board-found",
                             detail={"board": board, "variant": variant, "where": where}, ts=T0)


def passed(m, boot_id="b2"):
    BootEvent.objects.create(machine=m, boot_id=boot_id, stage="fpga-verified",
                             detail={"result": "pass", "mode": "auto"}, ts=T0)


@pytest.fixture
def c(settings):
    settings.DOMAIN_NAME = "welland.fpgas.online"
    settings.PI_PW = "cGFzc3dvcmQ="
    return Client(HTTP_HOST="welland.fpgas.online")


@pytest.mark.parametrize("board, variant, title", [
    ("acorn", "cle-215+", "Acorn (cle-215+)"),
    ("arty", "a7-35", "Arty A7 (a7-35)"),
    ("netv2", "a7-35", "NeTV2 (a7-35)"),
    ("tt", "tt-fpga", "TT FPGA"),  # a Tiny Tapeout board is titled by its variant
    ("tt", "tt-asic", "TT ASIC"),
    ("tt", "", "Tiny Tapeout"),
    ("fomu", "evt", "Fomu EVT (evt)"),
    ("acorn", "-", "Acorn"),  # "-": read, and no variant
    ("acorn", "", "Acorn"),
    ("ulx3s", "85f", "ulx3s (85f)"),  # a board this site has no title for: its key, as sent
])
def test_board_title(board, variant, title):
    assert board_title({"board": board, "variant": variant}) == title


@pytest.mark.django_db
def test_found_boards_are_this_boots_only():
    m = machine("now")
    found(m, "acorn", "cle-215+", where="0001:01:00.0", boot_id="b1")
    found(m, "arty", "a7-35")
    found(machine("last-boot", boot_id="b9"), "arty", "a7-35", boot_id="b8")
    machine("none")
    assert found_boards() == {"now": [{"board": "arty", "variant": "a7-35", "where": "1-1.4"}]}


@pytest.mark.django_db
def test_found_boards_one_per_place_newest_first_found_order_kept():
    m = machine("two")
    found(m, "arty", "a7-35", where="1-1.4")
    found(m, "tt", "tt-fpga", where="1-1.2")
    found(m, "arty", "a7-100", where="1-1.4")  # the check ran again this boot
    assert found_boards() == {"two": [{"board": "arty", "variant": "a7-100", "where": "1-1.4"},
                                      {"board": "tt", "variant": "tt-fpga", "where": "1-1.2"}]}


@pytest.mark.django_db
def test_found_boards_ignore_a_detail_that_is_not_a_board():
    """The fleet broker is open on the site LAN: anyone on a Pi can publish."""
    m = machine("odd")
    for detail in ("acorn", {"variant": "x"}, {"board": 7}, {"board": ""}):
        BootEvent.objects.create(machine=m, boot_id="b2", stage="fpga-board-found",
                                 detail=detail, ts=T0)
    assert found_boards() == {}


@pytest.mark.django_db
def test_the_list_names_the_board_each_port_found(c):
    verified_pi("pi-sw2-p46", ("acorn", "cle-215+"))
    verified_pi("pi-sw2-p47")  # passed, but found nothing this boot
    html = c.get("/fpgas/").content.decode()
    assert "pi-sw2-p46</h1>Acorn (cle-215+)" in html
    assert "pi-sw2-p47</h1></td>" in html


@pytest.mark.django_db
def test_the_label_follows_the_board_to_its_new_port(c):
    # the Pi that moved away still holds its old hostname's registration; the
    # newest Pi registered with a hostname speaks for that port
    old = verified_pi("pi-sw2-p46", ("acorn", "cle-215+"), serial="moved")
    Machine.objects.filter(pk=old.pk).update(last_seen=timezone.now() - datetime.timedelta(minutes=1))
    verified_pi("pi-sw2-p46", ("arty", "a7-35"), serial="here")
    html = c.get("/fpgas/").content.decode()
    assert "Arty A7 (a7-35)" in html and "Acorn" not in html


@pytest.mark.django_db
def test_the_board_page_names_the_board(c):
    verified_pi("pi-sw2-p46", ("acorn", "cle-215+"))
    html = c.get("/fpgas/pi-sw2-p46.html").content.decode()
    assert "Accessing pi-sw2-p46 &mdash; Acorn (cle-215+)</h1>" in html


@pytest.mark.django_db
def test_two_boards_on_one_pi_are_both_named(c):
    verified_pi("pi-sw2-p9", ("arty", "a7-35"), ("tt", "tt-fpga"))
    assert "Arty A7 (a7-35), TT FPGA" in c.get("/fpgas/").content.decode()


@pytest.mark.django_db
def test_a_tiny_tapeout_board_has_its_page_on_any_port_and_the_old_address_leads_to_the_list(c):
    """#188: /fpgas/tt.html was one page for the board on port 21, and a 404 for a board anywhere else."""
    verified_pi("pi-sw1-p7", ("tt", "tt-fpga"))
    old = c.get("/fpgas/tt.html")
    assert (old.status_code, old["Location"]) == (302, "/fpgas/")
    assert 'href="pi-sw1-p7.html"' in c.get("/fpgas/").content.decode()
    assert "Accessing pi-sw1-p7 &mdash; TT FPGA" in c.get("/fpgas/pi-sw1-p7.html").content.decode()


@pytest.mark.django_db
def test_a_tiny_tapeout_boards_page_offers_no_button_that_opens_the_demo_boards_python_prompt(c):
    """Nothing of ours may change a file on a Tiny Tapeout demo board, so the page has no
    button that types `mpremote` (the board's Python prompt) into the terminal."""
    verified_pi("pi-sw1-p21", ("tt", "tt-fpga"))
    html = c.get("/fpgas/pi-sw1-p21.html").content.decode()
    assert "tt910" not in html
    assert "mpremote" not in html
    demos = (pathlib.Path(__file__).parent.parent / "pibfpgas/src/pibfpgas/static/demos.js").read_text()
    assert "mpremote" not in demos
