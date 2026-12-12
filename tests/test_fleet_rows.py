"""What says which machine is meant is its row, never its serial (fpgas.online-infra#196). The awkward fleet's pages
name every machine by its own serial, whatever the rows' primary keys are. (Only the error about a stored record that
cannot be read names a primary key, so that somebody can find the record. This fleet has one such record.)"""

import re
from types import SimpleNamespace

import pytest
from django.db import connection
from fleet.models import BootEvent, GatewayRecord, HardwareSnapshot, Machine, SitePowerCycle
from management.views import switches
from ttsite.boards import reported

from fleet import services
from management import fpga
from tests import awkward_fleet as fleet
from tests.fleet_pis import by_serial


@pytest.fixture
def switches_read(settings, monkeypatch, tmp_path):
    """The awkward fleet's two switches, as stand-ins, and the settings its pages need."""
    settings.SETUP_PORT, settings.MANAGEMENT_SITE_NAME = fleet.SETUP_PORT, "welland"
    settings.MANAGEMENT_TIME_ZONE = "Australia/Adelaide"
    inventory = {i: SimpleNamespace(index=i, access_ports=40, gateway_trunk_port=47, downstream_trunk_ports=(50,),
                                    house_uplink_port=48) for i in (1, 2)}
    monkeypatch.setattr(switches, "_inventory", lambda: inventory)
    monkeypatch.setattr(switches, "_reader", lambda: lambda cache, *a, **k: fleet.switch_views())
    monkeypatch.setattr(switches, "SYS_CLASS_NET", tmp_path)
    monkeypatch.setattr("pibfpgas.poe._spec", inventory.get)
    monkeypatch.setattr("ttsite.daemon.health", lambda board: {"ip": board.ip})
    monkeypatch.setattr("ttsite.daemon.designs", lambda board: (200, {"ip": board.ip}))
    # the CSRF token of a page with a form, the same in two answers
    monkeypatch.setattr("django.middleware.csrf.get_random_string", lambda length, allowed_chars: "x" * length)


@pytest.fixture
def machines(db, switches_read):
    """The awkward fleet: [(serial, hostname)]."""
    fleet.build()
    return list(Machine.objects.order_by("pk").values_list("serial", "hostname"))


def renumber():
    """Every machine's primary key changed, the newest the lowest, and what refers to it with it."""
    top = 1000
    with connection.cursor() as cursor:
        cursor.execute("UPDATE fleet_machine SET id = %s - id", [top])
        for model in (BootEvent, GatewayRecord, HardwareSnapshot, SitePowerCycle):
            cursor.execute(f"UPDATE {model._meta.db_table} SET machine_id = %s - machine_id", [top])


def test_every_page_is_the_same_whatever_the_rows_primary_keys_are(machines):
    def answers():
        found = {}
        for host, path in fleet.addresses(machines):
            response = fleet.get(host, path)
            # an unreadable record is named by its row, in the error the page and the log both give
            found[host, path] = response.status_code, re.sub(rb"of machine \d+", b"of machine N", response.content)
        return found

    before, ids = answers(), set(Machine.objects.values_list("pk", flat=True))
    renumber()
    assert not ids & set(Machine.objects.values_list("pk", flat=True))
    after = answers()
    assert [key for key in before if before[key] != after[key]] == []
    assert {status for status, _ in before.values()} <= {200, 302, 404, 503}


def test_each_machine_is_given_its_own_answer(machines):
    """The two on one hostname, the one that moved, the one on the setup port, the ones that stopped, the ones whose
    last report is of an earlier boot: each by its own serial in the registry, and on the port it is on."""
    registry = {m["serial"]: m for m in fleet.get(fleet.WELLAND, "/fleet/registry.json").json()["machines"]}
    assert len(registry) == len(machines)
    want = {
        fleet.ACORN: ("operational", "pass", ["acorn-holly 0x00200c8664b04854"]),
        fleet.DIGIT: ("operational", "pass", ["netv2-topaz 0x00300c8664b04854"]),
        fleet.OLDER: ("checking", "verifying", []), fleet.NEWER: ("attention", "fail", ["Arty A7 210319B"]),
        fleet.MOVED: ("operational", "pass", ["Fomu"]),
        fleet.MOVED_IN: ("operational", "pass", ["acorn-cypress 0x00400c8664b04854"]),
        fleet.SETUP: ("attention", "fail", ["Arty A7"]), fleet.SILENT: ("attention", "pass", ["Arty A7"]),
        fleet.GONE: ("missing", "pass", ["Arty A7"]), fleet.ASKING: ("attention", "pass", ["Arty A7"]),
        fleet.WILL: ("attention", "pass", ["Arty A7"]), fleet.CHECKING: ("checking", "verifying", []),
        fleet.NOT_STARTED: ("checking", None, []), fleet.FOUND_NONE: ("attention", "missing", []),
        fleet.TT_HOST: ("operational", "pass", [f"TT FPGA {fleet.USB_FPGA}"]),
        fleet.NAMED_AS_A_BOARD: ("operational", "pass", ["Arty A7"]),
    }
    assert {serial: (m["condition"], m["check"]["result"], [b["label"] for b in m["boards"]])
            for serial, m in registry.items() if serial in want} == want
    assert "schema is 2, not 1" in registry[fleet.MARKUP]["network"]["error"]
    assert [s for s, m in registry.items() if m["network"] and m["network"]["error"]] == [fleet.MARKUP]

    rows = {(s["index"], p["port"]): p for s in fleet.get(fleet.WELLAND, "/management/switches.json").json()["switches"]
            for p in s["ports"]}
    on = {place: [m["serial"] for m in row["machines"]] for place, row in rows.items()}
    assert (on[1, 14], on[1, 15], on[2, 33]) == ([fleet.MOVED_IN], [fleet.MOVED], [])
    # the neighbour a port's LLDP names links the machine that speaks for that name
    assert {port: rows[1, port]["lldp_url"] for port in (12, 13, 14, 15)} == {
        12: f"/fleet/{fleet.NEWER}/", 13: f"/fleet/{fleet.TIE_FIRST}/", 14: f"/fleet/{fleet.MOVED_IN}/",
        15: f"/fleet/{fleet.MOVED}/"}


def test_the_visitor_pages_are_of_the_machine_that_speaks_for_the_name(machines):
    page = {port: fleet.get(fleet.WELLAND, f"/fpgas/pi-sw1-p{port}.html") for port in range(10, 20)}
    assert [port for port, r in page.items() if r.status_code == 200] == [10, 11, 13, 14, 15]
    for port, serial in ((10, fleet.ACORN), (11, fleet.DIGIT), (13, fleet.TIE_FIRST), (14, fleet.MOVED_IN),
                         (15, fleet.MOVED)):
        assert f'<a href="/fleet/{serial}/">The full results</a>' in page[port].content.decode()
    with fleet.clock():
        assert by_serial(services.offered_hosts()).items() >= {
            "pi-sw1-p13": fleet.TIE_FIRST, "pi-sw2-p23": fleet.TT_HOST, "pi-sw2-p24": fleet.NAMED_AS_A_BOARD}.items()


def test_a_tiny_tapeout_board_is_on_the_pi_that_named_it_last(machines):
    with fleet.clock():
        boards = reported()
        assert {usb: board.pi_serial for usb, board in boards.items()
                if usb in (fleet.USB_FPGA, fleet.USB_MOVED, fleet.USB_CHECKING, fleet.USB_NOT_STARTED,
                           fleet.USB_FOUND_NONE)} == {
            fleet.USB_FPGA: fleet.TT_HOST, fleet.USB_MOVED: fleet.BOARD_CAME, fleet.USB_CHECKING: fleet.CHECKING,
            fleet.USB_NOT_STARTED: fleet.NOT_STARTED, fleet.USB_FOUND_NONE: fleet.FOUND_NONE}
        # asked for by its USB serial, a board is not looked for on the Pi whose own serial that is
        assert by_serial(services.naming([fleet.USB_FPGA])) == {fleet.TT_HOST}
        assert reported({fleet.USB_FPGA}) == {fleet.USB_FPGA: boards[fleet.USB_FPGA]}


@pytest.mark.parametrize("ask", [
    services.checked_in, services.asking_for_address, services.fpga_reports, services.fpga_checks,
    services.reporting_machines, fpga.seen_ports, lambda machines: fpga.hosts(machines=machines)])
def test_a_machine_asked_for_by_its_serial_is_an_error(machines, ask):
    """Not an empty answer: nobody would notice that. A serial of digits alone is the worst, as it can be a key too."""
    for serial in (fleet.ACORN, "1"):
        with pytest.raises(TypeError, match=f"not by '{serial}'"):
            ask([serial])


def test_the_gateways_records_are_of_the_row(machines):
    """A lease record with a MAC is of the machine that has it; one without is of the newest on the port's name."""
    for port, serial in ((14, fleet.MOVED_IN), (15, fleet.MOVED), (16, fleet.SILENT), (18, fleet.ASKING)):
        assert GatewayRecord.objects.filter(kind="lease", switch=1, port=port).last().machine.serial == serial
    with fleet.clock():
        assert by_serial(services.asking_for_address()) == {fleet.ASKING: fleet.NOW - fleet.datetime.timedelta(minutes=2)}
        assert services.match_machine(None, "pi-sw1-p12") == Machine.objects.get(serial=fleet.NEWER)
        assert services.match_machine(None, "pi-sw1-p40") is None
