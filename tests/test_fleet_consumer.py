import datetime
import json
import logging
import re

import pytest
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from fleet.models import GatewayRecord, Machine

from fleet import consumer, services

DOC = {"schema": 1, "machine": {"serial": "abc"},
       "connection": {"site": "welland", "hostname": "pi-sw2-p9"}}


@pytest.mark.django_db
def test_dispatch_routes_registration_status_event():
    t = "fpgas/welland/pi/abc/"
    assert consumer.dispatch(t + "registration", json.dumps(DOC).encode()) \
        == "registration"
    assert Machine.objects.get(serial="abc").hostname == "pi-sw2-p9"
    assert consumer.dispatch(t + "status",
                             b'{"online": true, "boot_id": "b", "uptime_s": 5}') \
        == "status"
    assert Machine.objects.get(serial="abc").online is True
    assert consumer.dispatch(t + "event",
                             b'{"stage": "ssh-up", "boot_id": "b"}') == "event"


@pytest.mark.django_db
def test_dispatch_ignores_foreign_topics_and_garbage():
    assert consumer.dispatch("sensors/gateway/cpu_temp", b"41.2") == "ignored"
    assert consumer.dispatch("fpgas/welland/pi/abc/registration", b"{nope") \
        == "ignored"


# transaction=True: dispatch runs on a sync_to_async worker thread whose own
# DB connection must see (and write) real committed rows, not the test
# transaction private to the main thread's connection
@pytest.mark.django_db(transaction=True)
def test_events_bridge_into_the_board_page_channel_group():
    # the board pages (dcws.js) subscribe to pistat_<hostname>; the bridge
    # keeps their status log working after the legacy curls are retired
    import asyncio

    from asgiref.sync import sync_to_async
    from channels.layers import get_channel_layer

    t = "fpgas/welland/pi/abc/"
    consumer.dispatch(t + "registration", json.dumps(DOC).encode())

    async def listen_and_fire():
        layer = get_channel_layer()
        ch = await layer.new_channel()
        await layer.group_add("pistat_pi-sw2-p9", ch)   # DOC's hostname
        # dispatch is sync (ORM); run it off-loop as any real caller would
        await sync_to_async(consumer.dispatch)(
            t + "event", b'{"stage": "ssh-up", "boot_id": "b"}')
        return await asyncio.wait_for(layer.receive(ch), timeout=1)

    msg = asyncio.run(listen_and_fire())
    assert msg["type"] == "stat.message" and msg["status"] == "ssh-up"
    assert msg["message"].startswith("piview: ")


@pytest.mark.parametrize("hostname, group", [
    ("pi-sw2-p9", "pistat_pi-sw2-p9"),
    ("pi-sw1-p9", "pistat_pi-sw1-p9"),  # not the same group as switch 2's port 9
    ("pi-sw2-p9.welland.fpgas.online", "pistat_pi-sw2-p9"),
    ("pi9", "pistat_pi9"),
    ("pi-sw2-p09", None),  # not the one spelling of that port
    ("gateway", None),
    ("", None),
    (None, None),
])
def test_widget_group_is_the_short_hostname(hostname, group):
    assert consumer._widget_group(hostname) == group


# --- the gateway's records: fpgas/<site>/gw/port and fpgas/<site>/gw/lease ---

# Golden records: copied by hand from what the real producers print. PORT is fpgas.online-poe's Change.record()
# (poller.py); LEASE is fpgas.online-infra's fpgas-lease-event record() for an "old" renewal on v2209 (switch 2,
# port 9); DEL_LEASE the same script's "del"; RELEASED_V6 and RELEASED_V4 are fpgas-release-port-lease's
# lease_record() (a v6 lease has no MAC; the release carries its cause).
PORT = {"schema": 1, "switch": 2, "port": 9, "hostname": "pi-sw2-p9", "link": "down", "at": "2026-10-14T01:02:03+00:00"}
LEASE = {"schema": 1, "switch": 2, "port": 9, "hostname": "pi-sw2-p9", "at": "2026-10-14T01:02:04+00:00",
         "event": "old", "family": 4, "address": "10.2.9.2", "mac": "88:a2:9e:45:85:77", "server": None,
         "lifetime_s": 300, "acked_at": "2026-10-14T01:02:04+00:00", "expires": 1791940024, "interface": "v2209"}
DEL_LEASE = {"schema": 1, "switch": 2, "port": 9, "hostname": "pi-sw2-p9", "at": "2026-10-14T01:02:04+00:00",
             "event": "del", "family": 4, "address": "10.2.9.2", "mac": "88:a2:9e:45:85:77", "server": None,
             "lifetime_s": None, "acked_at": None, "expires": 1791940024, "interface": "v2209"}
RELEASED_V6 = {"schema": 1, "switch": 2, "port": 9, "hostname": "pi-sw2-p9", "at": "2026-10-14T01:02:05+00:00",
               "event": "released", "family": 6, "address": "fd00::9", "mac": None, "server": None,
               "lifetime_s": None, "acked_at": None, "expires": 1791940024, "interface": "v2209",
               "cause": "link-down"}
RELEASED_V4 = {**RELEASED_V6, "family": 4, "address": "10.2.9.2", "mac": "88:a2:9e:45:85:77",
               "cause": "power-cycle"}
# fpgas-lease-event's netboot_record() for dnsmasq's "tftp"
NETBOOT = {"schema": 1, "switch": 2, "port": 9, "hostname": "pi-sw2-p9", "at": "2026-10-14T01:02:04+00:00",
           "file": "bootcode.bin", "bytes": 52624, "address": "10.2.9.2", "interface": "v2209"}
GW = "fpgas/welland/gw/"


def send(kind, doc):
    return consumer.dispatch(GW + kind, json.dumps(doc).encode())


@pytest.mark.django_db
def test_gateway_records_are_stored_and_matched_by_mac_then_hostname():
    by_mac = {**DOC, "machine": {"serial": "abc", "macs": {"eth0": "88:a2:9e:45:85:77"}},
              "connection": {"site": "welland", "hostname": "pi-sw3-p3"}}
    consumer.dispatch("fpgas/welland/pi/abc/registration", json.dumps(by_mac).encode())
    consumer.dispatch("fpgas/welland/pi/def/registration", json.dumps(
        {**DOC, "machine": {"serial": "def"}}).encode())
    assert send("lease", LEASE) == "gw/lease"
    lease = GatewayRecord.objects.get(kind="lease")
    # the MAC wins over the hostname (pi-sw2-p9 is "def"'s)
    assert lease.machine.serial == "abc" and lease.mac == "88:a2:9e:45:85:77"
    assert (lease.site, lease.switch, lease.port, lease.hostname) == ("welland", 2, 9, "pi-sw2-p9")
    assert lease.doc == LEASE and lease.at.isoformat() == "2026-10-14T01:02:04+00:00"
    assert send("port", PORT) == "gw/port"
    port = GatewayRecord.objects.get(kind="port")
    assert port.machine.serial == "def" and port.mac is None and port.doc == PORT


@pytest.mark.django_db
def test_half_a_surrogate_pair_in_a_gateway_record_is_replaced():
    """Issue #236: no page that shows one can be written as UTF-8."""
    assert send("lease", {**LEASE, "interface": "\ud800"}) == "gw/lease"
    assert GatewayRecord.objects.get().doc["interface"] == "\ufffd"


@pytest.mark.django_db
def test_gateway_record_of_an_unknown_machine_is_kept_unmatched():
    assert send("port", PORT) == "gw/port"
    assert GatewayRecord.objects.get().machine is None


@pytest.mark.django_db
def test_the_producers_golden_records_are_all_accepted():
    consumer.dispatch("fpgas/welland/pi/abc/registration", json.dumps(
        {**DOC, "machine": {"serial": "abc", "macs": {"eth0": "88:A2:9E:45:85:77"}}}).encode())
    for kind, doc in (("port", PORT), ("lease", LEASE), ("lease", DEL_LEASE), ("lease", RELEASED_V6),
                      ("lease", RELEASED_V4)):
        assert send(kind, doc) == f"gw/{kind}"
    stored = {(r.kind, r.doc.get("event"), r.doc["family"] if r.kind == "lease" else None): r
              for r in GatewayRecord.objects.all()}
    assert len(stored) == 5 and all(r.doc in (PORT, LEASE, DEL_LEASE, RELEASED_V6, RELEASED_V4) for r in stored.values())
    # a v4 record matches by its MAC; the v6 release has none and falls back to the port's hostname (abc's)
    assert stored[("lease", "old", 4)].machine.serial == "abc"
    assert stored[("lease", "released", 6)].machine.serial == "abc" and stored[("lease", "released", 6)].mac is None


@pytest.mark.django_db
def test_a_stranger_mac_is_not_credited_to_the_pi_on_the_port():
    """A visitor's laptop answered by the gateway on a board's port: the record has a MAC no machine has, so it is
    stored unmatched, not given to the Pi registered on that port by hostname."""
    consumer.dispatch("fpgas/welland/pi/def/registration", json.dumps(
        {**DOC, "machine": {"serial": "def", "macs": {"eth0": "88:a2:9e:00:00:01"}}}).encode())
    send("lease", {**LEASE, "mac": "aa:bb:cc:dd:ee:ff"})
    assert GatewayRecord.objects.get().machine is None
    assert services.latest_gateway_ack(Machine.objects.get(serial="def")) is None


@pytest.mark.django_db
def test_a_record_without_a_mac_falls_back_to_the_hostname():
    consumer.dispatch("fpgas/welland/pi/def/registration", json.dumps(
        {**DOC, "machine": {"serial": "def"}}).encode())
    send("lease", RELEASED_V6)
    assert GatewayRecord.objects.get().machine.serial == "def"


@pytest.mark.django_db
def test_latest_gateway_lease_is_the_newest():
    consumer.dispatch("fpgas/welland/pi/abc/registration", json.dumps(
        {**DOC, "machine": {"serial": "abc", "macs": {"eth0": LEASE["mac"]}}}).encode())
    machine = Machine.objects.get(serial="abc")
    assert services.latest_gateway_lease(machine) is None
    send("lease", {**LEASE, "at": "2026-10-14T01:00:00+00:00", "event": "add"})
    send("lease", {**LEASE, "at": "2026-10-14T01:05:00+00:00", "event": "old"})
    send("lease", {**LEASE, "at": "2026-10-14T01:03:00+00:00", "event": "old"})
    send("port", PORT)  # not a lease
    assert services.latest_gateway_lease(machine).doc["at"] == "2026-10-14T01:05:00+00:00"


@pytest.mark.django_db
def test_latest_gateway_ack_skips_records_that_are_not_an_ack():
    consumer.dispatch("fpgas/welland/pi/abc/registration", json.dumps(
        {**DOC, "machine": {"serial": "abc", "macs": {"eth0": LEASE["mac"]}}}).encode())
    machine = Machine.objects.get(serial="abc")
    assert services.latest_gateway_ack(machine) is None
    send("lease", {**LEASE, "at": "2026-10-14T01:00:00+00:00", "event": "old", "acked_at": "2026-10-14T01:00:00+00:00"})
    send("lease", {**LEASE, "at": "2026-10-14T01:02:00+00:00", "event": "del", "acked_at": None})
    assert services.latest_gateway_ack(machine).doc["acked_at"] == "2026-10-14T01:00:00+00:00"
    send("lease", {**LEASE, "at": "2026-10-14T01:04:00+00:00", "event": "add", "acked_at": "2026-10-14T01:04:00+00:00"})
    assert services.latest_gateway_ack(machine).doc["acked_at"] == "2026-10-14T01:04:00+00:00"


@pytest.mark.django_db
@pytest.mark.parametrize("kind, doc", [
    ("port", {**PORT, "schema": 2}),
    ("port", {**PORT, "schema": True}),
    ("port", {**PORT, "link": "sideways"}),
    ("port", {**PORT, "port": "9"}),
    ("port", {**PORT, "switch": None}),
    ("port", {**PORT, "hostname": None}),
    ("port", {**PORT, "hostname": "pi9"}),
    ("port", {**PORT, "hostname": "pi-sw2-p9; drop"}),
    ("port", {**PORT, "hostname": "pi-sw2-p8"}),      # the hostname of another port than the record's own
    ("port", {**PORT, "hostname": "pi-sw3-p9"}),
    ("lease", {**LEASE, "hostname": "pi-sw1-p9"}),
    ("port", {**PORT, "at": "yesterday"}),
    ("port", {**PORT, "at": "2026-10-14T01:02:03"}),
    ("port", {k: v for k, v in PORT.items() if k != "at"}),
    ("lease", {**LEASE, "event": "renewed"}),
    ("lease", {**LEASE, "family": 5}),
    ("lease", {**LEASE, "family": "4"}),
    ("lease", {**LEASE, "address": 4}),
    ("lease", {**LEASE, "mac": 4}),
    ("lease", {**LEASE, "lifetime_s": "600"}),
    ("lease", {**LEASE, "cause": "boredom"}),
    ("lease", {**LEASE, "hostname": "gateway"}),
    ("lease", {**LEASE, "acked_at": 1791939724}),  # an epoch: the registry reads ISO 8601 only
    ("lease", {**LEASE, "acked_at": 1791939724.5}),
    ("lease", {**LEASE, "acked_at": "2026-10-14T01:02:04"}),  # no offset
    ("lease", {**LEASE, "acked_at": "soon"}),
    ("lease", {**LEASE, "acked_at": True}),
    ("lease", {**LEASE, "expires": "1791940024"}),
    ("lease", {**LEASE, "expires": -1}),
    ("lease", {**LEASE, "expires": True}),
])
def test_invalid_gateway_records_are_ignored(kind, doc):
    assert send(kind, doc) == "ignored"
    assert GatewayRecord.objects.count() == 0


@pytest.mark.django_db
def test_gateway_lease_may_have_no_port_and_a_cause():
    doc = {**LEASE, "switch": None, "port": None, "hostname": None, "cause": "power-cycle"}
    assert send("lease", doc) == "gw/lease"
    assert GatewayRecord.objects.get().hostname == ""


@pytest.mark.django_db
@pytest.mark.parametrize("topic, payload", [
    (GW + "port", b"{nope"),
    (GW + "port", b"[1]"),
    (GW + "other", json.dumps(PORT).encode()),
    ("fpgas/welland/gw/port/extra", json.dumps(PORT).encode()),
    ("fpgas/welland/gwx/port", json.dumps(PORT).encode()),
    ("other/welland/gw/port", json.dumps(PORT).encode()),
])
def test_gateway_garbage_and_foreign_topics_are_ignored(topic, payload):
    assert consumer.dispatch(topic, payload) == "ignored"
    assert GatewayRecord.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_a_port_record_reaches_its_board_page_and_the_switch_dashboard_only():
    import asyncio

    from asgiref.sync import sync_to_async
    from channels.layers import get_channel_layer

    async def listen_and_fire():
        layer = get_channel_layer()
        page, other, dashboard = [await layer.new_channel() for _ in range(3)]
        await layer.group_add("pistat_pi-sw2-p9", page)
        await layer.group_add("pistat_pi-sw1-p9", other)  # another switch's port 9
        await layer.group_add("switch_events", dashboard)
        await sync_to_async(send)("port", PORT)
        await sync_to_async(send)("lease", LEASE)
        got = {"page": [await asyncio.wait_for(layer.receive(page), timeout=1) for _ in range(2)],
               "dashboard": await asyncio.wait_for(layer.receive(dashboard), timeout=1)}
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(layer.receive(other), timeout=0.2)
        with pytest.raises(asyncio.TimeoutError):  # only port records go to the dashboard
            await asyncio.wait_for(layer.receive(dashboard), timeout=0.2)
        return got

    got = asyncio.run(listen_and_fire())
    assert [m["message"] for m in got["page"]] == [
        "switch: link down", "dhcp: old 10.2.9.2 88:a2:9e:45:85:77"]
    assert all(m["type"] == "stat.message" for m in got["page"])
    assert got["dashboard"] == {"type": "switch.event", "record": PORT}


@pytest.mark.django_db(transaction=True)
def test_a_lease_records_cause_reaches_the_board_page_and_no_other_record_has_one():
    """The page says "Restarting" on the gateway's power-cycle lease record (dcws.js follow_board, site issue 284)."""
    import asyncio

    from asgiref.sync import sync_to_async
    from channels.layers import get_channel_layer

    cycled = {**DEL_LEASE, "event": "released", "at": "2026-10-14T01:02:06+00:00", "cause": "power-cycle"}

    async def listen_and_fire():
        layer = get_channel_layer()
        page = await layer.new_channel()
        await layer.group_add("pistat_pi-sw2-p9", page)
        for kind, doc in (("lease", cycled), ("lease", LEASE), ("port", PORT)):
            await sync_to_async(send)(kind, doc)
        return [await asyncio.wait_for(layer.receive(page), timeout=1) for _ in range(3)]

    got = asyncio.run(listen_and_fire())
    assert got[0] == {"type": "stat.message", "status": "lease", "cause": "power-cycle",
                      "message": "dhcp: released 10.2.9.2 88:a2:9e:45:85:77 (power-cycle)"}
    assert "cause" not in got[1] and got[1]["status"] == "lease"
    assert "cause" not in got[2] and got[2]["status"] == "port"


@pytest.mark.parametrize("doc, text", [
    ({"kind": "port", "link": "bounced"}, "switch: link bounced"),
    ({"kind": "lease", "event": "released", "address": "10.2.9.2", "mac": "aa:bb", "cause": "link-down"},
     "dhcp: released 10.2.9.2 aa:bb (link-down)"),
    ({"kind": "lease", "event": "del", "address": "fd00::9", "mac": None}, "dhcp: del fd00::9"),
])
def test_gateway_text(doc, text):
    kind = doc.pop("kind")
    assert consumer._gateway_text(GatewayRecord(kind=kind, doc=doc)) == text


@pytest.mark.django_db
def test_old_gateway_records_are_pruned_but_each_ports_newest_is_kept(settings, monkeypatch):
    from datetime import timedelta

    from django.utils import timezone

    monkeypatch.setattr(services, "_last_prune", None)
    settings.GATEWAY_RECORD_DAYS = 7
    now = timezone.now()

    def at(days):
        return (now - timedelta(days=days)).isoformat()

    send("lease", {**LEASE, "at": at(20)})                      # port 9, old, and not the newest: goes
    send("lease", {**LEASE, "at": at(10)})                      # port 9, old, but the newest... until one arrives
    send("lease", {**LEASE, "port": 8, "hostname": "pi-sw2-p8", "at": at(30)})   # port 8's only record: kept
    send("port", {**PORT, "at": at(10)})                        # another kind of port 9: its own newest, kept
    assert GatewayRecord.objects.count() == 4                   # the prune ran on the first store only
    monkeypatch.setattr(services, "_last_prune", None)
    send("lease", {**LEASE, "at": at(1)})                       # inside the window; runs the prune
    kept = sorted((r.kind, r.port, r.at.date()) for r in GatewayRecord.objects.all())
    assert kept == sorted([("lease", 8, (now - timedelta(days=30)).date()), ("port", 9, (now - timedelta(days=10)).date()),
                           ("lease", 9, (now - timedelta(days=1)).date())])


@pytest.mark.django_db
def test_the_prune_runs_at_most_once_per_interval(settings, monkeypatch):
    from datetime import timedelta

    from django.utils import timezone

    monkeypatch.setattr(services, "_last_prune", None)
    old = (timezone.now() - timedelta(days=30)).isoformat()
    send("lease", {**LEASE, "at": old})
    send("lease", {**LEASE, "at": old})   # within the interval: not pruned
    assert GatewayRecord.objects.count() == 2
    monkeypatch.setattr(services, "_last_prune", services._last_prune - services.PRUNE_EVERY_SECONDS)
    send("lease", {**LEASE, "at": timezone.now().isoformat()})
    assert GatewayRecord.objects.count() == 1


@pytest.mark.django_db
def test_a_failed_prune_does_not_stop_the_record_being_pushed(monkeypatch, caplog):
    def broken():
        raise RuntimeError("database is locked")

    sent = []
    monkeypatch.setattr(services, "_last_prune", None)
    monkeypatch.setattr(services, "prune_gateway_records", broken)
    monkeypatch.setattr(consumer, "_send", lambda group, message: sent.append(group))
    with caplog.at_level("ERROR"):
        assert send("port", PORT) == "gw/port"
    assert GatewayRecord.objects.count() == 1          # stored
    assert consumer.SWITCH_EVENTS_GROUP in sent        # and bridged
    assert "could not be pruned" in caplog.text


@pytest.mark.django_db
def test_every_stored_acked_at_parses_as_an_iso_time_with_an_offset():
    for acked in ("2026-10-14T01:02:04+00:00", "2026-10-14T11:32:04+10:30", None):
        assert send("lease", {**LEASE, "acked_at": acked}) == "gw/lease"
    for record in GatewayRecord.objects.filter(kind="lease"):
        acked = record.doc["acked_at"]
        assert acked is None or not timezone.is_naive(parse_datetime(acked))


@pytest.mark.django_db
def test_the_migration_drops_every_ipv6_lease_record_and_nothing_else():
    """fleet 0003 (site #115): IPv6 lease records stored before infra #293 were filed under the wrong port."""
    import importlib

    from django.apps import apps

    send("lease", {**LEASE, "family": 6, "address": "2404:e80:a137:2102::30", "mac": None,
                   "acked_at": "2026-10-14T05:45:02+00:00"})
    send("lease", LEASE)
    send("port", PORT)
    assert GatewayRecord.objects.count() == 3
    migration = importlib.import_module("fleet.migrations.0003_drop_misfiled_ipv6_lease_records")
    migration.drop_ipv6_lease_records(apps, None)
    assert sorted((r.kind, r.doc["family"] if r.kind == "lease" else None) for r in GatewayRecord.objects.all()) == [
        ("lease", 4), ("port", None)]


# --- retained messages (site #119) --------------------------------------------------------------------------------
# The Pi publishes its registration, status beat and will retained, so the broker replays each machine's last copy to
# the consumer whenever it subscribes. Such a copy updates state but is no sign the Pi spoke now.

DAY_AGO = timezone.now() - timezone.timedelta(days=1)
PI = "fpgas/welland/pi/abc/"


def _known_machine_seen_a_day_ago():
    consumer.dispatch(PI + "registration", json.dumps(DOC).encode())
    Machine.objects.filter(serial="abc").update(last_seen=DAY_AGO)


@pytest.mark.django_db
def test_a_retained_status_applies_the_state_but_leaves_last_seen():
    _known_machine_seen_a_day_ago()
    will = json.dumps({"online": False, "reason": "connection-lost"}).encode()
    assert consumer.dispatch(PI + "status", will, retained=True) == "status"
    m = Machine.objects.get(serial="abc")
    assert m.last_seen == DAY_AGO and m.online is False


@pytest.mark.django_db
def test_a_live_status_sets_last_seen():
    _known_machine_seen_a_day_ago()
    beat = json.dumps({"online": True, "boot_id": "b", "uptime_s": 5}).encode()
    assert consumer.dispatch(PI + "status", beat, retained=False) == "status"
    m = Machine.objects.get(serial="abc")
    assert m.last_seen > DAY_AGO and m.online is True and m.last_boot_id == "b"


@pytest.mark.django_db
def test_a_retained_registration_of_a_known_machine_leaves_last_seen():
    _known_machine_seen_a_day_ago()
    moved = {**DOC, "connection": {"site": "welland", "hostname": "pi-sw2-p10"}}
    assert consumer.dispatch(PI + "registration", json.dumps(moved).encode(), retained=True) == "registration"
    m = Machine.objects.get(serial="abc")
    assert m.last_seen == DAY_AGO and m.hostname == "pi-sw2-p10"


@pytest.mark.django_db
def test_a_retained_registration_of_a_new_machine_creates_it():
    before = timezone.now()
    assert consumer.dispatch(PI + "registration", json.dumps(DOC).encode(), retained=True) == "registration"
    # last_seen is required: a machine new to the site gets the time the site first heard of it
    assert before <= Machine.objects.get(serial="abc").last_seen <= timezone.now()


@pytest.mark.django_db
def test_a_retained_status_is_not_told_to_the_board_page(monkeypatch):
    _known_machine_seen_a_day_ago()
    told = []
    monkeypatch.setattr(consumer, "_bridge", lambda hostname, stage, heard=None: told.append((hostname, stage)))
    consumer.dispatch(PI + "status", b'{"online": false, "reason": "connection-lost"}', retained=True)
    assert told == []
    consumer.dispatch(PI + "status", b'{"online": true, "boot_id": "b", "uptime_s": 5}', retained=False)
    assert told == [("pi-sw2-p9", "online")]


@pytest.mark.django_db
def test_an_earlier_boots_will_is_not_told_to_the_board_page(monkeypatch):
    _known_machine_seen_a_day_ago()
    told = []
    monkeypatch.setattr(consumer, "_bridge", lambda hostname, stage, heard=None: told.append((hostname, stage)))
    consumer.dispatch(PI + "status", b'{"online": true, "boot_id": "new", "uptime_s": 5}')
    consumer.dispatch(PI + "status", b'{"online": false, "reason": "connection-lost", "boot_id": "old"}')
    assert told == [("pi-sw2-p9", "online")] and Machine.objects.get(serial="abc").online
    consumer.dispatch(PI + "status", b'{"online": false, "reason": "connection-lost", "boot_id": "new"}')
    assert told[-1] == ("pi-sw2-p9", "offline (connection-lost)")


@pytest.mark.parametrize("retain", [0, 1])
def test_the_mqtt_callback_passes_the_retain_flag(monkeypatch, retain):
    from types import SimpleNamespace

    from fleet.management.commands import fleet_consumer

    seen = []
    monkeypatch.setattr(fleet_consumer.consumer, "dispatch",
                        lambda topic, payload, retained=False: seen.append((topic, payload, retained)))
    fleet_consumer.on_message(None, None, SimpleNamespace(topic=PI + "status", payload=b"{}", retain=retain))
    assert seen == [(PI + "status", b"{}", bool(retain))]


def test_the_command_wires_the_callback_and_a_real_paho_message_carries_retain(monkeypatch, settings):
    """handle() hands the module's on_message to paho, and paho's own MQTTMessage carries the flag it passes."""
    import paho.mqtt.client as mqtt
    from fleet.management.commands import fleet_consumer

    made = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            made.append(self)
            self.kwargs, self.subscribed = kwargs, []

        def reconnect_delay_set(self, **kwargs):
            self.reconnect = kwargs

        def username_pw_set(self, username, password):
            self.login = (username, password)

        def subscribe(self, topics):
            self.subscribed += topics

        def connect(self, host, port):
            pass

        def loop_forever(self, **kwargs):
            pass

    settings.FLEET_MQTT = {"host": "127.0.0.1", "port": 1883, "username": "fpgas-gateway", "password": "the-gateways-own", "client_id": "fpgas-site-this-gateways-own"}
    monkeypatch.setattr(fleet_consumer.mqtt, "Client", FakeClient)
    finished = []
    monkeypatch.setattr(fleet_consumer.recovery, "finish_interrupted", lambda: finished.append(len(made)))
    fleet_consumer.Command().handle()
    assert finished == [0]  # before it listens: a port left off is switched on first (fleet.recovery)
    assert made[0].on_message is fleet_consumer.on_message
    # the broker keeps what comes while the consumer is away: not a status, of which it has the newest
    assert made[0].kwargs == {"client_id": "fpgas-site-this-gateways-own", "clean_session": False}
    assert made[0].login == ("fpgas-gateway", "the-gateways-own")  # an anonymous client is sent nothing
    made[0].on_connect(made[0], None, {}, mqtt.ReasonCode(mqtt.PacketTypes.CONNACK, identifier=0), None)
    assert made[0].reconnect == {"max_delay": 10}
    assert ("fpgas/+/gw/+", 0) in made[0].subscribed  # so many that they would push the events out
    kinds = {topic.split("/")[-1]: qos for topic, qos in made[0].subscribed if "/pi/" in topic}
    assert kinds == {"registration": 1, "event": 1, "status": 0} and set(kinds) == set(fleet_consumer.consumer.KINDS)

    seen = []
    monkeypatch.setattr(fleet_consumer.consumer, "dispatch",
                        lambda topic, payload, retained=False: seen.append(retained))
    msg = mqtt.MQTTMessage(topic=(PI + "status").encode())
    msg.payload = b"{}"
    msg.retain = True
    fleet_consumer.on_message(None, None, msg)
    assert seen == [True]


# --- fpgas/<site>/gw/netboot: one row a port, the newest file (site #196) ---


def netboot(file, at, **over):
    assert send("netboot", {**NETBOOT, "file": file, "at": f"2026-10-14T{at}+00:00", **over}) == "gw/netboot"


def ack(at):
    iso = f"2026-10-14T{at}+00:00"
    assert send("lease", {**LEASE, "at": iso, "acked_at": iso}) == "gw/lease"


def newest():
    """(last file, its time, whether a kernel was sent in that boot) of the one port with a netboot record."""
    (record,) = GatewayRecord.objects.filter(kind="netboot")
    return record.doc["file"], record.at.strftime("%H:%M:%S"), bool(record.doc["kernel_at"])


@pytest.mark.django_db
def test_the_files_of_a_boot_are_one_row_with_the_last_file_and_the_kernel():
    netboot("bootcode.bin", "01:00:00")
    record = GatewayRecord.objects.get()
    assert (record.kind, record.switch, record.port, record.hostname, record.machine) == (
        "netboot", 2, 9, "pi-sw2-p9", None)
    assert newest() == ("bootcode.bin", "01:00:00", False)
    netboot("kernel8.img", "01:00:30")
    netboot("bcm2710-rpi-3-b.dtb", "01:02:30")  # exactly the gap after the file before it: the same boot
    assert newest() == ("bcm2710-rpi-3-b.dtb", "01:02:30", True)


@pytest.mark.django_db
@pytest.mark.parametrize("kernel", ["kernel8.img", "kernel_2712.img", "vmlinuz", "vmlinuz-6.12-sunxi"])
def test_each_boards_kernel_is_known_by_its_name(kernel):
    netboot(kernel, "01:00:00")
    assert newest()[2] is True


@pytest.mark.django_db
def test_bootcode_bin_begins_another_boot_at_once():
    netboot("kernel8.img", "01:00:10")
    netboot("bootcode.bin", "01:00:11")
    assert newest() == ("bootcode.bin", "01:00:11", False)


@pytest.mark.django_db
def test_a_pi_4_that_restarts_each_minute_begins_another_boot_with_each_lease():
    ack("01:00:00")
    netboot("config.txt", "01:00:01")
    netboot("kernel8.img", "01:00:10")
    assert newest()[2] is True
    ack("01:01:00")
    netboot("config.txt", "01:01:01")
    assert newest() == ("config.txt", "01:01:01", False)


@pytest.mark.django_db
def test_a_file_after_the_gap_belongs_to_another_boot():
    netboot("kernel8.img", "01:00:00")
    netboot("config.txt", "01:02:01")
    assert newest() == ("config.txt", "01:02:01", False)


@pytest.mark.django_db
def test_a_late_record_and_the_same_one_again_change_nothing():
    netboot("bootcode.bin", "01:00:00")
    netboot("start.elf", "01:00:05")
    netboot("kernel8.img", "01:00:09")
    netboot("kernel8.img", "01:00:09")
    netboot("bootcode.bin", "01:00:00")
    assert newest() == ("kernel8.img", "01:00:09", True)


@pytest.mark.django_db
def test_each_port_has_its_own_row():
    netboot("bootcode.bin", "01:00:00")
    netboot("start4.elf", "01:00:01", port=10, hostname="pi-sw2-p10")
    assert {k: r.doc["file"] for k, r in services.latest_netboots().items()} == {
        (2, 9): "bootcode.bin", (2, 10): "start4.elf"}
    assert list(services.latest_netboots(switch=2, port=10)) == [(2, 10)]


@pytest.mark.django_db
@pytest.mark.parametrize("bad", [{"file": None}, {"file": ""}, {"file": "a/b"}, {"file": "<b>"}, {"switch": None},
                                 {"port": "9"}, {"at": "yesterday"},
                                 {"at": "2999-01-01T00:00:00+00:00"}, {"bytes": {"a": 1}}, {"bytes": -1},
                                 {"address": None}, {"address": 5}, {"address": "x" * 1000}])
def test_a_netboot_record_that_is_not_right_is_dropped(bad):
    assert send("netboot", {**NETBOOT, **bad}) == "ignored" and not GatewayRecord.objects.exists()


@pytest.mark.parametrize("missing", ["client_id", "username", "password"])
@pytest.mark.parametrize("empty", [False, True], ids=["absent", "empty"])
def test_the_consumer_does_not_start_without_its_id_and_login(monkeypatch, settings, missing, empty):
    """A fixed id would let any client of the broker take the consumer's session, and an anonymous client is sent
    nothing (issue 258): without them no consumer, no client is made, nothing is recovered, and the message names the
    infra change that writes them."""
    from django.core.management.base import CommandError
    from fleet.management.commands import fleet_consumer

    made, recovered = [], []
    cfg = dict({"host": "127.0.0.1", "port": 1883, "username": "fpgas-gateway", "password": "the-gateways-own", "client_id": "fpgas-site-this-gateways-own"})
    if empty:
        cfg[missing] = ""
    else:
        del cfg[missing]
    settings.FLEET_MQTT = cfg
    monkeypatch.setattr(fleet_consumer.mqtt, "Client", lambda *a, **k: made.append(k))
    monkeypatch.setattr(fleet_consumer.recovery, "finish_interrupted", lambda: recovered.append(1))
    with pytest.raises(CommandError, match=f'"{missing}".*infra pull request 388'):
        fleet_consumer.Command().handle()
    assert made == [] and recovered == []
    assert not hasattr(fleet_consumer, "CLIENT_ID")
    assert set(fleet_consumer.NEEDS) <= set(fleet_consumer.FLEET_MQTT_KEYS)
    assert "username" in fleet_consumer.FLEET_MQTT_KEYS  # what fpgas.online-infra checks for


def test_a_refused_login_stops_the_consumer():
    """A wrong password does not get better by trying again: the command stops, saying so, and systemd starts it again."""
    import paho.mqtt.client as mqtt
    from django.core.management.base import CommandError
    from fleet.management.commands import fleet_consumer

    calls = {}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def reconnect_delay_set(self, **kwargs):
            pass

        def username_pw_set(self, *args):
            pass

        def subscribe(self, topics):
            calls["subscribed"] = topics

        def connect(self, host, port):
            pass

        def loop_forever(self, **kwargs):
            # 135, "Not authorized": what mosquitto answers a wrong password with
            self.on_connect(self, None, {}, mqtt.ReasonCode(mqtt.PacketTypes.CONNACK, identifier=135), None)

    from django.test import override_settings
    with override_settings(FLEET_MQTT=dict({"host": "127.0.0.1", "port": 1883, "username": "fpgas-gateway", "password": "the-gateways-own", "client_id": "fpgas-site-this-gateways-own"})), \
            pytest.MonkeyPatch.context() as mp:
        mp.setattr(fleet_consumer.mqtt, "Client", FakeClient)
        mp.setattr(fleet_consumer.recovery, "finish_interrupted", lambda: None)
        with pytest.raises(CommandError, match="refused the consumer"):
            fleet_consumer.Command().handle()
    assert "subscribed" not in calls


# --- the link-down of a network boot's handoff (site issue 282 point 3) ---------------------------------------------

def _boot(m, start, steps):
    """Store the gateway records of `steps` [(seconds after start, kind, doc)] for machine m's port."""
    from datetime import timedelta

    made = []
    for seconds, kind, doc in steps:
        made.append(GatewayRecord.objects.create(site="welland", kind=kind, switch=2, port=41, hostname="pi-sw2-p41",
                                                 mac="98:fe:54:13:e0:75" if kind == "lease" else None, machine=m,
                                                 at=start + timedelta(seconds=seconds), doc=doc))
    return made


LEASE_DOC = {"family": 4, "address": "10.21.2.41", "mac": "98:fe:54:13:e0:75"}
ACKED = {**LEASE_DOC, "event": "add", "acked_at": "2026-12-22T22:56:02+00:00"}
# acorn-linden's boot of 22 Dec 2026 22:55:43 UTC, as the gateway published it: the power-cycle release, the cut's
# link-down, the firmware's link-up and its DHCP, the handoff's link-down and the release it caused, the system's
# link-up and its DHCP
BOOT = [
    (0, "lease", {**LEASE_DOC, "event": "released", "acked_at": None, "cause": "power-cycle"}),
    (0, "port", {"link": "down"}),
    (10, "port", {"link": "up"}),
    (17, "lease", ACKED),
    (32, "port", {"link": "down"}),
    (33, "lease", {**LEASE_DOC, "event": "released", "acked_at": None, "cause": "link-down"}),
    (38, "port", {"link": "up"}),
    (45, "lease", ACKED),
]


@pytest.mark.django_db
def test_the_link_down_in_which_a_restarting_pis_system_takes_over_its_port_says_so():
    from datetime import timedelta

    start = timezone.now() - timedelta(seconds=60)
    m = Machine.objects.create(serial="55effc3376226b41", site="welland", hostname="pi-sw2-p41", online=True,
                               last_seen=start - timedelta(seconds=20))
    lines = [consumer._gateway_text(r) for r in _boot(m, start, BOOT)]
    assert lines == [
        "dhcp: released 10.21.2.41 98:fe:54:13:e0:75 (power-cycle)",
        "switch: link down",  # the cut itself: no link-up since it
        "switch: link up",
        "dhcp: add 10.21.2.41 98:fe:54:13:e0:75",
        f"switch: link down {consumer.HANDOFF_NOTE}",
        f"dhcp: released 10.21.2.41 98:fe:54:13:e0:75 (link-down) {consumer.HANDOFF_NOTE}",
        "switch: link up",
        "dhcp: add 10.21.2.41 98:fe:54:13:e0:75",
    ]


@pytest.mark.django_db
@pytest.mark.parametrize("beat", ["after the cut", "long before"])
def test_a_link_down_of_a_running_pi_or_one_silent_too_long_has_no_note(beat):
    """Running: its beat came after the power cut, so it is not restarting. Silent for longer than a restart takes
    (RESTART_WITHIN): whatever its port does is not a boot this site waits for."""
    from datetime import timedelta

    start = timezone.now() - timedelta(seconds=60)
    seen = start + timedelta(seconds=25) if beat == "after the cut" else start - services.RESTART_WITHIN
    m = Machine.objects.create(serial="55effc3376226b41", site="welland", hostname="pi-sw2-p41", online=True,
                               last_seen=seen)
    lines = [consumer._gateway_text(r) for r in _boot(m, start, BOOT)]
    assert not any("expected step of a network boot" in line for line in lines)


@pytest.mark.django_db
def test_a_later_link_down_before_the_first_beat_is_not_called_a_step_of_the_boot():
    """Review of site PR 292: after the system's own DHCP, a link-down (a crash, a flap) before its first beat is a
    fault, not the handoff, which happens once."""
    from datetime import timedelta

    start = timezone.now() - timedelta(seconds=90)
    m = Machine.objects.create(serial="55effc3376226b41", site="welland", hostname="pi-sw2-p41", online=True,
                               last_seen=start - timedelta(seconds=20))
    later = [(60, "port", {"link": "down"}),
             (61, "lease", {**LEASE_DOC, "event": "released", "acked_at": None, "cause": "link-down"})]
    lines = [consumer._gateway_text(r) for r in _boot(m, start, BOOT + later)]
    assert [line for line in lines if "expected step of a network boot" in line] == lines[4:6]
    assert lines[-2:] == ["switch: link down", "dhcp: released 10.21.2.41 98:fe:54:13:e0:75 (link-down)"]


@pytest.mark.django_db
def test_an_ipv6_ack_alone_is_not_the_firmwares():
    """The firmware takes an IPv4 address; only an IPv4 ACK counts (as services.gateway_acks)."""
    from datetime import timedelta

    start = timezone.now() - timedelta(seconds=60)
    m = Machine.objects.create(serial="55effc3376226b41", site="welland", hostname="pi-sw2-p41", online=True,
                               last_seen=start - timedelta(seconds=20))
    v6 = [(s, k, {**d, "family": 6, "address": "fd00::41"} if d is ACKED else d) for s, k, d in BOOT]
    lines = [consumer._gateway_text(r) for r in _boot(m, start, v6)]
    assert not any("expected step of a network boot" in line for line in lines)


@pytest.mark.django_db(transaction=True)
def test_a_failed_look_for_the_handoff_keeps_the_bare_line_logs_it_and_the_next_record_goes_on(monkeypatch, caplog):
    """Review of site PR 292: the look at the records (services.network_boot_handoff) runs for every gateway record
    as it reaches the page. If it raises, the page still gets that record's line, without the note; the error is
    logged; and the next record is bridged as usual."""
    import asyncio
    import logging

    from asgiref.sync import sync_to_async
    from channels.layers import get_channel_layer

    def broken(record):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(services, "network_boot_handoff", broken)

    async def listen_and_fire():
        layer = get_channel_layer()
        page = await layer.new_channel()
        await layer.group_add("pistat_pi-sw2-p9", page)
        results = [await sync_to_async(send)("port", PORT), await sync_to_async(send)("lease", LEASE)]
        return results, [await asyncio.wait_for(layer.receive(page), timeout=1) for _ in range(2)]

    with caplog.at_level(logging.ERROR, logger="fleet.consumer"):
        results, got = asyncio.run(listen_and_fire())
    assert [m["message"] for m in got] == ["switch: link down", "dhcp: old 10.2.9.2 88:a2:9e:45:85:77"]
    assert GatewayRecord.objects.count() == 2  # both stored
    failed = [r for r in caplog.records if "network boot's handoff" in r.getMessage()]
    assert len(failed) == 2 and all(r.exc_info and "database is locked" in str(r.exc_info[1]) for r in failed)
    assert results == ["gw/port", "gw/lease"]


LONG = "x" * 300


def _one_short_line_each(caplog, *expected):
    """Every fleet log line is one line and cut short, and each of `expected` is in one of them."""
    lines = [r.getMessage() for r in caplog.records if r.name.startswith("fleet")]
    assert all("\n" not in line and not re.search(r"(.)\1{119}", line) and len(line) < 600 for line in lines), lines
    for words in expected:
        assert any(words in line for line in lines), (words, lines)


@pytest.mark.django_db
@pytest.mark.parametrize("topic, payload, expected", [
    ("fpgas/welland/pi/a\nb/status", b"{", "malformed JSON on"),
    ("fpgas/welland/pi/a\nb/status", b"[1]", "non-object payload on"),
    ("fpgas/welland/pi/a\nb/status", json.dumps({"online": True}).encode(), "status for unknown machine"),
    ("fpgas/welland/pi/a\nb/event", json.dumps({"stage": "ssh-up", "boot_id": "b"}).encode(),
     "boot event for unknown machine"),
    ("fpgas/welland/pi/a\nb/registration", json.dumps({"schema": 1, "machine": {"serial": "c"}}).encode(),
     "registration serial mismatch on"),
    ("fpgas/welland/pi/" + "0" * 300 + "/registration",
     json.dumps({"schema": 1, "machine": {"serial": "0" * 300}}).encode(), "registration with no serial on"),
    ("fpgas/welland/pi/" + LONG + "/status", json.dumps({"online": True}).encode(), "status for unknown machine"),
    ("fpgas/w\n" + LONG + "/gw/port", b"{", "malformed JSON on"),
    ("fpgas/w\n" + LONG + "/gw/port", b"[1]", "non-object payload on"),
    ("fpgas/w\n" + LONG + "/gw/port", json.dumps({"schema": 1, "hostname": "a\n" + LONG}).encode(),
     "invalid gateway record on"),
])
def test_log_lines_quote_the_topic_and_serial_from_messages(topic, payload, expected, caplog, settings):
    """The topic and the serial in a log line come from the message: quoted, and cut short, as the other values are."""
    settings.FLEET_MQTT = {**settings.FLEET_MQTT, "port_prefix": False}
    with caplog.at_level(logging.DEBUG, logger="fleet"):
        consumer.dispatch(topic, payload)
    _one_short_line_each(caplog, expected)


@pytest.mark.django_db
@pytest.mark.parametrize("topic, expected", [
    ("port/pi-sw2-p9/fpgas/w\n" + LONG + "/gw/lease", "refused: a record of the gateway"),
    ("port/pi-sw2-p9/fpgas/welland/pi/a\n" + LONG + "/status", "refused: "),
])
def test_log_lines_of_stamped_messages_quote_the_topic(topic, expected, caplog, settings):
    settings.FLEET_MQTT = {**settings.FLEET_MQTT, "port_prefix": True}
    with caplog.at_level(logging.DEBUG, logger="fleet"):
        assert consumer.dispatch(topic, json.dumps({"online": True}).encode()) == "refused"
    _one_short_line_each(caplog, expected)


@pytest.mark.django_db
def test_log_lines_of_a_known_machine_quote_what_its_messages_gave(caplog, settings, monkeypatch, tmp_path):
    """The serial and the host name of a machine, its start and its stage were all given by its messages."""
    import datetime

    from django.utils import timezone

    settings.FLEET_MQTT = {**settings.FLEET_MQTT, "port_prefix": False}
    off = tmp_path / "off"
    off.write_text("")
    settings.FLEET_NO_POWER_CYCLE_FILE = str(off)  # recovery stops at the switch, and says so with the machine's name

    def broken():
        raise RuntimeError("no layer")

    monkeypatch.setattr(consumer, "get_channel_layer", broken)
    serial, hostname = "a\n" + LONG, "pi-sw2-p9\n" + LONG
    with caplog.at_level(logging.DEBUG, logger="fleet"):
        consumer.dispatch(f"fpgas/welland/pi/{serial}/registration", json.dumps(
            {"schema": 1, "machine": {"serial": serial}, "connection": {"site": "welland", "hostname": hostname}}
        ).encode())
        consumer.dispatch(f"fpgas/welland/pi/{serial}/status", json.dumps(
            {"online": True, "boot_id": "b1", "uptime_s": 30, "start": "y\n" * 200}).encode())
        consumer.dispatch(f"fpgas/welland/pi/{serial}/event", json.dumps(
            {"stage": "fpga-verified", "boot_id": "b1", "ts": timezone.now().isoformat(), "detail": {
                "result": "fail", "board0": "acorn cle-215+ fail", "board0_tests": "power-cycle=fail"}}).encode())
        consumer.dispatch(f"fpgas/welland/pi/{serial}/status", json.dumps({"online": True, "boot_id": "b2"}).encode())
        Machine.objects.update(booted_at=timezone.now() - datetime.timedelta(hours=1))  # a start long ago
        consumer.dispatch(f"fpgas/welland/pi/{serial}/event", json.dumps(
            {"stage": "fpga-verified", "boot_id": "b2", "ts": timezone.now().isoformat(), "detail": {
                "result": "fail", "board0": "acorn cle-215+ fail", "board0_tests": "power-cycle=fail"}}).encode())
    _one_short_line_each(caplog, "unreadable start", "widget bridge failed for", "says to leave it",
                         "the first check of this start says")


@pytest.mark.django_db
def test_the_consumers_own_lines_quote_the_topic(caplog, monkeypatch):
    from types import SimpleNamespace

    from fleet.management.commands import fleet_consumer

    msg = SimpleNamespace(topic="fpgas/welland/pi/a\n" + LONG + "/status", payload=b"{", retain=False)
    monkeypatch.setattr(fleet_consumer.recovery, "finish_interrupted", lambda: None)
    with caplog.at_level(logging.DEBUG, logger="fleet"):
        fleet_consumer.on_message(None, None, msg)

        def broken(*args, **kwargs):
            raise RuntimeError("database is locked")

        monkeypatch.setattr(fleet_consumer.consumer, "dispatch", broken)
        fleet_consumer.on_message(None, None, msg)
    _one_short_line_each(caplog, "-> ignored", "dispatch failed for")


@pytest.mark.django_db
def test_a_will_tells_the_board_page_when_the_pi_was_last_heard_from(monkeypatch):
    """The will comes about 90 s after the Pi last spoke; the page gets that time, which it cannot know (site issue
    311). Its stage is unchanged, so the page's state line still takes it for an offline."""
    _known_machine_seen_a_day_ago()
    sent = []
    monkeypatch.setattr(consumer, "get_channel_layer", lambda: type("L", (), {"group_send": None})())
    monkeypatch.setattr(consumer, "async_to_sync", lambda f: lambda group, message: sent.append((group, message)))
    consumer.dispatch(PI + "status", b'{"online": false, "reason": "connection-lost"}')
    at = DAY_AGO.astimezone(datetime.timezone.utc)  # timezone.UTC is not in the Django of Python 3.11
    assert sent == [("pistat_pi-sw2-p9", {
        "type": "stat.message", "status": "offline (connection-lost)", "heard": at.isoformat(timespec="seconds"),
        "message": f"piview: offline (connection-lost); last heard from at {at:%H:%M:%S} UTC"})]
    consumer.dispatch(PI + "status", b'{"online": true, "boot_id": "b", "uptime_s": 5}')
    assert sent[-1] == ("pistat_pi-sw2-p9", {"type": "stat.message", "status": "online", "message": "piview: online"})
