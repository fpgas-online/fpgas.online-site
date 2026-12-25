"""A Pi whose boot check never ends (site issue 340): its board page has said "stuck" after RESTART_WITHIN (15 min)
since the check or the boot began, and offered the Reset; the registry and /fleet/ said "checking" without end. Both
now decide it by one rule (fleet.services.stuck), from one read of the row, so they say it at the same moment.

The machines here speak through the fleet consumer, as Pis do (status, events), and the clock is moved by changing
the row's times and the events' stamps, as a Pi that started that long ago would have left them."""

import json
from datetime import timedelta

import pytest
from django.db import connection
from django.test import Client
from django.utils import timezone
from fleet.models import BootEvent, GatewayRecord, Machine

from fleet import consumer, services
from management import fpga
from pibfpgas import away

SERIAL = "c36b093f773d46b8"
HOST = "pi-sw2-p44"
PI = f"fpgas/welland/pi/{SERIAL}/"
PAGE = f"/fpgas/{HOST}.html"
OLD, NEW = "0ld0b00t-1111-2222-3333-444455556666", "c2e7e20e-0b48-4ac9-871d-7076f005b584"
DOC = {"schema": 1, "machine": {"serial": SERIAL}, "connection": {"site": "welland", "hostname": HOST}}
PASS = {"result": "pass", "mode": "auto", "board0": "acorn cle-215+ pass", "board0_id": "dna=0x00200c8664b04854"}
JUST_UNDER, JUST_OVER = services.RESTART_WITHIN - timedelta(seconds=1), services.RESTART_WITHIN + timedelta(seconds=1)
REASON = "its boot check has not ended 15 minutes after it began"


def send(kind, payload):
    return consumer.dispatch(PI + kind, json.dumps(payload).encode())


def beat(boot, uptime=40):
    return send("status", {"online": True, "boot_id": boot, "uptime_s": uptime})


def event(boot, stage, detail=None, ago=timedelta(0)):
    return send("event", {"stage": stage, "boot_id": boot, "ts": (timezone.now() - ago).isoformat(),
                          "detail": detail or {}})


def machine():
    return Machine.objects.get(serial=SERIAL)


def started(boot=NEW, ago=timedelta(minutes=1)):
    """A Pi that registered and beats, in boot `boot` that began `ago` before now (its booted_at, from the uptime of a
    live beat); no check of that boot yet."""
    send("registration", DOC)
    beat(boot, uptime=int(ago.total_seconds()))


def verifying_began(ago, boot=NEW):
    """Its check of `boot` began `ago` before now, by the Pi's stamp."""
    event(boot, "fpga-verifying", ago=ago)


def host():
    [found] = fpga.hosts(machines=[machine().pk])
    return found


def registry():
    """The machine's entry of /fleet/registry.json."""
    response = Client(HTTP_HOST="welland.fpgas.online").get("/fleet/registry.json")
    assert response.status_code == 200
    [entry] = [m for m in response.json()["machines"] if m["serial"] == SERIAL]
    return entry


def board_page_state():
    """away_state of the machine, as its board page decides it."""
    [entry] = services.reporting_machines([machine().pk])
    [(state, _)] = away.away_states([(entry, entry["since"], "")], timezone.now())
    return state


@pytest.fixture
def site(db, settings):
    settings.MANAGEMENT_SITE_NAME = "welland"
    settings.DOMAIN_NAME = "welland.fpgas.online"


def test_a_check_that_never_starts_is_attention_after_15_minutes(site):
    started(ago=JUST_UNDER)
    assert (host().condition, host().why) == ("unknown", "its boot check has not started this boot")
    Machine.objects.filter(pk=machine().pk).update(booted_at=timezone.now() - JUST_OVER)
    assert host().condition == "attention"
    assert host().why.startswith(REASON)
    assert registry()["condition"] == "attention"


def test_a_check_stuck_at_verifying_is_attention_15_minutes_after_it_began(site):
    started(ago=timedelta(minutes=40))
    verifying_began(JUST_UNDER)
    assert (host().condition, host().why) == ("unknown", "its boot check is running")
    BootEvent.objects.filter(machine=machine(), stage="fpga-verifying").update(ts=timezone.now() - JUST_OVER)
    assert host().condition == "attention"
    assert host().why.startswith(REASON)


def test_a_check_run_again_restarts_the_15_minutes(site):
    started(ago=timedelta(minutes=40))
    verifying_began(timedelta(minutes=30))
    event(NEW, "fpga-verified", PASS, ago=timedelta(minutes=29))
    verifying_began(timedelta(minutes=2))  # run again by hand, in the same boot
    assert host().condition == "unknown"
    assert board_page_state() == away.CHECKING


def test_a_verifying_of_an_earlier_boot_does_not_count(site):
    """The newest `fpga-verifying` of any boot gave the board page its start: with no start of this boot known, a check
    that the boot before began 20 minutes ago made a Pi that started a minute ago "stuck" (fleet.services.busy_since).
    An agent that sends no uptime (an older one) never gives a start of any boot."""
    send("registration", DOC)
    send("status", {"online": True, "boot_id": OLD})
    verifying_began(timedelta(minutes=20), boot=OLD)
    event(OLD, "fpga-verified", PASS, ago=timedelta(minutes=19))
    send("status", {"online": True, "boot_id": NEW})
    page = Client(HTTP_HOST="welland.fpgas.online").get(PAGE).content.decode()
    assert "still not ended" not in page and "is starting</h1>" in page
    assert services.busy_since(machine().pk) is None
    assert board_page_state() == away.STARTING
    assert host().condition == "unknown"


def test_no_start_known_stays_checking(site):
    started()
    Machine.objects.filter(pk=machine().pk).update(booted_at=None)
    assert host().condition == "unknown"
    assert board_page_state() == away.STARTING


def test_a_restarting_board_is_never_stuck(site):
    """A cut since its last beat: restarting, "checking", whatever its start or check says."""
    started(ago=timedelta(minutes=40))
    then = timezone.now() - timedelta(seconds=60)
    Machine.objects.filter(pk=machine().pk).update(last_seen=then, last_beat=then)
    GatewayRecord.objects.create(site="welland", kind="lease", switch=2, port=44, hostname=HOST,
                                 mac="2c:cf:67:00:00:44", machine=machine(), at=then + timedelta(seconds=40),
                                 doc={"family": 4, "address": "10.21.2.44", "mac": "2c:cf:67:00:00:44",
                                      "event": "released", "acked_at": None, "cause": "power-cycle"})
    assert host().condition == "unknown" and host().restarting
    assert board_page_state() == away.RESTARTING


@pytest.mark.parametrize("arrange", [
    lambda: started(ago=JUST_UNDER),
    lambda: started(ago=JUST_OVER),
    lambda: (started(ago=timedelta(hours=1)), verifying_began(JUST_UNDER)),
    lambda: (started(ago=timedelta(hours=1)), verifying_began(JUST_OVER)),
    lambda: (started(ago=timedelta(hours=1)), verifying_began(JUST_OVER),
             event(NEW, "fpga-verified", PASS)),
    lambda: (started(ago=timedelta(hours=1)), verifying_began(JUST_OVER),
             event(NEW, "fpga-verified", {**PASS, "result": "fail"})),
], ids=["start-under", "start-over", "verifying-under", "verifying-over", "passed", "failed"])
def test_the_board_page_and_the_registry_agree(site, arrange):
    arrange()
    stuck_here = host().condition == "attention" and host().why.startswith(REASON)
    assert stuck_here == (board_page_state() == away.STUCK)


def test_the_reason_is_shown_on_the_management_index(site):
    """The index's list of what needs a person names it, in the index's short words."""
    started(ago=JUST_OVER)
    html = Client(HTTP_HOST="welland.fpgas.online").get("/management/").content.decode()
    assert "boot check not ended after 15 min" in html


def test_a_reset_reads_as_before(site):
    """fo-verify's run 51689212832 (25 Dec 2026): operational, then checking from the cut, checking while the new boot's
    check runs, operational when it passes. A check that ends in time is never "attention"."""
    started(boot=OLD, ago=timedelta(hours=3))
    verifying_began(timedelta(hours=3), boot=OLD)
    event(OLD, "fpga-verified", PASS, ago=timedelta(hours=3))
    rows = [(host().condition, host().offered, host().state)]
    then = timezone.now() - timedelta(seconds=2)
    Machine.objects.filter(pk=machine().pk).update(last_seen=then, last_beat=then)
    GatewayRecord.objects.create(site="welland", kind="lease", switch=2, port=44, hostname=HOST,
                                 mac="2c:cf:67:00:00:44", machine=machine(), at=then + timedelta(seconds=1),
                                 doc={"family": 4, "address": "10.21.2.44", "mac": "2c:cf:67:00:00:44",
                                      "event": "released", "acked_at": None, "cause": "power-cycle"})
    rows.append((host().condition, host().offered, host().state))
    beat(NEW, uptime=30)
    rows.append((host().condition, host().offered, host().state))
    verifying_began(timedelta(seconds=1))
    rows.append((host().condition, host().offered, host().state))
    event(NEW, "fpga-verified", PASS)
    rows.append((host().condition, host().offered, host().state))
    assert rows == [("operational", True, "pass"), ("unknown", False, "pass"), ("unknown", False, ""),
                    ("unknown", False, "verifying"), ("operational", True, "pass")]


def test_the_registry_read_makes_no_more_queries_for_it(site):
    """booted_at is a column of the row hosts() reads, and the check's start an event it reads already."""
    from django.test.utils import CaptureQueriesContext

    started(ago=timedelta(hours=1))
    verifying_began(JUST_OVER)
    with CaptureQueriesContext(connection) as read:
        fpga.hosts(machines=[machine().pk])
    stuck_queries = len(read.captured_queries)
    event(NEW, "fpga-verified", PASS)
    with CaptureQueriesContext(connection) as read:
        fpga.hosts(machines=[machine().pk])
    assert stuck_queries == len(read.captured_queries)


@pytest.mark.parametrize("first_word", [
    lambda: consumer.dispatch(PI + "status", json.dumps({"online": True, "boot_id": NEW, "uptime_s": 20}).encode(),
                              retained=True),
    lambda: send("status", {"online": True, "boot_id": NEW, "uptime_s": 20.5}),
    lambda: send("status", {"online": True, "boot_id": NEW}),
], ids=["retained", "fractional-uptime", "no-uptime"])
def test_a_new_boot_is_not_stuck_on_the_start_of_the_boot_before(site, first_word):
    """booted_at is the start of the boot the row names: a new boot whose first word gives no start of its own (the
    broker's retained copy, replayed as the consumer restarts after a reboot; an uptime that is no live start; an agent
    that sends none) is a boot whose start is unknown, not one that began when the boot before did (the review of site
    PR 341). Stuck "never means a board in its first 15 minutes" (site issue 340)."""
    started(boot=OLD, ago=timedelta(hours=3))
    verifying_began(timedelta(hours=3), boot=OLD)
    event(OLD, "fpga-verified", PASS, ago=timedelta(hours=3))
    first_word()
    assert machine().last_boot_id == NEW and machine().booted_at is None
    assert (host().condition, host().stuck_since) == ("unknown", None)
    assert board_page_state() == away.STARTING
