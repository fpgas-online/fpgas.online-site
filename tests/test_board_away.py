"""What a board's address answers while the board is not offered, and every other unknown address (issue #217): always
a 404, and always a page that says what is going on and leads on."""

import datetime
import io

import pytest
from django.core.management import call_command
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from fleet.models import GatewayRecord, Machine
from fleet.services import RESTART_WITHIN

from pibfpgas import away
from tests.fleet_pis import machine, registered, verified, verified_pi, verifying

HOST = "pi-sw2-p46"
PAGE = f"/fpgas/{HOST}.html"
ACORN = ("acorn", "cle-215+", {"dna": "0x00200c8664b04854"})
RELOAD = f'<meta http-equiv="refresh" content="30; url={PAGE}">'


@pytest.fixture
def c(db):
    return Client(HTTP_HOST="welland.fpgas.online")


def acorn(**changes):
    """An Acorn whose check passed in the boot "b1", its Pi's row then changed as `changes` say."""
    m = verified_pi(HOST, ACORN, serial="10000000abcdef01")
    Machine.objects.filter(pk=m.pk).update(**changes)
    return m


def ago(**span):
    return timezone.now() - datetime.timedelta(**span)


def page(c, path=PAGE):
    response = c.get(path)
    html = response.content.decode()
    assert response.status_code == 404
    # the controls exist only while the check has passed, and every such page leads on
    assert "wssh" not in html and 'type="submit"' not in html
    assert 'href="/fpgas/"' in html and 'href="https://fpgas.online/"' in html
    return html


def test_after_a_reset_the_page_says_the_board_restarts_and_loads_itself_again(c):
    acorn(online=False, last_seen=ago(minutes=1))
    html = page(c)
    assert "<h1>acorn-holly is not answering just now</h1>" in html
    assert "about two minutes" in html and ">1 min ago</time>" in html
    assert RELOAD in html and 'href="/fleet/10000000abcdef01/"' in html


def test_a_pi_back_from_a_restart_is_starting_and_then_being_checked(c):
    m = acorn(last_boot_id="b2")
    html = page(c)
    assert "<h1>acorn-holly is starting</h1>" in html and RELOAD in html
    verifying(m)
    html = page(c)
    assert "<h1>acorn-holly is being checked</h1>" in html and RELOAD in html


def test_the_reload_finds_the_board_once_its_check_has_passed(c):
    acorn()
    assert c.get(PAGE).status_code == 200


def test_a_board_whose_check_did_not_pass_says_so_and_does_not_reload(c):
    registered("10000000abcdef02", HOST, "fail")
    html = page(c)
    assert f"<h1>{HOST} cannot be used now</h1>" in html  # no check ever named its board
    assert "did not pass" in html and "http-equiv" not in html


def test_a_pi_silent_for_longer_than_a_restart_is_not_said_to_be_restarting(c):
    acorn(last_seen=timezone.now() - RESTART_WITHIN - datetime.timedelta(minutes=1))
    html = page(c)
    assert "switched off or has a fault" in html and "two minutes" not in html and "http-equiv" not in html


def link(m, name, **span):
    GatewayRecord.objects.create(site="welland", kind="port", switch=2, port=46, hostname=HOST, machine=m,
                                 at=ago(**span), doc={"link": name})


def test_a_pi_silent_for_a_day_is_waited_for_once_its_power_was_cut_and_restored(c):
    """Issue #238: until it checks in again only the switch says that it starts."""
    m = acorn(online=False, last_seen=ago(days=1))
    link(m, "up", days=2)  # from before it was last heard
    link(m, "down", minutes=2)
    assert "switched off or has a fault" in page(c)
    link(m, "up", minutes=1)
    html = page(c)
    assert "Its network connection came up" in html and ">1 min ago</time>, so it is probably starting: that takes" in html
    assert "If somebody pressed" not in html and RELOAD in html


def test_a_link_from_before_the_pi_was_last_heard_says_nothing_of_a_restart(c):
    m = acorn(online=False, last_seen=ago(minutes=8))
    link(m, "up", minutes=10)
    html = page(c)
    assert "If somebody pressed Reset" in html and "network connection" not in html


def test_a_link_that_went_down_again_and_stays_down_is_not_waited_for(c):
    m = acorn(online=False, last_seen=ago(days=1))
    link(m, "up", minutes=5)
    link(m, "down", seconds=20)  # a Pi that starts drops it for a moment
    assert "probably starting" in page(c)
    GatewayRecord.objects.filter(doc__link="down").update(at=ago(minutes=4))
    assert "switched off or has a fault" in page(c)


def test_a_pi_whose_link_keeps_coming_up_is_not_waited_for_for_ever(c):
    m = acorn(online=False, last_seen=ago(days=1))
    for minutes in (1, 9, 17, 25):
        link(m, "bounced", minutes=minutes)
    assert "switched off or has a fault" in page(c)


RESET = (
    '<button id="away-reset" type="button" data-port="46" data-switch="2" data-page="/fpgas/pi-sw2-p46.html" '
    'data-state="%s" data-again="30">Reset</button>'
)


def test_a_board_that_does_not_come_back_by_itself_has_a_reset(c, settings):
    """Each state in turn: a power cut helps none of those without the button, and makes a start longer."""
    m = acorn(online=False, last_seen=ago(days=1))
    assert RESET % away.GONE in page(c) and "js/away.js" in page(c)
    Machine.objects.filter(pk=m.pk).update(last_seen=ago(minutes=3))
    assert "not answering just now" in page(c) and "away-reset" not in page(c)
    Machine.objects.filter(pk=m.pk).update(online=True, last_seen=timezone.now(), last_boot_id="b2")
    assert "is starting" in page(c) and "away-reset" not in page(c)
    verifying(m)
    assert "is being checked" in page(c) and "away-reset" not in page(c)
    m.events.filter(stage="fpga-verifying").update(ts=ago(minutes=20))
    assert RESET % away.STUCK in page(c)
    verified(m, "fail")
    assert RESET % away.FAILED in page(c)
    settings.SETUP_PORT = 46
    assert "sets up its Raspberry Pis" in page(c) and "away-reset" not in page(c)


@pytest.mark.parametrize("result", ["fail", None])
def test_while_the_pi_still_counts_as_checked_in_its_port_says_that_it_was_reset(c, result):
    """Somebody else's reset: a second one would cut the start short."""
    m = acorn(last_boot_id="b2", booted_at=ago(minutes=40))
    verifying(m, minutes=-39)
    if result:
        verified(m, result, minutes=-35)
    link(m, "up", minutes=41)  # of that start
    link(m, "bounced", minutes=10)
    assert "away-reset" in page(c), "the Pi has been heard since"
    Machine.objects.filter(pk=m.pk).update(last_seen=ago(minutes=1))
    link(m, "up", seconds=20)
    html = page(c)
    assert "acorn-holly is not answering just now" in html and RELOAD in html and "away-reset" not in html
    verifying(m, boot_id="b3")
    Machine.objects.filter(pk=m.pk).update(last_boot_id="b3", booted_at=timezone.now(),
                                             last_seen=timezone.now())
    assert "is being checked" in page(c)


def test_a_pi_on_the_setup_port_is_not_said_to_have_failed(c, settings):
    settings.SETUP_PORT = 46
    acorn()
    html = page(c)
    assert "sets up its Raspberry Pis" in html and "did not pass" not in html and "http-equiv" not in html


@pytest.mark.parametrize("changes", [{}, {"online": False}])
def test_a_board_with_a_tiny_tapeout_chip_leads_to_its_page_there(c, changes, settings):
    serial = "de641070db746f27"
    m = verified_pi(HOST, ("tt", "tt-asic", {"chip": "asic", "shuttle": "tt07", "usb_serial": serial}))
    Machine.objects.filter(pk=m.pk).update(**changes)
    html = page(c)
    assert "is on the Tiny Tapeout site</h1>" in html and "http-equiv" not in html
    assert f'href="https://{settings.TTSITE_HOST}/board/tt-{serial}/"' in html


def test_at_a_site_without_the_tiny_tapeout_pages_nothing_leads_there(c, settings):
    settings.TTSITE_HOST = ""
    verified_pi(HOST, ("tt", "tt-asic", {"chip": "asic", "shuttle": "tt07", "usb_serial": "de641070db746f27"}))
    verified_pi("pi-sw2-p9", ("tt", "tt-fpga", {"chip": "fpga", "usb_serial": "4df39a7a6856f86f"}), serial="fpga")
    html = page(c)
    assert f"<h1>{HOST} cannot be used now</h1>" in html and "no board that this site has a page for" in html
    board = c.get("/fpgas/pi-sw2-p9.html").content.decode()
    assert 'id="upform"' in board  # its design cannot be loaded anywhere else
    for shown in (html, board, c.get("/fpgas/").content.decode()):
        assert "https:///" not in shown and "tinytapeout.fpgas.online" not in shown


@pytest.mark.parametrize("detail", [
    {"board0": "garbage"},  # not a board's entry
    {"board0": "tt tt-unknown pass", "board0_identity_kind": "tt"},  # no USB serial: the Tiny Tapeout site has no page
])
def test_a_check_that_found_nothing_to_show_is_not_said_to_be_running(c, detail):
    m = machine("odd", HOST, boot_id="b1")
    m.events.create(boot_id="b1", stage="fpga-verified", ts=timezone.now(), detail={"result": "pass", **detail})
    html = page(c)
    assert f"<h1>{HOST} cannot be used now</h1>" in html and "http-equiv" not in html and "away-reset" not in html
    assert "no board that this site has a page for" in html and "Tiny Tapeout site" not in html


def test_a_chip_beside_an_entry_that_cannot_be_read_is_named_alone(c):
    serial = "de641070db746f27"
    m = machine("two", HOST, boot_id="b1")
    m.events.create(boot_id="b1", stage="fpga-verified", ts=timezone.now(), detail={
        "result": "pass", "board0": "garbage", "board1": "tt tt-asic pass", "board1_identity_kind": "tt",
        "board1_identity_chip": "asic", "board1_identity_usb_serial": serial})
    html = page(c)
    assert f"/board/tt-{serial}/" in html and "not readable" not in html and "garbage" not in html


@pytest.mark.parametrize("running", [False, True])
def test_a_check_that_never_ends_stops_the_reload_and_says_so(c, running):
    m = acorn(last_boot_id="b2", booted_at=ago(minutes=5))
    if running:
        verifying(m)
    assert RELOAD in page(c)
    Machine.objects.filter(pk=m.pk).update(booted_at=ago(minutes=20))
    m.events.filter(stage="fpga-verifying").update(ts=ago(minutes=20))
    html = page(c)
    assert "<h1>acorn-holly cannot be used now</h1>" in html and "http-equiv" not in html
    assert ">20 min ago</time>" in html and "still not ended" in html


def test_a_check_that_is_run_again_later_is_not_said_to_be_stuck(c):
    verifying(acorn(last_boot_id="b2", booted_at=ago(days=15)))
    html = page(c)
    assert "<h1>acorn-holly is being checked</h1>" in html and RELOAD in html


def test_a_name_another_pi_takes_meanwhile_is_no_server_error(c, monkeypatch):
    """The page reloads just while Pis register again: the machine found first may have lost the name a query later."""
    acorn(online=False)
    monkeypatch.setattr(away, "reporting_machines", lambda serials: [])
    assert "There is no board at this address" in page(c)


def test_a_gateway_clock_set_back_is_no_server_error(c):
    acorn(online=False, last_seen=timezone.now() + datetime.timedelta(minutes=30))
    assert "by a clock" in page(c)


def test_a_failed_upload_stands_until_it_is_read(rf, db):
    """Without JavaScript the answer to an upload is this page: it does not load the board's page over it."""
    acorn(online=False)
    html = away.away(rf.post("/pibup/upload"), HOST, uploading=True).content.decode()
    assert "Nothing was uploaded" in html and "http-equiv" not in html
    assert f'<a href="{PAGE}">See whether the board is ready</a>' in html


def test_what_a_pi_sent_is_shown_as_text(c):
    acorn(online=False)
    m = machine("odd", "pi-sw2-p9", boot_id="b9")
    m.events.create(boot_id="b1", stage="fpga-verified", ts=timezone.now(), detail={
        "result": "pass", "board0": "tt tt-fpga pass", "board0_identity_kind": "tt", "board0_identity_chip": "fpga",
        "board0_identity_usb_serial": "<script>x</script>"})
    html = page(c, "/fpgas/pi-sw2-p9.html")
    assert "<script>x" not in html and "&lt;script&gt;x" in html


@pytest.mark.parametrize("name", ["pi-sw2-p99", "pi42", "gateway", "pi-sw2-p046", "nope"])
def test_an_address_no_board_has_says_so(c, name):
    acorn()
    machine("gw", "gateway")  # registered, and its name is no board's address
    html = page(c, f"/fpgas/{name}.html")
    assert "There is no board at this address" in html and "http-equiv" not in html and name not in html


def test_any_other_unknown_address_is_a_page_of_the_site(c):
    html = page(c, "/fpgas/no/such/page")
    assert "There is no page at this address" in html


@pytest.mark.django_db
def test_an_unknown_address_under_the_tiny_tapeout_name_is_a_page_of_that_site(settings):
    response = Client(HTTP_HOST=settings.TTSITE_HOST).get("/board/nope/")
    html = response.content.decode()
    assert response.status_code == 404 and "There is no page at this address" in html
    assert 'class="tt-header"' in html and 'href="/fpgas/"' not in html and 'href="https://fpgas.online/"' in html


def test_the_list_names_the_boards_that_are_probably_back_in_minutes(c, settings):
    """Issue #250: who pressed Reset looks for the board there."""
    def line():
        html = c.get("/fpgas/").content.decode()
        return html.split('<p id="not-ready">')[1].split("</p>")[0] if "not-ready" in html else ""

    m = acorn()
    assert line() == "", "it is offered"
    assert "Every board below passed" in c.get("/fpgas/").content.decode()
    Machine.objects.filter(pk=m.pk).update(online=False, last_seen=ago(minutes=1))
    assert line().endswith(f'<a href="{HOST}.html">acorn-holly</a> (not answering just now).')
    assert "Every board below passed" not in c.get("/fpgas/").content.decode(), "there is none"
    Machine.objects.filter(pk=m.pk).update(online=True, last_seen=timezone.now(), last_boot_id="b2")
    assert line().endswith("(starting).")
    verifying(m)
    assert line().endswith("(being checked).")
    settings.SETUP_PORT = 46
    assert line() == ""


@pytest.mark.parametrize("why", ["switched off", "never ended", "failed"])
def test_the_list_names_no_board_that_waiting_does_not_help(c, why):
    if why == "switched off":
        acorn(online=False, last_seen=ago(days=1))
    else:
        m = acorn(last_boot_id="b2")
        verifying(m, minutes=-40)
        if why == "failed":
            verified(m, "fail", minutes=-36)
    assert "not-ready" not in c.get("/fpgas/").content.decode()


def test_the_list_names_no_board_of_the_tiny_tapeout_site_and_none_without_a_name(c):
    chip = {"chip": "asic", "shuttle": "tt07", "usb_serial": "de641070db746f27"}
    for m in (verified_pi("pi-sw2-p7", ("tt", "tt-asic", chip), serial="tt"), machine("new", "pi-sw2-p8")):
        Machine.objects.filter(pk=m.pk).update(online=False, last_seen=ago(minutes=1))
    assert "not-ready" not in c.get("/fpgas/").content.decode()


@pytest.mark.parametrize("hostname", ["javascript:alert(1)//", "new-pi", "pi-sw2-p046"])
def test_the_list_links_only_what_can_be_a_boards_address(c, hostname):
    """A Pi says its hostname itself."""
    Machine.objects.filter(pk=acorn().pk).update(hostname=hostname, last_boot_id="b2")
    html = c.get("/fpgas/").content.decode()
    assert "not-ready" not in html and hostname not in html


def test_a_board_that_was_moved_is_named_once(c):
    acorn(online=False, last_seen=ago(minutes=5))
    verified_pi("pi-sw2-p9", ACORN, serial="its-new-pi")
    html = c.get("/fpgas/").content.decode()
    assert "acorn-holly</h1>" in html and "not-ready" not in html


def test_the_lists_queries_do_not_grow_with_the_boards_that_are_away(c, django_assert_num_queries):
    def away_pis(ports):
        for port in ports:
            board = ("acorn", "cle-215+", {"dna": f"0x{port:016x}"})
            m = verified_pi(f"pi-sw2-p{port}", board, serial=f"pi{port}")
            Machine.objects.filter(pk=m.pk).update(last_boot_id="b2")

    away_pis(range(1, 3))
    with CaptureQueriesContext(connection) as two:
        assert c.get("/fpgas/").content.decode().count("(starting)") == 2
    away_pis(range(3, 23))
    with django_assert_num_queries(len(two)):
        assert c.get("/fpgas/").content.decode().count("(starting)") == 22


def test_the_lists_queries_do_not_grow_with_the_boards_whose_power_was_cut(c, django_assert_num_queries):
    """power_cut_since: one query for all the restarting boards (site issue 288)."""
    def cut_pis(ports):
        for port in ports:
            board = ("acorn", "cle-215+", {"dna": f"0x{port:016x}"})
            m = verified_pi(f"pi-sw2-p{port}", board, serial=f"pi{port}")
            Machine.objects.filter(pk=m.pk).update(last_seen=ago(seconds=30))
            GatewayRecord.objects.create(site="welland", kind="lease", switch=2, port=port, hostname=f"pi-sw2-p{port}",
                                         machine=m, at=ago(seconds=20),
                                         doc={"event": "released", "cause": "power-cycle", "family": 4,
                                              "acked_at": None})

    cut_pis(range(1, 3))
    with CaptureQueriesContext(connection) as two:
        assert c.get("/fpgas/").content.decode().count("(restarting)") == 2
    cut_pis(range(3, 23))
    with django_assert_num_queries(len(two)):
        assert c.get("/fpgas/").content.decode().count("(restarting)") == 22


def not_ready_line(c):
    html = c.get("/fpgas/").content.decode()
    return html.split('<p id="not-ready">')[1].split("</p>")[0] if "not-ready" in html else ""


@pytest.mark.parametrize("result", ["fail", None])
def test_a_board_reset_while_its_pi_still_counts_as_checked_in_is_named_in_the_list(c, result):
    """Who pressed Reset on a board whose check failed or never ended, and went back to the list, finds it there: its
    Pi counts as checked in for some minutes more, but its port came up after it was last heard."""
    m = acorn(last_boot_id="b2", booted_at=ago(minutes=40))
    verifying(m, minutes=-39)
    if result:
        verified(m, result, minutes=-35)
    assert not_ready_line(c) == "", "waiting does not help it"
    Machine.objects.filter(pk=m.pk).update(last_seen=ago(minutes=1))
    link(m, "up", seconds=20)
    assert "acorn-holly is not answering just now" in page(c)
    assert not_ready_line(c).endswith(f'<a href="{HOST}.html">acorn-holly</a> (not answering just now).')


def _reset_after_a_failed_check(m):
    verified(m, "fail", minutes=-35)
    Machine.objects.filter(pk=m.pk).update(last_seen=ago(minutes=1))
    link(m, "up", seconds=20)


def _reset_after_a_check_that_never_ended(m):
    Machine.objects.filter(pk=m.pk).update(last_seen=ago(minutes=1))
    link(m, "up", seconds=20)


def _failed(m):
    verified(m, "fail", minutes=-35)


def _silent_a_minute(m):
    Machine.objects.filter(pk=m.pk).update(online=False, last_seen=ago(minutes=1))


def _silent_a_minute_with_its_port_up(m):
    Machine.objects.filter(pk=m.pk).update(online=False, last_seen=ago(minutes=1))
    link(m, "up", seconds=20)


def _started_again(m):
    Machine.objects.filter(pk=m.pk).update(last_boot_id="b3", booted_at=timezone.now(), last_seen=timezone.now())


def _checked_again(m):
    _started_again(m)
    verifying(m, boot_id="b3")


def _held(m):
    call_command("board_hold", "set", ACORN[2]["dna"], "--minutes", "45", "--by", "fo-acorn", "--why", "a test",
                 stdout=io.StringIO())


def _held_after_a_reset_of_a_failed_check(m):
    """A hold comes before the port's word: the board stays held, not restarting."""
    _reset_after_a_failed_check(m)
    _held(m)


@pytest.mark.parametrize("then", [
    _reset_after_a_failed_check, _reset_after_a_check_that_never_ended, _failed, lambda m: None, _silent_a_minute,
    _silent_a_minute_with_its_port_up, _started_again, _checked_again, _held, _held_after_a_reset_of_a_failed_check,
], ids=lambda then: getattr(then, "__name__", "").strip("_") or "stuck")
def test_the_page_and_the_list_say_the_same_of_a_board(c, then):
    """The list names a board exactly when its page waits for it or it is held, in the words of its page
    (away_states())."""
    m = acorn(last_boot_id="b2", booted_at=ago(minutes=40))
    verifying(m, minutes=-39)
    then(m)
    state = c.get(PAGE).context["state"]
    assert (state == away.HELD) == (then in (_held, _held_after_a_reset_of_a_failed_check))
    named = {board["hostname"]: board["state"] for board in away.not_ready([])}
    if state in (*away.WAITING, away.HELD):
        assert named == {HOST: state}
    else:
        assert named == {}


def cut(m, **span):
    """The gateway's record that the power of m's port was cut by a Reset (fpgas.online-poe, cause power-cycle)."""
    GatewayRecord.objects.create(site="welland", kind="lease", switch=2, port=46, hostname=HOST, mac="98:fe:54:13:e0:75",
                                 machine=m, at=ago(**span), doc={"event": "released", "cause": "power-cycle",
                                                                 "family": 4, "acked_at": None})


def test_a_power_cut_ends_the_offer_at_once_and_the_page_says_the_board_restarts(c):
    """Site issue 288: the Pi beat 20 s ago, so it still counts as checked in, but its power was cut since."""
    m = acorn(last_seen=ago(seconds=20))
    assert c.get(PAGE).status_code == 200
    cut(m, seconds=10)
    html = page(c)
    assert "<h1>acorn-holly is restarting</h1>" in html and RELOAD in html
    assert "Its power was cut <time" in html and ", so it is restarting: that takes about two minutes" in html
    assert "last heard" not in html and "away-reset" not in html
    assert [(board["hostname"], board["state"], board["cut"]) for board in away.not_ready([])] == [
        (HOST, away.RESTARTING, True)]
    assert '<a href="pi-sw2-p46.html">acorn-holly</a> (restarting)' in c.get("/fpgas/").content.decode()


def test_after_a_power_cut_the_next_boots_first_beat_and_pass_offer_the_board_again(c):
    m = acorn(last_seen=ago(seconds=50))
    cut(m, seconds=40)
    link(m, "up", seconds=30)
    assert "Its power was cut <time" in page(c) and "and its network connection came up" in page(c)
    Machine.objects.filter(pk=m.pk).update(last_seen=timezone.now(), last_boot_id="b2")  # the new boot's first beat
    assert "is starting" in page(c)
    verifying(m, boot_id="b2")
    verified(m, "pass", boot_id="b2")
    assert c.get(PAGE).status_code == 200


def test_the_list_says_restarting_between_the_new_boots_registration_and_its_first_beat(c):
    """Site issue 331: a new boot registers before its first beat, and the registration moves last_seen alone. Until
    the beat the board is restarting: its page and the list say so, not "not answering just now"."""
    m = acorn(last_seen=ago(seconds=50))
    if any(f.name == "last_beat" for f in Machine._meta.fields):
        Machine.objects.filter(pk=m.pk).update(last_beat=ago(seconds=50))
    cut(m, seconds=40)
    # the old boot's will, then the new boot's registration: offline, and last_seen just now
    Machine.objects.filter(pk=m.pk).update(online=False, last_seen=timezone.now())
    assert [(board["hostname"], board["state"], board["cut"]) for board in away.not_ready([])] == [
        (HOST, away.RESTARTING, True)]
    assert '<a href="pi-sw2-p46.html">acorn-holly</a> (restarting)' in c.get("/fpgas/").content.decode()
    assert "<h1>acorn-holly is restarting</h1>" in page(c)


def test_a_power_cut_from_before_the_last_beat_does_not_end_the_offer(c):
    m = acorn(last_seen=ago(seconds=5))
    cut(m, seconds=30)  # a Reset of an earlier boot
    assert c.get(PAGE).status_code == 200


def test_a_board_that_never_came_back_after_a_power_cut_is_said_to_be_missing_not_restarting(c):
    """What bounds "restarting": RESTART_WITHIN after the Pi was last heard (away_state), and a port that came up
    after that only for RESTART_WITHIN (link_up_since)."""
    m = acorn(last_seen=timezone.now() - RESTART_WITHIN - datetime.timedelta(minutes=1))
    cut(m, minutes=15, seconds=50)
    html = page(c)
    assert "switched off or has a fault" in html and "restarting" not in html and "http-equiv" not in html


# Site issue 303: the restarting page says what fpgas.online-poe's records of the power cycle say, and nothing else.
# The records are written by poe's own code (snmp_switch.owed), on the switches file of a per-port-VLAN site.
POWER_SWITCHES = """switches:
  - index: 2
    model: s3300
    mgmt_host: 192.0.2.2
    access_ports: 48
    gateway_trunk_port: 51
    downstream_trunk_ports: []
    house_uplink_port: 52
"""


@pytest.fixture
def port46(tmp_path, monkeypatch):
    """HOST's port, as poe names it, on a site whose switches file has switch 2."""
    from snmp_switch.switches import requested_port

    cfg = tmp_path / "switches.yml"
    cfg.write_text(POWER_SWITCHES)
    monkeypatch.setenv("FPGAS_SWITCHES_CONFIG", str(cfg))
    return requested_port({"port": 46, "switch": 2})


def restarting_acorn():
    return acorn(online=False, last_seen=ago(minutes=1))


def power_line(html):
    import re
    from html import unescape

    found = re.findall(r'<p id="away-power">(.*?)</p>', html, re.S)
    assert len(found) <= 1
    return unescape(found[0]) if found else None  # as a visitor reads it


def clock(epoch):
    """An epoch time as the restart page writes it. From the record's own value: a second now() can be in the next
    second, and the words a second off (CI of site PR 317)."""
    return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).strftime("%H:%M:%S UTC")


def off_confirmed(ref, off_seconds=10):
    """A power cycle's owed record as poe keeps it once the switch confirmed the off: written before the off is sent,
    then moved to the switch's answer with its off_at (snmp_switch.views._cycle)."""
    from snmp_switch import owed

    rec = owed.record(ref, off_seconds, "reset")
    at = owed.now()
    return owed.reschedule(ref, rec, at + off_seconds, at)


def test_while_the_power_cycle_owes_the_port_its_on_the_page_says_when_it_comes_back(c, port46):

    restarting_acorn()
    rec = off_confirmed(port46)
    due = datetime.datetime.fromtimestamp(rec["due"], datetime.timezone.utc).strftime("%H:%M:%S UTC")
    assert power_line(page(c)) == f"Its power comes back on by itself at {due}."


def test_an_on_that_is_late_is_said_to_be_due_and_coming_not_done(c, port46):
    from django.core.cache import caches
    from snmp_switch import owed

    restarting_acorn()
    rec = off_confirmed(port46)
    rec["due"] = timezone.now().timestamp() - 20
    caches["poe"].set(owed.record_key(port46), rec)
    line = power_line(page(c))
    assert line == f"Its power was due back on at {clock(rec['due'])}, and the site switches it on by itself."
    assert "switched on again" not in line


@pytest.mark.parametrize("by, words", [
    ("reset", "by the Reset"),
    ("cycle", "by the site's power cycle"),
    ("poller", "by the switch poller"),
    ("hand", "by hand"),
])
def test_after_the_on_the_page_says_when_and_who_switched_it_on(c, port46, by, words):
    from snmp_switch import owed

    restarting_acorn()
    rec = off_confirmed(port46)
    owed.clear(port46)
    owed.finished(port46, rec, timezone.now().timestamp() - 40, by)
    line = power_line(page(c))
    assert line.startswith("Its power was switched on again <time ")
    assert line.endswith(f">40 s ago</time>, {words}.")


def test_a_later_cut_the_gateway_recorded_means_the_kept_on_is_not_said(c, port46):
    from snmp_switch import owed

    m = restarting_acorn()
    rec = off_confirmed(port46)
    owed.clear(port46)
    owed.finished(port46, rec, timezone.now().timestamp() - 300, "reset")
    # the cycle's own release, a moment after its on (a cycle whose on comes in its request): still the same cycle
    GatewayRecord.objects.create(site="welland", kind="lease", switch=2, port=46, hostname=HOST, machine=m,
                                 at=ago(seconds=290), doc={"event": "released", "cause": "power-cycle", "family": 4,
                                                           "acked_at": None})
    assert "switched on again" in power_line(page(c))
    # a cut a minute later, which poe did not make (the fleet watchdog, the switch's own interface)
    GatewayRecord.objects.create(site="welland", kind="lease", switch=2, port=46, hostname=HOST, machine=m,
                                 at=ago(seconds=240), doc={"event": "released", "cause": "power-cycle", "family": 4,
                                                           "acked_at": None})
    assert power_line(page(c)) is None


def test_with_no_record_the_page_says_nothing_of_the_power(c, port46):
    restarting_acorn()
    assert power_line(page(c)) is None


def test_records_that_cannot_be_read_leave_the_page_as_it_was(c, settings, caplog):
    restarting_acorn()  # no switches file: poe's configuration is incomplete
    html = page(c)
    assert power_line(html) is None and "is not answering just now" in html
    assert "the power cycle records could not be read" in caplog.text


def test_a_store_that_is_not_set_leaves_the_page_as_it_was(c, port46, settings, caplog):
    settings.SNMP_SWITCH_RATE_LIMIT_CACHE = None
    restarting_acorn()
    assert power_line(page(c)) is None
    assert "SNMP_SWITCH_RATE_LIMIT_CACHE is not set" in caplog.text


@pytest.mark.parametrize("rec", [{"on_at": "yesterday", "by": "reset"}, {"on_at": None, "by": "reset"},
                                 {"on_at": 1798150166.0, "by": "somebody"}, {"by": "reset"}])
def test_a_kept_cycle_that_does_not_say_when_and_by_whom_is_not_said(c, port46, rec):
    from django.core.cache import caches
    from snmp_switch import owed

    restarting_acorn()
    caches["poe"].set(owed.finished_key(port46), {"off_at": 1798150150.0, "why": "reset", "id": "x", **rec})
    assert power_line(page(c)) is None


def test_a_board_that_does_not_come_back_by_itself_does_not_ask_for_the_records(c, monkeypatch):
    acorn(last_boot_id="b2", last_seen=ago(minutes=20))  # its check never reported: not one of the waiting states
    monkeypatch.setattr(away, "power_cycle_records", lambda pi: pytest.fail("asked"))
    page(c)


@pytest.mark.parametrize("value", ["garbage", [1, 2], 5])
@pytest.mark.parametrize("key", ["record_key", "finished_key"])
def test_a_store_value_that_is_not_poes_record_leaves_the_page_as_it_was(c, port46, caplog, key, value):
    from django.core.cache import caches
    from snmp_switch import owed

    restarting_acorn()
    rec = off_confirmed(port46)  # a good record beside the bad one is not trusted either
    owed.clear(port46)
    owed.finished(port46, rec, timezone.now().timestamp() - 40, "reset")
    caches["poe"].set(getattr(owed, key)(port46), value)
    html = page(c)
    assert power_line(html) is None and "is not answering just now" in html
    assert "not poe's records" in caplog.text


def test_while_the_off_is_being_sent_the_page_says_nothing_of_the_power(c, port46):
    """Site issue 310: poe records the owed on before it sends the off; until the switch confirms it (off_at), the
    power may not have been cut at all."""
    from snmp_switch import owed

    restarting_acorn()
    owed.record(port46, 10, "reset")
    assert power_line(page(c)) is None


def test_a_kept_cycle_whose_off_was_not_answered_is_not_said_to_have_switched_the_power_on_again(c, port46):
    """Site issue 310: an off the switch did not answer, then an on it confirmed: poe keeps the cycle without off_at,
    and whether the power was cut is not known."""
    from snmp_switch import owed

    restarting_acorn()
    rec = owed.record(port46, 10, "reset")  # never moved: the off had no answer
    owed.clear(port46)
    owed.finished(port46, rec, timezone.now().timestamp() - 40, "reset")
    assert owed.last_cycle(port46)["off_at"] is None
    assert power_line(page(c)) is None
