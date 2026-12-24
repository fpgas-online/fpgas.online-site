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
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from fleet.models import BoardHold, BootEvent, Machine, SitePowerCycle
from fleet.services import HELD_LOOKBACK, held, held_words
from management.fpga import report_boards
from pibfpgas.away import not_ready
from pibfpgas.pis import offered, offered_pi
from pibfpgas.poe import registered_on

from fleet import recovery, services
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


def offered_now():
    return [pi.hostname for pi in offered()]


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
    assert offered_now() == [] and WORDS.search(get(c, f"/fpgas/{HOST}.html"))


def test_a_check_that_cannot_read_the_boards_value_does_not_end_the_hold(c):
    m = verified_pi(HOST, WILLOW)
    hold_set()
    BootEvent.objects.create(machine=m, boot_id="b1", stage="fpga-verified", ts=timezone.now(),
                             detail={"result": "pass", **verified_detail([("acorn", "cle-215+")])})
    assert offered_now() == []


def test_a_hold_follows_the_board_to_another_pi(c):
    verified_pi(HOST, WILLOW)
    hold_set()
    moved = verified_pi(NEXT, WILLOW)
    assert offered_now() == [] and moved.pk in held()


def check(m, *boards, result="pass"):
    """Another boot check of a machine, in the boot it runs."""
    return BootEvent.objects.create(machine=m, boot_id="b1", stage="fpga-verified", ts=timezone.now(),
                                    detail={"result": result, **verified_detail(list(boards))})


def test_swapped_boards_hold_the_held_one_only(c):
    """Nobody holds acorn-holly: the Pi that the hold began on does not keep it from visitors."""
    here, there = verified_pi(HOST, WILLOW), verified_pi(NEXT, OTHER)
    hold_set()
    check(here, OTHER)
    check(there, WILLOW)
    assert offered_now() == [HOST] and "acorn-willow" in get(c, "/fpgas/").split('<p id="held">')[1].split("</p>")[0]


@pytest.mark.parametrize("read", [None, DNA[:-2]])
def test_a_moved_board_stays_held_when_its_value_is_not_read(c, read):
    here, there = verified_pi(HOST, WILLOW), verified_pi(NEXT, OTHER)
    hold_set()
    check(here, OTHER)
    check(there, WILLOW)
    check(there, ("acorn", "cle-215+", {"dna": read} if read else {}))
    assert offered_now() == [HOST]
    check(here, ("acorn", "cle-215+"))  # it read acorn-holly since: the board it cannot read now is not the held one
    assert offered_now() == [HOST]


@pytest.mark.parametrize("skew", [datetime.timedelta(days=-2), datetime.timedelta(days=2)])
def test_a_pis_clock_does_not_decide_which_report_is_its_last(c, skew):
    """A Pi says when it sent a report by its own clock, which may be days off. Which reports are its newest is the
    order they arrived in (their id): a moved board whose value the next check cannot read stays held all the same."""
    here, there = verified_pi(HOST, WILLOW), verified_pi(NEXT, OTHER)
    hold_set()
    check(here, OTHER)
    for boards in ([WILLOW], [("acorn", "cle-215+")]):
        BootEvent.objects.create(machine=there, boot_id="b1", stage="fpga-verified", ts=timezone.now() + skew,
                                 detail={"result": "pass", **verified_detail(boards)})
    assert offered_now() == [HOST] and there.pk in held()


def test_a_check_that_passes_and_names_no_board_does_not_end_the_hold(c):
    """The hold is on the boards of the last report that named any; a later check that names none says nothing of
    them, so it does not put the Pi back on the list."""
    m = verified_pi(HOST, WILLOW)
    hold_set()
    BootEvent.objects.create(machine=m, boot_id="b1", stage="fpga-verified", ts=timezone.now(), detail={"result": "pass"})
    assert offered_now() == [] and WORDS.search(get(c, f"/fpgas/{HOST}.html"))


def test_a_value_in_capitals_is_the_same_value(c):
    m = verified_pi(HOST, WILLOW)
    hold_set()
    check(m, ("acorn", "cle-215+", {"dna": DNA.upper().replace("X", "x")}))
    assert offered_now() == []


def test_a_board_of_another_kind_without_a_value_is_not_the_held_one(c):
    m = verified_pi(HOST, WILLOW)
    hold_set()
    check(m, ("fomu", "evt"))
    assert offered_now() == [HOST]


def test_two_boards_on_one_pi_are_held_one_by_one(c, settings):
    tt = Client(HTTP_HOST=settings.TTSITE_HOST)
    address, panel = f"/board/tt-{TT_SERIAL}/", 'id="tt-commander-panel"'
    m = verified_pi(HOST, WILLOW, TT)
    hold_set()
    assert offered_now() == [] and panel in get(tt, address) and 'id="held"' not in get(tt, address)
    entry, = c.get("/fleet/registry.json").json()["machines"]
    assert entry["offered"] is True and entry["held"]["board"] == f"acorn-willow {DNA}"
    assert c.get(f"/fleet/{m.serial}/machine.json").json()["machine"]["board_page"].endswith(address)
    hold("clear", DNA, "--by", "x", "--why", "y")
    hold_set(TT_SERIAL)
    assert offered_now() == [HOST] and panel not in get(tt, address) and WORDS.search(get(tt, address))
    assert c.get(f"/fleet/{m.serial}/machine.json").json()["machine"]["board_page"].endswith(f"/fpgas/{HOST}.html")
    hold_set()
    entry, = c.get("/fleet/registry.json").json()["machines"]
    assert entry["offered"] is False


def test_ping_and_upload_stay_with_a_board_that_is_not_held(c, settings):
    """Ping serves the Pi: it is refused only when every board of it is held. An upload is refused when a board that
    the site it came to serves on that Pi is held: the Acorn on welland, the Tiny Tapeout board on its own site."""
    verified_pi(HOST, WILLOW, TT)
    hold_set()
    assert offered_pi(HOST) is not None and offered_pi(HOST, ttsite=True) is not None
    assert offered_pi(HOST, ttsite=False) is None
    hold("clear", DNA, "--by", "x", "--why", "y")
    hold_set(TT_SERIAL)
    assert offered_pi(HOST) is not None and offered_pi(HOST, ttsite=False) is not None
    assert offered_pi(HOST, ttsite=True) is None
    said = Client(HTTP_HOST=settings.TTSITE_HOST).post(f"/pibup/upload?host={HOST}", HTTP_ACCEPT="application/json")
    assert said.status_code == 404 and WORDS.search(said.json()["error"])
    hold_set()
    assert offered_pi(HOST) is None


def test_a_pi_whose_page_is_held_is_offered_only_for_a_tiny_tapeout_board(c):
    """Two Acorns on one Pi share its page: with one held, nothing of the Pi is offered, and the data for programs says
    so as the pages do. A Tiny Tapeout board of a Pi is still offered on its own site (two_boards_on_one_pi)."""
    m = verified_pi(HOST, WILLOW, OTHER)
    hold_set()
    entry, = c.get("/fleet/registry.json").json()["machines"]
    assert offered_now() == [] and entry["offered"] is False and entry["held"]["board"] == f"acorn-willow {DNA}"
    assert c.get(f"/fleet/{m.serial}/machine.json").json()["machine"]["offered"] is False


def test_an_offered_board_is_not_called_not_ready_for_a_hold_on_its_neighbour(c):
    """A hold on the Tiny Tapeout board of a Pi leaves its page and its Acorn offered: the list of boards that are not
    ready, whatever cards it is given, does not take the Acorn in as "being checked"."""
    verified_pi(HOST, WILLOW, TT)
    hold_set(TT_SERIAL)
    assert offered_now() == [HOST] and not_ready([]) == []


def test_a_held_tiny_tapeout_board_changes_nothing_under_fpgas(c):
    verified_pi(HOST, TT)
    before = get(c, f"/fpgas/{HOST}.html")
    hold_set(TT_SERIAL)
    assert "is on the Tiny Tapeout site" in before and get(c, f"/fpgas/{HOST}.html") == before
    assert 'id="held"' not in get(c, "/fpgas/")


def test_a_held_board_on_the_setup_port_is_not_said_to_come_back(c, monkeypatch):
    verified_pi(HOST, WILLOW)
    hold_set()
    monkeypatch.setattr("pibfpgas.away.on_setup_port", lambda hostname: True)
    assert not WORDS.search(get(c, f"/fpgas/{HOST}.html"))


def test_a_moved_board_is_in_the_list_once(c):
    verified_pi(HOST, WILLOW)
    hold_set()
    verified_pi(NEXT, WILLOW)
    line = get(c, "/fpgas/").split('<p id="held">')[1].split("</p>")[0]
    assert line.count("acorn-willow") == 1 and f'href="{NEXT}.html"' in line


def test_a_held_board_that_is_silent_for_long_stays_in_the_list(c):
    m = verified_pi(HOST, WILLOW)
    hold_set()
    Machine.objects.filter(pk=m.pk).update(online=False, last_seen=timezone.now() - datetime.timedelta(hours=2))
    assert 'id="held"' in get(c, "/fpgas/")


def test_the_page_of_a_held_board_comes_back_at_the_end(c):
    verified_pi(HOST, WILLOW)
    hold_set(minutes=2)
    again = int(re.search(r'http-equiv="refresh" content="(\d+);', get(c, f"/fpgas/{HOST}.html"))[1])
    left = (BoardHold.objects.get().until - timezone.now()).total_seconds()
    assert left <= again <= left + 3


def test_of_two_holds_the_later_end_counts(c):
    m = verified_pi(HOST, WILLOW)
    hold_set(minutes=90)
    first = BoardHold.objects.get()
    BoardHold.objects.create(board=DNA, kind="acorn", label="x", pi_serial=m.serial, by="x", why="y",
                             until=timezone.now() + datetime.timedelta(minutes=5))
    assert held() == {m.pk: (first,)}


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
    assert offered_now() == ["pi-sw2-p7", NEXT]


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
    assert offered_now() == [HOST]
    ended = BoardHold.objects.get()
    assert (ended.cleared_by, ended.cleared_why) == ("fo-acorn", "test over") and ended.cleared_at


def test_a_hold_can_be_renewed_while_the_check_reads_no_value(c):
    """The check that follows may not read the held board's value (it stays held all the same); the hold that runs on it
    can still be given another end, by the same names as `clear` takes."""
    m = verified_pi(HOST, WILLOW)
    hold_set()
    check(m, ("acorn", "cle-215+"))
    said = hold_set(minutes=90, why="longer")
    first, second = BoardHold.objects.order_by("id")
    assert first.cleared_why == "held anew" and (second.board, second.why) == (DNA, "longer") and "in place of" in said
    assert offered_now() == []


def test_a_label_in_other_capitals_is_the_same_label(c):
    verified_pi(HOST, ("acorn", "cle-215+", {"dna": DNA.upper().replace("X", "x")}))
    hold_set(DNA.upper())
    hold_set(DNA)
    hold("clear", DNA.upper(), "--by", "x", "--why", "y")
    assert offered_now() == [HOST]


def test_the_last_line_says_what_still_reaches_the_board(c):
    verified_pi(HOST, WILLOW)
    last = hold_set().strip().splitlines()[-1]
    assert "ssh" in last and "terminal" in last and "Tiny Tapeout page" in last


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


def test_a_label_that_fits_several_boards_is_refused(c, monkeypatch):
    verified_pi(HOST, WILLOW)
    verified_pi(NEXT, OTHER)
    monkeypatch.setattr("management.management.commands.board_hold.report_boards", lambda detail: [
        {**board, "name": "twins"} for board in report_boards(detail)])
    with pytest.raises(CommandError, match="'twins' names several boards: acorn-.*, acorn-"):
        hold_set("twins")
    for value in (DNA, OTHER[2]["dna"]):
        hold_set(value)
    BoardHold.objects.update(label="twins")
    with pytest.raises(CommandError, match="'twins' names several held boards"):
        hold("clear", "twins", "--by", "x", "--why", "y")
    with pytest.raises(CommandError, match="'twins' names several boards: acorn-"):
        hold_set("twins")  # not the hold that runs on one of them
    assert len(held()) == 2


def test_who_and_why_have_to_fit(c):
    verified_pi(HOST, WILLOW)
    with pytest.raises(CommandError, match="--why must say something, in at most 200"):
        hold_set(why="y" * 201)
    with pytest.raises(CommandError, match="--by must say something, in at most 100"):
        hold("set", DNA, "--minutes", "5", "--by", "x" * 101, "--why", "y")


def test_a_hold_lasts_to_the_end_of_its_last_minute(c):
    verified_pi(HOST, WILLOW)
    before = timezone.now()
    hold_set(minutes=1)
    until = BoardHold.objects.get().until
    assert until.second == 0 and datetime.timedelta(minutes=1) <= until - before <= datetime.timedelta(minutes=2)


@pytest.mark.parametrize("second, microsecond, ends_after", [
    (0, 0, 1),  # on the minute: the end is exactly the minutes asked
    (0, 500_000, 2),  # in the first second of a minute: the end was 0.5 s short of the minute asked
    (30, 0, 2),
    (59, 999_999, 2),
])
def test_a_hold_is_never_shorter_than_its_minutes_whatever_the_second(c, monkeypatch, second, microsecond, ends_after):
    """`--minutes 1` at hh:mm:ss.f ends at the first whole minute at least one minute later (site issue 324): never
    before, whatever the second, the first second of a minute included."""
    verified_pi(HOST, WILLOW)
    minute = (timezone.now() + datetime.timedelta(minutes=1)).replace(second=0, microsecond=0)
    now = minute.replace(second=second, microsecond=microsecond)
    monkeypatch.setattr(timezone, "now", lambda: now)
    hold_set(minutes=1)
    until = BoardHold.objects.get().until
    assert until == minute + datetime.timedelta(minutes=ends_after)
    assert until - now >= datetime.timedelta(minutes=1)


@pytest.mark.parametrize("left, words", [(119, "in 1 h 59 min"), (60, "in 1 h"), (45, "in 45 min"), (0, "in 0 min"), (-5, "in 0 min")])
def test_the_words_say_how_long_to_the_minute(left, words):
    hold = BoardHold(until=timezone.now() + datetime.timedelta(minutes=left, seconds=5))
    assert held_words(hold).endswith(words)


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


def test_the_walk_back_gives_every_report_to_each_board_that_asks(c):
    """held() walks a Pi's earlier reports once for all its boards: a walk one board stops early must not cost another
    board the reports of that chunk."""
    m = verified_pi(HOST, WILLOW)
    for i in range(30):
        check(m, ("acorn", "cle-215+", {"dna": f"0x00{i:014x}"}))
    last = BootEvent.objects.filter(machine=m).order_by("-id").first()
    walk = services._Earlier(m.pk, last.pk + 1)
    first = []
    for boards in walk:
        first.append(boards)
        if len(first) == 3:
            break
    assert len(list(walk)) == 31  # 30 checks and verified_pi's own, newest first, the first three among them
    assert [services.board_value(b[0]) for b in list(walk)[:3]] == [services.board_value(b[0]) for b in first]


def _queries(c, path):
    with CaptureQueriesContext(connection) as said:
        assert c.get(path).status_code == 200
    return len(said.captured_queries)


def test_a_page_with_a_hold_does_not_read_a_pis_whole_history(c):
    """A Pi whose check never reads its Acorn's value has its earlier reports read, but only HELD_LOOKBACK of them, and
    once a request however many parts of the page ask: the queries do not grow with what it ever sent."""
    verified_pi(HOST, WILLOW)
    blind = verified_pi(NEXT, ("acorn", "cle-215+"))
    hold_set()

    def reports(n):
        BootEvent.objects.bulk_create([BootEvent(machine=blind, boot_id="b1", stage="fpga-verified", ts=timezone.now(),
                                                 detail={"result": "pass", **verified_detail([("acorn", "cle-215+")])})
                                       for _ in range(n)])

    reports(HELD_LOOKBACK)
    few = {path: _queries(c, path) for path in ("/fpgas/", "/fleet/")}
    reports(10 * HELD_LOOKBACK)
    assert {path: _queries(c, path) for path in few} == few


@pytest.mark.parametrize("path", ["/fpgas/", f"/fpgas/{HOST}.html", "/fleet/", "/fleet/registry.json"])
def test_a_page_works_the_holds_out_once(c, monkeypatch, path):
    """Several parts of a page ask for the holds; within one request the first answer serves them all
    (fleet.middleware), also a part that asks for only some of the machines."""
    verified_pi(HOST, WILLOW, TT)
    hold_set()
    worked = []
    real = services._held_boards
    monkeypatch.setattr(services, "_held_boards", lambda *args: worked.append(1) or real(*args))
    c.get(path)  # the held Pi's own page is the 404 that says it is held
    assert len(worked) == 1
    held()
    held()
    assert len(worked) == 3  # outside a request every call works it out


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
