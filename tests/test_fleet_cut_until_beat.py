"""A power cut counts until the machine's next status beat, not its next message (site issue 331).

A new boot's fleet agent publishes its registration first and its first status beat right after it
(fpgas.online-setup-pi fleet-scripts/fleet_agent.py). The registration moves `last_seen` alone; the beat moves `online`,
`last_seen` and `last_boot_id`. Between the two the row had the new boot's `last_seen` with the old boot's `online` and
check: "attention" when the old boot's will had come first (seen in an e2e Reset), "operational, offered" on the old
boot's check when it had not. From the cut until the new boot's first beat the board is "checking" and offered nowhere."""

import json
from datetime import timedelta

import pytest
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


def beat(boot, uptime=30):
    return send("status", {"online": True, "boot_id": boot, "uptime_s": uptime})


def will(boot):
    return send("status", {"online": False, "reason": "connection-lost", "boot_id": boot})


def event(boot, stage, detail=None):
    return send("event", {"stage": stage, "boot_id": boot, "ts": timezone.now().isoformat(), "detail": detail or {}})


def backdate(seconds):
    """Every time the machine's row keeps of when it last spoke, `seconds` ago."""
    then = timezone.now() - timedelta(seconds=seconds)
    fields = {f: then for f in ("last_seen", "last_beat") if any(x.name == f for x in Machine._meta.fields)}
    Machine.objects.filter(serial=SERIAL).update(**fields)
    return then


def cut(at):
    m = Machine.objects.get(serial=SERIAL)
    GatewayRecord.objects.create(site="welland", kind="lease", switch=2, port=44, hostname="pi-sw2-p44",
                                 mac="2c:cf:67:00:00:44", machine=m, at=at,
                                 doc={"family": 4, "address": "10.21.2.44", "mac": "2c:cf:67:00:00:44",
                                      "event": "released", "acked_at": None, "cause": "power-cycle"})


def row():
    """(condition, offered, check) as the registry gives them, and whether the /fpgas/ pages offer it."""
    m = Machine.objects.get(serial=SERIAL)
    [host] = fpga.hosts(machines=[m.pk])
    return host.condition, host.offered, host.state, m.pk in set(services.offered_hosts().values())


def passed_then_cut():
    """A machine whose boot OLD passed its check, then the Reset's cut 40 s after its last beat."""
    send("registration", DOC)
    beat(OLD)
    event(OLD, "fpga-verifying")
    event(OLD, "fpga-verified", PASS)
    assert row() == ("operational", True, "pass", True)
    spoke = backdate(60)
    cut(spoke + timedelta(seconds=40))
    return spoke


def assert_checking_and_not_offered(when):
    condition, offered, _, listed = row()
    assert (condition, offered, listed) == ("unknown", False, False), f"{when}: {row()}"


@pytest.mark.django_db
def test_a_registration_after_a_cut_and_the_will_is_checking_not_attention():
    """The order of run 51633775863: the old boot's will, then the new boot's registration, then its beat."""
    passed_then_cut()
    assert_checking_and_not_offered("after the cut")
    will(OLD)
    assert_checking_and_not_offered("after the old boot's will")
    send("registration", DOC)
    assert_checking_and_not_offered("after the new boot's registration")
    beat(NEW, uptime=40)
    assert row()[:3] == ("unknown", False, ""), "the new boot's beat: checking, its check not started"


@pytest.mark.django_db
def test_a_registration_after_a_cut_never_offers_the_old_boots_pass():
    """The other order: the new boot's registration and beat before the old boot's will (which is then ignored)."""
    passed_then_cut()
    send("registration", DOC)
    assert_checking_and_not_offered("after the new boot's registration, the old will still to come")
    beat(NEW, uptime=40)
    assert row()[:3] == ("unknown", False, "")
    will(OLD)  # names the old boot: ignored (site issue 286)
    assert row()[:3] == ("unknown", False, "")


@pytest.mark.django_db
@pytest.mark.parametrize("will_first", [True, False], ids=["will-first", "will-last"])
def test_after_the_new_boots_beat_the_row_follows_its_check(will_first):
    passed_then_cut()
    if will_first:
        will(OLD)
    send("registration", DOC)
    assert_checking_and_not_offered("before the new boot's beat")
    beat(NEW, uptime=40)
    if not will_first:
        will(OLD)
    event(NEW, "fpga-verifying")
    assert row()[:3] == ("unknown", False, "verifying")
    event(NEW, "fpga-verified", PASS)
    assert row() == ("operational", True, "pass", True)


@pytest.mark.django_db
def test_a_registration_after_a_cut_leaves_the_machine_restarting_until_its_first_beat():
    passed_then_cut()
    send("registration", DOC)
    m = Machine.objects.get(serial=SERIAL)
    assert services.restarting({m.pk: m.last_seen}) == {m.pk}
    assert m.pk not in services.checked_in([m.pk])
    [host] = fpga.hosts(machines=[m.pk])
    assert host.restarting


@pytest.mark.django_db
def test_the_new_boots_first_beat_ends_restarting_and_the_check_reads_not_started():
    passed_then_cut()
    send("registration", DOC)
    beat(NEW, uptime=40)
    m = Machine.objects.get(serial=SERIAL)
    assert services.restarting({m.pk: m.last_seen}) == set()
    assert m.pk in services.checked_in([m.pk])
    [host] = fpga.hosts(machines=[m.pk])
    assert (host.restarting, host.condition, host.state) == (False, "unknown", "")


@pytest.mark.django_db
def test_a_beat_of_the_same_boot_after_a_cut_ends_restarting():
    """A Pi that kept its power through a cut: its next beat is of the same boot, and it is what it was."""
    passed_then_cut()
    beat(OLD, uptime=4000)
    m = Machine.objects.get(serial=SERIAL)
    assert services.restarting({m.pk: m.last_seen}) == set()
    assert row() == ("operational", True, "pass", True)


@pytest.mark.django_db
def test_a_row_with_no_beat_recorded_compares_the_cut_with_last_seen():
    """A row from before the column has no beat recorded: the cut is compared with last_seen, as before."""
    passed_then_cut()
    Machine.objects.filter(serial=SERIAL).update(last_beat=None)
    m = Machine.objects.get(serial=SERIAL)
    assert services.power_cut_since([m.pk]) != {}, "the cut is newer than last_seen"
    Machine.objects.filter(serial=SERIAL).update(last_seen=timezone.now())
    assert services.power_cut_since([m.pk]) == {}, "a last_seen after the cut ends it, with no beat recorded"


@pytest.mark.django_db
def test_a_live_beat_records_last_beat_and_a_registration_or_will_does_not():
    send("registration", DOC)
    assert Machine.objects.get(serial=SERIAL).last_beat is None
    before = timezone.now()
    beat(OLD)
    first = Machine.objects.get(serial=SERIAL).last_beat
    assert first is not None and first >= before
    send("registration", DOC)
    will(OLD)
    assert Machine.objects.get(serial=SERIAL).last_beat == first
    consumer.dispatch(PI + "status", json.dumps({"online": True, "boot_id": OLD, "uptime_s": 99}).encode(),
                      retained=True)
    assert Machine.objects.get(serial=SERIAL).last_beat == first, "a replayed stored beat is no beat"
    send("status", {"online": False, "reason": "shutdown", "boot_id": OLD})
    assert Machine.objects.get(serial=SERIAL).last_beat == first, "a shutdown notice is the Pi's word, not a beat"


@pytest.mark.django_db
def test_run_51633775863s_row_sequence_never_reads_attention_or_offered_before_the_new_check():
    """The e2e Reset of 24 Dec 2026 17:36:20Z on acorn-olive, step by step: operational; the cut; the old boot's will;
    the new boot's registration (the row that read "attention, offered False, check pass" at 58 s); its beat; its
    check. Every row from the cut to the new boot's result is "checking" and offered nowhere."""
    passed_then_cut()
    seen = [row()]
    for step in (lambda: will(OLD), lambda: send("registration", DOC), lambda: beat(NEW, uptime=40),
                 lambda: event(NEW, "fpga-verifying")):
        step()
        seen.append(row())
    assert all(r[0] == "unknown" and not r[1] and not r[3] for r in seen), seen
    event(NEW, "fpga-verified", PASS)
    assert row() == ("operational", True, "pass", True)


@pytest.mark.django_db(transaction=True)
def test_the_migration_adds_an_empty_last_beat_and_goes_back():
    """0012 only adds the column: existing rows get None (the fallback to last_seen), nothing is guessed; back to 0011
    the column goes and the rows stay."""
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    send("registration", DOC)
    beat(OLD)
    try:
        MigrationExecutor(connection).migrate([("fleet", "0011_board_hold")])
        with connection.cursor() as cursor:
            columns = [c.name for c in connection.introspection.get_table_description(cursor, "fleet_machine")]
        assert "last_beat" not in columns and "last_seen" in columns
    finally:
        MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes("fleet"))
    m = Machine.objects.get(serial=SERIAL)
    assert m.last_beat is None, "after the way back and forth the column is new: no beat recorded, no value guessed"
    assert m.last_seen is not None and m.last_boot_id == OLD
