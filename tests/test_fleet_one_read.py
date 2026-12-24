"""A machine's row is decided from one read: a message committed while the registry reads cannot mix two states
(site issue 331, the remainder).

`management.fpga.hosts()` made several queries, each its own snapshot (SQLite, no transaction on the request). In
fo-verify's e2e Reset of 24 Dec 2026 22:20:42Z (run 51675285474), one read of 73 said "attention, offered False, check
pass" at +61 s. The new boot's first beat had been committed between the read of the checks (still the old boot's
"pass") and the read of "restarting" (no cut since the new last beat), after "checked in" had been read as false.

These tests run a Pi's message in the middle of the read, before each query `hosts()` makes in turn, through Django's
own `connection.execute_wrapper`: a seam of the test, nothing in the code it tests. Whichever query the message comes
before, the row is one of the two states, before the message or after it, never a mix."""

import json
from datetime import timedelta

import pytest
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from fleet.models import GatewayRecord, Machine

from fleet import consumer, services
from management import fpga

SERIAL = "c36b093f773d46b8"
PI = f"fpgas/welland/pi/{SERIAL}/"
OLD, NEW = "0ld0b00t-1111-2222-3333-444455556666", "c2e7e20e-0b48-4ac9-871d-7076f005b584"
DOC = {"schema": 1, "machine": {"serial": SERIAL}, "connection": {"site": "welland", "hostname": "pi-sw2-p44"}}
PASS = {"result": "pass", "mode": "auto", "board0": "acorn cle-215+ pass"}


def send(kind, payload):
    return consumer.dispatch(PI + kind, json.dumps(payload).encode())


def beat(boot, uptime=40):
    return send("status", {"online": True, "boot_id": boot, "uptime_s": uptime})


def will(boot):
    return send("status", {"online": False, "reason": "connection-lost", "boot_id": boot})


def event(boot, stage, detail=None):
    return send("event", {"stage": stage, "boot_id": boot, "ts": timezone.now().isoformat(), "detail": detail or {}})


def passed_then_cut():
    """Boot OLD passed its check; its last beat 60 s ago; the Reset's cut 20 s ago."""
    send("registration", DOC)
    beat(OLD, uptime=4000)
    event(OLD, "fpga-verifying")
    event(OLD, "fpga-verified", PASS)
    then = timezone.now() - timedelta(seconds=60)
    Machine.objects.filter(serial=SERIAL).update(last_seen=then, last_beat=then)
    m = Machine.objects.get(serial=SERIAL)
    GatewayRecord.objects.create(site="welland", kind="lease", switch=2, port=44, hostname="pi-sw2-p44",
                                 mac="2c:cf:67:00:00:44", machine=m, at=then + timedelta(seconds=40),
                                 doc={"family": 4, "address": "10.21.2.44", "mac": "2c:cf:67:00:00:44",
                                      "event": "released", "acked_at": None, "cause": "power-cycle"})


def row():
    """(condition, offered, check) of the machine, as /fleet/registry.json gives them."""
    [host] = fpga.hosts(machines=[Machine.objects.get(serial=SERIAL).pk])
    return host.condition, host.offered, host.state


def queries_of_a_read():
    pk = Machine.objects.get(serial=SERIAL).pk
    with CaptureQueriesContext(connection) as read:
        fpga.hosts(machines=[pk])
    return len(read.captured_queries)


def read_with(message, before):
    """The row as hosts() reads it when `message` is committed just before its query number `before` (0 is the
    first). The message's own queries go straight through."""
    pk = Machine.objects.get(serial=SERIAL).pk
    seen = {"n": 0, "sent": False}

    def wrapper(execute, sql, params, many, context):
        if not seen["sent"] and seen["n"] == before:
            seen["sent"] = True
            message()
        seen["n"] += 1
        return execute(sql, params, many, context)

    with connection.execute_wrapper(wrapper):
        [host] = fpga.hosts(machines=[pk])
    assert seen["sent"], f"hosts() made fewer than {before + 1} queries"
    return host.condition, host.offered, host.state


def every_boundary(message, setup):
    """The row of a read with `message` before each of hosts()'s queries in turn, each from the same start (`setup`,
    then rolled back); also the rows before and after it with no read in between."""
    rows = []
    with transaction.atomic():
        setup()
        before = row()
        n = queries_of_a_read()
        message()
        after = row()
        transaction.set_rollback(True)
    for at in range(n):
        with transaction.atomic():
            setup()
            rows.append((at, read_with(message, at)))
            transaction.set_rollback(True)
    return before, after, rows


def after_registration():
    passed_then_cut()
    send("registration", DOC)


def after_first_beat():
    after_registration()
    beat(NEW)


def silent_but_asking():
    """A Pi silent for longer than MISSING_AFTER, its boot NEW unchecked, that the gateway ACKed 2 minutes ago: it is
    asking for an address (asking_for_address), so "attention", not "missing" (found by the review of site PR 338)."""
    send("registration", DOC)
    beat(NEW)
    old = timezone.now() - timedelta(hours=7)
    Machine.objects.filter(serial=SERIAL).update(last_seen=old, last_beat=old)
    m = Machine.objects.get(serial=SERIAL)
    at = timezone.now() - timedelta(minutes=2)
    GatewayRecord.objects.create(site="welland", kind="lease", switch=2, port=44, hostname="pi-sw2-p44",
                                 mac="2c:cf:67:00:00:44", machine=m, at=at,
                                 doc={"family": 4, "address": "10.21.2.44", "mac": "2c:cf:67:00:00:44",
                                      "event": "add", "acked_at": at.isoformat()})


def after_verifying():
    after_first_beat()
    event(NEW, "fpga-verifying")


@pytest.mark.django_db
@pytest.mark.parametrize("setup, message, expect_before, expect_after", [
    # run 51675285474: the new boot's first beat in the middle of a read (the row that read "attention")
    (after_registration, lambda: beat(NEW), ("unknown", False, "pass"), ("unknown", False, "")),
    # the old boot's will, before the new boot's first beat
    (after_registration, lambda: will(OLD), ("unknown", False, "pass"), ("unknown", False, "pass")),
    # the old boot's will after the new boot's first beat (ignored: site issue 286)
    (after_first_beat, lambda: will(OLD), ("unknown", False, ""), ("unknown", False, "")),
    # the new boot's check starting, and ending
    (after_first_beat, lambda: event(NEW, "fpga-verifying"), ("unknown", False, ""), ("unknown", False, "verifying")),
    (after_verifying, lambda: event(NEW, "fpga-verified", PASS), ("unknown", False, "verifying"),
     ("operational", True, "pass")),
    # a beat of the new boot's that comes before its first word reached the site: its registration mid-read
    (passed_then_cut, lambda: send("registration", DOC), ("unknown", False, "pass"), ("unknown", False, "pass")),
    # a silent Pi the gateway still ACKs, that beats in the middle of a read: the ACK is compared with the last_seen
    # of the same read
    (silent_but_asking, lambda: beat(NEW), ("attention", False, ""), ("unknown", False, "")),
], ids=["first-beat", "old-will-before-beat", "old-will-after-beat", "verifying", "verified", "registration",
        "asking-then-beat"])
def test_a_message_mid_read_gives_the_row_before_it_or_after_it_never_a_mix(setup, message, expect_before,
                                                                           expect_after):
    before, after, rows = every_boundary(message, setup)
    assert (before, after) == (expect_before, expect_after)
    mixed = [(at, r) for at, r in rows if r not in (before, after)]
    assert not mixed, f"a read with the message before query n gave a row that is neither {before} nor {after}: {mixed}"


@pytest.mark.django_db
def test_no_read_mid_reset_says_attention_or_offers_the_old_check():
    """The claim the e2e Reset test makes, at every query boundary of every step from the cut to the new result."""
    steps = [(passed_then_cut, lambda: send("registration", DOC)), (after_registration, lambda: beat(NEW)),
             (after_first_beat, lambda: event(NEW, "fpga-verifying"))]
    for setup, message in steps:
        _, _, rows = every_boundary(message, setup)
        bad = [(at, r) for at, r in rows if r[0] == "attention" or r[1]]
        assert not bad, bad


def _pk():
    return Machine.objects.get(serial=SERIAL).pk


# Each reader that offers a board, or says whether one checks in or is restarting, and what it says of the machine:
# (offered, checked in, power cut since its last beat) as far as the reader tells them; None where it does not.
def _reporting():
    [m] = services.reporting_machines([_pk()])
    return m["offered"], m["checked_in"], None


def _hosts():
    [h] = fpga.hosts(machines=[_pk()])
    return h.offered, h.checked_in, h.restarting


READERS = {
    "offered_hosts": lambda: (_pk() in set(services.offered_hosts().values()), None, None),
    "offered_checks": lambda: (bool(services.offered_checks(["pi-sw2-p44"])), None, None),
    "reporting_machines": _reporting,
    "checked_in": lambda: (None, _pk() in services.checked_in([_pk()]), None),
    "power_cut_since": lambda: (None, None, _pk() in services.power_cut_since([_pk()])),
    "hosts": _hosts,
}


def reads_with_a_beat_mid_read(reader):
    """What `reader` says with the new boot's first beat committed before each of its queries in turn, each from the
    state just after the new boot's registration (then rolled back); and what it says before and after the beat."""
    with transaction.atomic():
        after_registration()
        before = READERS[reader]()
        with CaptureQueriesContext(connection) as read:
            READERS[reader]()
        n = len(read.captured_queries)
        beat(NEW)
        after = READERS[reader]()
        transaction.set_rollback(True)
    rows = []
    for at in range(n):
        with transaction.atomic():
            after_registration()
            seen = {"n": 0, "sent": False}

            def wrapper(execute, sql, params, many, context, at=at, seen=seen):
                if not seen["sent"] and seen["n"] == at:
                    seen["sent"] = True
                    beat(NEW)
                seen["n"] += 1
                return execute(sql, params, many, context)

            with connection.execute_wrapper(wrapper):
                rows.append((at, READERS[reader]()))
            assert seen["sent"]
            transaction.set_rollback(True)
    return before, after, n, rows


@pytest.mark.django_db
@pytest.mark.parametrize("reader", list(READERS))
def test_a_first_beat_mid_read_never_offers_and_never_mixes_two_states(reader):
    """Before the beat the machine is restarting and not checked in; after it, checked in with no cut since its beat;
    offered by neither (its new boot has no check yet). A read with the beat before any of its queries says one of
    the two, never checked in AND cut, never offered."""
    before, after, n, rows = reads_with_a_beat_mid_read(reader)
    expect_before = {"offered_hosts": (False, None, None), "offered_checks": (False, None, None),
                     "reporting_machines": (False, False, None), "checked_in": (None, False, None),
                     "power_cut_since": (None, None, True), "hosts": (False, False, True)}[reader]
    expect_after = {"offered_hosts": (False, None, None), "offered_checks": (False, None, None),
                    "reporting_machines": (False, True, None), "checked_in": (None, True, None),
                    "power_cut_since": (None, None, False), "hosts": (False, True, False)}[reader]
    assert (before, after) == (expect_before, expect_after)
    assert n >= 1
    mixed = [(at, r) for at, r in rows if r not in (before, after)]
    assert not mixed, f"{reader}, {n} queries: a beat before query n gave {mixed}"


def _reporting_with_cut():
    [m] = services.reporting_machines([_pk()])
    return m["offered"], m["checked_in"], m["cut"] is not None


@pytest.mark.django_db
def test_reporting_machines_cut_is_of_the_same_read_as_checked_in(monkeypatch):
    """reporting_machines' "cut" (the board page's "restarting since"): with the first beat before any of its
    queries, an entry is restarting with its cut, or checked in with none, never both and never neither."""
    monkeypatch.setitem(READERS, "reporting_machines", _reporting_with_cut)
    before, after, n, rows = reads_with_a_beat_mid_read("reporting_machines")
    assert (before, after) == ((False, False, True), (False, True, False))
    mixed = [(at, r) for at, r in rows if r not in (before, after)]
    assert not mixed, f"{n} queries: {mixed}"
