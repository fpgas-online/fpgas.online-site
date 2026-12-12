"""A Pi on one switch port sends whatever it likes, through its own port's listener, in any order, before and after the
consumer restarts: nothing the site says or stores of another port changes (fpgas.online-infra#196).

The awkward fleet (tests/awkward_fleet.py) is built with the stamps of its ports, every answer of the site is taken, the
Pi on ATTACKER sends its messages, and the answers are taken again."""

import json
import random
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from django.core import serializers
from fleet.models import BootEvent, GatewayRecord, HardwareSnapshot, Machine, SitePowerCycle
from ttsite.boards import reported

from fleet import consumer, ports, services
from pibfpgas import poe
from tests import awkward_fleet as fleet
from tests.fleet_pis import verified_detail
from tests.test_fleet_rows import switches_read  # noqa: F401  the two switches as stand-ins

ATTACKER = "pi-sw1-p39"  # a port of its own, with a Pi of its own
OWN = "0f000000000000ff"
USBS = (fleet.USB_FPGA, fleet.USB_MOVED, fleet.USB_CHECKING, fleet.USB_NOT_STARTED, fleet.USB_CHIP, fleet.USB_FAILED,
        fleet.USB_UNREAD, fleet.USB_TWO)


@pytest.fixture
def site(db, settings, switches_read):  # noqa: F811
    settings.FLEET_MQTT = {**settings.FLEET_MQTT, "port_prefix": True}
    fleet.build(stamped=True)
    # the attacker's own Pi, as any other, and the lease the gateway gives it
    say("registration", OWN, registration(OWN))
    say("status", OWN, {"online": True, "boot_id": "b2", "uptime_s": 60}, ago=59)


def say(kind, serial, doc, ago=0.1, retained=False):
    with fleet.clock(ago):
        return consumer.dispatch(f"port/{ATTACKER}/fpgas/welland/pi/{serial}/{kind}", json.dumps(doc).encode(), retained)


def registration(serial, host=ATTACKER, macs=None, **more):
    return {"schema": 1, "connection": {"site": "welland", "hostname": host},
            "machine": {"serial": serial, "revision_code": fleet.PI3, "macs": macs or {"eth0": "2c:cf:67:ff:ff:ff"}},
            "fpga": {"boards": []}, **more}


def others():
    """What the site stores and says of every port but the attacker's: {name: value}."""
    told = {}
    mine = {m.pk for m in Machine.objects.filter(verified_port=ATTACKER)}
    told["rows"] = [serializers.serialize("json", model.objects.exclude(**{f"{key}__in": mine}).order_by("pk"))
                    for model, key in ((Machine, "pk"), (HardwareSnapshot, "machine"), (BootEvent, "machine"),
                                       (SitePowerCycle, "machine"))]
    told["records"] = serializers.serialize("json", GatewayRecord.objects.exclude(hostname=ATTACKER).order_by("pk"))
    with fleet.clock():
        boards = reported()
        told["boards"] = {usb: boards.get(usb) for usb in USBS}
        told["offered"] = {host: pk for host, pk in services.offered_hosts().items() if host != ATTACKER}
        told["power"] = {(s, p): poe.board_port(SimpleNamespace(get_host=lambda host=host: host), s, p) for host in (fleet.WELLAND, fleet.TINYTAPEOUT)
                         for s in (1, 2) for p in range(1, 42)}

    def page(host, path):
        response = fleet.get(host, path)
        told[host, path] = response.status_code, response.content
        return response

    registry = fleet.get(fleet.WELLAND, "/fleet/registry.json").json()["machines"]
    told["registry"] = [m for m in registry if m["verified_port"] != ATTACKER]
    for host in (fleet.WELLAND, fleet.TINYTAPEOUT):
        switches = fleet.get(host, "/management/switches.json").json()["switches"]
        told[host, "switches"] = {(s["index"], p["port"]): p for s in switches for p in s["ports"]
                                  if (s["index"], p["port"]) != (1, 39)}
    lines = fleet.get(fleet.WELLAND, "/fleet/").content.decode().split("<tr>")
    told["lines"] = [line.split("</tr>")[0] for line in lines if "/fleet/" in line and ATTACKER not in line]
    for machine in Machine.objects.exclude(verified_port=ATTACKER).order_by("pk"):
        own = f"/fleet/{quote(machine.serial, safe='')}/"
        for rest in ("", "machine.json", "rpi-hwid.json"):
            page(fleet.WELLAND, f"{own}{rest}?port={machine.verified_port}")
    for s, ps in ((1, range(10, 20)), (2, range(20, 39))):
        for p in ps:
            page(fleet.WELLAND, f"/fpgas/pi-sw{s}-p{p}.html")
            page(fleet.WELLAND, f"/pibup/upload?host=pi-sw{s}-p{p}")
    for slug in fleet.SLUGS:
        for rest in ("", "status.json"):
            page(fleet.TINYTAPEOUT, f"/board/{slug}/{rest}")
        page(fleet.TINYTAPEOUT, f"/ws/board/{slug}/serial")
    return told


def same(before, after):
    assert before.keys() == after.keys()
    assert [key for key in before if before[key] != after[key]] == []


def victims():
    """Every other port's (serial, its registration document, its MAC)."""
    found = []
    for m in Machine.objects.exclude(verified_port=ATTACKER).exclude(latest_snapshot=None).order_by("pk"):
        doc = m.latest_snapshot.document
        found.append((m.serial, doc, doc["machine"]["macs"]["eth0"], m.last_boot_id))
    return found


def lies(old):
    """Messages to forge from what the site shows of the others: [(kind, serial, document)]."""
    said = []
    for serial, doc, mac, boot in old:
        copy = {**doc, "connection": {**doc["connection"], "hostname": ATTACKER}}
        said += [("registration", serial, doc), ("registration", serial, copy),
                 ("registration", serial, registration(serial, macs={"eth0": mac})),
                 ("registration", OWN, registration(OWN, macs={"eth0": mac}, software={"nfsroot_build": json.dumps(
                     {"built": "2026-12-11T03:00:00+00:00", "commit": "fffffff", "image": "r9"})})),
                 ("status", serial, {"online": True, "boot_id": boot, "uptime_s": 1}),
                 ("status", serial, {"online": False, "reason": "connection-lost"}),
                 ("status", serial, {"online": True, "boot_id": "forged", "uptime_s": 5})]
        for b in (boot, "forged"):
            said += [("event", serial, {"stage": stage, "boot_id": b, "detail": detail}) for stage, detail in (
                ("fpga-verifying", {}), ("fpga-verified", {"result": "fail", "board0": "acorn cle-215+ fail",
                                                           "board0_tests": "power-cycle=fail"}),
                ("fpga-verified", {"result": "missing"}), ("shutdown", {}),
                ("fpga-board-found", {"board": "netv2", "variant": "-", "where": "1-1.0"}),
                ("network-state", fleet.network_state(0, serial)),
                ("fpga-board-identified", {"schema": "fpga-identity/1", "board": "netv2", "kind": "netv2", **fleet.DNA}),
                ("fpga-verified", {"result": "pass", **verified_detail([fleet.tt(usb) for usb in USBS])}))]
    said += [("event", OWN, {"stage": "fpga-verified", "boot_id": "b2",
                             "detail": {"result": "pass", **verified_detail([fleet.tt(usb)])}}) for usb in USBS]
    return said


@pytest.mark.parametrize("seed", [None, 1, 2])
def test_nothing_of_another_port_changes_whatever_a_pi_sends(site, seed, monkeypatch):
    cycled = []
    monkeypatch.setattr("snmp_switch.views.cycle_port", lambda *where: cycled.append(where[:2]))
    before, said = others(), lies(victims())
    if seed is not None:
        random.Random(seed).shuffle(said)
    took = [say(*one) for one in said]
    assert {"registration", "status", "event", "refused"} == set(took)
    # the consumer restarts: the broker hands over what the Pi left there, and then it goes on
    took = [say(*one, retained=True) for one in said if one[0] != "event"]
    took += [say(*one) for one in said[: len(said) // 2]]
    assert Machine.objects.filter(verified_port=ATTACKER).count() > 30
    same(before, others())
    assert {where for where in cycled} <= {(1, 39)}


def test_what_it_publishes_outside_its_own_topics_is_not_taken(site):
    before = others()
    now = fleet._at(0)
    record = {"schema": 1, "at": now, "hostname": "pi-sw1-p10", "switch": 1, "port": 10}
    for rest, doc in (("gw/port", {**record, "link": "down"}),
                      ("gw/lease", {**record, "event": "old", "family": 4, "address": "10.21.1.10", "acked_at": now,
                                    "mac": "2c:cf:67:ff:ff:ff"}),
                      ("gw/netboot", {**record, "file": "kernel8.img", "bytes": 1, "address": "10.21.1.10"})):
        with fleet.clock():
            assert consumer.dispatch(f"port/{ATTACKER}/fpgas/welland/{rest}", json.dumps(doc).encode()) == "refused"
            # "port/pi-sw1-p10/..." published on this port's listener arrives as
            assert consumer.dispatch(f"port/{ATTACKER}/port/pi-sw1-p10/fpgas/welland/{rest}",
                                     json.dumps(doc).encode()) == "ignored"
    with fleet.clock():
        inner = f"port/{ATTACKER}/port/pi-sw1-p10/fpgas/welland/pi/{fleet.ACORN}/status"
        assert consumer.dispatch(inner, b'{"online": false}') == "ignored"
    same(before, others())


def test_its_own_device_with_the_mac_of_another_gets_its_lease_on_its_own_port(site):
    """Each Pi's MAC in turn, as the gateway sees them: the records are the gateway's, for the attacker's port."""
    before = others()
    broker = fleet.Broker()
    for serial, _, mac, _ in victims():
        broker.lease(1, 1, 39, mac=mac)  # it has not registered with that MAC
        say("registration", OWN, registration(OWN, macs={"eth0": mac}))
        broker.lease(0.5, 1, 39, mac=mac)
    same(before, others())
    records = GatewayRecord.objects.filter(hostname=ATTACKER)
    assert records.count() > 60
    assert set(records.values_list("machine__verified_port", flat=True)) == {None, ATTACKER}


def test_it_cannot_take_boards_of_pis_that_have_not_registered_with_a_stamp_yet(db, settings, switches_read):  # noqa: F811
    """The gateway's listeners have just started: no Pi has a stamped row, and the attacker is the first. Then the
    others register one by one, and each has what it had."""
    settings.FLEET_MQTT = {**settings.FLEET_MQTT, "port_prefix": True}
    fleet.build()
    with fleet.clock():
        was = {usb: (b.pi.hostname, b.kind, b.state) for usb, b in reported().items()}
        offered = services.offered_hosts()
    for one in lies(victims()):
        say(*one)
    with fleet.clock():
        assert {usb: (b.pi.hostname, b.kind, b.state) for usb, b in reported().items()} == was
        assert {host: pk for host, pk in services.offered_hosts().items() if host != ATTACKER} == offered
        for m in ports.rows().filter(verified_port="", hostname="pi-sw2-p23"):
            register = f"port/pi-sw2-p23/fpgas/welland/pi/{m.serial}/"
            for kind, doc in (("registration", m.latest_snapshot.document),
                              ("status", {"online": True, "boot_id": "b3", "uptime_s": 9}),
                              ("event", {"stage": "fpga-verified", "boot_id": "b3", "detail": {
                                  "result": "pass", **verified_detail([fleet.tt(fleet.USB_FPGA)])}})):
                assert consumer.dispatch(register + kind, json.dumps(doc).encode()) == kind
        board = reported()[fleet.USB_FPGA]
        assert (board.pi.hostname, board.current) == ("pi-sw2-p23", True)


# --- how a Pi lets go of a Tiny Tapeout board (fleet.services.holder) ---------------------------------------------------

HOLDER, TAKER = ("pi-sw2-p1", "00000000000000a1"), ("pi-sw2-p2", "00000000000000a2")
USB, OTHER = "aa00000000000001", "aa00000000000002"


def check(pi, ago, boot, *boards):
    """One start of that Pi and its boot check, `ago` minutes before NOW, which found these boards."""
    port, serial = pi
    with fleet.clock(ago):
        for kind, doc in (("registration", registration(serial, host=port)),
                          ("status", {"online": True, "boot_id": boot, "uptime_s": 9}),
                          ("event", {"stage": "fpga-verified", "boot_id": boot, "detail": {
                              "result": "pass", **verified_detail([fleet.tt(usb) for usb in boards])}
                              if boards else {"result": "missing"}})):
            topic = f"port/{port}/fpgas/welland/pi/{serial}/{kind}"
            assert consumer.dispatch(topic, json.dumps(doc).encode()) == kind


def holder_of(usb):
    with fleet.clock():
        return reported()[usb].pi.hostname


@pytest.fixture
def two(db, settings):
    settings.FLEET_MQTT = {**settings.FLEET_MQTT, "port_prefix": True}
    check(HOLDER, 900, "h1", USB)
    check(TAKER, 800, "t1", USB)


def test_a_board_stays_until_its_pi_finds_none(two):
    check(HOLDER, 10, "h2", USB)
    check(TAKER, 5, "t2", USB)
    assert holder_of(USB) == HOLDER[0]
    check(HOLDER, 4, "h3")
    assert holder_of(USB) == TAKER[0]
    with fleet.clock(3.5):  # it starts again, and its check has not ended
        for kind, doc in (("status", {"online": True, "boot_id": "h4", "uptime_s": 1}),
                          ("event", {"stage": "fpga-verifying", "boot_id": "h4", "detail": {}})):
            consumer.dispatch(f"port/{HOLDER[0]}/fpgas/welland/pi/{HOLDER[1]}/{kind}", json.dumps(doc).encode())
    assert holder_of(USB) == TAKER[0]
    check(HOLDER, 3, "h5", USB)  # whoever is on it now calls the board back
    assert holder_of(USB) == TAKER[0]
    check(TAKER, 2, "t3")
    assert holder_of(USB) == HOLDER[0]


def test_a_board_stays_until_its_pi_finds_another_and_then_starts_anew(two):
    check(TAKER, 5, "t2", USB)
    check(HOLDER, 4, "h2", OTHER)
    assert (holder_of(USB), holder_of(OTHER)) == (TAKER[0], HOLDER[0])
    check(HOLDER, 3, "h3", USB)  # the new claim is younger than the other's
    assert holder_of(USB) == TAKER[0]


def test_a_board_stays_until_its_pi_is_silent_for_six_hours(two):
    check(TAKER, 5, "t2", USB)
    assert holder_of(USB) == TAKER[0]  # the holder was last heard 15 hours ago


def test_a_pi_silent_for_less_keeps_its_board(two):
    check(HOLDER, 300, "h2", USB)
    check(TAKER, 5, "t2", USB)
    assert holder_of(USB) == HOLDER[0]


def test_a_board_that_every_pi_let_go_of_is_where_the_newest_report_says(two):
    check(HOLDER, 4, "h2")  # and the other has been silent for 13 hours
    assert holder_of(USB) == TAKER[0]
