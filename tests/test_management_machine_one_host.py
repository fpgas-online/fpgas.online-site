"""One host's page (/fleet/<serial>/) and machine.json answer with the work of one host, not of the fleet.

machine.json is public and made for programs to poll, so what one host's answer costs must not grow with the fleet
(the review of #182). Each one-machine path runs the fleet version's own rules on that machine's rows, so the two
cannot drift: these tests pin that, for the same database, the one-machine answer is the fleet answer picked out
for that machine (hosts, the port it is seen on, its switch row, its visitor page), the cross-machine rules
included (one device a port; the newest machine on a hostname; a board several Pis named is on the one that
reported last); and that with 2 or 20 machines registered, one host's page and JSON make the same number of
queries and read the same number of rows."""

import datetime
import json
import re

import pytest
from django.db import connection
from django.test import Client, RequestFactory
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from fleet.models import BootEvent, GatewayRecord, Machine
from management.views import fpgas as fpgas_page
from management.views import machine as machine_page
from management.views import switches as page
from ttsite.models import Board

from fleet import services
from management import fpga
from tests.fleet_pis import by_serial, verified_detail
from tests.test_management_switches import (  # noqa: F401 (fixtures)
    ACK,
    READ_AT,
    PortView,
    SwitchView,
    seat,
    welland_inventory,
)
from ttsite import boards as tt_boards

WELLAND = "welland.fpgas.online"
FPGA4, CHIP6 = "a2961e5cac65b25f", "06060606aaaa0006"
PORTS = 40


@pytest.fixture(autouse=True)
def site_address(settings):
    settings.DOMAIN_NAME = WELLAND
    settings.MANAGEMENT_TIME_ZONE = "Australia/Adelaide"
    settings.MANAGEMENT_SITE_NAME = "welland"


@pytest.fixture
def reader(monkeypatch):
    """Two switches, the second with PORTS ports, each in its own board VLAN; a link up on every odd port."""
    views = [SwitchView(index=index, name=f"switch {index}", model="gsm7252ps", reachable=True, error="",
                        read_at=READ_AT, good_at=READ_AT,
                        ports=[PortView(port=p, link_up=bool(p % 2), speed_mbps=1000 if p % 2 else None,
                                        poe_state="delivering" if p % 2 else "searching", poe_admin_enabled=True,
                                        poe_watts=2.5, lldp_name=f"pi-sw{index}-p{p}" if p % 2 else None,
                                        pvid=2000 + 100 * index + p, untagged_vlans=[2000 + 100 * index + p],
                                        rx_errors=0, tx_errors=0)
                               for p in range(1, PORTS + 1)])
             for index in (1, 2)]
    monkeypatch.setattr(page, "_reader", lambda: lambda cache, *a, **k: views)
    return views


def tt_machine(hostname, serial, usb_serial, chip="asic", lease=None):
    """A Pi whose check found only a Tiny Tapeout board (`chip` "asic": not shown on the /fpgas/ pages, so its
    visitor page is its board's page on tinytapeout.fpgas.online)."""
    now = timezone.now()
    m = Machine.objects.create(serial=serial, site="welland", hostname=hostname, online=True, last_seen=now,
                               last_boot_id="b1", last_uptime_s=60)
    BootEvent.objects.create(machine=m, boot_id="b1", stage="fpga-verified", ts=now, detail={
        "result": "pass", **verified_detail([("tt", f"tt-{chip}", {"usb_serial": usb_serial, "chip": chip})])})
    if lease:
        GatewayRecord.objects.create(site="welland", kind="lease", switch=lease[0], port=lease[1], hostname=hostname,
                                     at=now, doc=ACK, machine=m)
    return m


def fleet(n, start=0):
    """`n` machines on switch 2, one a port, of every kind the page tells apart: passing Acorns, a failed one, one
    still checking, one stopped checking in, a Tiny Tapeout ASIC and FPGA board, and one moved off its port by a
    later device. Returns the serials worth asking for."""
    kinds = ["pass", "tt-asic", "fail", "pass", "tt-fpga", "stopped", "moved"]
    serials = []
    for i in range(start, start + n):
        port, kind = i + 1, kinds[i % len(kinds)]
        hostname, serial = f"pi-sw2-p{port}", f"1000000000{port:06x}"
        if kind == "tt-asic":
            tt_machine(hostname, serial, f"{port:08x}aaaa0006", lease=(2, port))
        elif kind == "tt-fpga":
            tt_machine(hostname, serial, f"{port:08x}bbbb0004", chip="fpga", lease=(2, port))
        elif kind == "stopped":
            m = seat(hostname, serial, result="pass", seen_ago=30, lease=(2, port), lease_ago=30)
            Machine.objects.filter(pk=m.pk).update(online=False)
        else:
            seat(hostname, serial, result="pass" if kind != "fail" else "fail", lease=(2, port), lease_ago=5)
        if kind == "moved":  # a device not registered yet was ACKed on its port since: it is on no port
            GatewayRecord.objects.create(site="welland", kind="lease", switch=2, port=port, hostname="",
                                         at=timezone.now(), doc=ACK, machine=None)
        serials.append(serial)
    return serials


# --- the one-machine answer is the fleet's, picked out ---------------------------------------------------------------


def crowded():
    """fleet(20), and the cases where one machine's answer depends on others: two machines registered with one
    hostname (the newest speaks for it), one with a domain after its name, a machine moved from one port to another,
    a Tiny Tapeout board two Pis named (the one that reported last has it) and one a catalogue row gives a page."""
    fleet(20)
    old = seat("pi-sw2-p30", "3000000000000001", result="pass", seen_ago=1, lease=(2, 30), lease_ago=9)
    seat("pi-sw2-p30", "3000000000000002", result="fail", lease=(2, 30), lease_ago=1)
    seat("pi-sw2-p31", "3000000000000003", result="pass", seen_ago=1)
    seat("pi-sw2-p31", "3000000000000004", result="pass")  # both offered: the newer one's page
    seat("pi-sw2-p32.lan", "3000000000000005", result="pass", lease=(2, 32))
    moved = seat("pi-sw2-p33", "3000000000000006", result="pass", lease=(2, 21), lease_ago=20)
    GatewayRecord.objects.create(site="welland", kind="lease", switch=2, port=33, hostname="pi-sw2-p33",
                                 at=timezone.now(), doc=ACK, machine=moved)
    first = tt_machine("pi-sw2-p34", "3000000000000007", FPGA4, chip="asic", lease=(2, 34))
    tt_machine("pi-sw2-p35", "3000000000000008", FPGA4, chip="asic", lease=(2, 35))
    BootEvent.objects.filter(machine=first).update(id=10 ** 6)  # ... the first Pi's report came last
    tt_machine("pi-sw2-p36", "3000000000000009", CHIP6, chip="asic", lease=(2, 36))
    Board.objects.create(slug="chip-6", usb_serial=CHIP6, title="chip 6")
    tt_machine("pi-sw2-p37", "300000000000000a", "0bad", chip="asic", lease=(2, 37))  # no serial a page takes
    # one short name registered bare and with a domain, in both win orders: on p30 the bare ones are newer, on p38
    # the one with a domain is (and passes: the bare one, offered, is given that name's /fpgas/ page)
    seat("pi-sw2-p30.lan", "300000000000000b", result="pass", seen_ago=3)
    seat("pi-sw2-p38", "300000000000000c", result="pass", seen_ago=1, lease=(2, 38))
    seat("pi-sw2-p38.lan", "300000000000000d", result="pass")
    # names in mixed case: one spelling is not another's, though sqlite's LIKE takes them for each other
    seat("Pi-SW2-p39", "300000000000000e", result="pass")
    seat("pi-sw2-p39", "300000000000000f", result="pass", seen_ago=1)
    seat("PI-SW2-P39.lan", "3000000000000010", result="pass", seen_ago=2)
    return old


AGO = re.compile(r"\d+ (s|min|h|d)( \d+ (min|h))? ago")


def request():
    return RequestFactory().get("/", HTTP_HOST=WELLAND)


@pytest.mark.django_db
def test_host_of_is_the_machines_row_of_hosts():
    crowded()
    now = timezone.now()
    fleet_rows = {h.machine.pk: h for h in fpga.hosts(now)}
    assert len(fleet_rows) == Machine.objects.count()
    for m in Machine.objects.all():
        assert fpga.host_of(m, now) == fleet_rows[m.pk], m.serial


@pytest.mark.django_db
def test_one_machines_seen_port_is_the_fleets():
    """One device a port: a machine another device was ACKed after is on no port, one moved is on its new port."""
    crowded()
    seen = fpga.seen_ports()
    for m in Machine.objects.all():
        assert fpga.seen_ports([m.pk]) == ({m.pk: seen[m.pk]} if m.pk in seen else {}), m.serial
    assert Machine.objects.get(serial="3000000000000006").pk in seen
    assert Machine.objects.get(serial="3000000000000001").pk not in seen  # the newer machine on its port has it
    assert seen[Machine.objects.get(serial="3000000000000006").pk].port == 33


@pytest.mark.django_db
def test_the_newest_machine_on_a_hostname_is_the_fleets():
    crowded()
    every = services.machine_hosts()
    names = {m.hostname.split(".")[0] for m in Machine.objects.all()} | {"pi-sw2-p3", "nothing", ""}
    for name in names:
        assert services.machine_hosts([name]) == ({name: every[name]} if name in every else {}), name
    every = by_serial(every)
    assert every["pi-sw2-p30"] == "3000000000000002" and every["pi-sw2-p32"] == "3000000000000005"
    assert every["pi-sw2-p38"] == "300000000000000d"  # the one with a domain is newer
    assert (every["Pi-SW2-p39"], every["pi-sw2-p39"], every["PI-SW2-P39"]) == (
        "300000000000000e", "300000000000000f", "3000000000000010")
    assert services.machine_hosts([]) == {}


@pytest.mark.django_db
def test_the_listed_pis_of_a_hostname_are_the_fleets():
    crowded()
    every = {pi.hostname: pi for pi in fpgas_page.listed()}
    for m in Machine.objects.all():
        mine = fpgas_page.listed([m.hostname])
        assert mine == ([every[m.hostname]] if m.hostname in every else []), m.serial


@pytest.mark.django_db
def test_the_reported_boards_of_some_serials_are_the_fleets():
    """A board two Pis named is on the one that reported last, also when asked for that board alone."""
    crowded()
    every = tt_boards.reported()
    assert every[FPGA4].pi_serial == "3000000000000007"
    for serials in ({FPGA4}, {CHIP6}, {FPGA4, CHIP6}, {"0bad"}, {"ffffffffffffffff"}, set()):
        assert tt_boards.reported(serials) == {s: every[s] for s in serials if s in every}, serials
    reports = {r["machine"]: r for r in services.reporting_machines()}
    for m in Machine.objects.all():
        assert services.reporting_machines([m.pk]) == ([reports[m.pk]] if m.pk in reports else [])


@pytest.mark.django_db
def test_one_hosts_visitor_page_is_the_fleets():
    """What _offer says of a host, offered or not and its page, from its own pages as from the fleet's; and each
    page it is given is the fleet's (a host's own pages hold only what _offer reads for it)."""
    crowded()
    now = timezone.now()
    every = fpgas_page._visitor_pages(request())
    for host in fpga.hosts(now):
        mine = fpgas_page._visitor_pages(request(), host)
        assert fpgas_page._offer(host, now, mine) == fpgas_page._offer(host, now, every), host.machine.serial
        assert all(every.get(k) == v for k, v in mine.items()), host.machine.serial
    offers = {h.machine.serial: fpgas_page._offer(h, now, every) for h in fpga.hosts(now)}
    # passed and checking in, but a newer machine (failed) speaks for its hostname: no /fpgas/ page
    assert offers["3000000000000001"] == (False, "no visitor page", "")
    assert offers["3000000000000009"][2].endswith("/board/chip-6/")
    assert offers["3000000000000003"][2] == offers["3000000000000004"][2]
    assert offers["300000000000000c"] == (True, "", "/fpgas/pi-sw2-p38.html")  # the newer pi-sw2-p38.lan's page
    assert offers["300000000000000e"] == (False, "no visitor page", "")  # "Pi-SW2-p39" names no port


@pytest.mark.django_db
def test_a_host_not_offered_looks_up_no_visitor_page(django_assert_num_queries):
    """_offer reads no page of a host that is not offered: its own pages are not looked up at all, nor a Tiny
    Tapeout board's of a host its /fpgas/ page offers."""
    failed = tt_machine("pi-sw2-p1", "5000000000000001", CHIP6)
    BootEvent.objects.filter(machine=failed).update(detail={**BootEvent.objects.get(machine=failed).detail,
                                                            "result": "fail"})
    host = fpga.host_of(failed)
    assert host.condition != "operational" and host.boards[0]["usb_serial"] == CHIP6
    with django_assert_num_queries(0):
        assert fpgas_page._visitor_pages(request(), host) == {}
    acorn = seat("pi-sw2-p2", "5000000000000002", result="pass")
    with CaptureQueriesContext(connection) as captured:
        pages = fpgas_page._visitor_pages(request(), fpga.host_of(acorn))
    assert pages == {("pi", "pi-sw2-p2"): "/fpgas/pi-sw2-p2.html"}
    assert not any("ttsite_board" in q["sql"] for q in captured.captured_queries)


def test_no_host_is_not_the_fleet():
    """_visitor_pages(request) is the fleet's; a host that is None is a mistake, said, never the fleet's work."""
    with pytest.raises(ValueError):
        fpgas_page._visitor_pages(request(), None)

def fleet_port_of(serial, req=None):
    """The switch port of machine `serial` as the dashboard's own data has it: its row picked out of every switch's."""
    with timezone.override(machine_page.localtime.zone()):
        data = page._switch_dicts(req or request())
    for position, sw in enumerate(data):
        for row in sw["ports"]:
            if any(m["serial"] == serial for m in row["machines"]):
                switch = {k: v for k, v in sw.items() if k not in ("ports", "empty_ports")
                          and not k.startswith("panel") and k not in ("narrow_width", "narrow_height")}
                anchor = str(sw["index"] if sw["index"] is not None else position)
                return {"switch": switch, "anchor": anchor, "row": row, "problem": ""}
    return {"problem": "the gateway has leased this Pi an address on no port of the switches it reads"}


@pytest.mark.django_db
@pytest.mark.usefixtures("reader")
def test_one_machines_switch_port_is_its_row_of_the_dashboard(monkeypatch):
    crowded()
    now = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: now)  # the two are worked out one after the other, and say "N s ago"
    for n, seen in enumerate(fpga.seen_ports().values()):  # a netboot record of its own on every other port (#196)
        if n % 2:
            services.gateway_record("welland", "netboot", {
                "schema": 1, "switch": seen.switch, "port": seen.port, "hostname": f"pi-sw{seen.switch}-p{seen.port}",
                "at": now.isoformat(), "file": f"file{n}", "bytes": 1, "address": "10.21.1.2"})
    for m in Machine.objects.all():
        host, observed = fpga.host_of(m, now), fpga.seen_ports([m.pk]).get(m.pk)
        assert page.port_of(request(), host, observed) == fleet_port_of(m.serial), m.serial
    on_a_port = [m for m in Machine.objects.all() if fpga.seen_ports([m.pk])]
    assert len(on_a_port) > 10
    booted = [fleet_port_of(m.serial)["row"]["boot"] for m in on_a_port]
    assert len({b["netboot_file"] for b in booted if b}) > 5 and None in booted


@pytest.mark.django_db
def test_switches_that_cannot_be_read_say_so_for_one_machine_as_for_the_fleet(monkeypatch):
    m = seat("pi-sw2-p1", "4000000000000001", lease=(2, 1))
    monkeypatch.setattr(page, "_reader", lambda: None)
    host, observed = fpga.host_of(m), fpga.seen_ports([m.pk]).get(m.pk)
    assert page.port_of(request(), host, observed) == {"problem": page.NOT_INSTALLED}


def rows_read(captured):
    """How many rows the captured SELECTs returned, each run again: a query that reads the whole fleet reads more rows
    as the fleet grows, whatever the query count."""
    total = 0
    with connection.cursor() as cursor:
        for query in captured:
            sql = query["sql"]
            if sql.lstrip().upper().startswith("SELECT"):
                cursor.execute(sql)
                total += len(cursor.fetchall())
    return total


def cost(serial, path):
    client = Client(HTTP_HOST=WELLAND)
    client.get(f"/fleet/{serial}/{path}")  # once first: what a process reads once (a resolver call) is not counted
    with CaptureQueriesContext(connection) as captured:
        response = client.get(f"/fleet/{serial}/{path}")
    assert response.status_code == 200
    return len(captured), rows_read(captured.captured_queries)


# --- what one host costs --------------------------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.usefixtures("reader")
@pytest.mark.parametrize("path", ["", "machine.json"])
@pytest.mark.parametrize("which", [0, 1])  # an Acorn its /fpgas/ page offers; a TT ASIC its board's page offers
def test_one_hosts_answer_costs_the_same_with_2_or_20_machines(path, which):
    """The same queries, the same rows read, whether 2 or 20 machines are registered (the other 18 of every kind:
    one on each port of its switch, failed, checking, stopped, Tiny Tapeout boards, one moved off its port)."""
    serials = fleet(2)
    small = cost(serials[which], path)
    fleet(18, start=2)
    assert Machine.objects.count() == 20
    big = cost(serials[which], path)
    assert big == small, f"{path or 'page'}: (queries, rows) {small} with 2 machines, {big} with 20"


def old_boots(serials, boots, usb_serial):
    """`boots` earlier boots of each machine in `serials`, each with a boot check that named an Acorn and the Tiny
    Tapeout board `usb_serial`: a long history, older than every boot the machines run now (their events are
    renumbered after it)."""
    long_ago = timezone.now() - datetime.timedelta(days=30)
    detail = {"result": "pass", **verified_detail([("acorn", "cle-215+"),
                                                   ("tt", "tt-asic", {"usb_serial": usb_serial, "chip": "asic"})])}
    BootEvent.objects.bulk_create(
        BootEvent(machine=m, boot_id=f"old{i}", stage=stage, ts=long_ago, detail=detail if stage == "fpga-verified"
                  else {}) for m in Machine.objects.filter(serial__in=serials) for i in range(boots)
        for stage in ("fpga-verifying", "fpga-verified"))
    newest = BootEvent.objects.order_by("-id").values_list("id", flat=True).first()
    for event in BootEvent.objects.filter(ts__gt=long_ago).order_by("id"):  # the boots they run now: last again
        BootEvent.objects.filter(pk=event.pk).update(id=event.pk + newest)


@pytest.mark.django_db
@pytest.mark.usefixtures("reader")
@pytest.mark.parametrize("path", ["", "machine.json"])
@pytest.mark.parametrize("which", [0, 1])
def test_one_hosts_answer_costs_the_same_with_the_others_long_histories(path, which):
    """Other machines' earlier boots, however many (each naming the board the Tiny Tapeout host has now), cost one
    host's answer nothing: the same queries, the same rows read."""
    serials = fleet(20)
    small = cost(serials[which], path)
    others = [s for s in serials if s != serials[which]]
    old_boots(others, 10, "00000002aaaa0006")  # fleet()'s Tiny Tapeout ASIC on port 2: serials[1]'s board
    assert BootEvent.objects.filter(stage="fpga-verified").count() > 10 * len(others)
    big = cost(serials[which], path)
    assert big == small, f"{path or 'page'}: (queries, rows) {small} before the others' histories, {big} after"


def bootevent_scans(serial, path):
    """The lines of SQLite's query plans of one host's answer that read the whole boot event table."""
    client = Client(HTTP_HOST=WELLAND)
    with CaptureQueriesContext(connection) as captured:
        assert client.get(f"/fleet/{serial}/{path}").status_code == 200
    scans = []
    with connection.cursor() as cursor:
        for query in captured.captured_queries:
            if query["sql"].lstrip().upper().startswith("SELECT"):
                cursor.execute("EXPLAIN QUERY PLAN " + query["sql"])
                scans += [(row[-1], query["sql"][:200]) for row in cursor.fetchall()
                          if row[-1].startswith("SCAN fleet_bootevent")]
    return scans


@pytest.mark.django_db
@pytest.mark.usefixtures("reader")
@pytest.mark.parametrize("path", ["", "machine.json"])
@pytest.mark.parametrize("which", [0, 1, 2])  # an Acorn, a Tiny Tapeout ASIC, a host whose check failed
def test_no_query_of_one_hosts_answer_scans_the_boot_events(path, which):
    """Boot events are kept forever (fleet.models): every query of one host's answer seeks them by an index, and
    none scans the table, through an index or not (SQLite's plan says SCAN)."""
    if connection.vendor != "sqlite":
        pytest.skip("the plans read are SQLite's, the production database (pib/settings.py)")
    serials = fleet(20)
    old_boots(serials, 3, "00000002aaaa0006")
    assert bootevent_scans(serials[which], path) == []


@pytest.mark.django_db
@pytest.mark.usefixtures("reader")
def test_the_page_and_the_json_are_what_the_fleet_wide_build_gives(monkeypatch):
    """Every machine's page and machine.json, once by the one-machine paths and once with each of them swapped for
    the fleet-wide build picked out for that machine (as _facts did before): the same, byte for byte (the JSON's
    generated_at and every '3 s ago' apart)."""
    crowded()
    client = Client(HTTP_HOST=WELLAND)
    serials = list(Machine.objects.values_list("serial", flat=True))

    def answers():
        out = {}
        for serial in serials:
            data = client.get(f"/fleet/{serial}/machine.json").json()
            data.pop("generated_at")
            data = json.loads(AGO.sub("ago", json.dumps(data)))  # a switch row's lease_ago too
            html = client.get(f"/fleet/{serial}/").content.decode()
            out[serial] = (AGO.sub("ago", html), data)  # "3 s ago": the clock moved on between the two
        return out

    mine = answers()
    hosts, seen, pages = fpga.hosts, fpga.seen_ports, fpgas_page._visitor_pages
    monkeypatch.setattr(fpga, "host_of", lambda m, now=None: next(h for h in hosts(now) if h.machine.pk == m.pk))
    monkeypatch.setattr(fpga, "seen_ports", lambda machines=None: seen())
    monkeypatch.setattr(machine_page, "_visitor_pages", lambda req, host=None: pages(req))
    monkeypatch.setattr(page, "port_of", lambda req, host, observed: fleet_port_of(host.machine.serial, req))
    fleet_wide = answers()
    for serial in serials:
        assert mine[serial][1] == fleet_wide[serial][1], serial
        assert mine[serial][0] == fleet_wide[serial][0], serial
    assert any(data["switch_port"] for _, data in mine.values())
    assert any(data["machine"]["board_page"] for _, data in mine.values())
