"""The FPGA dashboard's data (#68): every registered machine with what its boot check reported, and a summary
by board type. Everything comes from the fleet registry (each Pi's registration and boot events); nothing here
is a remembered table of which board is on which port."""

import datetime
import re
from dataclasses import dataclass, field

from django.db.models import Exists, OuterRef, Q, Subquery
from django.utils import timezone
from fleet.models import BootEvent, GatewayRecord, Machine
from fleet.services import (
    _BOARD_KEY,
    CONDITIONS,
    FPGA_STAGES,
    MAX_BOARDS,
    RESTART_WITHIN,
    SETUP_PORT_REASON,
    _reported_boards,
    asking_for_address,
    beat_of,
    busy_from,
    condition,
    held_boards,
    machine_ids,
    on_setup_port,
    setup_port_state,
    stuck,
    with_cut,
)
from pibfpgas.pis import Pi, is_tiny_tapeout, page_hold
from rpi_hwid import names
from rpi_hwid.boards import identify
from rpi_hwid.model import Summary
from rpi_hwid.probe import nominal_memory
from rpi_hwid.revision import decode_revision

from fleet import ports

from . import check_groups
from .states import WORDS

# The board names fpgas-verify's modules use (board<i>), as a visitor reads them. "xilinx-pcie" is its name
# (conclusion.OTHER_PCIE) for a Xilinx PCIe card that is not ours (15 Oct 2026: one on welland showed as "other").
TYPE_TITLES = {"acorn": "Acorn", "arty": "Arty A7", "netv2": "NeTV2", "fomu": "Fomu", "pcileech": "PCIe card",
               "xilinx-pcie": "PCIe card"}
OTHER = "other"  # a board name this page does not know: one bucket, so a Pi cannot make a row per name it sends
# a Tiny Tapeout demo board: its registration does not say whether an FPGA or a chip is on it, only its check does
SNAPSHOT_TT = "TT board"
# What a registration's hardware document calls a board kind, for a machine whose check reported none this boot. The
# first four are all that fpgas.online-setup-pi's fleet-scripts/collect.py sends.
SNAPSHOT_KINDS = {"tt-demo-board": SNAPSHOT_TT, "arty-a7": "Arty A7", "xilinx-pcie": "PCIe card",
                  "acorn-cle-215+": "Acorn", "netv2": "NeTV2", "fomu": "Fomu", "acorn": "Acorn"}
NO_BOARD = "no board"
# a check that has not ended this long after it began is stuck (fleet.services.stuck), in the reason's words
STUCK_MINUTES = int(RESTART_WITHIN.total_seconds() // 60)
NOT_READ = "not read"  # null in a registration: the Pi could not read it (setup-pi's collect.py), so it is not "none"
TT_UNIDENTIFIED = "TT board, not identified"  # the check could not tell which: the Boot check cell says why
# rpi-hwid's names for a board by its Device DNA (rpi_hwid.names): the name on its label. An Arty's name depends on
# the order the registry took the serials, so it is not made here; it is shown by its serial.
DNA_NAMES = {"acorn": names.acorn_name, "netv2": names.netv2_name, "pcileech": names.pcileech_name}
# "unknown" is the condition of a Pi whose boot check has not finished this boot (not started, or running): the
# page calls it what it is, "checking" (the coordinator, 11 Oct 2026: no state reads "unknown").
CONDITION_TITLES = WORDS  # one set of names everywhere (management.states, #131)
MAX_TEXT = 300


def _text(value, limit=MAX_TEXT):
    return value[:limit] if isinstance(value, str) else ""


def board_title(board):
    """A reported board's type, for the summary: a Tiny Tapeout board by what it said it carries."""
    if board["board"] == "tt":
        chip = _text(board["identity"].get("chip", ""), 20).lower()
        return {"fpga": "TT FPGA", "asic": "TT chip"}.get(chip, TT_UNIDENTIFIED)
    if not board["board"]:
        return "not readable"
    return TYPE_TITLES.get(board["board"], OTHER)


def board_parts(board):
    """(name, id) of a board as its label gives them: rpi-hwid's name and the DNA where its check read one
    ("acorn-holly", "0x00200c8664b04854"), else its type and the id its check read ("TT FPGA", "4df39a7a6856f86f"),
    else its type and "". The Pi table shows the two in two columns (one value a column)."""
    title = board_title(board)
    dna = _text(board["identity"].get("dna", ""), 40)
    namer = DNA_NAMES.get(board["board"])
    if dna and namer:
        try:
            return namer(dna), dna
        except ValueError:  # a DNA rpi-hwid cannot read: the type and what was sent
            return title, dna
    return title, board_id(board)


def board_label(board):
    """A board as its label names it: "acorn-holly 0x00200c8664b04854", "TT FPGA 4df39a7a6856f86f", "Fomu"."""
    return " ".join(part for part in board_parts(board) if part)


# the fields of a registration in a page's words; one not in this list is shown by its own name
FIELD_WORDS = {
    "machine.macs": "MAC addresses", "machine.mem_total_kb": "memory", "machine.revision_code": "revision code",
    "software.os_release": "Debian release", "software.os_version_id": "Debian version",
    "software.nfsroot_build": "root record", "connection.hostname": "host name",
    "connection.ssh_host_keys": "SSH host keys", "connection.login_password": "login password",
    "peripherals.usb": "USB devices", "peripherals.pcie": "PCIe devices", "peripherals.hats": "HATs",
    "fpga.tt_board_present": "whether it has a Tiny Tapeout board",
}


def field_words(name):
    """"SSH host keys" for "connection.ssh_host_keys"."""
    return FIELD_WORDS.get(name, name.partition(".")[2])


def not_read(doc):
    """["software.packages", ...]: the fields of a registration that are null, which its Pi could not read."""
    return [f"{section}.{name}" for section, fields in sorted(doc.items()) if isinstance(fields, dict)
            for name, value in sorted(fields.items()) if value is None] if isinstance(doc, dict) else []


def registered_model(machine):
    """The model string the host's registration sent, as it sent it (cut), or ""."""
    doc = machine.latest_snapshot.document if machine.latest_snapshot else {}
    facts = doc.get("machine") if isinstance(doc, dict) else None
    model = facts.get("model") if isinstance(facts, dict) else None
    return _text(model, MAX_TEXT) if isinstance(model, str) else ""


def short_model(model):
    """"Pi 3 Model B+" -> "Pi 3B+", "Pi 4 Model B" -> "Pi 4B", "Pi Compute Module 4" -> "Pi CM4", "Orange Pi PC" ->
    "OPi PC"; any other model as it is ("Pi 5", "Pi Zero 2 W")."""
    short = re.sub(r"(\d) Model ", r"\1", model)
    short = short.replace("Compute Module ", "CM")
    return re.sub(r"^Orange Pi\b", "OPi", short)


@dataclass(frozen=True)
class PiFields:
    """A host's label as its values, each its own column on the Pi dashboard (Tim, 15 Oct 2026: "Model names in the
    same column as serial numbers"): the model as the label's header names it ("Pi 5", "Pi 3 Model B+", "Orange Pi
    PC"), the memory ("2 GB", "" where the registration gave none), the serial. `why` and `note` say what keeps the
    host from its label (both "" for a host with one); such a host has no model and no memory, only its serial."""
    model: str
    memory: str
    serial: str
    why: str = ""
    note: str = ""
    kind: str = "rpi"  # rpi-hwid's kind of host: "rpi" for a Raspberry Pi, else what identify() says ("h3" ...)
    memory_unread: bool = False  # `memory` is "" because the Pi could not read it

    @property
    def memory_text(self):
        """The memory for a page: "2 GB", "not read", or "" where the registration gave none."""
        return self.memory or (NOT_READ if self.memory_unread else "")

    @property
    def short(self):
        """The model in a few characters for a dashboard column (Tim, 9 Oct 2026: "Pi 3B+", "Pi 5", "OPi PC"): the
        label's "Model " and "Compute Module " folded ("Pi 3 Model B+" -> "Pi 3B+", "Pi Compute Module 4" -> "Pi
        CM4"), "Orange Pi" as "OPi". The label's own words stay in the cell's title."""
        return short_model(self.model)

    @property
    def label(self):
        """"Pi 5 2 GB 285df3f84af242d0", or the serial alone for a host with no label."""
        return " ".join(part for part in (self.model, self.memory, self.serial) if part)

    @property
    def memory_mb(self):
        """The memory as a number of MB, for sorting ("512 MB" before "1 GB"); 0 for none."""
        if not self.memory:
            return 0
        number, _, unit = self.memory.partition(" ")
        scale = {"MB": 1, "GB": 1024, "TB": 1024 * 1024}.get(unit)
        try:
            value = float(number)
        except ValueError:
            value = None
        if scale is None or value is None:
            raise ValueError(f"memory {self.memory!r} is not '<number> MB|GB|TB'")
        return int(value * scale)


def _memory(facts):
    kb = facts.get("mem_total_kb")
    return nominal_memory(kb) if isinstance(kb, int) and not isinstance(kb, bool) and kb > 0 else None


def _unread(facts, name):
    return name in facts and facts[name] is None


def _other_board(facts, model, serial):
    """PiFields of a host whose registered model rpi-hwid identifies as a board that is not a Raspberry Pi, else
    None."""
    if not isinstance(model, str) or not model.strip():
        return None
    memory = _memory(facts)
    try:
        ident = identify(Summary(model=model.strip(), serial=serial, revision="", memory=memory))
    except (ValueError, KeyError):  # a Raspberry Pi model: its revision code is what names it
        return None
    if ident is None or ident.kind == "rpi":
        return None
    return PiFields(ident.short, memory or "", serial, kind=ident.kind,
                    memory_unread=_unread(facts, "mem_total_kb"))


def pi_fields(machine):
    """A host's label by rpi-hwid's own rules, as its values (PiFields): from the revision code its registration sent
    (decode_revision, the label header's "Pi <model>"), or for a host with no revision code, an Orange Pi, by
    rpi-hwid's identify() ("Orange Pi PC"). What keeps a host from its label is `why` in full ("revision 'zz' not
    readable") and `note` as a short value ("revision unreadable")."""
    doc = machine.latest_snapshot.document if machine.latest_snapshot else {}
    facts = doc.get("machine") if isinstance(doc, dict) else None
    facts = facts if isinstance(facts, dict) else {}
    code, model = facts.get("revision_code"), facts.get("model")
    serial = machine.serial
    if code is not None and (not isinstance(code, str) or not code):
        return PiFields("", "", serial, f"revision {_text(str(code), 20)!r} not readable", "revision unreadable")
    if code:
        try:
            rev = decode_revision(code)
        except (ValueError, KeyError):
            # not a Raspberry Pi's code: an Orange Pi's kernel says "0000" (welland's seven, 15 Oct 2026). Its
            # registered model names it when rpi-hwid knows that model as another board; else the code is the fault.
            other = _other_board(facts, model, serial)
            if other is not None:
                return other
            return PiFields("", "", serial, f"revision {_text(code, 20)!r} not readable", "revision unreadable")
        return PiFields(f"Pi {rev.model}", rev.memory, serial)
    if _unread(facts, "model"):
        return PiFields("", "", serial, "model not read", "model not read")
    if model is None:
        return PiFields("", "", serial, "no model registered", "no model registered")
    if not isinstance(model, str) or not model.strip():
        return PiFields("", "", serial, f"model {_text(str(model), 40)!r} not readable", "model unreadable")
    memory = _memory(facts)
    try:
        ident = identify(Summary(model=model.strip(), serial=serial, revision="", memory=memory))
    except (ValueError, KeyError):  # a Raspberry Pi by its model, with no revision code to decode
        if _unread(facts, "revision_code"):
            return PiFields("", "", serial, "revision code not read", "revision code not read")
        return PiFields("", "", serial, "no revision code registered", "no revision code")
    if ident is None:
        return PiFields("", "", serial, f"model {_text(model.strip(), 40)!r} not known to rpi-hwid", "model unknown")
    return PiFields(ident.short, memory or "", serial, kind=ident.kind,
                    memory_unread=_unread(facts, "mem_total_kb"))


def pi_label_parts(machine):
    """(label, why, note) of a host: its label ("Pi 5 2 GB 285df3f84af242d0", "Orange Pi PC 02c0008164c2a1b0"), or
    its serial alone with what keeps it from its label (pi_fields)."""
    fields = pi_fields(machine)
    return fields.label, fields.why, fields.note


def pi_label(machine):
    """A host as its label names it, in one form for a program: the label, or "<serial> (<why>)" for a host that
    has none (fail loud: the page does not quietly lose it). The Pi dashboard shows the two apart."""
    label, why, _ = pi_label_parts(machine)
    return f"{label} ({why})" if why else label


NONE = "–"  # a value that is not known, as the switch page shows it


def port_text(machine):
    """"sw2 p48": the port a Pi's host name says it booted on (an observation, never its name), or NONE."""
    pi = Pi.from_hostname(machine.hostname.split(".")[0]) if machine.hostname else None
    if pi is None:
        return NONE
    return f"sw{pi.switch} p{pi.port}" if pi.switch else f"p{pi.port}"


def board_id(board):
    """The value on the board's label that its check read: a USB serial, a DNA, a serial."""
    ids = board["identity"]
    return _text(ids.get("usb_serial") or ids.get("dna") or ids.get("serial") or "", 40)


def board_indices(detail):
    """The `i` of each board<i> entry, in the order _reported_boards reads them (the check's own numbering, which
    need not be 0, 1, 2, ...)."""
    found = sorted(int(m[1]) for key in detail if isinstance(key, str) and (m := _BOARD_KEY.fullmatch(key)))
    return found[:MAX_BOARDS]


def board_tests(detail, index, alias=True):
    """[(name, result)] of a board's tests, in the check's order, from `board<i>_tests` ("sdk=pass
    dip-switches=fail"); a word without "=" is not a test."""
    tests = detail.get(f"board{index}_tests", "")
    words = tests.split() if isinstance(tests, str) else []
    return [(check_groups.name(_text(name, 40)) if alias else _text(name, 40), _text(result, 20))
            for name, _, result in (w.partition("=") for w in words) if result]


def _not_run_names(detail, index):
    names = detail.get(f"board{index}_not_run", "")
    if not isinstance(names, str):
        return []
    return [_text(n.strip(), 60) for n in names.split(",") if n.strip()]


def not_run_tests(detail, index):
    """The tests a board's check left out because something earlier did not pass (fpgas-verify's `board<i>_not_run`:
    names joined by ", "), in its order: "should have run, did not" on the Pi table (site #127)."""
    return [check_groups.name(n) for n in _not_run_names(detail, index) if " " not in n]


def planned_tests(detail, index):
    """The checks the board's type gets, as its own report says (fpgas-verify's `board<i>_planned`, space-separated,
    in run order; fpgas.online-test-designs#339), or None for a report that does not say (an older verify)."""
    planned = detail.get(f"board{index}_planned")
    if not isinstance(planned, str):
        return None
    return [check_groups.name(_text(n, 40)) for n in planned.split()]


def test_groups(detail, index):
    """{check: its group} as the board's own report says (fpgas-verify's `board<i>_groups`: "jtag=basic ddr=memory"),
    each group by the name the page shows; a group the site does not know is left out."""
    said = detail.get(f"board{index}_groups", "")
    words = said.split() if isinstance(said, str) else []
    return {check_groups.name(_text(name, 40)): check_groups.GROUP_IDS[group]
            for name, _, group in (w.partition("=") for w in words) if name and group in check_groups.GROUP_IDS}


def keyed_reasons(detail, index, key):
    """{check: reason} of the report's `board<i>_<key>_<check>` entries (`not_run`: why a planned check did not run;
    `not_applicable`: why a common check does not apply to this type), cut as every text a Pi sends."""
    prefix = f"board{index}_{key}_"
    return {check_groups.name(k[len(prefix):][:40]): _text(v) for k, v in detail.items()
            if isinstance(k, str) and k.startswith(prefix) and isinstance(v, str)}


def not_run_parts(detail, index):
    """The parts of tests that ran which the check left out ("scratch over BAR0": a name with a space, the test's
    name first): said in that test's cell, never dropped (the review of #128)."""
    return [n for n in _not_run_names(detail, index) if " " in n]


def failing_tests(detail, index):
    """The names of a board's tests that did not pass."""
    return [name for name, result in board_tests(detail, index) if result != "pass"]


def _snapshot_kinds(doc):
    """The board kinds a registration document names (fpga.boards[].kind), whatever shape the document has: it
    is what a Pi sent, and one that does not fit must not break the page."""
    fpga_doc = doc.get("fpga") if isinstance(doc, dict) else None
    boards = fpga_doc.get("boards") if isinstance(fpga_doc, dict) else None
    if not isinstance(boards, list):
        return []
    kinds = (b.get("kind") for b in boards[:MAX_BOARDS] if isinstance(b, dict))
    return [k for k in kinds if isinstance(k, str) and k]


def _boards_unread(doc):
    """Whether a registration's boards may lack one its Pi could not read: the list itself, or the Tiny Tapeout board,
    which the bridge on the Pi names once the boot check is done (tt_board_present, null until then)."""
    fpga_doc = doc.get("fpga") if isinstance(doc, dict) else None
    return isinstance(fpga_doc, dict) and (_unread(fpga_doc, "boards") or _unread(fpga_doc, "tt_board_present"))


@dataclass
class Host:
    machine: Machine
    condition: str
    state: str  # the check of the boot it is running: "pass", "fail", "verifying", "" (not started), ...
    checked: object  # when that check reported: its event's time, as the Pi stamped it; or None
    boards: list = field(default_factory=list)  # [{"title", "variant", "id", "result", "reason", "failing", "tests"}]
    board_type: str = NO_BOARD
    checked_in: bool = False
    pi: Pi | None = None
    registered_kinds: list = field(default_factory=list)  # the board kinds its registration names, as it named them
    boards_unread: bool = False  # no board reported, and its registration may lack one (_boards_unread)
    asking_at: object = None  # the gateway's last ACK, for one that asks and does not check in (asking_for_address)
    setup_port: bool = False  # registered on the setup / config port (fleet.services.on_setup_port): never offered
    holds: tuple = ()  # the hold on each of held_boards, or None (fleet.services.held_boards)
    held_boards: tuple = ()  # the boards `holds` are about: its last report's that named any
    restarting: bool = False  # its power was cut since its last beat (fleet.services.restarting): condition UNKNOWN
    # when its boot or its boot check began, for one that is stuck (fleet.services.stuck): condition ATTENTION; or None
    stuck_since: object = None

    @property
    def held(self):
        """The hold on a board of it, the one that ends last of several; None when none is held."""
        return max(filter(None, self.holds), key=lambda hold: hold.until, default=None)

    @property
    def offered(self):
        """Whether visitors are offered a board of it: it is operational, and its page is not held (pibfpgas.pis.page_hold:
        one page serves every board of it this site shows) or a Tiny Tapeout board of it, which its own site offers, is
        not held."""
        if self.condition != "operational" or not self.holds:
            return self.condition == "operational"
        of = list(zip(self.held_boards, self.holds, strict=False))
        return page_hold(self.held_boards, self.holds) is None or any(
            is_tiny_tapeout(board) and hold is None for board, hold in of)

    @property
    def condition_title(self):
        """The condition's word; "restarting" for one restarting after a power cut, which is UNKNOWN (site issue 290)."""
        return "restarting" if self.restarting else CONDITION_TITLES[self.condition]

    @property
    def uptime(self):
        """The uptime the Pi last reported, as a person reads it: "1 h 0 min", "3 d 4 h", "12 min"."""
        s = self.machine.last_uptime_s
        if not s or not self.checked_in:  # the uptime of a Pi that stopped checking in says nothing now
            return ""
        days, rest = divmod(s, 86400)
        hours, rest = divmod(rest, 3600)
        minutes = rest // 60
        if days:
            return f"{days} d {hours} h"
        if hours:
            return f"{hours} h {minutes} min"
        return f"{minutes} min"

    @property
    def place(self):
        """The sort key: switch, then port, as numbers (pi-sw2-p4 before pi-sw2-p33); a name that names no port
        after every one that does."""
        if self.pi is None:
            return (1, 0, 0, self.machine.hostname, self.machine.serial)
        return (0, self.pi.switch or 0, self.pi.port, self.machine.hostname, self.machine.serial)

    @property
    def registered(self):
        """When the Pi last sent its registration (the hostname it booted with is its word from then)."""
        snap = self.machine.latest_snapshot
        return snap.last_confirmed if snap else None

    @property
    def why(self):
        """Why the machine is not offered to visitors, in the words its check gave (empty when it is offered)."""
        if self.condition == "operational":
            return ""
        if self.setup_port:
            return SETUP_PORT_REASON
        if self.restarting:
            return "its power was cut, and it is restarting"
        if not self.checked_in:
            if self.asking_at:
                return ("it has stopped checking in, but the gateway still gives it an address: it keeps restarting, "
                        "its start does not finish, or its fleet agent has died")
            return "it has stopped checking in"
        if self.stuck_since is not None:
            return (f"its boot check has not ended {STUCK_MINUTES} minutes after it began "
                    f"({self.stuck_since.astimezone(datetime.UTC):%Y-%m-%d %H:%M} UTC)")
        if self.state == "":
            return "its boot check has not started this boot"
        if self.state == "verifying":
            return "its boot check is running"
        reasons = "; ".join(b["reason"] for b in self.boards if b["reason"])
        # a host whose check found no board needs a person, an Orange Pi with no board yet too (Tim, 16 Oct 2026,
        # coord-65: "(B) Needs attention", site #144)
        said = {"fail": "its boot check failed", "error": "its boot check could not finish",
                "missing": "no board found"}.get(
            self.state, f"its boot check gave {self.state}")
        return said + (f": {reasons}" if reasons else "")


def report_boards(detail):
    """[{board}] of one boot check's report (its fpga-verified detail), in the check's own order: a board's type,
    label, result and each test's result, as /fleet/, the device page and its history show them."""
    boards = []
    for i, b in zip(board_indices(detail), _reported_boards(detail)) if detail else ():
        # the variant, when it says more than the type: an Acorn's model, not a Tiny Tapeout board's "tt-fpga"
        variant = "" if b["board"] == "tt" else _text(b["variant"], 40)
        name, ident = board_parts(b)
        boards.append({"kind": _text(b["board"], 40), "title": board_title(b), "label": board_label(b),
                       "name": name, "label_id": ident,
                       "variant": variant, "id": board_id(b),
                       "usb_serial": _text(b["identity"].get("usb_serial", ""), 40) if b["board"] == "tt" else "",
                       "result": _text(b["result"], 20), "reason": _text(b.get("reason", "")),
                       "failing": failing_tests(detail, i), "tests": board_tests(detail, i),
                       # as the Pi sent them, old names and all: /fleet/registry.json's contract
                       "reported_tests": board_tests(detail, i, alias=False),
                       "not_run": not_run_tests(detail, i), "not_run_parts": not_run_parts(detail, i),
                       "planned": planned_tests(detail, i), "groups": test_groups(detail, i),
                       "not_run_reasons": keyed_reasons(detail, i, "not_run"),
                       "not_applicable": keyed_reasons(detail, i, "not_applicable"),
                       # the type as a visitor reads it, its variant with it (#127): "Acorn CLE-215+", "TT FPGA"
                       "type": f"{board_title(b)} {variant.upper()}" if variant else board_title(b)})
    return boards


def hosts(now=None, machines=None):
    """Every registered machine, by switch and port, with its check of the boot it is running. `machines`: those
    machine ids only, by the same rules (a machine's row depends on its own rows alone)."""
    now = now or timezone.now()
    # One read of the rows decides whether each checks in, whether it is restarting, and which boot's check is its
    # (fleet.services.Beat, site issue 331): a message committed during the other queries changes none of them.
    registered = ports.rows() if machines is None else Machine.objects.filter(pk__in=machine_ids(machines))
    registered = list(with_cut(registered).select_related("latest_snapshot").order_by("hostname", "serial"))
    read = {m.pk: beat_of(m) for m in registered}
    live = {pk for pk, beat in read.items() if beat.checked_in(now)}
    cut = {pk for pk, beat in read.items() if beat.restarting(now)}
    holds = held_boards(machines)
    checks, began = {}, {}
    boots = {pk: beat.boot_id for pk, beat in read.items() if beat.boot_id}
    events = BootEvent.objects.filter(stage__in=FPGA_STAGES, boot_id__in=set(boots.values()),
                                      machine__in=list(boots))
    events = events.values_list("machine_id", "boot_id", "stage", "detail", "ts").order_by("id")
    for machine, boot, stage, detail, ts in events:
        if boots.get(machine) != boot:
            continue
        if stage == "fpga-verifying":
            checks[machine] = ("verifying", {}, ts)
            began[machine] = ts  # the newest start of this boot's check (fleet.services.busy_from)
        elif isinstance(detail, dict) and detail.get("result"):
            checks[machine] = (_text(str(detail["result"]), 20), detail, ts)
        else:
            checks[machine] = ("unknown", {}, ts)
    rows = []
    asking = asking_for_address(machines, now, last_seen={pk: beat.last_seen for pk, beat in read.items()})
    for m in registered:
        state, detail, ts = checks.get(m.pk, ("", {}, None))
        found_none = state == "missing"  # a check that found no board has looked for every kind itself
        state = setup_port_state(state, m.hostname)
        boards = report_boards(detail)
        kinds, unread = [], False
        if boards:
            board_type = " + ".join(dict.fromkeys(b["title"] for b in boards))
        else:
            doc = m.latest_snapshot.document if m.latest_snapshot else {}
            kinds, unread = _snapshot_kinds(doc), not found_none and _boards_unread(doc)
            board_type = " + ".join(dict.fromkeys(SNAPSHOT_KINDS.get(k, OTHER) for k in kinds if k)) \
                or (NOT_READ if unread else NO_BOARD)
        has_checked_in = m.pk in live
        asking_at = None if has_checked_in else asking.get(m.pk)
        # the start of the boot that read saw (Beat.booted_at) and of its check: of the same read
        since = busy_from(read[m.pk].booted_at, began.get(m.pk))
        rows.append(Host(machine=m, state=state, asking_at=asking_at,
                         condition=condition(state, has_checked_in, m.last_seen, now, asking_at is not None,
                                             m.pk in cut, since),
                         restarting=m.pk in cut,
                         stuck_since=since if m.pk not in cut and stuck(state, has_checked_in, since, now) else None,
                         checked=ts, boards=boards, board_type=board_type, checked_in=has_checked_in,
                         boards_unread=unread,
                         registered_kinds=list(dict.fromkeys(_text(k, 40) for k in kinds if k)),
                         pi=Pi.from_hostname(m.hostname.split(".")[0]) if m.hostname else None,
                         setup_port=on_setup_port(m.hostname), held_boards=tuple(holds.get(m.pk, ((), ()))[0]),
                         holds=holds.get(m.pk, ((), ()))[1]))
    return sorted(rows, key=lambda r: r.place)


def registered_words(host):
    """The board types a registration names, for a sentence: a type this page does not know by the registration's own
    word, because "other" alone says nothing."""
    return ", ".join(dict.fromkeys(SNAPSHOT_KINDS.get(kind, kind) for kind in host.registered_kinds))


def host_of(machine, now=None):
    """One machine's Host, as hosts() gives it, from that machine's rows alone (its own page, machine.json)."""
    return next(iter(hosts(now, machines=[machine.pk])), None)


def summary(rows):
    """[(board type, {condition: count}, total)] in board-type order, then the totals row."""
    types = {}
    for row in rows:
        counts = types.setdefault(row.board_type, dict.fromkeys(CONDITIONS, 0))
        counts[row.condition] += 1
    table = [(t, counts, sum(counts.values())) for t, counts in sorted(types.items())]
    total = {c: sum(counts[c] for _, counts, _ in table) for c in CONDITIONS}
    return table, total, sum(total.values())


@dataclass(frozen=True)
class SeenPort:
    """The port a machine is on: its newest DHCPACK from the gateway on a port (fleet.GatewayRecord, from dnsmasq on
    the gateway), and when. An observation with its time, never a remembered table."""
    switch: int
    port: int
    at: object  # datetime
    # the lease record's id: records are numbered as they arrive, so of two leases in the same second the higher is the
    # later
    record: int = 0

    @property
    def text(self):
        return f"sw{self.switch} p{self.port}"


def seen_ports(machines=None):
    """{machine id: SeenPort} of every machine on a port: one device a port (Tim, 18 Oct 2026: "When a device is
    switched to a port which already had a device, two devices appear on the switch port. As there is suppose to be a
    strict one device per port, only the latest should.").

    Only a DHCPACK counts (a record with doc["acked_at"]: a new lease or a renewal; a `del`, a release or dnsmasq's
    re-read at its start says nothing about who is on the port now, so a lease expiring after a swap cannot hand the
    port back). A machine is on the port of its newest ACK, and only while no other device has been ACKed on that
    port since: a machine moved out is on no port until it is ACKed somewhere again, and a device not registered yet
    (a record with no machine) takes the port too. Newest is by (at, id), here and for every page (/fleet/, a Pi's
    page, the switch port dashboard).

    `machines`: of those machine ids only (each still against every device ACKed on its port since)."""
    acks = GatewayRecord.objects.filter(kind="lease", switch__isnull=False, port__isnull=False,
                                        doc__acked_at__isnull=False).exclude(doc__acked_at=None)
    # each machine's newest ACK on a port (one row a machine, by the (machine, kind, at) index)
    newest = (ports.rows() if machines is None else Machine.objects.filter(pk__in=machine_ids(machines))).annotate(last=Subquery(
        acks.filter(machine=OuterRef("pk")).order_by("-at", "-id").values("pk")[:1])).exclude(last=None) \
        .values_list("last", flat=True)
    # ...unless another device (registered or not) was ACKed on that port after it: one range seek of the (switch,
    # port, at) index from the machine's ACK on (at >= its time; of two in the same second the higher id is the later),
    # so a Pi unplugged for days costs only the rows on its own port since (an "at > ? OR (at = ? AND id > ?)" test
    # instead walked every newer row of every port on sqlite)
    later = acks.filter(switch=OuterRef("switch"), port=OuterRef("port"), at__gte=OuterRef("at")) \
        .exclude(Q(at=OuterRef("at")) & Q(id__lte=OuterRef("id"))) \
        .filter(Q(machine__isnull=True) | ~Q(machine=OuterRef("machine")))
    held = GatewayRecord.objects.filter(id__in=list(newest)).annotate(taken=Exists(later)).filter(taken=False)
    return {r.machine_id: SeenPort(r.switch, r.port, r.at, r.id) for r in held}
