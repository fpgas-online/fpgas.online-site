"""tinytapeout.fpgas.online follows the device each Pi's boot check reported.

Tim, 4 October 2026: "Don't hardcode port names and which device is on which port, just record the hardware
exists using names / values on the generated labels." 5 October 2026: "The features shown on the board
specific page should be keyed on the device reported by the verify." and "The verify should be the authority
on what is connected."

So: no list is needed for a board to appear and work; a catalogue row adds words to a USB serial and decides
nothing; a board moved to another port keeps its page; a board the check could not read says so.
"""

import datetime
import re

import pytest
from django.contrib.staticfiles import finders
from django.test import Client
from django.utils import timezone
from fleet.models import BootEvent, GatewayRecord, Machine
from fleet.services import RESTART_WITHIN
from ttsite.models import Board

from ttsite import boards, daemon

from .fleet_pis import machine, verified_detail, verified_pi

FPGA4, CHIP6, UNREAD = "a2961e5cac65b25f", "06060606aaaa0006", "0bad0bad0bad0bad"
# The identity the boot check sent for the FPGA demo board Tim moved on 5 October 2026 (read on its Pi).
REAL_FPGA = {"usb_serial": FPGA4, "serial": FPGA4, "usb": "1-1.2", "mcu": "RP2350", "shuttle": "-", "chip": "fpga",
             "repo": "-", "commit": "-", "demoboard": "TTDBv3 [3.2]", "demoboard_version": "-", "sdk": "3.1.0"}
MAIN_PY = "the demo board's main.py is not known to be the SDK's own"


def tt(usb_serial, chip=None, **identity):
    """A Tiny Tapeout board as a boot check reports it: the variant is `tt-fpga` whatever the board is."""
    return ("tt", "tt-fpga", {"usb_serial": usb_serial, **({"chip": chip} if chip else {}), **identity})


@pytest.fixture
def c():
    return Client(HTTP_HOST="tinytapeout.fpgas.online")


@pytest.fixture
def commander(settings):
    settings.TTSITE_COMMANDER_VERSION = "0.2.0"
    settings.TTSITE_COMMANDER_LEGACY_VERSION = "0.1.0"


# --- no list is needed --------------------------------------------------------------------------------


@pytest.mark.django_db
def test_a_board_in_no_catalogue_has_the_full_page_of_its_kind(c, commander):
    assert Board.objects.count() == 0
    verified_pi("pi-sw2-p13", ("tt", "tt-fpga", REAL_FPGA))
    index = c.get("/").content.decode()
    assert f'href="/board/tt-{FPGA4}/"' in index and "/live/pi-sw2-p13.m3u8" in index
    html = c.get(f"/board/tt-{FPGA4}/").content.decode()
    assert "TT FPGA demo board " + FPGA4 in html
    assert 'data-kind="fpga"' in html and 'id="tt-commander"' in html
    assert 'id="tt-gallery"' in html and 'id="tt-upload"' in html and 'id="tt-power"' in html
    assert f'data-ws-path="/ws/board/tt-{FPGA4}/serial"' in html
    assert f'data-api-base="/api/board/tt-{FPGA4}"' in html
    assert "/live/pi-sw2-p13.m3u8" in html and 'data-pistat-groups="pi-sw2-p13"' in html
    assert "TTDBv3 [3.2]" in html and "SDK 3.1.0" in html and "USB serial " + FPGA4 in html
    assert "tt-commander/0.2.0/tt-commander-embed.js" in html


@pytest.mark.django_db
def test_a_chip_board_in_no_catalogue_has_the_commander_and_no_gallery(c, commander):
    verified_pi("pi-sw2-p6", tt(CHIP6, "asic", shuttle="tt06", sdk="2.0.4"))
    html = c.get(f"/board/tt-{CHIP6}/").content.decode()
    assert f"Tiny Tapeout board {CHIP6} (tt06)" in html and 'data-kind="asic"' in html
    assert 'id="tt-commander"' in html and 'data-shuttle="tt06"' in html
    assert "tinytapeout.com/chips/tt06/" in html
    assert 'id="tt-gallery"' not in html and 'id="tt-upload"' not in html
    assert c.get(f"/api/board/tt-{CHIP6}/designs").status_code == 404


@pytest.mark.django_db
def test_the_design_api_serves_a_board_in_no_catalogue(c, monkeypatch):
    verified_pi("pi-sw2-p13", ("tt", "tt-fpga", REAL_FPGA))
    asked = []
    monkeypatch.setattr(daemon, "designs", lambda b: asked.append(b.ip) or (200, {"enabled": None, "designs": []}))
    assert c.get(f"/api/board/tt-{FPGA4}/designs").status_code == 200
    assert asked == ["10.21.2.13"]


# --- the catalogue adds words and decides nothing ---------------------------------------------------


@pytest.mark.django_db
def test_a_catalogue_row_names_the_page_and_does_not_decide_its_features(c, commander):
    """The row says `asic` and names a shuttle; the board said it carries the FPGA breakout."""
    Board.objects.create(slug="fpga-4", usb_serial=FPGA4, kind="asic", shuttle="tt06",
                         title="TT FPGA emulation board 4", description="Fourth from the left.")
    verified_pi("pi-sw2-p13", ("tt", "tt-fpga", REAL_FPGA))
    html = c.get("/board/fpga-4/").content.decode()
    assert "TT FPGA emulation board 4" in html and "Fourth from the left." in html
    assert 'data-kind="fpga"' in html and 'id="tt-gallery"' in html
    assert 'data-shuttle=""' in html and "tinytapeout.com/chips/" not in html
    # one page per board: the serial's own address leads to it
    moved = c.get(f"/board/tt-{FPGA4}/")
    assert (moved.status_code, moved["Location"]) == (302, "/board/fpga-4/")
    index = c.get("/").content.decode()
    assert "TT FPGA emulation board 4" in section(index, "fpga")
    assert [p.slug for p in boards.pages() if p.kind == "fpga"] == ["fpga-4"]


@pytest.mark.django_db
def test_the_commander_follows_the_sdk_the_board_named(c, commander):
    verified_pi("pi-sw2-p3", tt("03050305aaaa0035", "asic", shuttle="tt03p5", sdk="1.2.2"))
    verified_pi("pi-sw2-p6", tt(CHIP6, "asic", shuttle="tt06", sdk="2.0.4"))
    old = c.get("/board/tt-03050305aaaa0035/").content.decode()
    assert "tt-commander/legacy-0.1.0/tt-commander-embed.js" in old and "tt-commander/0.2.0/" not in old
    new = c.get(f"/board/tt-{CHIP6}/").content.decode()
    assert "tt-commander/0.2.0/tt-commander-embed.js" in new and "legacy" not in new


# --- a board is where its Pi says it is ---------------------------------------------------------------


@pytest.mark.django_db
def test_a_board_moved_to_another_port_keeps_its_page_and_everything_on_it(c, commander, monkeypatch):
    """5 October 2026: Tim moved this board from switch 2 port 36 to port 13. Nothing was edited."""
    Board.objects.create(slug="fpga-4", usb_serial=FPGA4, kind="fpga", title="TT FPGA emulation board 4")
    m = verified_pi("pi-sw2-p36", ("tt", "tt-fpga", REAL_FPGA), serial="1000000062c15d4f")
    assert "/live/pi-sw2-p36.m3u8" in c.get("/board/fpga-4/").content.decode()
    # the Pi boots on the other port: it registers its new name and its check reports the same board
    m.hostname, m.last_boot_id = "pi-sw2-p13", "b2"
    m.save()
    BootEvent.objects.create(machine=m, boot_id="b2", stage="fpga-verified", ts=timezone.now(),
                             detail={"result": "pass", **verified_detail([("tt", "tt-fpga", REAL_FPGA)])})
    html = c.get("/board/fpga-4/").content.decode()
    assert "/live/pi-sw2-p13.m3u8" in html and "pi-sw2-p36" not in html
    assert 'data-port="13"' in html and 'id="tt-gallery"' in html
    asked = []
    monkeypatch.setattr(daemon, "health", lambda b, timeout=3.0: asked.append(b.ip) or {"reachable": True})
    monkeypatch.setattr(daemon, "enable", lambda b, name, body: asked.append(b.ip) or (200, {"enabled": name}))
    assert c.get("/board/fpga-4/status.json").json()["reachable"] is True
    assert c.post("/api/board/fpga-4/designs/tt_um_x/enable", data=b"{}", content_type="application/json").status_code == 200
    assert asked == ["10.21.2.13", "10.21.2.13"]
    r = c.get("/ws/board/fpga-4/serial")
    assert r.status_code == 200 and r["X-Accel-Redirect"] == "/_tt-serial/10.21.2.13"


def report(m, *boards_, boot_id=None, result="pass"):
    """One more fpga-verified event from a machine, in the boot it is running unless another is named."""
    return BootEvent.objects.create(machine=m, boot_id=boot_id or m.last_boot_id, stage="fpga-verified",
                                    ts=timezone.now(), detail={"result": result, **verified_detail(boards_)})


@pytest.mark.django_db
def test_a_board_moved_from_a_pi_that_keeps_running_is_on_the_pi_it_was_moved_to(c):
    """Both Pis are checking in and each one's report of the boot it is running names the board: the report
    that came last is where the board is, however the two Pis' status beats fall."""
    left = verified_pi("pi-sw2-p36", tt(FPGA4, "fpga"), serial="left-pi")
    verified_pi("pi-sw2-p13", tt(FPGA4, "fpga"), serial="new-pi")
    for beat_from in ("left-pi", "new-pi", "left-pi"):
        Machine.objects.filter(serial=beat_from).update(last_seen=timezone.now())
        board = boards.reported()[FPGA4]
        assert (board.pi.hostname, board.pi_serial, board.current) == ("pi-sw2-p13", "new-pi", True)
    # the Pi it was moved to restarts, runs its check, finds nothing: the board is still that Pi's, and that
    # Pi's port is the one Reset acts on. The Pi it left still names the board in a boot it is still running;
    # that older word does not win the board back.
    new = Machine.objects.get(serial="new-pi")
    new.last_boot_id = "b9"
    new.save()
    for event in (None, ("fpga-verifying", {}), ("fpga-verified", {"result": "missing"})):
        if event:
            BootEvent.objects.create(machine=new, boot_id="b9", stage=event[0], ts=timezone.now(), detail=event[1])
        board = boards.reported()[FPGA4]
        assert (board.pi.hostname, board.current) == ("pi-sw2-p13", False), event
        page = boards.page(f"tt-{FPGA4}")
        assert (page.switch, page.port) == (2, 13) and page.can_power_cycle and not page.has_commander
        assert boards.reported_port(2, 13)
    # ... and when it is power-cycled (the bridge says goodbye, or its beats just stop): Reset pressed once
    # must not move the board's page, and its next Reset, to the Pi it left
    for gone in ({"online": False}, {"online": True, "last_seen": timezone.now() - datetime.timedelta(minutes=10)}):
        Machine.objects.filter(serial="new-pi").update(**gone)
        board = boards.reported()[FPGA4]
        assert (board.pi.hostname, board.current, board.checked_in) == ("pi-sw2-p13", False, False), gone
        page = boards.page(f"tt-{FPGA4}")
        assert (page.switch, page.port) == (2, 13) and not page.has_commander and not page.has_gallery
    Machine.objects.filter(serial="new-pi").update(online=True, last_seen=timezone.now())
    # the Pi it left is still a Pi whose check named a Tiny Tapeout board: it can be reset too
    assert boards.reported_port(2, 36)
    # ... and the board goes back when the Pi it left reports it again
    report(left, tt(FPGA4, "fpga"))
    assert boards.reported()[FPGA4].pi.hostname == "pi-sw2-p36"


@pytest.mark.django_db
def test_the_newest_report_places_a_board_also_on_a_pi_that_has_stopped():
    """The check is the authority: the Pi that named the board last has it, and if that Pi has stopped it is
    the one to reset. An older report from a Pi that is still running does not take the board."""
    verified_pi("pi-sw2-p13", tt(FPGA4, "fpga"), serial="older-report")
    last = verified_pi("pi-sw2-p36", tt(FPGA4, "fpga"), serial="newest-report")
    Machine.objects.filter(pk=last.pk).update(online=False, last_seen=timezone.now() - datetime.timedelta(hours=2))
    board = boards.reported()[FPGA4]
    assert (board.pi.hostname, board.current, board.checked_in) == ("pi-sw2-p36", False, False)
    assert board.waiting == "its Raspberry Pi has stopped reporting"
    assert boards.reported_port(2, 36) and boards.reported_port(2, 13)


@pytest.mark.django_db
def test_the_serial_bridge_is_handed_to_the_pi_that_carries_the_board(c):
    verified_pi("pi-sw2-p13", ("tt", "tt-fpga", REAL_FPGA))
    r = c.get(f"/ws/board/tt-{FPGA4}/serial", HTTP_UPGRADE="websocket", HTTP_CONNECTION="Upgrade")
    assert r.status_code == 200 and r["X-Accel-Redirect"] == "/_tt-serial/10.21.2.13"
    assert c.get("/ws/board/nope/serial").status_code == 404
    Board.objects.create(slug="tt09", kind="asic", title="Tiny Tapeout 9")
    assert c.get("/ws/board/tt09/serial").status_code == 404  # a row no Pi reports


# --- a board the check could not read says so ---------------------------------------------------------


@pytest.mark.django_db
def test_a_board_the_check_could_not_read_has_a_page_that_says_why(c, commander, monkeypatch):
    Board.objects.create(slug="fpga-3", usb_serial=UNREAD, kind="fpga", title="TT FPGA emulation board 3")
    m = machine("pi-serial-3", "pi-sw2-p35")
    BootEvent.objects.create(machine=m, boot_id="b2", stage="fpga-verified", ts=timezone.now(), detail={
        "result": "error", **verified_detail([tt(UNREAD, tinytapeout_error=MAIN_PY)], result="error")})
    page = boards.page("fpga-3")
    assert (page.kind, page.live.reason, page.live.result) == ("unknown", MAIN_PY, "error")
    html = c.get("/board/fpga-3/").content.decode()
    assert 'id="tt-no-controls"' in html and "main.py is not known to be the SDK" in html
    assert 'id="tt-commander"' not in html and "tt-commander-embed.js" not in html and 'data-ws-path=""' in html
    assert 'id="tt-gallery"' not in html and 'id="tt-upload"' not in html
    # the camera, the status and Reset are the Pi's: still there
    assert "/live/pi-sw2-p35.m3u8" in html and 'id="tt-power"' in html and 'id="tt-status"' in html
    index = c.get("/").content.decode()
    assert '<section id="unknown">' in index and "<p>not identified</p>" in index
    assert "Power-cycle board button" not in index  # the card has no such button
    assert boards.CHECK_AGAIN in html
    assert "main.py is not known to be the SDK" not in index  # its page has the check's words
    r = c.get("/api/board/fpga-3/designs")
    assert r.status_code == 404 and r.json() == {"error": "not an fpga board", "detail": MAIN_PY}


@pytest.mark.django_db
def test_the_variant_alone_does_not_make_a_page_an_fpga_page():
    """fpgas.online-test-designs issue #124: every Raspberry Pi USB device is reported as `tt-fpga`."""
    verified_pi("pi-sw2-p4", ("tt", "tt-fpga", {"usb_serial": CHIP6}))
    assert boards.reported()[CHIP6].kind == "unknown"


@pytest.mark.django_db
def test_no_unidentified_section_when_every_board_was_read(c):
    verified_pi("pi-sw2-p13", ("tt", "tt-fpga", REAL_FPGA))
    assert '<section id="unknown">' not in c.get("/").content.decode()


# --- what is and is not a Tiny Tapeout board here ----------------------------------------------------


@pytest.mark.django_db
def test_other_boards_and_pis_with_no_board_are_not_tiny_tapeout_pages(c):
    verified_pi("pi-sw2-p46", ("acorn", "cle-215+", {"serial": "0123456789abcdef"}))
    verified_pi("pi-sw2-p47")
    assert boards.reported() == {}
    assert "pi-sw2-p4" not in c.get("/").content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize("serial", ["", "-", "../../etc", "A2961E5CAC65B25F", "abc", "a" * 33, "a2961e5c ac65b25f"])
def test_a_reported_serial_that_is_not_plainly_one_gets_no_page(c, serial, caplog):
    """The fleet broker takes reports from anything on the site LAN."""
    verified_pi("pi-sw2-p13", ("tt", "tt-fpga", {"usb_serial": serial, "chip": "fpga"}))
    assert boards.reported() == {}
    assert "no usable USB serial" in caplog.text
    assert c.get("/").status_code == 200


@pytest.mark.django_db
def test_a_pi_with_a_name_that_names_no_port_is_left_out():
    verified_pi("raspberrypi", tt(FPGA4, "fpga"))
    assert boards.reported() == {}


@pytest.mark.django_db
def test_a_board_keeps_its_page_and_its_reset_while_its_pi_restarts(c, commander):
    """A board is its Pi's until a check on that Pi names another: through a restart, while the check runs, and
    after a check that found nothing (a board that dropped off USB is the one that needs its Reset). The
    controls are only there when the boot the Pi is running has named the board."""
    Board.objects.create(slug="fpga-4", usb_serial=FPGA4, kind="fpga", title="TT FPGA emulation board 4")
    m = verified_pi("pi-sw2-p13", ("tt", "tt-fpga", REAL_FPGA), boot_id="b1")

    def page_now():
        page = boards.page("fpga-4")
        html = c.get("/board/fpga-4/").content.decode()
        assert 'id="tt-power"' in html and 'data-port="13"' in html and "/live/pi-sw2-p13.m3u8" in html
        assert boards.reported_port(2, 13)
        assert ('id="tt-commander"' in html) == ('id="tt-gallery"' in html) == page.live.current
        return page, html

    assert page_now()[0].live.current
    # the Pi restarts: its status beat names a new boot
    m.last_boot_id = "b2"
    m.save()
    page, html = page_now()
    assert not page.live.current and "has restarted and the boot check has not started yet" in html
    assert c.get("/api/board/fpga-4/designs").status_code == 503
    assert c.get("/ws/board/fpga-4/serial").status_code == 503
    # its check starts
    BootEvent.objects.create(machine=m, boot_id="b2", stage="fpga-verifying", ts=timezone.now(), detail={})
    assert "boot check is running" in page_now()[1]
    # ... and finds no board at all: the board is still this Pi's, and can be reset
    BootEvent.objects.create(machine=m, boot_id="b2", stage="fpga-verified", ts=timezone.now(),
                             detail={"result": "missing", "mode": "auto"})
    assert "did not name it this boot (the check&#x27;s result: missing)" in page_now()[1]
    # ... and then, run again, finds it
    report(m, ("tt", "tt-fpga", REAL_FPGA))
    assert page_now()[0].live.current


@pytest.mark.django_db
def test_a_pi_whose_check_names_another_board_no_longer_carries_the_first():
    m = verified_pi("pi-sw2-p13", tt(FPGA4, "fpga"), boot_id="b1")
    m.last_boot_id = "b2"
    m.save()
    report(m, tt(CHIP6, "asic", shuttle="tt06"))
    assert set(boards.reported()) == {CHIP6}
    assert boards.reported_port(2, 13)


@pytest.mark.django_db
def test_a_tiny_tapeout_board_is_not_another_boards_pi(c):
    """A Pi that carried a Tiny Tapeout board and now reports an Acorn is no Tiny Tapeout page and no port of
    this site's."""
    m = verified_pi("pi-sw2-p13", tt(FPGA4, "fpga"), boot_id="b1")
    m.last_boot_id = "b2"
    m.save()
    report(m, ("acorn", "cle-215+", {"serial": "0123456789abcdef"}))
    assert boards.reported() == {} and not boards.reported_port(2, 13)


# --- what a forged report can and cannot do (the fleet broker takes reports from anything on the site LAN) ---


@pytest.mark.django_db
@pytest.mark.parametrize("hostname", ["pi-sw300-p13", "pi-sw2-p99999", "pi-sw2-p256", "pi99999"])
def test_a_registered_name_that_gives_no_address_is_left_out(c, hostname):
    verified_pi(hostname, tt(FPGA4, "fpga"))
    assert boards.reported() == {}
    assert c.get(f"/ws/board/tt-{FPGA4}/serial").status_code == 404


@pytest.mark.django_db
def test_reported_text_is_cut_short_escaped_and_kept_out_of_links(c, commander):
    nasty = "<script>alert(1)</script>'\"" + "x" * 5000
    verified_pi("pi-sw2-p13", tt(CHIP6, "asic", shuttle="../../x?y=1#", sdk=nasty, demoboard=nasty, mcu=nasty))
    verified_pi("pi-sw2-p14", tt(UNREAD, tinytapeout_error=nasty))
    for path in ("/", f"/board/tt-{CHIP6}/", f"/board/tt-{UNREAD}/"):
        html = c.get(path).content.decode()
        page, _, words = html.partition('id="tt-check-words"')
        assert "<script>alert(1)" not in html and "x" * 400 not in page and "x" * boards.MAX_REASON not in words, path
        assert "tinytapeout.com/chips/.." not in html
    assert boards.page(f"tt-{CHIP6}").shuttle == ""


@pytest.mark.django_db
def test_a_catalogue_slug_cannot_hide_a_board(c):
    """A row made by hand at a board's own address (the loader refuses one) is that board's row."""
    Board.objects.create(slug=f"tt-{FPGA4}", kind="asic", title="made by hand")
    verified_pi("pi-sw2-p13", ("tt", "tt-fpga", REAL_FPGA))
    assert [(p.slug, p.title, p.has_commander) for p in boards.pages()] == [(f"tt-{FPGA4}", "made by hand", True)]


@pytest.mark.django_db
@pytest.mark.parametrize("sdk, commander_dir", [("1.2.2", "legacy-0.1.0"), ("v1.2.2", "legacy-0.1.0"), ("V1.2", "legacy-0.1.0"),
                                                ("0.9", "legacy-0.1.0"),
                                                ("2.0.4", "0.2.0"), ("10.0.0", "0.2.0"), ("-", "0.2.0")])
def test_which_commander_for_which_sdk(c, commander, sdk, commander_dir):
    verified_pi("pi-sw2-p6", tt(CHIP6, "asic", shuttle="tt06", sdk=sdk))
    assert f"tt-commander/{commander_dir}/tt-commander-embed.js" in c.get(f"/board/tt-{CHIP6}/").content.decode()


@pytest.mark.django_db
def test_the_serial_hand_off_is_a_get(c):
    verified_pi("pi-sw2-p13", ("tt", "tt-fpga", REAL_FPGA))
    assert c.post(f"/ws/board/tt-{FPGA4}/serial").status_code == 405


@pytest.mark.django_db
def test_the_polled_routes_answer_from_their_cache_without_asking_the_fleet(c, monkeypatch, django_assert_num_queries):
    verified_pi("pi-sw2-p13", ("tt", "tt-fpga", REAL_FPGA))
    monkeypatch.setattr(daemon, "health", lambda b, timeout=3.0: {"reachable": True})
    monkeypatch.setattr(daemon, "designs", lambda b: (200, {"enabled": None, "designs": []}))
    for path in (f"/board/tt-{FPGA4}/status.json", f"/api/board/tt-{FPGA4}/designs"):
        assert c.get(path).status_code == 200
        with django_assert_num_queries(0):
            assert c.get(path).status_code == 200


# --- a board is offered only when its Pi's check passed, as at /fpgas/ (issue #70) --------------------------

DIP = "dip-switches fail: switch 1 is on: set all DIP switches off"


def checked_pi(hostname, board, result, reason=""):
    """A Pi whose check of this boot gave `result` for its one board, with the check's reason for it."""
    now = timezone.now()
    m = Machine.objects.create(serial=hostname, site="welland", hostname=hostname, last_seen=now, online=True,
                               last_boot_id="b1")
    detail = {"result": result, "mode": "auto", **verified_detail([board], result=result)}
    if reason:
        detail["board0_reason"] = reason
    BootEvent.objects.create(machine=m, boot_id="b1", stage="fpga-verified", ts=now, detail=detail)
    return m


@pytest.fixture(params=["row", "unlisted"])
def slug(request):
    """The two kinds of page: a catalogue row's (fpga-4) and a board in no catalogue (tt-<serial>)."""
    if request.param == "row":
        Board.objects.create(slug="fpga-4", usb_serial=FPGA4, kind="fpga", title="TT FPGA emulation board 4")
        return "fpga-4"
    return f"tt-{FPGA4}"


def controls(c, slug, monkeypatch):
    """What the board's controls answer: the designs, enable and upload APIs and the serial hand-off."""
    monkeypatch.setattr(daemon, "designs", lambda b: (200, {"enabled": None, "designs": []}))
    monkeypatch.setattr(daemon, "enable", lambda b, name, body: (200, {"enabled": name}))
    return [c.get(f"/api/board/{slug}/designs").status_code,
            c.post(f"/api/board/{slug}/designs/tt_um_x/enable", data=b"{}",
                   content_type="application/json").status_code,
            c.post(f"/api/board/{slug}/bitstream", data={}).status_code,
            c.get(f"/ws/board/{slug}/serial").status_code]


@pytest.mark.django_db
def test_a_board_whose_check_passed_is_offered(c, commander, slug, monkeypatch):
    checked_pi("pi-sw2-p35", ("tt", "tt-fpga", REAL_FPGA), "pass")
    assert f'href="/board/{slug}/">Use this board' in c.get("/").content.decode()
    html = c.get(f"/board/{slug}/").content.decode()
    assert 'id="tt-commander"' in html and 'id="tt-gallery"' in html and 'id="tt-upload"' in html
    assert 'id="tt-no-controls"' not in html
    designs, enable, _upload, serial = controls(c, slug, monkeypatch)
    assert (designs, enable, serial) == (200, 200, 200)


@pytest.mark.django_db
@pytest.mark.parametrize("result, reason, said", [
    ("fail", DIP, DIP),
    ("fail", "<b>loose</b>", "&lt;b&gt;loose&lt;/b&gt;"),  # the reason is a Pi's text
    ("error", "", ""),
])
def test_a_board_whose_check_did_not_pass_keeps_its_page_and_offers_no_controls(
        c, commander, slug, monkeypatch, result, reason, said):
    """9 Oct 2026: board fd1a167bd863a198 failed its DIP check and tinytapeout offered it, the Commander and the
    upload included, while welland did not offer its Pi."""
    m = checked_pi("pi-sw2-p33", ("tt", "tt-fpga", REAL_FPGA), result, reason)
    index = c.get("/").content.decode()
    assert f'href="/board/{slug}/">Use this board' not in index and "not offered: did not pass its boot check" in index
    html = c.get(f"/board/{slug}/").content.decode()
    assert 'id="tt-commander"' not in html and 'id="tt-gallery"' not in html and 'id="tt-upload"' not in html
    assert 'data-ws-path=""' in html and 'data-commander-js=""' in html
    assert "This board is not offered: it did not pass its boot check." in html
    assert ('id="tt-check-words"' in html) == bool(reason)
    assert not reason or said in html.split('id="tt-check-words"')[1]
    assert "/live/pi-sw2-p33.m3u8" in html and 'id="tt-power"' in html  # the camera and the power button stay
    assert controls(c, slug, monkeypatch) == [503, 503, 503, 503]
    from fleet.services import offered_hosts
    assert m.pk not in offered_hosts().values()  # welland does not offer it either: the same rule


AGAIN, SITE, US = boards.CHECK_AGAIN, boards.AT_THE_BOARD, boards.BY_US


@pytest.mark.django_db
@pytest.mark.parametrize("tests, what, next_step", [
    ("sdk=pass wiring=fail", "something on the wires between it and its Raspberry Pi is not right (a cable, a wire, a switch or the chip)", SITE),
    ("sdk=pass wiring=error", "its wires could not be tested", AGAIN),
    ("sdk=fail", "the check does not know its software to work with the chip it carries", US),
    ("sdk=error", "its software could not be checked", AGAIN),
    ("sdk=pass dip-switches=fail wiring=pass", "a switch on it is in the wrong position", SITE),
    ("sdk=pass uart=fail", "it did not pass one of its tests (uart)", AGAIN),
    ("sdk=pass uart=not-run", "it did not pass its boot check", AGAIN),  # no test says why
    (7, "it did not pass its boot check", AGAIN),  # the broker is open: any type may come
])
def test_a_visitor_learns_what_is_wrong_and_what_helps(c, commander, tests, what, next_step):
    """Issue #216: the page gave the check's raw words, such as a Python TimeoutExpired with the path of a script."""
    raw = "wiring error: (TimeoutExpired(['/usr/bin/python3', '/usr/lib/x.py'], 75)"
    m = checked_pi("pi-sw2-p3", ("tt", "tt-fpga", REAL_FPGA), "fail", raw)
    event = BootEvent.objects.get(machine=m)
    event.detail |= {"board0_tests": tests}
    event.save()
    why = boards.page(f"tt-{FPGA4}").why_no_controls
    assert why == f"This board is not offered: {what}. {next_step}"
    html = c.get(f"/board/tt-{FPGA4}/").content.decode()
    words = html.split('id="tt-check-words"')[1].split("</details>")[0]
    assert "TimeoutExpired" in words and "TimeoutExpired" not in html.replace(words, "")
    assert 'href="/#fpga"' in html  # what to use instead: the boards of this kind


@pytest.mark.django_db
def test_a_board_that_restarts_is_waited_for_not_power_cycled_again(c, commander, settings):
    """Until 12 Dec 2026 the page of a board power-cycled two minutes ago said to power-cycle it, which starts the
    wait again."""
    m = checked_pi("pi-sw2-p3", ("tt", "tt-fpga", REAL_FPGA), "pass")

    def page():
        html = c.get(f"/board/tt-{FPGA4}/").content.decode()
        waiting = re.search(r'id="tt-no-controls" data-waiting="(\w*)" data-again="30"', html)
        # the script looks again (board.js); without scripts the browser does, at an address without a fragment
        refresh = f'<noscript><meta http-equiv="refresh" content="30; url=/board/tt-{FPGA4}/"></noscript>'
        assert (refresh in html) == ("This page looks again every 30 seconds" in html) == bool(waiting and waiting[1])
        return waiting and waiting[1], html

    def now(**fields):
        Machine.objects.filter(pk=m.pk).update(**fields)
        return page()

    def ago(**time):
        return timezone.now() - datetime.timedelta(**time)

    assert page()[0] is None  # it works: nobody's page goes from under them
    state, html = now(online=False, last_seen=ago(minutes=4))
    assert state == "restarting" and boards.SILENT not in html
    assert "was last heard from 4\xa0minutes ago. If somebody pressed Power-cycle board, it is restarting" in html
    # longer than any restart takes: it does not come back by itself, and the button is what is left
    state, html = now(last_seen=timezone.now() - RESTART_WITHIN - datetime.timedelta(minutes=1))
    assert state == "" and boards.SILENT in html
    # back, and then its check runs
    state, html = now(online=True, last_seen=timezone.now(), last_boot_id="b-next", booted_at=ago(minutes=1))
    assert state == "starting" and boards.WAIT in html
    check = BootEvent.objects.create(machine=m, boot_id="b-next", stage="fpga-verifying", detail={}, ts=timezone.now())
    state, html = page()
    assert state == "checking" and boards.WAIT in html
    # a check that has not ended for longer than any takes
    BootEvent.objects.filter(pk=check.pk).update(ts=ago(hours=5))
    state, html = now(booted_at=ago(hours=5))
    assert state == "" and boards.STUCK in html and boards.WAIT + "<" not in html
    # on the port for setting up SD cards no wait brings it back
    settings.SETUP_PORT = 3
    assert now(online=False, last_seen=ago(minutes=4))[0] == ""


@pytest.mark.django_db
def test_the_checks_own_words_are_whole(c, commander):
    """tt08 said "or a chip output .": cut at 300 characters, in the middle of a sentence."""
    long = "ui_in[1] is held low on the demo board; " * 20 + "the end"
    assert 300 < len(long) < boards.MAX_REASON
    checked_pi("pi-sw2-p3", ("tt", "tt-fpga", REAL_FPGA), "fail", long)
    assert long in c.get(f"/board/tt-{FPGA4}/").content.decode()
    endless = boards._said({"reason": "word " * 5000}, "reason", boards.MAX_REASON)
    assert len(endless) <= boards.MAX_REASON and endless.endswith("…")


@pytest.mark.django_db
def test_a_board_whose_pi_is_silent_says_what_may_bring_it_back(c, commander):
    m = checked_pi("pi-sw2-p3", ("tt", "tt-fpga", REAL_FPGA), "pass")
    Machine.objects.filter(pk=m.pk).update(online=False, last_seen=timezone.now() - datetime.timedelta(hours=2))
    why = boards.page(f"tt-{FPGA4}").why_no_controls
    assert why == f"This board is not ready: its Raspberry Pi has stopped reporting, 2\xa0hours ago. {boards.SILENT}"
    Machine.objects.filter(pk=m.pk).update(last_seen=timezone.now() - datetime.timedelta(days=56))
    why = boards.page(f"tt-{FPGA4}").why_no_controls
    assert why == f"This board is not ready: its Raspberry Pi has stopped reporting, 1\xa0month ago. {boards.SILENT}"
    # its power was cut and restored: the switch says so before the Pi can (#238)
    GatewayRecord.objects.create(site="welland", kind="port", machine=m, doc={"link": "up"},
                                 at=timezone.now() - datetime.timedelta(minutes=1))
    page = boards.page(f"tt-{FPGA4}")
    assert page.waiting == "restarting"
    assert page.why_no_controls == (
        "This board is not ready: its Raspberry Pi was last heard from 1\xa0month ago. Its network connection came up "
        f"1\xa0minute ago, so it is probably starting: {boards.RESTARTING}")


@pytest.mark.django_db
def test_several_failed_tests_are_not_said_as_one(c, commander):
    m = checked_pi("pi-sw2-p3", ("tt", "tt-asic", tt(CHIP6, "asic")[2]), "fail", "x")
    event = BootEvent.objects.get(machine=m)
    event.detail |= {"board0_tests": "sdk=error wiring=fail"}
    event.save()
    why = boards.page(f"tt-{CHIP6}").why_no_controls
    assert why == ("This board is not offered: its software could not be checked. It did not pass other tests either. "
                   f"{AGAIN}")
    assert 'href="/#asic"' in c.get(f"/board/tt-{CHIP6}/").content.decode()


@pytest.mark.django_db
def test_a_board_that_passed_beside_one_that_failed_says_so(c, commander):
    """A Pi's check is one for all its boards: this board's page does not say that it failed (issue #72)."""
    m = checked_pi("pi-sw2-p35", ("tt", "tt-fpga", REAL_FPGA), "pass")
    event = BootEvent.objects.get(machine=m)
    event.detail |= {"result": "fail", "board1": "fomu evt fail", "board1_reason": "no USB device"}
    event.save()
    html = c.get(f"/board/tt-{FPGA4}/").content.decode()
    assert "This board is not offered: it passed, but something else on its Raspberry Pi did not." in html
    assert "not offered: something else on its Raspberry Pi did not pass" in c.get("/").content.decode()
    assert 'id="tt-check-words"' not in html
    assert 'id="tt-commander"' not in html


@pytest.mark.django_db
def test_a_board_whose_pi_has_not_reported_this_boot_is_not_ready(c, commander, slug, monkeypatch):
    """Its Pi restarted and the check has not reported yet: the earlier boot's pass offers nothing now."""
    m = checked_pi("pi-sw2-p35", ("tt", "tt-fpga", REAL_FPGA), "pass")
    m.last_boot_id = "b2"
    m.save()
    BootEvent.objects.create(machine=m, boot_id="b2", stage="fpga-verifying", ts=timezone.now(), detail={})
    index = c.get("/").content.decode()
    assert f'href="/board/{slug}/">Use this board' not in index and "not ready" in index
    html = c.get(f"/board/{slug}/").content.decode()
    assert 'id="tt-commander"' not in html and "This board is not ready: its Raspberry Pi&#x27;s boot check is running" in html
    assert boards.WAIT in html and AGAIN not in html
    assert controls(c, slug, monkeypatch) == [503, 503, 503, 503]


@pytest.mark.parametrize("state, checked_in, offered", [
    ("pass", True, True), ("pass", False, False), ("fail", True, False), ("error", True, False),
    ("verifying", True, False), ("", True, False), ("unknown", True, False),
])
def test_one_rule_offers_a_pi_on_both_sites(state, checked_in, offered):
    from fleet.services import is_offered
    assert is_offered(state, checked_in, None) is offered
    assert is_offered(state, checked_in, object()) is False  # held


# --- a chip's row is words about the chip; the boards that carry it are the tiles ------------------------------

CHIP6B = "0606060600000066"


def chip_row(shuttle="tt06", **fields):
    return Board.objects.create(**{"slug": shuttle or "none", "kind": "asic", "shuttle": shuttle, "title": "Tiny Tapeout 6",
                                   "blurb": "TT06 (sky130) on a demo board", "pcb": "a row's word", **fields})


def section(html, name):
    return html.split(f'<section id="{name}">')[1].split("</section>")[0]


@pytest.mark.django_db
def test_a_chip_a_board_carries_is_one_tile_with_the_rows_words_and_the_boards_serial(c, commander):
    chip_row()
    verified_pi("pi-sw2-p6", tt(CHIP6, "asic", shuttle="tt06", sdk="2.0.4", demoboard="TTDBv2"))
    tiles = section(c.get("/").content.decode(), "asic")
    assert tiles.count("<article") == 1 and "not connected" not in tiles
    assert f"Tiny Tapeout 6, board {CHIP6}" in tiles and "TT06 (sky130) on a demo board" in tiles
    assert f'href="/board/tt-{CHIP6}/">Use this board' in tiles and "Boot check passed: checked when its Raspberry Pi last started, <time" in tiles
    html = c.get(f"/board/tt-{CHIP6}/").content.decode()
    assert "TTDBv2" in html and "a row&#x27;s word" not in html  # the board's own word for what it is


@pytest.mark.django_db
def test_two_boards_with_one_chip_are_two_tiles_and_the_chips_page_names_both(c, commander):
    chip_row()
    for host, serial in (("pi-sw2-p6", CHIP6), ("pi-sw2-p7", CHIP6B)):
        verified_pi(host, tt(serial, "asic", shuttle="tt06"))
    tiles = section(c.get("/").content.decode(), "asic")
    assert tiles.count("<article") == 2
    html = c.get("/board/tt06/").content.decode()  # its address is linked from elsewhere: it stays
    assert "Boards here with this chip" in html and "not connected" not in html
    assert f'href="/board/tt-{CHIP6}/"' in html and f'href="/board/tt-{CHIP6B}/"' in html


@pytest.mark.django_db
def test_two_dies_with_one_shuttle_name_are_not_shown_as_one_chip(c, commander):
    """Both dies' ROMs say ttgf0p2; the boot check names the die (fpgas.online-test-designs issue 374)."""
    chip_row("ttgf0p2", title="Tiny Tapeout GF 0.2", blurb="The GF 0.2 chip's own words")
    verified_pi("pi-sw2-p6", tt(CHIP6, "asic", shuttle="ttgf0p2", tinytapeout_die="ttgf0p2"))
    verified_pi("pi-sw2-p7", tt(CHIP6B, "asic", shuttle="ttgf0p2", tinytapeout_die="ttgf0p2-powergate"))
    tiles = section(c.get("/").content.decode(), "asic")
    assert f"Tiny Tapeout GF 0.2, board {CHIP6}" in tiles
    assert f"Tiny Tapeout board {CHIP6B} (ttgf0p2-powergate)" in tiles and tiles.count("own words") == 1
    carriers = c.get("/board/ttgf0p2/").content.decode()
    assert f"tt-{CHIP6}/" in carriers and f"tt-{CHIP6B}/" not in carriers
    html = c.get(f"/board/tt-{CHIP6B}/").content.decode()
    # the shuttle is what its ROM says: the Commander and the link to the list of designs go by it
    assert 'data-shuttle="ttgf0p2"' in html and "tinytapeout.com/chips/ttgf0p2/" in html


@pytest.mark.django_db
def test_a_chip_is_not_connected_when_only_the_other_die_of_its_shuttle_is(c, commander):
    chip_row("ttgf0p2", title="Tiny Tapeout GF 0.2")
    verified_pi("pi-sw2-p7", tt(CHIP6B, "asic", shuttle="ttgf0p2", tinytapeout_die="ttgf0p2-powergate"))
    tiles = section(c.get("/").content.decode(), "asic")
    assert tiles.count(f"Tiny Tapeout board {CHIP6B} (ttgf0p2-powergate)") == 1
    assert tiles.count("Tiny Tapeout GF 0.2") == 1 and tiles.count("not connected") == 1


@pytest.mark.django_db
def test_a_die_the_check_does_not_know_is_not_taken_for_the_usual_one(c, commander):
    chip_row("ttgf0p2", title="Tiny Tapeout GF 0.2")
    verified_pi("pi-sw2-p6", tt(CHIP6, "asic", shuttle="ttgf0p2", tinytapeout_die="ttgf0p2-unknown"))
    html = c.get("/").content.decode()
    assert f"Tiny Tapeout board {CHIP6} (ttgf0p2-unknown)" in html and "GF 0.2, board" not in html


@pytest.mark.django_db
@pytest.mark.parametrize("said", [{}, {"tinytapeout_die": "-"}, {"tinytapeout_die": "<b>x</b>"},
                                  {"tinytapeout_die": "ttgf0p2"}, {"tinytapeout_die": "ttgf0p2-powergate"}])
def test_a_board_that_names_no_die_of_its_shuttle_is_filed_under_its_shuttle(c, commander, said):
    chip_row()
    verified_pi("pi-sw2-p6", tt(CHIP6, "asic", shuttle="tt06", **said))
    html = c.get("/").content.decode()
    assert f"Tiny Tapeout 6, board {CHIP6}" in html and "<b>x" not in html


@pytest.mark.django_db
def test_a_chip_no_board_carries_is_a_tile_that_is_not_connected(c):
    chip_row("tt05", title="Tiny Tapeout 5")
    chip_row()
    verified_pi("pi-sw2-p6", tt(CHIP6, "asic", shuttle="tt06"))
    tiles = section(c.get("/").content.decode(), "asic")
    assert tiles.count("<article") == 2 and tiles.count("not connected") == 1 and "Tiny Tapeout 5" in tiles
    assert "not connected" in c.get("/board/tt05/").content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize("row", [{"shuttle": "", "slug": "ttgf"}, {"kind": "kianv", "slug": "kianv-tt06"}])
def test_an_empty_shuttle_and_a_row_of_another_kind_match_no_board(c, row):
    chip_row(**row)
    verified_pi("pi-sw2-p6", tt(CHIP6, "asic", shuttle="-" if row.get("shuttle") == "" else "tt06"))
    html = c.get("/").content.decode()
    assert "Tiny Tapeout 6, board" not in html and f"Tiny Tapeout board {CHIP6}" in html
    assert "not connected" in html or "No board set up for it is connected yet" in html  # the row is still there


@pytest.mark.django_db
def test_a_chip_boards_own_row_wins_over_the_chips(c):
    chip_row()
    Board.objects.create(slug="the-first-tt06", usb_serial=CHIP6, kind="asic", shuttle="tt06", title="The first TT06")
    verified_pi("pi-sw2-p6", tt(CHIP6, "asic", shuttle="tt06"))
    tiles = section(c.get("/").content.decode(), "asic")
    assert tiles.count("<article") == 1 and "The first TT06" in tiles


@pytest.mark.django_db
def test_a_boards_serial_address_works_for_the_api_and_the_serial_bridge_when_a_row_names_it(c, monkeypatch):
    Board.objects.create(slug="fpga-4", usb_serial=FPGA4, kind="fpga", title="TT FPGA emulation board 4")
    verified_pi("pi-sw2-p13", ("tt", "tt-fpga", REAL_FPGA))
    asked = []
    monkeypatch.setattr(daemon, "designs", lambda b: asked.append(b.slug) or (200, {"enabled": None, "designs": []}))
    monkeypatch.setattr(daemon, "enable", lambda b, name, body: (200, {"ok": True}))
    for address in ("fpga-4", f"tt-{FPGA4}"):
        assert c.get(f"/api/board/{address}/designs").status_code == 200
        assert c.get(f"/ws/board/{address}/serial")["X-Accel-Redirect"] == "/_tt-serial/10.21.2.13"
    assert asked == ["fpga-4", "fpga-4"]
    # a load through one address is seen at both
    assert c.post("/api/board/fpga-4/designs/tt_um_x/enable", data=b"{}", content_type="application/json").status_code == 200
    c.get(f"/api/board/tt-{FPGA4}/designs")
    assert len(asked) == 3
    assert c.get("/board/tt-ffffffffffffffff/").status_code == 404


@pytest.mark.django_db
def test_the_pages_load_the_no_picture_script_and_every_player_has_the_id_it_needs(c, commander):
    """Issue #60: a board with no stream showed a player that never starts."""
    verified_pi("pi-sw2-p13", ("tt", "tt-fpga", REAL_FPGA))
    for path in ("/", f"/board/tt-{FPGA4}/"):
        html = c.get(path).content.decode()
        assert '/static/js/no-picture.js"' in html and finders.find("js/no-picture.js")
        assert all(' id="' in tag.split(">")[0] for tag in html.split("<video")[1:])
    assert 'id="tt-video"' in html and 'id="refresh-tt-video"' in html  # the button the script listens to


@pytest.mark.django_db
def test_the_boards_a_visitor_can_use_come_first(c):
    chip_row("tt03p5", title="Tiny Tapeout 3.5")
    chip_row()
    checked_pi("pi-sw2-p7", tt(CHIP6B, "asic"), "fail")
    verified_pi("pi-sw2-p6", tt(CHIP6, "asic", shuttle="tt06"))
    tiles = section(c.get("/").content.decode(), "asic")
    assert tiles.index(CHIP6) < tiles.index(CHIP6B) < tiles.index("Tiny Tapeout 3.5")


@pytest.mark.django_db
def test_every_row_of_a_chip_leads_to_the_boards_that_carry_it(c):
    chip_row()
    chip_row(slug="tt06-again", title="Tiny Tapeout 6 again")
    verified_pi("pi-sw2-p6", tt(CHIP6, "asic", shuttle="tt06"))
    assert section(c.get("/").content.decode(), "asic").count("<article") == 1
    for address in ("tt06", "tt06-again"):
        assert "Boards here with this chip" in c.get(f"/board/{address}/").content.decode()


@pytest.mark.django_db
def test_a_chip_rows_pcb_is_not_said_of_a_board_that_did_not_name_its_own(c):
    chip_row()
    verified_pi("pi-sw2-p6", tt(CHIP6, "asic", shuttle="tt06"))
    html = c.get(f"/board/tt-{CHIP6}/").content.decode()
    assert "a row&#x27;s word" not in html and "<dt>PCB</dt>" not in html


@pytest.mark.django_db
def test_a_board_that_is_not_offered_says_when_its_check_ran(c):
    chip_row()
    checked_pi("pi-sw2-p6", tt(CHIP6, "asic", shuttle="tt06"), "fail")
    tiles = section(c.get("/").content.decode(), "asic")
    assert tiles.count("<article") == 1 and "not offered: did not pass its boot check" in tiles and "Checked when its Raspberry Pi last started, <time" in tiles
    html = c.get(f"/board/tt-{CHIP6}/").content.decode()
    assert "<dt>Boot check</dt><dd>fail; checked when its Raspberry Pi last started, <time" in html
    assert "Boards here with this chip" in c.get("/board/tt06/").content.decode()


# --- the order, and what can be used now (issue #216) -------------------------------------------------


def usable_line(html, name):
    return html.split(f'id="tt-usable-{name}">')[1].split("</p>")[0]


def serials(*, start=0x10):
    """A USB serial for each call, unlike any other here."""
    while True:
        yield f"{start:016x}"
        start += 1


@pytest.mark.django_db
def test_in_each_group_the_newest_chip_comes_first(c):
    new = serials()
    for host, shuttle in enumerate(("tt07", "ttgf0p2", "tt99", "tt03p5", "ttgf0p3", "", "tt10"), 1):
        verified_pi(f"pi-sw2-p{host}", tt(next(new), "asic", shuttle=shuttle))
    checked_pi("pi-sw2-p20", tt(next(new), "asic", shuttle="tt08"), "fail")
    checked_pi("pi-sw2-p21", tt(next(new), "asic", shuttle="ttsky25b"), "fail")
    for shuttle in ("tt04", "ttsky25a", "tt09"):
        chip_row(shuttle, title=f"Row {shuttle}")
    with_controls, reported, not_connected = [], [], []
    for card in section(c.get("/").content.decode(), "asic").split("<article")[1:]:
        group = with_controls if "Use this board" in card else not_connected if "Row " in card else reported
        assert not (reported and group is with_controls) and not (not_connected and group is not not_connected)
        group.append(next((s for s in ("tt03p5", "tt04", "tt07", "tt08", "tt09", "tt10", "tt99", "ttgf0p2", "ttgf0p3",
                                       "ttsky25a", "ttsky25b") if f"({s})" in card or f"Row {s}" in card), ""))
    # tt99 is in no list: newer than the list. A board that named no chip is last.
    assert with_controls == ["tt99", "ttgf0p3", "ttgf0p2", "tt10", "tt07", "tt03p5", ""]
    assert reported == ["ttsky25b", "tt08"]
    assert not_connected == ["ttsky25a", "tt09", "tt04"]


@pytest.mark.django_db
def test_a_rows_own_place_wins_over_the_age_of_its_chip(c):
    for shuttle, order in (("tt04", 2), ("tt05", 1), ("ttgf0p3", 0)):
        chip_row(shuttle, title=f"Row {shuttle}", sort_order=order)
    tiles = section(c.get("/").content.decode(), "asic")
    assert tiles.index("Row tt05") < tiles.index("Row tt04") < tiles.index("Row ttgf0p3")


@pytest.mark.django_db
def test_the_top_of_the_list_names_the_chips_and_fpga_boards_that_can_be_used(c):
    chip_row("tt05", title="Tiny Tapeout 5")
    verified_pi("pi-sw2-p6", tt(CHIP6, "asic", shuttle="tt06"))
    verified_pi("pi-sw2-p7", tt(CHIP6B, "asic", shuttle="tt06"))
    verified_pi("pi-sw2-p9", tt("00000000000000f1", "asic", shuttle="ttgf0p2", tinytapeout_die="ttgf0p2-powergate"))
    checked_pi("pi-sw2-p8", tt("00000000000000f2", "asic", shuttle="tt08"), "fail")
    verified_pi("pi-sw2-p13", ("tt", "tt-fpga", REAL_FPGA))
    html = c.get("/").content.decode()
    assert usable_line(html, "chips") == (
        'Chips you can use now: <a href="/#card-tt-00000000000000f1">Tiny Tapeout GF 0.2 (ttgf0p2-powergate)</a>, '
        f'<a href="/#card-tt-{min(CHIP6, CHIP6B)}">Tiny Tapeout 6</a> (2 boards).')
    assert f'<a href="/#card-tt-{FPGA4}">TT FPGA demo board {FPGA4}</a>.' in usable_line(html, "fpga")
    for link in (f"card-tt-{CHIP6}", f"card-tt-{FPGA4}", "card-tt-00000000000000f1"):
        assert f'<article id="{link}"' in html


@pytest.mark.django_db
def test_the_chips_that_can_be_used_are_named_the_newest_first_and_one_without_a_name_last(c):
    """Whatever place a KianV row gives its board in its own section."""
    Board.objects.create(slug="kianv-1", kind="kianv", usb_serial=CHIP6, shuttle="tt06", title="K", sort_order=1)
    verified_pi("pi-sw2-p6", tt(CHIP6, "asic", shuttle="tt06"))
    verified_pi("pi-sw2-p7", tt("00000000000000f1", "asic"))
    verified_pi("pi-sw2-p9", tt("00000000000000f2", "asic", shuttle="ttsky25b"))
    html = c.get("/").content.decode()
    assert usable_line(html, "chips") == (
        'Chips you can use now: <a href="/#card-tt-00000000000000f2">Tiny Tapeout SKY 25b</a>, '
        '<a href="/#card-kianv-1">Tiny Tapeout 6</a>, '
        '<a href="/#card-tt-00000000000000f1">a chip that did not give its name (board 00000000000000f1)</a>.')


@pytest.mark.django_db
def test_the_top_of_the_list_says_when_nothing_can_be_used(c):
    chip_row()
    html = c.get("/").content.decode()
    assert "No board with a Tiny Tapeout chip can be used just now" in usable_line(html, "chips")
    assert "No FPGA board can be used just now" in usable_line(html, "fpga")


@pytest.mark.django_db
def test_every_card_has_a_line_about_its_board(c):
    Board.objects.create(slug="tt05", kind="asic", shuttle="tt05", title="Tiny Tapeout 5", blurb="The row's line")
    Board.objects.create(slug="tt04", kind="asic", shuttle="tt04", title="Tiny Tapeout 4")
    verified_pi("pi-sw2-p6", tt(CHIP6, "asic", shuttle="tt06"))
    verified_pi("pi-sw2-p13", ("tt", "tt-fpga", REAL_FPGA))
    html = c.get("/").content.decode()
    tiles = section(html, "asic")
    assert "<h2>Tiny Tapeout ASIC boards <small>ASIC: a chip with its designs built in" in tiles
    assert tiles.count("many people&#x27;s designs on one chip") == 2 and "The row&#x27;s line" in tiles
    assert "it runs the design you load into it" in section(html, "fpga")


@pytest.mark.django_db
def test_the_page_of_a_chip_that_is_not_connected_leads_to_those_that_can_be_used(c):
    """It offered "Select a design on the chip and drive it"."""
    chip_row("tt05", title="Tiny Tapeout 5")
    chip_row()
    verified_pi("pi-sw2-p6", tt(CHIP6, "asic", shuttle="tt06"))
    html = c.get("/board/tt05/").content.decode()
    assert 'id="tt-how-to"' not in html and "select-design.html" not in html
    assert f'<a href="/#card-tt-{CHIP6}">Tiny Tapeout 6</a>' in usable_line(html, "chips")
    for address in ("tt06", f"tt-{CHIP6}"):  # the chip's page names its boards itself, and a board is there
        html = c.get(f"/board/{address}/").content.decode()
        assert 'id="tt-usable-chips"' not in html and "select-design.html" in html


@pytest.mark.django_db
def test_a_board_with_no_controls_does_not_say_how_to_use_them(c):
    checked_pi("pi-sw2-p13", ("tt", "tt-fpga", REAL_FPGA), "fail")
    assert 'id="tt-how-to"' not in c.get(f"/board/tt-{FPGA4}/").content.decode()
