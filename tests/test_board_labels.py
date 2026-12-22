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

from tests.fleet_pis import by_serial, verified_pi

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
    assert by_serial(found_boards()) == {"now": [{"board": "arty", "variant": "a7-35", "where": "1-1.4"}]}


@pytest.mark.django_db
def test_found_boards_one_per_place_newest_first_found_order_kept():
    m = machine("two")
    found(m, "arty", "a7-35", where="1-1.4")
    found(m, "tt", "tt-fpga", where="1-1.2")
    found(m, "arty", "a7-100", where="1-1.4")  # the check ran again this boot
    assert by_serial(found_boards()) == {"two": [{"board": "arty", "variant": "a7-100", "where": "1-1.4"},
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
    assert 'data-hostname="pi-sw2-p46">\n  <h1>Acorn CLE-215+</h1>' in html
    assert "<h1>pi-sw2-p47</h1>" in html  # its host name, when there is no board to name


@pytest.mark.django_db
def test_the_label_follows_the_board_to_its_new_port(c):
    # the Pi that moved away still holds its old hostname's registration; the
    # newest Pi registered with a hostname speaks for that port
    old = verified_pi("pi-sw2-p46", ("acorn", "cle-215+"), serial="moved")
    Machine.objects.filter(pk=old.pk).update(last_seen=timezone.now() - datetime.timedelta(minutes=1))
    verified_pi("pi-sw2-p46", ("arty", "a7-35"), serial="here")
    html = c.get("/fpgas/").content.decode()
    assert "Arty A7" in html and "Acorn" not in html


@pytest.mark.django_db
def test_the_board_page_names_the_board(c):
    verified_pi("pi-sw2-p46", ("acorn", "cle-215+"))
    html = c.get("/fpgas/pi-sw2-p46.html").content.decode()
    assert '<h1 data-hostname="pi-sw2-p46">Acorn CLE-215+</h1>' in html and "On host pi-sw2-p46" in html


@pytest.mark.django_db
def test_two_boards_on_one_pi_are_both_named(c):
    verified_pi("pi-sw2-p9", ("arty", "a7-35"), ("tt", "tt-fpga", {"chip": "fpga", "usb_serial": "4df39a7a6856f86f"}))
    assert "<h1>Arty A7 A7-35 + TT FPGA 4df39a7a6856f86f</h1>" in c.get("/fpgas/").content.decode()


@pytest.mark.django_db
def test_a_tiny_tapeout_board_has_its_page_on_any_port_and_the_old_address_leads_to_the_list(c):
    """#188: /fpgas/tt.html was one page for the board on port 21, and a 404 for a board anywhere else."""
    verified_pi("pi-sw1-p7", ("tt", "tt-fpga", {"chip": "fpga", "usb_serial": "4df39a7a6856f86f"}))
    old = c.get("/fpgas/tt.html")
    assert (old.status_code, old["Location"]) == (302, "/fpgas/")
    assert 'href="pi-sw1-p7.html"' in c.get("/fpgas/").content.decode()
    page = c.get("/fpgas/pi-sw1-p7.html").content.decode()
    assert '<h1 data-hostname="pi-sw1-p7">TT FPGA 4df39a7a6856f86f</h1>' in page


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


# What a board page offers follows the kind of board the Pi's check reported (issue #52).

ARTY_DEMO_BUTTONS = ("blink_leds", "boot_micro_python", "boot_linux", "check_wire")


@pytest.mark.django_db
def test_an_arty_page_has_the_arty_demos_and_the_arty_links(c):
    verified_pi("pi-sw2-p9", ("arty", "a7-35"))
    html = c.get("/fpgas/pi-sw2-p9.html").content.decode()
    for button in ARTY_DEMO_BUTTONS:
        assert f'id="{button}"' in html
    assert '<script src="/demos.js"></script>' in html
    assert "user/boards/arty-a7/load.html" in html and "digilent.com/reference/programmable-logic/arty-a7" in html
    assert "Acorn" not in html.split("<h1>Useful links</h1>")[1]


@pytest.mark.django_db
def test_an_acorn_page_has_no_arty_demos_and_has_the_acorn_links(c):
    verified_pi("pi-sw2-p46", ("acorn", "cle-215+"))
    html = c.get("/fpgas/pi-sw2-p46.html").content.decode()
    for button in ARTY_DEMO_BUTTONS:
        assert f'id="{button}"' not in html
    assert "Demos:" not in html and "demos.js" not in html
    links = html.split("<h1>Useful links</h1>")[1]
    assert "user/boards/acorn/about.html" in links and "user/boards/acorn/load.html" in links
    # what the visitor came for is beside the controls, above the camera and the terminal
    assert html.index("How to load your own design onto this Acorn") < html.index('class="whep-live"')
    assert "Arty" not in links and "arty" not in links


@pytest.mark.django_db
def test_the_page_follows_the_board_when_the_pi_reports_another(c):
    """Nothing but the check's report decides the page: the same hostname with another board is another page."""
    old = verified_pi("pi-sw2-p46", ("acorn", "cle-215+"), serial="moved")
    Machine.objects.filter(pk=old.pk).update(last_seen=timezone.now() - datetime.timedelta(minutes=1))
    verified_pi("pi-sw2-p46", ("arty", "a7-35"), serial="here")
    html = c.get("/fpgas/pi-sw2-p46.html").content.decode()
    assert 'id="blink_leds"' in html and "boards/arty-a7/" in html and "boards/acorn/" not in html


@pytest.mark.django_db
def test_two_kinds_on_one_pi_show_both_kinds_links(c):
    verified_pi("pi-sw2-p9", ("fomu", "evt"), ("arty", "a7-35"))
    html = c.get("/fpgas/pi-sw2-p9.html").content.decode()
    assert html.index("user/boards/fomu-evt/") < html.index("user/boards/arty-a7/")
    assert 'id="blink_leds"' in html


@pytest.mark.django_db
def test_a_tiny_tapeout_fpga_page_links_the_tiny_tapeout_site_and_has_no_arty_demos(c):
    verified_pi("pi-sw2-p9", ("tt", "tt-fpga"))
    html = c.get("/fpgas/pi-sw2-p9.html").content.decode()
    assert "Demos:" not in html and "demos.js" not in html
    links = html.split("<h1>Useful links</h1>")[1]
    assert 'href="https://tinytapeout.fpgas.online/"' in links and "user/boards/tt-fpga/own-bitstream.html" in links
    assert "arty" not in links.lower()


@pytest.mark.django_db
def test_only_a_board_a_file_can_be_for_has_the_upload_form(c):
    """Issue #217: a Tiny Tapeout board's designs are loaded on the Tiny Tapeout site."""
    serial = "4df39a7a6856f86f"
    tt = ("tt", "tt-fpga", {"chip": "fpga", "usb_serial": serial})
    verified_pi("pi-sw2-p9", tt)
    verified_pi("pi-sw2-p10", ("arty", "a7-35"), tt)
    verified_pi("pi-sw2-p11")
    html = c.get("/fpgas/pi-sw2-p9.html").content.decode()
    assert 'id="upform"' not in html and "upload.js" not in html
    assert f'To load a design onto TT FPGA {serial}, use <a href="https://tinytapeout.fpgas.online/board/tt-{serial}/">' in html
    both = c.get("/fpgas/pi-sw2-p10.html").content.decode()
    assert 'id="upform"' in both and "At most 64 MB" in both and "does not load the file into the FPGA" in both
    # what the script puts behind its answer: the steps for this kind of board
    assert "user/boards/arty-a7/load.html" in both.split('<template id="upload-next">')[1].split("</template>")[0]
    assert 'id="upform"' in c.get("/fpgas/pi-sw2-p11.html").content.decode()


@pytest.mark.django_db
def test_a_kind_this_site_has_nothing_for_gets_the_links_of_every_page_and_no_demos(c):
    verified_pi("pi-sw2-p9", ("ulx3s", "85f"))
    html = c.get("/fpgas/pi-sw2-p9.html").content.decode()
    assert "Demos:" not in html and "demos.js" not in html
    links = html.split("<h1>Useful links</h1>")[1]
    assert links.count("<h2>") == 1 and "user/boards/board-page.html" in links
    assert 'class="load"' not in html
    # the controls every board has are still there
    assert 'id="reset9"' in html and 'id="wssh_if"' in html


@pytest.mark.django_db
def test_a_pass_that_named_no_board_gets_the_links_of_every_page_and_no_demos(c):
    """Nothing says what is on such a Pi, so the page does not guess an Arty, as it did until December 2026."""
    verified_pi("pi-sw2-p9")
    html = c.get("/fpgas/pi-sw2-p9.html").content.decode()
    assert "Demos:" not in html and "demos.js" not in html and 'class="load"' not in html
    assert html.split("<h1>Useful links</h1>")[1].count("<h2>") == 1


@pytest.mark.django_db
def test_the_fomu_page_links_how_to_load_a_design_at_the_top(c):
    """Since 23 Dec 2026 the pi user loads the Fomu through its bootloader (fpga-tools issue 33); until then the
    page said no design could be loaded."""
    verified_pi("pi-sw2-p9", ("fomu", "evt"))
    html = c.get("/fpgas/pi-sw2-p9.html").content.decode()
    load = html.index("How to load your own design onto this Fomu")
    assert load < html.index('class="whep-live"')
    assert "user/boards/fomu-evt/load.html" in html[html.rindex("<a ", 0, load):load]
    links = html.split("<h1>Useful links</h1>")[1]
    steps = links.index("How to load a design onto it from this page")
    assert "user/boards/fomu-evt/load.html" in links[links.rindex("<a ", 0, steps):steps]
    assert "cannot load" not in html and "no design can be loaded" not in html
