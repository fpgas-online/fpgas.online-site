"""A hold keeps one board from visitors for a while, although it works (issue #256): fleet.services.held and
manage.py board_hold."""

import datetime
import io
import json
import re

import pytest
from django.core.management import CommandError, call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import Client
from django.utils import timezone
from fleet.models import BoardHold, BootEvent, Machine, SitePowerCycle
from fleet.services import held, offered_hosts
from pibfpgas.poe import registered_on

from fleet import recovery
from tests.fleet_pis import verified_detail, verified_pi

DNA = "0x0054b48664b04854"
WILLOW = ("acorn", "cle-215+", {"dna": DNA})
OTHER = ("acorn", "cle-215+", {"dna": "0x00200c8664b04854"})
TT_SERIAL = "de641070db746f27"
TT = ("tt", "tt-asic", {"chip": "asic", "shuttle": "tt07", "usb_serial": TT_SERIAL})
HOST, NEXT = "pi-sw2-p46", "pi-sw2-p9"


@pytest.fixture
def c(db):
    return Client(HTTP_HOST="welland.fpgas.online")


def hold(*args):
    out = io.StringIO()
    call_command("board_hold", *args, stdout=out)
    return out.getvalue()


def hold_set(label=DNA, minutes=45, why="fallback test"):
    return hold("set", label, "--minutes", str(minutes), "--by", "fo-acorn", "--why", why)


def over():
    """The time of every hold has come."""
    BoardHold.objects.update(until=timezone.now() - datetime.timedelta(seconds=1))


def get(c, path):
    return c.get(path).content.decode()


WORDS = re.compile(r"held for maintenance until \d\d:\d\d UTC, in 4[45] min")


def test_a_held_board_is_off_the_list_and_its_page_says_until_when(c):
    verified_pi(HOST, WILLOW)
    assert "Use this board" in get(c, "/fpgas/") and c.get(f"/fpgas/{HOST}.html").status_code == 200
    assert WORDS.search(hold_set())
    html = get(c, "/fpgas/")
    assert "Use this board" not in html and "not-ready" not in html
    line = html.split('<p id="held">')[1].split("</p>")[0]
    assert WORDS.search(line) and f'<a href="{HOST}.html">acorn-willow</a> is held' in line
    response = c.get(f"/fpgas/{HOST}.html")
    page = response.content.decode()
    assert response.status_code == 404 and "<h1>acorn-willow is held for maintenance</h1>" in page and WORDS.search(page)
    assert "wssh" not in page and "away-reset" not in page and 'content="300; url=' in page
    assert "fallback test" not in page and "fo-acorn" not in page


def test_an_upload_to_a_held_board_is_refused_with_the_same_sentence(c):
    verified_pi(HOST, WILLOW)
    hold_set()
    address = f"/pibup/upload?host={HOST}"
    said = c.post(address, HTTP_ACCEPT="application/json")
    assert said.status_code == 404 and WORDS.search(said.json()["error"]) and "nothing was uploaded" in said.json()["error"]
    page = c.post(address)
    assert page.status_code == 404 and "Nothing was uploaded" in page.content.decode() and WORDS.search(page.content.decode())


def test_a_held_tiny_tapeout_board_has_no_controls_and_says_why(db, settings):
    c = Client(HTTP_HOST=settings.TTSITE_HOST)
    verified_pi(HOST, TT)
    address = f"/board/tt-{TT_SERIAL}/"
    assert 'id="tt-commander-panel"' in get(c, address)
    hold_set(TT_SERIAL)
    page = get(c, address)
    assert WORDS.search(page) and 'data-waiting=""' in page
    assert 'id="tt-commander-panel"' not in page and 'id="tt-power"' not in page and "ssh-password" not in page
    assert WORDS.search(get(c, "/"))


def test_a_hold_outlives_a_restart_and_a_check_that_passes(c):
    m = verified_pi(HOST, WILLOW)
    hold_set()
    Machine.objects.filter(pk=m.pk).update(online=False, last_seen=timezone.now() - datetime.timedelta(minutes=1))
    assert WORDS.search(get(c, f"/fpgas/{HOST}.html"))
    Machine.objects.filter(pk=m.pk).update(online=True, last_seen=timezone.now(), last_boot_id="b2")
    BootEvent.objects.create(machine=m, boot_id="b2", stage="fpga-verified", ts=timezone.now(),
                             detail={"result": "pass", **verified_detail([WILLOW])})
    assert offered_hosts() == {} and WORDS.search(get(c, f"/fpgas/{HOST}.html"))


def test_a_check_that_cannot_read_the_boards_value_does_not_end_the_hold(c):
    m = verified_pi(HOST, WILLOW)
    hold_set()
    BootEvent.objects.create(machine=m, boot_id="b1", stage="fpga-verified", ts=timezone.now(),
                             detail={"result": "pass", **verified_detail([("acorn", "cle-215+")])})
    assert offered_hosts() == {}


def test_a_hold_follows_the_board_to_another_pi(c):
    verified_pi(HOST, WILLOW)
    hold_set()
    moved = verified_pi(NEXT, WILLOW)
    assert offered_hosts() == {} and moved.pk in held()


def test_a_hold_ends_by_itself(c):
    verified_pi(HOST, WILLOW)
    hold_set()
    over()
    assert c.get(f"/fpgas/{HOST}.html").status_code == 200 and "Use this board" in get(c, "/fpgas/")
    assert "ended  acorn-willow" in hold("list")


def test_a_board_that_is_not_held_keeps_every_control(c, settings):
    """Tim's rule: no fix takes a visitor's controls away."""
    verified_pi(HOST, WILLOW)
    verified_pi(NEXT, OTHER)
    verified_pi("pi-sw2-p7", TT)
    tt = Client(HTTP_HOST=settings.TTSITE_HOST)
    strip = re.compile(r'<time .*?</time>|name="csrfmiddlewaretoken" value="[^"]*"')
    pages = [(c, f"/fpgas/{NEXT}.html"), (tt, f"/board/tt-{TT_SERIAL}/"), (c, f"/pibup/upload?host={NEXT}")]
    before = [strip.sub("", get(client, path)) for client, path in pages]
    hold_set()
    assert [strip.sub("", get(client, path)) for client, path in pages] == before
    assert set(offered_hosts()) == {"pi-sw2-p7", NEXT}


def test_a_hold_is_no_lock_on_the_switch_port(c):
    """Tim, 16 October 2026: every access port is always switchable."""
    verified_pi(HOST, WILLOW)
    hold_set()
    assert registered_on(2, 46)


def test_the_data_for_programs_says_who_holds_it_and_why(c):
    m = verified_pi(HOST, WILLOW)
    other = verified_pi(NEXT, OTHER)
    hold_set()
    entries = {e["hostname"]: e for e in c.get("/fleet/registry.json").json()["machines"]}
    assert entries[HOST]["offered"] is False and entries[HOST]["condition"] == "operational"
    assert entries[HOST]["held"]["by"] == "fo-acorn" and entries[HOST]["held"]["why"] == "fallback test"
    assert datetime.datetime.fromisoformat(entries[HOST]["held"]["until"]) > timezone.now()
    assert entries[NEXT]["offered"] is True and entries[NEXT]["held"] is None
    one = c.get(f"/fleet/{m.serial}/machine.json").json()["machine"]
    assert one["held"] == entries[HOST]["held"] and one["offered"] is False and one["board_page"] is None
    assert WORDS.search(one["offered_reason"]) and "by fo-acorn: fallback test" in one["offered_reason"]
    assert c.get(f"/fleet/{other.serial}/machine.json").json()["machine"]["held"] is None
    for page in ("/fleet/", f"/fleet/{m.serial}/"):
        assert "by fo-acorn: fallback test" in get(c, page)


@pytest.mark.parametrize("label", [DNA, "acorn-willow", f"acorn-willow {DNA}"])
def test_the_command_takes_what_the_label_says(c, label):
    verified_pi(HOST, WILLOW)
    hold_set(label)
    assert BoardHold.objects.get().board == DNA
    hold("clear", label, "--by", "fo-acorn", "--why", "test over")
    assert list(offered_hosts()) == [HOST]
    ended = BoardHold.objects.get()
    assert (ended.cleared_by, ended.cleared_why) == ("fo-acorn", "test over") and ended.cleared_at


def test_the_command_guesses_nothing(c):
    verified_pi(HOST, WILLOW)
    verified_pi(NEXT, ("fomu", "evt"))
    for label, says in (("acorn-wil", "no Raspberry Pi has reported"), ("Fomu", "no value that its boot check reads"),
                        ("", "no Raspberry Pi has reported")):
        with pytest.raises(CommandError, match=says):
            hold_set(label)
    for minutes in (0, -5, 721):
        with pytest.raises(CommandError, match="1 to 720"):
            hold_set(minutes=minutes)
    with pytest.raises(CommandError, match="--why must say something"):
        hold_set(why=" ")
    with pytest.raises(CommandError, match="no hold runs"):
        hold("clear", DNA, "--by", "x", "--why", "y")
    assert not BoardHold.objects.exists()


def test_a_new_hold_takes_the_place_of_the_one_that_runs(c):
    verified_pi(HOST, WILLOW)
    hold_set()
    assert "in place of the hold it had" in hold_set(minutes=10, why="shorter")
    running, = BoardHold.objects.filter(cleared_at=None)
    assert running.why == "shorter" and running.until - timezone.now() <= datetime.timedelta(minutes=11)
    listed = hold("list")
    assert re.search(r"HELD   acorn-willow \S+: held .* by fo-acorn: shorter", listed) and "held anew" in listed


def test_the_site_does_not_power_cycle_a_held_board_by_itself(c, monkeypatch):
    m = verified_pi(HOST, WILLOW)
    BootEvent.objects.all().delete()
    Machine.objects.filter(pk=m.pk).update(booted_at=timezone.now())
    event = BootEvent.objects.create(machine=m, boot_id="b1", stage="fpga-verified", ts=timezone.now(), detail={
        "result": "fail", **verified_detail([WILLOW], "fail"), "board0_tests": "power-cycle=fail"})
    event.refresh_from_db()
    monkeypatch.setattr(recovery, "switched_off", lambda: False)
    hold_set()
    assert recovery.power_cycle_once(event) is None and not SitePowerCycle.objects.exists()


def test_pages_ask_once_when_nothing_is_held(c, django_assert_num_queries):
    verified_pi(HOST, WILLOW)
    with django_assert_num_queries(1):
        assert held() == {}


@pytest.mark.django_db(transaction=True)
def test_the_migration_goes_back_and_forth():
    verified_pi(HOST, WILLOW)
    hold_set()
    try:
        MigrationExecutor(connection).migrate([("fleet", "0010_machine_per_port")])  # the way back in the pull request
        assert "fleet_boardhold" not in connection.introspection.table_names()
        assert Machine.objects.filter(hostname=HOST).exists()
    finally:
        MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes("fleet"))
    assert not BoardHold.objects.exists()
    assert json.loads(Client(HTTP_HOST="welland.fpgas.online").get("/fleet/registry.json").content)["machines"][0]["held"] is None
