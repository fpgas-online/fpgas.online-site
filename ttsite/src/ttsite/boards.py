"""The Tiny Tapeout boards the fleet's boot checks reported, and the page each one gets.

The boot check (fpgas-verify, on every Pi) is the authority on what is
connected: it says which board is on which Pi and what it is. Nothing here,
and no catalogue, says where a board is plugged in, and no catalogue is
needed for a board to appear with every feature of its kind. A catalogue row
(models.Board) is words a person wrote, and decides no feature. A row with a
USB serial is about that board and gives its page an address. A chip row
(kind asic) without one is about a chip, by its shuttle's name: every reported
board that carries the chip gets its words, and the row itself is a tile on the
index only while no reported board carries that chip. Where two dies carry one
shuttle name, the check names the die, and a chip row is about the die of its
name.

What a board's page offers is keyed on the device the check reported in the
boot its Pi is running now:

* `chip` "fpga" (an FPGA demo board): the Commander, the gallery and upload;
* any other `chip` (a board with a Tiny Tapeout chip): the Commander;
* no `chip` (the check found the board and could not read what it is): a page
  that says so, with the check's own reason;
* not reported in this boot (the Pi is restarting, its check is running, or
  this boot's check did not find the board): a page that says that. The board
  is still that Pi's: the last check that named a board on that Pi named this
  one.

The camera and Reset are the Pi's and are on every one of those pages: a
board that has hung, is restarting or has dropped off its USB port is the one
that needs its Reset.

Where a board is comes from its Pi's own registration at the moment of the
request (fleet.services.reporting_machines): the Pi's hostname gives its
address, its camera and its switch port, as on the /fpgas/ pages.

What this trusts. The fleet broker takes registrations and reports from
anything on the site LAN, as the /fpgas/ pages already assume (pibfpgas/poe.py
says what bounds that for Reset). A machine on that LAN can therefore report a
board's serial and have that board's page lead to it; not once the gateway
names the port of what a Pi says (fleet/ports.py). What a report can do
here is bounded to that: an address is only ever built from a registered
`pi-sw<s>-p<p>` name and must be an address; reported text is cut short and
escaped; a serial that is not plainly one gets no page.
"""

import datetime
import ipaddress
import logging
import re
from dataclasses import dataclass, field, replace

from django.utils import timezone
from django.utils.timesince import timesince
from fleet.ports import port_prefix_on
from fleet.services import (
    RESTART_WITHIN,
    SETUP_PORT_REASON,
    busy_since,
    held_words,
    holder,
    link_up_since,
    naming,
    on_setup_port,
    reporting_machines,
    stuck,
)
from pibfpgas.pis import Pi

from .docs_links import HOW_TO, SHUTTLES, USEFUL, USEFUL_ALL, chip_url, launched
from .models import Board

log = logging.getLogger(__name__)

FPGA, ASIC, UNKNOWN = "fpga", "asic", "unknown"
KIND_TITLES = {FPGA: "FPGA emulation", ASIC: "TT ASIC", UNKNOWN: "not identified", "kianv": "KianV RISC-V"}
# What a card says of a board no catalogue row describes: true for every board of its kind.
KIND_WORDS = {
    FPGA: "An FPGA on a Tiny Tapeout demo board: it runs the design you load into it",
    ASIC: "A Tiny Tapeout chip on a demo board: many people's designs on one chip",
    "kianv": "The KianV RISC-V processor, a design on a Tiny Tapeout chip",
}
# A board's USB serial as it may appear in a page address. The broker takes reports from anything on the site
# LAN, so a serial that is not plainly one is not given a page. The catalogue's loader holds a row to the same.
SERIAL = re.compile(r"[0-9a-f]{8,32}")
# The address of a board no catalogue row names.
UNLISTED_PREFIX = "tt-"
# The identity's fields that say why a board's own word was not read (fpgas-verify: rpi-hwid's two, and
# `error` for an identity that could not be sent).
_WHY_NOT = ("tinytapeout_error", "tinytapeout_note", "error")
# The Commander that drives a board on firmware older than SDK 2: the main one needs SDK 2 or newer.
LEGACY_SDK = re.compile(r"v?[01]\.", re.IGNORECASE)
# A shuttle's name as it may go into a link to its chip page.
_SHUTTLE = re.compile(r"[a-z0-9]{1,16}")
# A die's name, as fpgas-verify gives it: the shuttle's, or that and which die it is (`ttgf0p2-powergate`).
_DIE = re.compile(r"[a-z0-9]{1,16}(-[a-z0-9]{1,16})?")
# How much of a reported field, and of a reason, a page shows.
MAX_FIELD, MAX_REASON = 60, 2000


def _said(identity, key, limit=MAX_FIELD):
    """An identity field as text, or "" for one that was not read (absent, or sent as "-"); cut to `limit`, and
    then it ends in "…"."""
    value = str(identity.get(key, "")).strip()
    if value in ("-", "None"):
        return ""
    return value if len(value) <= limit else value[:limit - 1] + "…"


def usb_serial_of(board):
    """The USB serial a reported board gave, or "" when it gave none that is plainly one."""
    identity = board.get("identity", {})
    serial = _said(identity, "usb_serial") or _said(identity, "serial")
    return serial if SERIAL.fullmatch(serial) else ""


def _ago(moment):
    return f"{timesince(moment, depth=1)} ago"


def kind_of(board):
    """(kind, reason) of a board a boot check reported: what its `chip` says. The variant is not asked: the
    check gives every Raspberry Pi USB device the variant `tt-fpga` before it has read anything
    (fpgas.online-test-designs issue #124)."""
    identity = board.get("identity", {})
    chip = _said(identity, "chip").lower()
    if chip == FPGA:
        return FPGA, ""
    if chip:
        return ASIC, ""
    why = next((_said(identity, key, MAX_REASON) for key in _WHY_NOT if _said(identity, key)), "")
    return UNKNOWN, why or "the boot check found this board and did not read what it is"


# What a Pi's boot check is doing when it has not reported a board in the boot the Pi is running.
_NOT_CURRENT = {
    "": "its Raspberry Pi has restarted and the boot check has not started yet",
    "verifying": "its Raspberry Pi's boot check is running",
}

# What a visitor can do about a board that is not offered (issue #216). A test's result does not say its cause, so each
# of these is true whatever the cause is; the check's own words (Page.check_words) are for who repairs it.
CHECK_AGAIN = ("The Power-cycle board button restarts it and its Raspberry Pi, and the check runs again, which takes a few "
               "minutes. If this page then says the same, the people who run this site have to look at it.")
WAIT = "That takes a few minutes."
STUCK = ("That should have ended by now. The Power-cycle board button restarts the board and its Raspberry Pi. If this "
         "page then says the same, the people who run this site have to look at it.")
PRESSED = "If somebody pressed Power-cycle board, it is restarting"
RESTARTING = "that takes about two minutes, and then the board is checked, which takes about three more."
SILENT = ("The Power-cycle board button restarts it. If the board is not back ten minutes after that, somebody at the "
          "site has to look at it.")
AT_THE_BOARD = "A power cycle is unlikely to repair that: somebody at the site has to look at it."
BY_US = "The people who run this site have to look at it."
# (a test of the boot check, its result) -> what that means to a visitor, and what to do.
_DID_NOT_PASS = {
    ("sdk", "fail"): ("the check does not know its software to work with the chip it carries", BY_US),
    ("sdk", "error"): ("its software could not be checked", CHECK_AGAIN),
    ("dip-switches", "fail"): ("a switch on it is in the wrong position", AT_THE_BOARD),
    ("wiring", "fail"): ("something on the wires between it and its Raspberry Pi is not right (a cable, a wire, a switch "
                         "or the chip)", AT_THE_BOARD),
    ("wiring", "error"): ("its wires could not be tested", CHECK_AGAIN),
}


@dataclass(frozen=True)
class Reported:
    """A Tiny Tapeout board as a Pi's boot check reported it."""
    usb_serial: str
    kind: str
    reason: str  # why the kind is UNKNOWN
    identity: dict = field(hash=False, compare=False)
    result: str  # the check's result for this board: "pass", "fail", "error", ...
    check_reason: str  # the check's own words for that result ("" when it gave none)
    tests: dict = field(hash=False, compare=False)  # {test: its result}, in the check's order
    state: str  # the Pi's check this boot: "pass", "fail", "verifying", "" (not started), ...
    offered: bool  # the board is named this boot and its Pi is offered (fleet.services.is_offered), as at /fpgas/; not held
    pi: Pi  # where it is now: the Pi's own registration
    pi_serial: str
    machine: int  # its Pi's row
    checked_in: bool  # whether that Pi has checked in recently
    last_seen: datetime.datetime  # when it last did
    held: object  # the hold on it (fleet.services.held), or None
    current: bool  # whether the check named the board in the boot the Pi is running now
    waiting: str  # when not current: what the Pi's check is doing instead
    at: datetime.datetime  # when that Pi's last check that named any board reported, by the Pi's clock


def _address(pi):
    """Whether a registered name gives an address: `pi-sw300-p99999` is a name and no address."""
    try:
        ipaddress.IPv4Address(pi.ip)
    except ValueError:
        return False
    return True


def _named(machines=None):
    """(machine, its Pi, a Tiny Tapeout board of the machine's last report that named any board, its serial)
    for every such board on every registered machine that has an address (`machines`: on those machine ids only)."""
    for machine in reporting_machines(machines):
        pi = Pi.from_hostname(machine["hostname"])
        if pi is None or not _address(pi):
            continue
        for last in machine["last_boards"]:
            if last["board"] != "tt":
                continue
            serial = usb_serial_of(last)
            if not serial:
                log.warning("%s reported a Tiny Tapeout board with no usable USB serial: not shown",
                            machine["hostname"])
                continue
            yield machine, pi, last, serial


def _held(named):
    """_named(), each board only on the one machine that holds it (fleet.services.holder)."""
    by_serial = {}
    for entry in named:
        by_serial.setdefault(entry[3], []).append(entry)
    for serial, entries in by_serial.items():
        held = holder([machine for machine, *_ in entries], serial)
        yield next(entry for entry in entries if entry[0] is held)


def reported(usb_serials=None):
    """{usb_serial: Reported} of every Tiny Tapeout board a registered Pi's boot check reported: the boards of
    each Pi's last report that named any (fleet.services.reporting_machines), `current` when the boot the Pi
    is running named it too.

    A board several Pis name is on the one whose report came last, whatever each Pi is doing now. So a board
    moved from a Pi that keeps running is on the Pi it was moved to, and stays there while that Pi restarts,
    is power-cycled or stops: the Pi it left still names it in a boot it is still running, and that older
    word never wins it back. Only a newer check does (a board put back without a restart is found at its
    Pi's next check). Where the gateway names the port of what a Pi says (fleet.ports), a Pi cannot take a board by
    naming it: the board stays where it was until that Pi has let go of it (fleet.services.holder).

    `usb_serials`: those boards only, from only the machines whose reports could name them (fleet.services.naming),
    each still placed against every Pi that named it."""
    boards = {}
    best = {}
    named = _named() if usb_serials is None else _named(naming(usb_serials)) if usb_serials else ()
    if port_prefix_on():
        named = _held(named)
    for machine, pi, last, serial in named:
        if usb_serials is not None and serial not in usb_serials:
            continue
        rank = machine["last_report"]
        if serial in best and best[serial] >= rank:
            continue
        best[serial] = rank
        now = {usb_serial_of(b): b for b in machine["boards"] if b["board"] == "tt"}
        # a Pi that has stopped checking in is not running the boot its last report came from
        current = serial in now and machine["checked_in"]
        if current:
            waiting = ""
        elif not machine["checked_in"]:
            waiting = "its Raspberry Pi has stopped reporting"
        else:
            waiting = _NOT_CURRENT.get(
                machine["state"],
                f"its Raspberry Pi's boot check did not name it this boot (the check's result: {machine['state'][:20]})")
        board = now.get(serial, last)
        kind, reason = kind_of(board)
        hold = next((hold for named, hold in zip(machine["last_boards"], machine.get("holds", ()), strict=False)
                     if named["board"] == "tt" and usb_serial_of(named) == serial), None)
        boards[serial] = Reported(
            usb_serial=serial, kind=kind, reason=reason, identity=board.get("identity", {}),
            result=str(board["result"])[:20],
            check_reason=_said(board, "reason", MAX_REASON), tests=board["tests"],
            state=str(machine["state"])[:20], offered=current and bool(machine.get("offered")) and hold is None,
            pi=pi, pi_serial=machine["serial"], machine=machine["machine"],
            checked_in=machine["checked_in"], last_seen=machine["last_seen"], held=hold, current=current, waiting=waiting,
            at=machine["last_report_at"])
    return boards


@dataclass(frozen=True)
class Page:
    """One board's page: what a boot check reported (`live`), with the words of its catalogue row (`row`) when
    it has one. Either may be missing, not both. A reported board with no row of its own has its chip's
    (`chip_row`) when there is one; a chip row's own page names the boards that carry the chip (`carriers`)."""
    live: Reported | None
    row: Board | None
    chip_row: Board | None = None
    carriers: tuple = ()

    # -- the address, and what a person wrote --
    @property
    def slug(self):
        return self.row.slug if self.row else UNLISTED_PREFIX + self.live.usb_serial

    @property
    def title(self):
        if self.row:
            return self.row.title
        if self.chip_row:  # two boards may carry one chip: the serial says which this is
            return f"{self.chip_row.title}, board {self.live.usb_serial}"
        if self.live.kind == FPGA:
            return f"TT FPGA demo board {self.live.usb_serial}"
        return f"Tiny Tapeout board {self.live.usb_serial}" + (f" ({self.die})" if self.die else "")

    def _words(self, name, default=""):
        row = self.row or self.chip_row
        return getattr(row, name) if row else default

    blurb = property(lambda self: self._words("blurb"))
    description = property(lambda self: self._words("description"))
    # these two are one board's, so a chip row's words do not stand in for what this board said
    pcb = property(lambda self: (self.row.pcb if self.row else "") or self.facts.get("demoboard", ""))
    pmods = property(lambda self: self.row.pmods if self.row else [])
    links = property(lambda self: self._words("links", []))
    sort_order = property(lambda self: self._words("sort_order", 0))

    @property
    def card_words(self):
        """The index card's line: the catalogue's, or what is true for every board of its kind."""
        return self.blurb or KIND_WORDS.get(self.kind, "")

    @property
    def place(self):
        """The key that orders the pages: first those whose catalogue row sets a `sort_order` (0 is none), in that
        order, then the newest chip first."""
        order = self.sort_order
        return (0, order, self.slug) if order else (1, -launched(self.shuttle), self.slug)

    # -- what the device is: the report's word, and a row's only where nothing was reported --
    @property
    def kind(self):
        return self.live.kind if self.live else self.row.kind

    @property
    def for_kianv(self):
        """Whether the index files it under KianV: a catalogue row says the board is set up for that processor, and
        what some Pi reported of it, if any did, is a board with a chip. Its page is that of what was reported."""
        return self.row is not None and self.row.kind == "kianv" and self.kind in (ASIC, "kianv")

    @property
    def kind_title(self):
        return KIND_TITLES.get(self.kind, self.kind)

    @property
    def shuttle(self):
        """The chip's shuttle: what the board said (when it is a name), or a row's word for a board nothing
        reported."""
        if self.live:
            said = _said(self.live.identity, "shuttle").lower()
            return said if _SHUTTLE.fullmatch(said) else ""
        return self.row.shuttle

    @property
    def chip_url(self):
        """The Tiny Tapeout site's page of its chip, or "" when there is none."""
        return chip_url(self.shuttle)

    @property
    def chip_name(self):
        """What people call the chip of a reported board, "Tiny Tapeout GF 0.2": the shuttle's name, and which die where
        there are two."""
        if not self.shuttle:
            return f"a chip that did not give its name (board {self.live.usb_serial})"
        name = f"Tiny Tapeout {SHUTTLES[self.shuttle]}" if self.shuttle in SHUTTLES else self.shuttle
        return name if self.die == self.shuttle else f"{name} ({self.die})"

    @property
    def how_to(self):
        """((text, url), ...): our documentation's pages for what a visitor can do here: on this board, or on the
        boards this chip's page leads to. None for a board that is not connected or has no controls."""
        return HOW_TO.get(self.kind, ()) if self.has_commander or self.carriers else ()

    @property
    def useful_links(self):
        """((text, url), ...) for every board and its kind; a catalogue row's own `links` come before them."""
        return USEFUL.get(self.kind, ()) + USEFUL_ALL

    @property
    def die(self):
        """The chip's die, the name a chip row goes by. It is the shuttle's, unless the check told apart two dies
        whose ROMs give one shuttle name (the identity's `tinytapeout_die`). A die of another shuttle's name is
        not believed: the report contradicts itself."""
        if self.live:
            said = _said(self.live.identity, "tinytapeout_die").lower()
            if _DIE.fullmatch(said) and said.split("-")[0] == self.shuttle:
                return said
        return self.shuttle

    @property
    def facts(self):
        """What the board said about itself, for the page: only the fields that were read."""
        if not self.live:
            return {}
        return {key: _said(self.live.identity, key) for key in ("demoboard", "sdk", "mcu")
                if _said(self.live.identity, key)}

    @property
    def commander(self):
        """Which Commander drives the board: "legacy" for firmware older than SDK 2, by the SDK the board said.
        A board that named no SDK gets the main one."""
        return "legacy" if LEGACY_SDK.match(self.facts.get("sdk", "")) else "main"

    # The controls (the Commander and its serial bridge, the designs, the upload) are offered by the rule the
    # /fpgas/ pages offer a Pi by (fleet.services.is_offered): the board's Pi named it this boot, checks in,
    # and its check passed. A board whose check failed keeps its page, its camera and its power button.
    @property
    def has_commander(self):
        return self.live is not None and self.live.offered and self.live.kind in (FPGA, ASIC)

    @property
    def has_gallery(self):
        return self.live is not None and self.live.offered and self.live.kind == FPGA

    @property
    def on_setup_port(self):
        """Its Pi is registered on the setup / config port (fleet.services.on_setup_port): never offered, and its check
        reads failed whatever the board's own result."""
        return self.live is not None and on_setup_port(self.hostname)

    @property
    def check_text(self):
        """The Boot check line of its page: the board's own result, or "failed: setup port" on the setup port."""
        return f"failed: {SETUP_PORT_REASON}" if self.on_setup_port else self.live.result

    @property
    def card_status(self):
        """For the index card of a reported board with no controls: why, in two or three words."""
        if self.live is None or self.has_commander:
            return ""
        if self.live.held is not None:
            return held_words(self.live.held)
        if self.on_setup_port:  # before "not ready", as on its page: waiting does not help
            return f"not offered: {SETUP_PORT_REASON}"
        if not self.live.current:
            return "not ready"
        if self.live.kind not in (FPGA, ASIC):
            return "not identified"
        if self.live.result == "pass":  # why_no_controls says the same at length
            return "not offered: something else on its Raspberry Pi did not pass"
        return "not offered: did not pass its boot check"

    @property
    def link_up(self):
        """When its silent Pi's network connection came up, when that says that the Pi is probably starting (link_up_since)."""
        return link_up_since(self.live.machine, self.live.last_seen, timezone.now())

    @property
    def waiting(self):
        """What its Pi is doing while that ends by itself, "restarting", "starting" or "checking": its page looks again
        until then. "" when there is nothing to wait for, as after a check that has run for longer than one takes."""
        if self.live is None or self.has_commander or self.live.held is not None or self.on_setup_port or self.live.current:
            return ""
        if not self.live.checked_in:
            heard = timezone.now() - self.live.last_seen <= RESTART_WITHIN
            return "restarting" if heard or self.link_up is not None else ""
        if self.live.state not in _NOT_CURRENT:
            return ""
        if stuck(self.live.state, True, busy_since(self.live.machine), timezone.now()):  # the board page's rule
            return ""
        return "checking" if self.live.state else "starting"

    @property
    def why_no_controls(self):
        """For a board some Pi reported whose page offers no controls: why, and what helps, for the visitor."""
        if self.live is None or self.has_commander:
            return ""
        if self.live.held is not None:
            return f"This board is {held_words(self.live.held)}. It is offered again by itself after that: load this page again then."
        if self.on_setup_port:
            return ("This board is not offered: its Raspberry Pi is on the setup / config port, and no board is offered "
                    "from there. Somebody at the site has to move it.")
        if not self.live.checked_in and self.waiting:
            up = self.link_up
            why = PRESSED if up is None else f"Its network connection came up {_ago(up)}, so it is probably starting"
            return (f"This board is not ready: its Raspberry Pi was last heard from {_ago(self.live.last_seen)}. "
                    f"{why}: {RESTARTING}")
        if not self.live.checked_in:
            return f"This board is not ready: {self.live.waiting}, {_ago(self.live.last_seen)}. {SILENT}"
        if not self.live.current:
            return f"This board is not ready: {self.live.waiting}. {WAIT if self.waiting else STUCK if self.live.state in _NOT_CURRENT else CHECK_AGAIN}"
        if self.live.kind not in (FPGA, ASIC):
            return ("This board is not offered: its Raspberry Pi's boot check found it and could not read what it is. "
                    f"{CHECK_AGAIN}")
        if self.live.result == "pass":  # the Pi's check is one for all its boards: another one's failed
            return ("This board is not offered: it passed, but something else on its Raspberry Pi did not. "
                    f"{CHECK_AGAIN}")
        failed = [(name, said) for name, said in self.live.tests.items() if said in ("fail", "error")]
        if not failed:
            return f"This board is not offered: it did not pass its boot check. {CHECK_AGAIN}"
        what, helps = _DID_NOT_PASS.get(
            failed[0], (f"it did not pass one of its tests ({failed[0][0][:MAX_FIELD]})", CHECK_AGAIN))
        more = " It did not pass other tests either." if len(failed) > 1 else ""
        return f"This board is not offered: {what}.{more} {helps}"

    @property
    def check_words(self):
        """The boot check's own words for why this board has no controls, for who repairs it; "" when it gave none."""
        if self.live is None or self.has_commander or not self.live.current:
            return ""
        return self.live.reason if self.live.kind not in (FPGA, ASIC) else self.live.check_reason

    # -- where it is: the Pi's own registration --
    def _pi(self, name, default=None):
        return getattr(self.live.pi, name) if self.live else default

    hostname = property(lambda self: self._pi("hostname"))
    ip = property(lambda self: self._pi("ip"))
    switch = property(lambda self: self._pi("switch"))
    port = property(lambda self: self._pi("port"))
    ssh_port = property(lambda self: self._pi("ssh_port"))
    stream_url = property(lambda self: self._pi("stream_url"))
    whep_url = property(lambda self: self._pi("whep_url"))

    @property
    def serial_ws_path(self):
        return f"/ws/board/{self.slug}/serial"

    @property
    def api_base(self):
        return f"/api/board/{self.slug}"

    @property
    def can_power_cycle(self):
        """Whether the page shows Reset: every board some Pi's check named, whether or not that Pi still checks
        in, is restarting, or found the board this boot (a hung board is the one to reset). The same Pis
        decide what /snmp/toggle accepts (reported_port), which takes a held board's port too: its page only has no
        button for it."""
        return self.live is not None and self.live.held is None


def _serial_of_row(row):
    """The USB serial of the board a row is about, or "". ttsite_loadboards refuses a row whose slug is a board's own
    address, `tt-<usb serial>`; one made by hand is about that board."""
    own = row.slug.removeprefix(UNLISTED_PREFIX) if row.slug.startswith(UNLISTED_PREFIX) else ""
    return row.usb_serial or (own if SERIAL.fullmatch(own) else "")


def _is_chip_row(row):
    return row.kind == ASIC and bool(row.shuttle) and not _serial_of_row(row)


def pages(usb_serials=None):
    """Every page, in the order of Page.place. `usb_serials`: of the boards some
    Pi reported, only those (reported); the catalogue's rows are all there, as their slugs decide the others'."""
    live = reported(usb_serials)
    rows = list(Board.objects.all())
    chips = {}
    for row in rows:
        if _is_chip_row(row):
            chips.setdefault(row.shuttle, row)
    # a row that names its board by usb_serial comes before one made by hand at the board's address
    listed = [Page(live=live.pop(_serial_of_row(row), None), row=row)
              for row in sorted(rows, key=lambda row: not row.usb_serial)]
    unlisted = []
    for board in live.values():
        found = Page(live=board, row=None)
        if board.kind == ASIC and found.die in chips:
            found = replace(found, chip_row=chips[found.die])
        unlisted.append(found)
    boards = sorted([*listed, *unlisted], key=lambda page: page.place)
    # a chip's carriers: every board that said it has that chip, also one with a row of its own
    return [replace(p, carriers=tuple(q for q in boards if q.live and q.kind == ASIC and q.die == p.row.shuttle))
            if p.row and _is_chip_row(p.row) else p for p in boards]


def usable(every):
    """Of these pages, the boards a visitor can use now: `chips`, [(the chip's name, its boards)], and `fpga` boards.
    The chips are the newest first, whatever `sort_order` a catalogue row gives a board in its own section."""
    chips = {}
    for p in sorted(every, key=lambda p: -launched(p.shuttle)):
        if p.has_commander and p.kind == ASIC:
            chips.setdefault(p.chip_name, []).append(p)
    return {"chips": list(chips.items()), "fpga": [p for p in every if p.has_commander and p.kind == FPGA]}


def page(slug):
    """The page at this address, or None. A board's own address, `tt-<usb serial>`, is its page's also when a row gives
    the page another (Page.slug): a label's serial always leads to its board."""
    every = pages()
    serial = slug.removeprefix(UNLISTED_PREFIX) if slug.startswith(UNLISTED_PREFIX) else ""
    return next((p for p in every if p.slug == slug), None) or next(
        (p for p in every if serial and serial == (p.live.usb_serial if p.live else p.row.usb_serial)), None)


def reported_port(switch, port):
    """Whether the Pi registered on this switch and port is one whose boot check named a Tiny Tapeout board
    (in its last report that named any board, whatever the Pi is doing now). Every such Pi counts, also one
    whose board another Pi has named since: until its own check says otherwise the board may still be there."""
    return (switch, port) in reported_ports()


def reported_ports():
    """{(switch, port)} of every Pi that reported_port() would accept: the same rule for all ports in one pass."""
    return {(pi.switch, pi.port) for _, pi, _, _ in _named()}
