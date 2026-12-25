"""A fleet of the cases in which one machine's answer could be given to another, built through the consumer's own
dispatch() as the broker's messages build it, and every page and JSON document that shows it.

Serials and primary keys are in different orders, one machine's serial is another's primary key written out, and one is
the USB serial of a Tiny Tapeout board on a third, so that no two of the three can be taken for each other unnoticed.
Nothing here asks the site which machine is which: tests/test_fleet_rows.py says what each page must show."""

import datetime
import json
from types import SimpleNamespace
from unittest import mock
from urllib.parse import quote

from django.core.cache import caches
from django.test import Client
from fleet.models import Machine
from management.views import switches
from snmp_switch.dashboard import PortView, SwitchView
from ttsite.models import Board

from fleet import consumer, ports
from tests.fleet_pis import verified_detail

NOW = datetime.datetime(2026, 12, 12, 5, 0, tzinfo=datetime.timezone.utc)
WELLAND, TINYTAPEOUT = "welland.fpgas.online", "tinytapeout.fpgas.online"
SETUP_PORT = 9
PI5, PI4, PI3 = "c04170", "b03111", "a020d3"

# the serials other modules name
ACORN, DIGIT = "f0000000000000aa", "5"  # 5 is the primary key of NEWER
OLDER, NEWER = "c000000000000001", "1000000000000002"  # both on pi-sw1-p12, both checking in
TIE_FIRST, TIE_SECOND = "a000000000000004", "b000000000000003"  # on pi-sw1-p13, last heard at the same moment
MOVED, MOVED_IN = "9000000000000005", "2000000000000006"
SETUP, SILENT, GONE, ASKING, WILL = ("e000000000000007", "8000000000000008", "7000000000000009", "7100000000000010",
                                     "d00000000000000b")
CHECKING, NOT_STARTED, FOUND_NONE = "600000000000000c", "500000000000000d", "400000000000000e"
USB_FPGA, USB_CHECKING, USB_NOT_STARTED, USB_FOUND_NONE = ("a2961e5cac65b25f", "b2961e5cac65b25f", "c2961e5cac65b25f",
                                                           "d2961e5cac65b25f")
USB_MOVED, USB_CHIP, USB_FAILED, USB_UNREAD, USB_TWO = ("0aaaaaaa00000001", "0aaaaaaa00000002", "0aaaaaaa00000003",
                                                        "0aaaaaaa00000004", "0aaaaaaa00000005")
TT_HOST, NAMED_AS_A_BOARD = "0a0000000000000f", USB_FPGA  # a Pi whose own serial is the serial of TT_HOST's board
BOARD_LEFT, BOARD_CAME = "0b00000000000010", "0c00000000000011"
NO_HOSTNAME, MARKUP = "0d00000000000019", "0e<b>&'\""
SLUGS = ("chip-row", "fpga-row", "lost-row", "tt-" + USB_MOVED, "tt-ffffffffffffffff",
         *("tt-" + usb for usb in (USB_FPGA, USB_CHECKING, USB_NOT_STARTED, USB_FOUND_NONE, USB_CHIP, USB_FAILED,
                                   USB_UNREAD, USB_TWO)))

DNA = {"dna": "0x00200c8664b04854"}


def clock(ago=0):
    """The site's clock at `ago` minutes before NOW."""
    return mock.patch("django.utils.timezone.now", return_value=NOW - datetime.timedelta(minutes=ago))


def _at(ago):
    return (NOW - datetime.timedelta(minutes=ago)).isoformat()


class Broker:
    """Sends the consumer one message at a time, `ago` minutes before NOW. `stamped`: a Pi's messages come with the
    stamp of the port its registration names, and with none when that is no port's plain name (fleet.ports)."""

    def __init__(self, site="welland", stamped=False):
        self.site, self.macs, self.stamped, self.stamps = site, {}, stamped, {}

    def send(self, ago, topic, doc, retained=False):
        stamp = self.stamps.get(topic.split("/")[1], "") if topic.startswith("pi/") else ""
        with clock(ago):
            return consumer.dispatch(f"{stamp}fpgas/{self.site}/{topic}", json.dumps(doc).encode(), retained)

    def register(self, ago, serial, hostname, revision=PI5, kinds=(), **more):
        mac = self.macs.setdefault(serial, f"2c:cf:67:00:00:{len(self.macs) + 1:02x}")
        if self.stamped and serial.isalnum() and ports.PORT.fullmatch(hostname):
            self.stamps[serial] = f"port/{hostname}/"
        doc = {"schema": 1, "connection": {"site": self.site, "hostname": hostname},
               "machine": {"serial": serial, "macs": {"eth0": mac}, **({"revision_code": revision} if revision else {}),
                           **more.pop("machine", {})},
               "fpga": {"boards": [{"kind": kind} for kind in kinds]}, **more}
        self.send(ago, f"pi/{serial}/registration", doc)

    def beat(self, ago, serial, boot="b2", uptime=None, **more):
        self.send(ago, f"pi/{serial}/status", {"online": True, "boot_id": boot, "uptime_s": uptime or 3600, **more})

    def event(self, ago, serial, stage, detail=None, boot="b2"):
        self.send(ago, f"pi/{serial}/event", {"stage": stage, "boot_id": boot, "ts": _at(ago), "detail": detail or {}})

    def check(self, ago, serial, *boards, result="pass", boot="b2", **more):
        """One boot check, each board found, then the report."""
        self.event(ago + 2, serial, "fpga-verifying", boot=boot)
        for n, (board, variant, *_) in enumerate(boards):
            self.event(ago + 1, serial, "fpga-board-found", {"board": board, "variant": variant, "where": f"1-1.{n}"},
                       boot)
        self.event(ago, serial, "fpga-verified", {"result": result, **verified_detail(boards, result), **more}, boot)

    def lease(self, ago, switch, port, serial=None, acked=True, mac=None, **more):
        """The gateway's lease record of a machine on a port (no serial and no `mac`: it knows only the port)."""
        mac = mac or self.macs.get(serial)
        self.send(ago, "gw/lease", {
            "schema": 1, "at": _at(ago), "event": "old", "family": 4, "address": f"10.21.{switch}.{port}", "mac": mac,
            "hostname": f"pi-sw{switch}-p{port}", "switch": switch, "port": port, "server": None, "interface": "eth0",
            "lifetime_s": 600, "acked_at": _at(ago) if acked else None, "expires": None, **more})

    def pi(self, serial, switch, port, *boards, hostname=None, result="pass", revision=PI5, report=None, **more):
        """A Pi that booted an hour ago, reported, has its lease and still beats."""
        self.register(60, serial, hostname or f"pi-sw{switch}-p{port}", revision, **more)
        self.beat(59, serial, uptime=60)
        self.check(50, serial, *boards, result=result, **(report or {}))
        self.lease(5, switch, port, serial)
        self.beat(1, serial, uptime=3540)


def tt(usb, chip="fpga", **more):
    return "tt", "tt-fpga" if chip == "fpga" else "tt-asic", {"usb_serial": usb, **({"chip": chip} if chip else {}), **more}


def network_state(ago, serial, **changes):
    return {"schema": 1, "serial": serial, "mac": "2c:cf:67:00:00:01", "hostname": None, "switch": None, "port": None,
            "at": _at(ago), "interface": "eth0", "trigger": "routable", "operational_state": "routable",
            "administrative_state": "configured", "addresses": [], "default_routes": [],
            "lease": {"address": None, "server": None, "lifetime_s": None, "acked_at": _at(ago), "expires": None},
            **changes}


def build(site="welland", stamped=False):
    """The whole fleet, its gateway records and the Tiny Tapeout catalogue. `stamped`: as Broker's, which needs the
    setting on."""
    b = Broker(site, stamped)
    b.beat(70, ACORN)  # before it ever registered: dropped, and logged
    b.pi(ACORN, 1, 10, ("acorn", "cle-215+", DNA), peripherals={"cameras": ["ov5647"]}, report={
        "board0_tests": "pcie-link=pass jtag=pass ddr=pass", "board0_planned": "pcie-link jtag ddr uart"},
        software={"nfsroot_build": json.dumps({"built": "2026-12-01T03:00:00+00:00", "commit": "abcdef1", "image": "r7"})})
    b.event(49, ACORN, "fpga-board-identified", {"schema": "fpga-identity/1", "board": "acorn", "kind": "acorn",
                                                 "variant": "cle-215+", "bdf": "0000:01:00.0", "idcode": "0x13636093",
                                                 "flash_jedec": "0x010219", "flash": "S25FL256S",
                                                 "flash_uid": "edcbeececb2b2a88b04f914d2e46af90", **DNA})
    b.event(48, ACORN, "network-state", network_state(48, ACORN))
    b.pi(BOARD_LEFT, 2, 25, tt(USB_MOVED), ("arty", "a7-35"))
    b.pi(DIGIT, 1, 11, ("netv2", "a7-35", {"dna": "0x00300c8664b04854"}), revision=PI3)
    # two machines on one hostname, both checking in: the newer speaks for it, and its check failed
    b.pi(OLDER, 1, 12, ("arty", "a7-35", {"serial": "210319A"}))
    b.pi(NEWER, 1, 12, ("arty", "a7-100", {"serial": "210319B"}), result="fail", revision=PI4,
         report={"board0_tests": "jtag=pass ddr=fail", "board0_reason": "ddr fail: no answer"})
    b.beat(0.5, NEWER)
    for serial, variant in ((TIE_SECOND, "a7-35"), (TIE_FIRST, "a7-100")):
        b.pi(serial, 1, 13, ("arty", variant))
    # one that moved to p15, and the one that took its place on p14
    b.pi(MOVED, 1, 14, ("fomu", "evt"))
    b.pi(MOVED_IN, 1, 14, ("acorn", "", {"dna": "0x00400c8664b04854"}))
    b.lease(3, 1, 14, MOVED_IN)
    b.register(4, MOVED, "pi-sw1-p15", PI4)
    b.beat(4, MOVED, boot="b3", uptime=20)
    b.check(1, MOVED, ("fomu", "evt"), boot="b3")
    b.lease(4, 1, 15, MOVED)
    b.beat(0.2, MOVED, boot="b3", uptime=240)
    b.pi(SETUP, 2, SETUP_PORT, ("arty", "a7-35"))
    # stopped: without a word, for days, for days while it asks for an address, with its will
    for serial, port, ago in ((SILENT, 16, 30), (GONE, 17, 4000), (ASKING, 18, 4100), (WILL, 19, 20)):
        b.register(ago + 60, serial, f"pi-sw1-p{port}")
        b.beat(ago + 59, serial, uptime=30)
        b.check(ago + 50, serial, ("arty", "a7-35"))
        b.beat(ago, serial)
        b.lease(ago, 1, port, serial)
    b.send(19, f"pi/{WILL}/status", {"online": False, "reason": "connection-lost"})
    b.lease(2, 1, 18, ASKING)
    b.lease(1, 1, 16)  # no MAC: the gateway's word for the port alone
    # boards named in an earlier boot: the check runs now, has not started, found nothing
    for serial, port, usb in ((CHECKING, 20, USB_CHECKING), (NOT_STARTED, 21, USB_NOT_STARTED),
                              (FOUND_NONE, 22, USB_FOUND_NONE)):
        b.register(200, serial, f"pi-sw2-p{port}", kinds=["tt-demo-board", "something-else"])
        b.beat(199, serial, boot="b1", uptime=30)
        b.check(190, serial, tt(usb, shuttle="tt06"), ("arty", "a7-35"), boot="b1")
        b.beat(30, serial, uptime=20)
        b.lease(4, 2, port, serial)
        b.beat(1, serial, uptime=49)  # the same boot, 29 s on: started 50 s ago, so its check is not stuck (site #340)
    b.event(2, CHECKING, "fpga-verifying")
    b.event(20, FOUND_NONE, "fpga-verified", {"result": "missing"})
    b.pi(TT_HOST, 2, 23, tt(USB_FPGA, demoboard="tt-fpga v1", sdk="2.0.1"))
    b.pi(NAMED_AS_A_BOARD, 2, 24, ("arty", "a7-35"))
    b.pi(BOARD_CAME, 2, 26, tt(USB_MOVED))  # named by BOARD_LEFT before
    b.check(3, BOARD_CAME, tt(USB_MOVED))
    b.pi("0f00000000000012", 2, 27, tt(USB_CHIP, "asic", shuttle="tt06"))
    b.pi("0f00000000000013", 2, 28, tt(USB_FAILED), result="fail", report={"board0_tests": "sdk=pass pin-id=fail"})
    b.pi("0f00000000000014", 2, 29, tt(USB_UNREAD, "", tinytapeout_error="no answer"))
    b.pi("0f00000000000015", 2, 30, ("acorn", "cle-215+", {"dna": "nonsense"}), tt(USB_TWO))
    # names: none, no port's, a domain after it, another case, a flat site's
    b.pi(NO_HOSTNAME, 2, 33, ("arty", "a7-35"), hostname="")
    b.lease(1, 2, 33, mac="02:00:00:00:00:01")  # a device that never registered took its port since
    b.pi("0f00000000000016", 2, 34, ("arty", "a7-35"), hostname="laptop")
    b.pi("0f00000000000017", 2, 31, ("arty", "a7-35"), hostname=f"pi-sw2-p31.{site}.example")
    b.pi("0f00000000000018", 2, 31, ("netv2", "a7-35"), hostname="Pi-SW2-p31")
    b.pi("0f00000000000019", 2, 35, ("arty", "a7-35"), hostname="pi7")
    # what cannot be read, and what is no Raspberry Pi
    b.pi(MARKUP, 2, 36, ("<i>", "x"), revision=None, software={"nfsroot_build": "not json"})
    b.event(40, MARKUP, "network-state", network_state(40, MARKUP, schema=2))
    b.pi("0f0000000000001a", 2, 37, revision="0000", result="error", machine={"model": "Xunlong Orange Pi PC",
                                                                             "mem_total_kb": 1020000})
    # its card did not restart with it, in a boot check that has just come: the site's own power cycle
    b.register(4, "0f0000000000001b", "pi-sw2-p38")
    b.beat(3, "0f0000000000001b", uptime=60)
    b.check(0, "0f0000000000001b", ("acorn", "cle-215+"), result="fail", board0_tests="power-cycle=fail")
    b.event(1, OLDER, "fpga-verifying")  # its check again in the same boot
    b.event(1, "never-registered", "ssh-up")
    b.send(1, "gw/port", {"schema": 1, "at": _at(1), "hostname": "pi-sw1-p10", "switch": 1, "port": 10, "link": "up"})
    b.send(2, "gw/netboot", {"schema": 1, "at": _at(2), "hostname": "pi-sw2-p33", "switch": 2, "port": 33,
                             "file": "kernel8.img", "bytes": 1, "address": "10.21.2.33"})
    b.send(40, f"pi/{GONE}/status", {"online": True, "boot_id": "b2", "uptime_s": 3600}, retained=True)
    Board.objects.create(slug="chip-row", kind="asic", shuttle="tt06", title="TT06")
    Board.objects.create(slug="fpga-row", kind="fpga", usb_serial=USB_FPGA, title="The FPGA board")
    Board.objects.create(slug="lost-row", kind="asic", usb_serial="0aaaaaaa000000ff", title="Not here")


def switch_views():
    """The two switches as the PoE service reads them: every port's link up, its Pi's name in its LLDP."""
    def port(index, p):
        return PortView(port=p, link_up=p != 40, speed_mbps=1000, poe_state="delivering", poe_admin_enabled=True,
                        poe_watts=2.5, lldp_name="pi-sw2-p31.lan" if (index, p) == (2, 32) else f"pi-sw{index}-p{p}",
                        pvid=2000 + 100 * index + p, untagged_vlans=[2000 + 100 * index + p], rx_errors=0, tx_errors=0)
    return [SwitchView(index=index, name=f"switch {index}", model="gsm7252ps", reachable=True, error="",
                       read_at=NOW.isoformat(), good_at=NOW.isoformat(), ports=[port(index, p) for p in range(1, 41)])
            for index in (1, 2)]


def prepare(settings, monkeypatch, tmp_path, site="welland"):
    """The settings of the site of that name, the fleet's two switches read and its boards' daemons answering."""
    settings.SETUP_PORT, settings.MANAGEMENT_SITE_NAME = SETUP_PORT, site
    settings.MANAGEMENT_TIME_ZONE = "Australia/Adelaide"
    inventory = {i: SimpleNamespace(index=i, access_ports=40, gateway_trunk_port=47, downstream_trunk_ports=(50,),
                                    house_uplink_port=48) for i in (1, 2)}
    monkeypatch.setattr(switches, "_inventory", lambda: inventory)
    monkeypatch.setattr(switches, "_reader", lambda: lambda cache, *a, **k: switch_views())
    monkeypatch.setattr(switches, "SYS_CLASS_NET", tmp_path)
    monkeypatch.setattr("pibfpgas.poe._spec", inventory.get)
    monkeypatch.setattr("ttsite.daemon.health", lambda board: {"ip": board.ip})
    monkeypatch.setattr("ttsite.daemon.designs", lambda board: (200, {"ip": board.ip}))
    # the CSRF token of a page with a form, the same in two answers
    monkeypatch.setattr("django.middleware.csrf.get_random_string", lambda length, allowed_chars: "x" * length)


def install(settings, monkeypatch, tmp_path, site="welland"):
    """The fleet at the site of that name, its two switches read and its boards' daemons answering: [(serial,
    hostname)]."""
    prepare(settings, monkeypatch, tmp_path, site)
    build(site)
    return list(Machine.objects.order_by("pk").values_list("serial", "hostname"))


def addresses(machines):
    """[(host, path)] of every page and document that shows the fleet (`machines`: [(serial, hostname)])."""
    both = ["/management/", "/management/fpgas/", "/management/switches/", "/management/switches.json"]
    fleet = ["/fpgas/", "/fleet/", "/fleet/?type=Arty+A7", "/fleet/registry.json", "/fleet/nobody/",
             "/fleet/nobody/machine.json", "/fleet/nobody/rpi-hwid.json",
             *(f"/fleet/?condition={c}" for c in ("operational", "attention", "missing", "unknown"))]
    for serial, hostname in ((quote(serial, safe=""), hostname) for serial, hostname in machines):
        fleet += [f"/fleet/{serial}/", f"/fleet/{serial}/machine.json", f"/fleet/{serial}/machine.json?events=2",
                  f"/fleet/{serial}/rpi-hwid.json", f"/fpgas/{hostname.split('.')[0] or '-'}.html",
                  f"/pibup/upload?host={hostname}"]
    boards = ["/", *(f"/board/{slug}/{rest}" for slug in SLUGS for rest in ("", "status.json"))]
    boards += [path for slug in SLUGS for path in (f"/ws/board/{slug}/serial", f"/api/board/{slug}/designs")]
    return [(WELLAND, path) for path in fleet + both] + [(TINYTAPEOUT, path) for path in boards + both]


def get(host, path):
    """One answer as a visitor with no session gets it at NOW, whatever was asked before."""
    for alias in ("default", "poe", "ttsite"):
        caches[alias].clear()
    with clock():
        return Client(HTTP_HOST=host, raise_request_exception=False).get(path)
