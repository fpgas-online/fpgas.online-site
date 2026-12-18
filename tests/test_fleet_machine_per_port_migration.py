"""Migration 0010: a machine becomes one row per switch port and serial number, forwards and backwards, on a seeded
SQLite database. Nothing of a row from before changes, and going backwards never chooses between two rows."""

import pytest
from django.core import serializers
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

BEFORE, AFTER = [("fleet", "0009_machine_last_start")], [("fleet", "0010_machine_per_port")]


def migrate(to):
    executor = MigrationExecutor(connection)
    executor.migrate(to)
    return MigrationExecutor(connection).loader.project_state(to).apps


@pytest.fixture
def before(transactional_db):
    """The apps of the schema before, with two machines and what refers to them."""
    apps = migrate(BEFORE)
    now = timezone.now()
    Machine, Snapshot, Event, Record, Cycle = (
        apps.get_model("fleet", name) for name in ("Machine", "HardwareSnapshot", "BootEvent", "GatewayRecord",
                                                   "SitePowerCycle"))
    for n, host in ((1, "pi-sw2-p46"), (2, "")):
        m = Machine.objects.create(serial=f"s{n}", site="welland", hostname=host, last_seen=now, online=True,
                                   last_boot_id="b", last_uptime_s=5, booted_at=now, last_start={"reason": "restart"})
        m.latest_snapshot = Snapshot.objects.create(machine=m, fingerprint=f"f{n}", document={"n": n})
        m.save()
        event = Event.objects.create(machine=m, boot_id="b", stage="fpga-verified", ts=now, detail={"n": n})
        Record.objects.create(machine=m, site="welland", kind="lease", switch=2, port=46, at=now, doc={"n": n})
        Cycle.objects.create(machine=m, event=event, switch=2, port=46, reason="r", at=now)
    yield apps
    migrate(MigrationExecutor(connection).loader.graph.leaf_nodes("fleet"))  # the newest, for the tests after it


def rows(apps):
    """Every row of every table of the app, without the new column."""
    found = [row for model in apps.get_app_config("fleet").get_models() for row in
             serializers.serialize("python", model.objects.order_by("pk"))]
    ports = [row["fields"].pop("verified_port", "") for row in found]
    return found, set(ports)


def test_forwards_and_backwards_change_no_row(before):
    was, _ = rows(before)
    assert len(was) == 10
    after = migrate(AFTER)
    assert rows(after) == (was, {""})
    assert rows(migrate(BEFORE)) == (was, {""})


def test_a_serial_is_unique_per_port_after_it(before):
    Machine = migrate(AFTER).get_model("fleet", "Machine")
    row = {"serial": "s1", "site": "welland", "last_seen": timezone.now()}
    Machine.objects.create(verified_port="pi-sw2-p47", **row)
    for port in ("", "pi-sw2-p47"):
        with pytest.raises(IntegrityError), transaction.atomic():
            Machine.objects.create(verified_port=port, **row)
    Machine.objects.filter(verified_port="pi-sw2-p47").delete()


def test_the_code_from_before_still_adds_a_machine(before):
    """A deploy migrates the database a while before it restarts the services."""
    old = before.get_model("fleet", "Machine")
    Machine = migrate(AFTER).get_model("fleet", "Machine")
    old.objects.create(serial="s3", site="welland", last_seen=timezone.now())
    assert Machine.objects.get(serial="s3").verified_port == ""


def test_backwards_stops_when_a_serial_has_two_rows(before):
    apps = migrate(AFTER)
    Machine = apps.get_model("fleet", "Machine")
    second = Machine.objects.create(serial="s1", verified_port="pi-sw2-p47", site="welland", last_seen=timezone.now())
    with connection.cursor() as cursor:
        def schema():
            return sorted(cursor.execute("SELECT name, sql FROM sqlite_master").fetchall(), key=str)

        was = rows(apps), schema()
        with pytest.raises(RuntimeError) as stopped:
            migrate(BEFORE)
        assert (rows(apps), schema()) == was
    said = str(stopped.value)
    assert "1 serial number(s)" in said and "Nothing was changed" in said and "Machine.objects.filter(pk=ID)" in said
    assert f"id {second.pk}: serial 's1', port pi-sw2-p47" in said and "serial 's1', port none" in said
    assert "'s2'" not in said
    second.delete()  # what the message says to do
    assert len(rows(migrate(BEFORE))[0]) == 10


def test_backwards_names_ten_serials_at_most(before):
    Machine = migrate(AFTER).get_model("fleet", "Machine")
    Machine.objects.bulk_create(Machine(serial=f"t{n:02}", verified_port=port, site="", last_seen=timezone.now())
                                for n in range(12) for port in ("", "pi-sw1-p1"))
    with pytest.raises(RuntimeError, match=r"12 serial number\(s\).*first 10") as stopped:
        migrate(BEFORE)
    assert str(stopped.value).count("\n  id ") == 20
    Machine.objects.filter(verified_port="pi-sw1-p1").delete()
