"""A registration with null in a field (fpgas.online-setup-pi, fleet-scripts/collect.py): the Pi could not read it.
It breaks no page and no JSON document, and is said as "not read", never as none. One parametrised test sends null in
each field in turn through everything that reads a registration."""

import copy
import json
import re

import pytest
from django.test import Client
from django.utils import timezone
from fleet.models import BootEvent, GatewayRecord, Machine

from fleet import consumer, hwid, services
from management import fpga, rootbuild
from tests.test_management_fpgas import ACK, REAL
from tests.test_management_switches import reader, welland_inventory  # noqa: F401 (fixtures)

SERIAL = "285df3f84af242d0"
MAC = "88:a2:9e:45:85:77"
# a Pi 5's registration, every field of the shape with a value
FULL = {
    "schema": 1,
    "machine": {"serial": SERIAL, "model": "Raspberry Pi 5 Model B Rev 1.0", "revision_code": "c04170",
                "macs": {"eth-uplink": MAC}, "mem_total_kb": 4045440},
    "software": {"kernel": "6.12.47+rpt-rpi-2712", "os_release": "Debian GNU/Linux 12 (bookworm)",
                 "os_version_id": "12", "nfsroot_build": "", "packages": {"fpgas-online-setup-pi": "1.2.post3"}},
    "connection": {"site": "welland", "hostname": "pi-sw1-p1", "login_user": "pi", "login_password": "",
                   "addresses": {"ipv4": ["10.21.1.1"], "ipv6": []}, "ssh_host_keys": ["ssh-ed25519 AAAA root@pi"]},
    "peripherals": {"usb": [], "pcie": [{"vendor": "1e24", "device": "021f", "class": "120000"}], "hats": [],
                    "cameras": ["ov5647"]},
    "fpga": {"tt_board_present": False, "boards": [{"kind": "acorn-cle-215+", "ids": {"pci": "1e24:021f"}}]},
}
# every field but the serial: without one the Pi does not register at all
FIELDS = [(section, field) for section, fields in FULL.items() if isinstance(fields, dict) for field in fields
          if field != "serial"]
WELLAND = Client(HTTP_HOST="welland.fpgas.online")
PAGES = ("/fleet/", f"/fleet/{SERIAL}/", "/management/", "/management/switches/", "/fpgas/", "/fpgas/pi-sw1-p1.html")
DOCUMENTS = ("/fleet/registry.json", f"/fleet/{SERIAL}/machine.json", f"/fleet/{SERIAL}/rpi-hwid.json",
             "/management/switches.json")

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def site(settings):
    settings.DOMAIN_NAME = "welland.fpgas.online"
    settings.MANAGEMENT_TIME_ZONE = "Australia/Adelaide"


def without(*fields, **values):
    """FULL with null in each "section.field", and `values` (section__field=...) put in."""
    doc = copy.deepcopy(FULL)
    for name in fields:
        section, field = name.split(".")
        doc[section][field] = None
    for name, value in values.items():
        section, field = name.split("__")
        doc[section][field] = value
    return doc


def send(kind, doc, serial=SERIAL):
    return consumer.dispatch(f"fpgas/welland/pi/{serial}/{kind}", json.dumps(doc).encode())


def register(doc, check=None):
    """The Pi registers `doc` and checks in; `check`: its boot check's report."""
    assert send("registration", doc) == "registration"
    send("status", {"online": True, "boot_id": "b1", "uptime_s": 60})
    machine = Machine.objects.get(serial=SERIAL)
    # the gateway's lease of it, so that the page knows its port
    GatewayRecord.objects.get_or_create(machine=machine, defaults=dict(
        site="welland", kind="lease", switch=1, port=1, hostname="pi-sw1-p1", at=timezone.now(), doc=ACK))
    if check:
        send("event", {"stage": "fpga-verified", "boot_id": "b1", "detail": check})
    return machine


def get(path):
    response = WELLAND.get(path)
    assert response.status_code == 200, (path, response.status_code)
    return response.content.decode()


def row(html):
    """{column: cell text} of the Pi's row on /fleet/."""
    cells = next(r for r in html.split("<tr>") if f"/fleet/{SERIAL}/" in r)
    return {name: re.sub(r"<[^>]+>", "", cell).strip()
            for name, cell in re.findall(r'<td[^>]*data-label="([^"]*)"[^>]*>(.*?)</td>', cells, re.S)}


# --- every field, everywhere ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("checked", [False, True])
@pytest.mark.parametrize("field", [f"{s}.{f}" for s, f in FIELDS])
def test_null_in_any_field_leaves_every_page_standing_and_is_said(field, checked, reader):  # noqa: F811
    register(FULL)
    register(without(field), REAL["pi-sw2-p46"] if checked else None)
    for path in PAGES if checked else PAGES[:-1]:  # an unchecked Pi has no /fpgas/ page
        get(path)
    for path in DOCUMENTS:
        json.loads(get(path))
    assert SERIAL in get("/management/switches.json")  # it is on a port there, so its registration was read
    html = get(f"/fleet/{SERIAL}/")
    assert f"not read: {fpga.field_words(field)}<" in html
    sent = json.loads(get(f"/fleet/{SERIAL}/machine.json"))["registrations"][0]["document"]
    section, name = field.split(".")
    assert sent[section][name] is None


def test_null_in_every_field_at_once(reader):  # noqa: F811
    register(without(*(f"{s}.{f}" for s, f in FIELDS)))
    for path in PAGES[:-1] + DOCUMENTS:
        get(path)
    machine, = json.loads(get("/fleet/registry.json"))["machines"]
    assert machine["serial"] == SERIAL and machine["cameras"] is None


def test_a_whole_registration_says_nothing_was_unread():
    register(FULL)
    assert "not read" not in get(f"/fleet/{SERIAL}/")
    assert row(get("/fleet/"))["Notes"] == ""


# --- what each one says ---------------------------------------------------------------------------------------------


def test_the_pi_table_names_the_fields_that_were_not_read():
    register(without("software.packages", "connection.addresses"))
    assert row(get("/fleet/"))["Notes"] == "not read: addresses, packages"
    register(without("connection.ssh_host_keys"))
    assert row(get("/fleet/"))["Notes"] == "not read: SSH host keys"


def test_a_model_not_read_is_not_a_model_never_registered():
    machine = register(without("machine.model", "machine.revision_code"))
    assert fpga.pi_label(machine) == f"{SERIAL} (model not read)"
    assert "no model registered" not in get("/fleet/")
    machine = register(without("machine.revision_code"))
    assert fpga.pi_label(machine) == f"{SERIAL} (revision code not read)"


def test_the_memory_of_an_orange_pi_not_read(reader):  # noqa: F811
    """A Raspberry Pi's revision code says its memory; an Orange Pi's comes from the registration alone."""
    machine = register(without("machine.mem_total_kb", machine__model="Xunlong Orange Pi PC",
                               machine__revision_code="0000"))
    assert fpga.pi_fields(machine).short == "OPi PC"
    assert row(get("/fleet/"))["Memory"] == "not read"
    assert re.search(r"RAM</a></th><td>not read</td>", get(f"/fleet/{SERIAL}/"))
    assert json.loads(get(f"/fleet/{SERIAL}/machine.json"))["machine"]["memory"] is None
    assert '"memory": "not read"' in get("/management/switches.json")


def test_boards_not_read_is_not_no_board():
    for doc in (without("fpga.boards"), without("fpga.tt_board_present", fpga__boards=[])):
        register(doc)
        assert fpga.hosts()[0].board_type == "not read"
        assert row(get("/fleet/"))["Board"] == "not read"
        assert "its registration could not read which boards it has" in get(f"/fleet/{SERIAL}/")
    register({**FULL, "fpga": {"tt_board_present": False, "boards": []}})
    assert fpga.hosts()[0].board_type == fpga.NO_BOARD


def test_a_check_that_found_no_board_is_the_answer():
    """Also where the Pi's Tiny Tapeout bridge never says anything."""
    register(without("fpga.tt_board_present", fpga__boards=[]), {"result": "missing"})
    line = row(get("/fleet/"))
    assert (line["Board"], fpga.hosts()[0].state) == (fpga.NO_BOARD, "missing")
    assert "could not read which boards" not in get(f"/fleet/{SERIAL}/")


def test_a_check_that_found_no_board_is_the_answer_on_the_setup_port_too(settings):
    settings.SETUP_PORT = 48
    doc = without("fpga.tt_board_present", fpga__boards=[], connection__hostname="pi-sw1-p48")
    register(doc, {"result": "missing"})
    host, = fpga.hosts()
    assert host.setup_port and host.board_type == fpga.NO_BOARD


def test_a_board_that_was_read_stands_beside_a_tt_bridge_that_was_not():
    register(without("fpga.tt_board_present"))
    assert fpga.hosts()[0].board_type == "Acorn"
    html = get(f"/fleet/{SERIAL}/")
    assert "Acorn</span>, and could not read whether it has a Tiny Tapeout board" in html
    assert row(get("/fleet/"))["Notes"] == ""  # so at every start, until the boot check is done


def test_a_root_build_not_read_is_not_a_root_that_names_none():
    machine = register(without("software.nfsroot_build"))
    assert rootbuild.entry(machine) == {"built": None, "commit": None, "image": None,
                                        "error": "root record: not read by the Pi"}
    assert row(get("/fleet/"))["Notes"] == "root not read"
    assert rootbuild.of(register(FULL)) is None


def test_the_label_input_says_not_read():
    """rpi-hwid's contract: null is not read, [] is none."""
    built = hwid.build(register(without("machine.macs", "machine.model")))
    assert built.document["summary"]["macs"] is None and built.document["summary"].get("model") is None
    assert "registration macs: not read by the Pi" in built.notes
    assert "registration model: not read by the Pi" in built.notes


# --- the registry ---------------------------------------------------------------------------------------------------


def test_a_hostname_not_read_keeps_the_one_the_site_knows():
    register(FULL)
    assert register(without("connection.hostname", "connection.site")).hostname == "pi-sw1-p1"
    assert Machine.objects.get().site == "welland"


def test_a_new_pi_whose_hostname_was_not_read_is_stored_without_one():
    assert register(without("connection.hostname")).hostname == ""


def test_macs_not_read_match_no_machine():
    register(without("machine.macs"))
    assert services.match_machine(MAC, "pi-sw1-p1") is None
    register(FULL)
    assert services.match_machine(MAC, "pi-sw1-p1").serial == SERIAL


@pytest.mark.parametrize("serial", ["", "0000000000000000", "0"])
def test_a_pi_with_no_serial_is_not_stored(serial, caplog):
    assert send("registration", {**FULL, "machine": {**FULL["machine"], "serial": serial}}, serial) == "ignored"
    assert not Machine.objects.exists() and "no serial" in caplog.text


@pytest.mark.parametrize("machine", [None, {"serial": None}])
def test_a_registration_with_no_machine_is_ignored(machine):
    assert send("registration", {**FULL, "machine": machine}) == "ignored"
    assert not Machine.objects.exists() and not BootEvent.objects.exists()
