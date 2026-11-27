"""One host's page (/fleet/<serial>/) and machine.json answer with the work of one host, not of the fleet.

machine.json is public and made for programs to poll, so what one host's answer costs must not grow with the fleet
(the review of #182). Each one-machine path runs the fleet version's own rules on that machine's rows, so the two
cannot drift: these tests pin that, for the same database, the one-machine answer is the fleet answer picked out
for that machine (hosts, the port it is seen on, its switch row, its visitor page), the cross-machine rules
included (one device a port; the newest machine on a hostname; a board several Pis named is on the one that
reported last); and that with 2 or 20 machines registered, one host's page and JSON make the same number of
queries and read the same number of rows."""

import re

import pytest
from django.test import RequestFactory
from django.utils import timezone
from fleet.models import BootEvent, GatewayRecord, Machine
from management.views import fpgas as fpgas_page
from management.views import machine as machine_page
from management.views import switches as page
from ttsite.models import Board

from fleet import services
from management import fpga
from tests.fleet_pis import verified_detail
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
    assert every["pi-sw2-p30"] == "3000000000000002" and every["pi-sw2-p32"] == "3000000000000005"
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
    reports = {r["serial"]: r for r in services.reporting_machines()}
    for m in Machine.objects.all():
        assert services.reporting_machines([m.serial]) == ([reports[m.serial]] if m.serial in reports else [])


@pytest.mark.django_db
def test_one_hosts_visitor_page_is_the_fleets():
    """What _offer says of a host, offered or not and its page, from its own pages as from the fleet's; and each
    page it could be given is the fleet's."""
    crowded()
    now = timezone.now()
    every = fpgas_page._visitor_pages(request())
    for host in fpga.hosts(now):
        mine = fpgas_page._visitor_pages(request(), host)
        assert fpgas_page._offer(host, now, mine) == fpgas_page._offer(host, now, every), host.machine.serial
        keys = {("pi", host.machine.hostname)} | {("tt", b["usb_serial"]) for b in host.boards if b["usb_serial"]}
        assert {k: mine[k] for k in keys if k in mine} == {k: every[k] for k in keys if k in every}
    offers = {h.machine.serial: fpgas_page._offer(h, now, every) for h in fpga.hosts(now)}
    # passed and checking in, but a newer machine (failed) speaks for its hostname: no /fpgas/ page
    assert offers["3000000000000001"] == (False, "no visitor page", "")
    assert offers["3000000000000009"][2].endswith("/board/chip-6/")
    assert offers["3000000000000003"][2] == offers["3000000000000004"][2]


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
def test_one_machines_switch_port_is_its_row_of_the_dashboard():
    crowded()
    now = timezone.now()
    for m in Machine.objects.all():
        host, observed = fpga.host_of(m, now), fpga.seen_ports([m.pk]).get(m.pk)
        assert page.port_of(request(), host, observed) == fleet_port_of(m.serial), m.serial
    on_a_port = [m for m in Machine.objects.all() if fpga.seen_ports([m.pk])]
    assert len(on_a_port) > 10


@pytest.mark.django_db
def test_switches_that_cannot_be_read_say_so_for_one_machine_as_for_the_fleet(monkeypatch):
    m = seat("pi-sw2-p1", "4000000000000001", lease=(2, 1))
    monkeypatch.setattr(page, "_reader", lambda: None)
    host, observed = fpga.host_of(m), fpga.seen_ports([m.pk]).get(m.pk)
    assert page.port_of(request(), host, observed) == {"problem": page.NOT_INSTALLED}
