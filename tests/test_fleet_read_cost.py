"""What one read of the fleet costs does not grow with the gateway's records from before each machine's last beat
(deploy 84).

Site PR 338 read each machine's newest power-cycle record in the same SELECT as its row, with no lower bound: the
newest-first walk tested the JSON of every lease record of the machine until it met a power cycle. The gateway sends
one at every DHCP renewal, every few minutes, so thousands a machine; on the deployed database (120,061 lease records,
up to about 4,500 a machine) the board list took about a second longer. Only a cut since the last beat counts, so the
walk stops there.

The work is counted in SQLite's own virtual machine steps (the progress handler), not in seconds: the same on every
machine, so the test cannot pass by being run on a fast one."""

import json
from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from fleet.models import GatewayRecord, Machine

from fleet import consumer, services

PASS = {"result": "pass", "mode": "auto", "board0": "acorn cle-215+ pass"}


def machine(i):
    serial = f"c0ffee{i:010x}"
    port, host, mac = 1 + i, f"pi-sw2-p{1 + i}", f"2c:cf:67:00:00:{i:02x}"
    topic = f"fpgas/welland/pi/{serial}/"
    doc = {"schema": 1, "machine": {"serial": serial, "macs": {"eth0": mac}},
           "connection": {"site": "welland", "hostname": host}}
    consumer.dispatch(topic + "registration", json.dumps(doc).encode())
    boot = f"b00t{i:04d}-0000-0000-0000-000000000000"
    consumer.dispatch(topic + "status", json.dumps({"online": True, "boot_id": boot, "uptime_s": 4000}).encode())
    now = timezone.now()
    for stage, detail in (("fpga-verifying", {}), ("fpga-verified", PASS)):
        consumer.dispatch(topic + "event", json.dumps({"stage": stage, "boot_id": boot, "ts": now.isoformat(),
                                                       "detail": detail}).encode())
    return Machine.objects.get(serial=serial), port, host, mac


def renewals(m, port, host, mac, count, before):
    """`count` lease renewals of the machine's port, 150 s apart, the newest 150 s before `before`."""
    GatewayRecord.objects.bulk_create([
        GatewayRecord(site="welland", kind="lease", switch=2, port=port, hostname=host, mac=mac, machine=m,
                      at=before - timedelta(seconds=150 * k),
                      doc={"family": 4, "address": f"10.21.2.{port}", "mac": mac, "event": "old",
                           "acked_at": (before - timedelta(seconds=150 * k)).isoformat()})
        for k in range(1, count + 1)], batch_size=2000)


def steps(read):
    """The SQLite virtual machine steps `read()` takes (the handler is called at every step)."""
    connection.ensure_connection()
    raw = connection.connection
    counted = [0]

    def handler():
        counted[0] += 1
        return 0

    raw.set_progress_handler(handler, 1)
    try:
        read()
    finally:
        raw.set_progress_handler(None, 0)
    return counted[0]


@pytest.mark.django_db
def test_a_read_does_not_walk_the_records_from_before_the_last_beat():
    m, port, host, mac = machine(0)
    last_beat = Machine.objects.get(pk=m.pk).last_beat
    renewals(m, port, host, mac, 50, last_beat)
    few = steps(lambda: services.beats([m.pk]))
    renewals(m, port, host, mac, 3000, last_beat - timedelta(seconds=150 * 50))
    many = steps(lambda: services.beats([m.pk]))
    # walking the 3,000 more renewals costs about 15 steps each (45,000): a bounded read takes the same steps
    assert many - few < 100, f"{few} steps with 50 renewals before the last beat, {many} with 3,050"


@pytest.mark.django_db
def test_a_cut_after_the_last_beat_is_still_found_among_many_renewals():
    """The bound keeps the rule: a power cut since the last beat, behind renewals, still counts."""
    m, port, host, mac = machine(0)
    last_beat = Machine.objects.get(pk=m.pk).last_beat
    renewals(m, port, host, mac, 2000, last_beat)
    cut = last_beat + timedelta(seconds=5)
    GatewayRecord.objects.create(site="welland", kind="lease", switch=2, port=port, hostname=host, mac=mac, machine=m,
                                 at=cut, doc={"family": 4, "address": f"10.21.2.{port}", "mac": mac,
                                              "event": "released", "acked_at": None, "cause": "power-cycle"})
    renewals(m, port, host, mac, 5, cut + timedelta(seconds=150 * 6))
    assert services.power_cut_since([m.pk]) == {m.pk: cut}
    beat = services.beats([m.pk])[m.pk]
    assert (beat.cut, beat.cut_since_beat()) == (cut, True)


@pytest.mark.django_db
def test_a_cut_from_before_the_last_beat_is_no_cut():
    m, port, host, mac = machine(0)
    last_beat = Machine.objects.get(pk=m.pk).last_beat
    GatewayRecord.objects.create(site="welland", kind="lease", switch=2, port=port, hostname=host, mac=mac, machine=m,
                                 at=last_beat - timedelta(seconds=5),
                                 doc={"family": 4, "address": f"10.21.2.{port}", "mac": mac,
                                      "event": "released", "acked_at": None, "cause": "power-cycle"})
    beat = services.beats([m.pk])[m.pk]
    assert (beat.cut, beat.cut_since_beat(), services.power_cut_since([m.pk])) == (None, False, {})


@pytest.mark.django_db
@pytest.mark.parametrize("path, queries", [("/fleet/registry.json", 5), ("/fpgas/", 13)])
def test_the_number_of_queries_of_a_page_does_not_grow_with_the_fleet(client, settings, path, queries):
    """The registry and the board list make the same number of queries for 2 machines as for 8."""
    settings.MANAGEMENT_SITE_NAME = "welland"
    settings.DOMAIN_NAME = "welland.example"
    counts = []
    for i in range(8):
        machine(i)
        if i in (1, 7):
            client.get(path)
            with CaptureQueriesContext(connection) as read:
                assert client.get(path).status_code == 200
            counts.append(len(read.captured_queries))
    assert counts == [queries, queries], f"{path}: {counts} queries for 2 and for 8 machines"
