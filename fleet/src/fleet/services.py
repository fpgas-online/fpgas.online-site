"""Transport-agnostic ingest services.

The MQTT consumer (and any future transport) calls these; they own all DB
semantics. What says which machine is meant, in what they return and take, is
its row: its primary key ("machine id"), or the Machine itself. Its serial is
what it says of itself: the consumer finds the row by it, and the pages show
it. `fingerprint` must stay byte-identical to the Pi agent's
implementation: canonical JSON (sorted keys, compact separators) → SHA-256.
"""

import datetime
import hashlib
import ipaddress
import json
import logging
import math
import re
import time
from dataclasses import dataclass, replace

from django.conf import settings
from django.db.models import F, Max, Min, OuterRef, Q, Subquery, TextField
from django.db.models.functions import Cast, Coalesce
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from . import ports
from .middleware import MEMO
from .models import BoardHold, BootEvent, GatewayRecord, Machine
from .timeago import FUTURE_SLACK

log = logging.getLogger(__name__)

# How recently a machine's status beat must have come for the /fpgas/ pages
# to offer it: three of the fleet agent's 60 s beats.
CHECKED_IN_WITHIN = datetime.timedelta(minutes=3)


def fingerprint(doc):
    canonical = json.dumps(doc, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def port_restarted(switch, port, since):
    """Whether the gateway's own records (its switch poller's and its DHCP server's, which only the gateway may
    publish) show that switch port coming up (a link "up", or "bounced": down and up between two of the poller's
    reads) and the Pi on it then taking an address, at or after `since`."""
    records = GatewayRecord.objects.filter(switch=switch, port=port, at__gte=since)
    up = (records.filter(kind="port", doc__link__in=["up", "bounced"])
          .order_by("at", "id").values_list("at", flat=True).first())
    return up is not None and records.filter(kind="lease", doc__acked_at__isnull=False, at__gte=up).exists()


def register_document(doc, retained=False, port=""):
    """Ingest a registration document. Returns (machine, changed) where
    changed means the machine's latest snapshot moved to a different
    fingerprint (a flap back to a previously seen document reuses its row).

    `port`: the port the gateway stamped on the message ("" for none), here and
    in status() and boot_event(): the row is that port's, never another's.

    `retained`: the broker's stored copy, handed to the consumer when it
    subscribes (the Pi publishes its registration retained), not something
    the Pi said now: it sets last_seen only for a machine new to the site
    (the field is required), never moves it for a known one (site #119).

    A null field is one the Pi could not read (fpgas.online-setup-pi, fleet-scripts/collect.py): a site or a
    hostname that is null leaves the machine's as it is. A new machine's is then the stamped port, if there is one."""
    now = timezone.now()
    connection = doc.get("connection") or {}
    named = {name: connection.get(name, "") for name in ("site", "hostname")}
    defaults = {name: value for name, value in named.items() if value is not None}
    machine, _ = Machine.objects.update_or_create(
        serial=doc["machine"]["serial"], verified_port=port,
        defaults=defaults if retained else defaults | {"last_seen": now},
        create_defaults={"site": named["site"] or "", "hostname": named["hostname"] or port, "last_seen": now})
    snapshot, created = machine.snapshots.get_or_create(
        fingerprint=fingerprint(doc), defaults={"document": doc})
    if not created:
        snapshot.last_confirmed = now
        snapshot.save(update_fields=["last_confirmed"])
    changed = machine.latest_snapshot_id != snapshot.id
    if changed:
        machine.latest_snapshot = snapshot
        machine.save(update_fields=["latest_snapshot"])
    return machine, changed


def _named(serial, port):
    """The machine a message is about, for the log: the serial as the message gave it, quoted and cut short."""
    return f"{serial!r:.100} of port {port}" if port else f"{serial!r:.100}"


# why a Pi's boot began (fpgas.online-setup-pi, onpi/restart-reason): a power-on reset (its power came on, or its reset
# line was pulled), a restart that kept the power (a reboot or a watchdog), the chip's value says neither, or the Pi
# could not read it (its rsts is then null). The word it sends, and the words a page shows for it
START_REASONS = {"power-on-reset": "power-on reset", "restart": "restarted, power kept", "unknown": "unknown",
                 "unreadable": "could not be read"}
_RSTS = re.compile(r"0x[0-9a-fA-F]{1,8}")


def start_reason(serial, sent):
    """A start as a status sends it, or as it is stored: {"reason", "rsts"}, None for none (an older Pi root sends no
    such key, a board that cannot tell sends null) and for one that cannot be read, which is logged."""
    if sent is None:
        return None
    if isinstance(sent, dict):
        reason, rsts = sent.get("reason"), sent.get("rsts")
        if reason == "unreadable" and rsts is None:
            return {"reason": reason, "rsts": None}
        if (isinstance(reason, str) and reason in START_REASONS and reason != "unreadable"
                and isinstance(rsts, str) and _RSTS.fullmatch(rsts)):
            return {"reason": reason, "rsts": rsts}
    log.warning("%.100r: unreadable start %.100r ignored", serial, sent)
    return None


def status(serial, payload, retained=False, port=""):
    """Apply a status-topic payload (60 s beat, LWT, or shutdown notice). None: an unknown machine, or an offline of
    another boot than the one the machine is running, which changes nothing.

    `retained`: the broker's stored copy, replayed to the consumer when it
    subscribes (the Pi publishes its status and its will retained), so it
    says nothing about when the Pi last spoke: the state is applied, last_seen
    is left as it was (site #119: every consumer restart used to stamp every
    machine, the long-missing ones too, as seen at the restart)."""
    machine = Machine.objects.filter(serial=serial, verified_port=port).first()
    if machine is None:
        log.warning("status for unknown machine %s dropped", _named(serial, port))
        return None
    # An offline that names a boot is about that boot only. A Pi whose power is cut leaves its agent's session open
    # at the broker until its keepalive runs out (1.5 x 60 s), and the broker then sends that boot's will, after the
    # next boot's agent is online (site issue 286): applied, it took a board that had just passed off the list. An
    # offline that names no boot (an agent from before fpgas.online-setup-pi put the boot in its will) is applied as
    # it always was, and so is one of a machine whose boot the site does not know yet.
    if (not payload.get("online") and "boot_id" in payload and machine.last_boot_id
            and payload["boot_id"] != machine.last_boot_id):
        # %.100r: the Pi's words, quoted and cut short, so a newline in them cannot forge a line of the journal
        log.info("%s: offline (%.100r) of boot %.100r ignored: it is running boot %.100r", _named(serial, port),
                 payload.get("reason", "no reason"), payload["boot_id"], machine.last_boot_id)
        return None
    machine.online = bool(payload.get("online"))
    fields = ["online", "last_boot_id", "last_uptime_s", "last_start"]
    # The will is the broker's word, not the Pi's: it sends it when the Pi's session runs out, about 90 s after the
    # Pi last spoke. last_seen stays when the Pi last spoke (site issues 311, 315): stamped with the will's arrival it
    # was after a power cut made in between, and the board was no longer restarting. A shutdown notice is the Pi's.
    if not retained and not is_will(payload):
        machine.last_seen = timezone.now()
        fields.append("last_seen")
        if machine.online:  # a beat: the Pi says it is up (a shutdown notice is its word too, but no beat)
            machine.last_beat = machine.last_seen
            fields.append("last_beat")
    another_boot = "boot_id" in payload and payload["boot_id"] != machine.last_boot_id
    if "boot_id" in payload:
        machine.last_boot_id = payload["boot_id"]
        machine.last_start = start_reason(serial, payload.get("start"))  # of this boot, so never the one before's
    if "uptime_s" in payload:
        machine.last_uptime_s = payload["uptime_s"]
        # a live beat: it left the Pi uptime_s after its boot began, and arrived just now (an uptime that is not a
        # whole number of seconds is the broker's open LAN's: no boot start from it)
        if not retained and not is_will(payload) and _is_int(payload["uptime_s"]) and payload["uptime_s"] >= 0:
            machine.booted_at = machine.last_seen - datetime.timedelta(seconds=payload["uptime_s"])
            fields.append("booted_at")
    if another_boot and "booted_at" not in fields:
        # booted_at is the start of the boot the row names: a new boot whose first word gives no start (a retained copy,
        # an uptime that is no live start, an agent that sends none) has none known yet, not the boot before's (the
        # review of site PR 341: that made a Pi seconds into its boot "stuck", fleet.services.stuck)
        machine.booted_at = None
        fields.append("booted_at")
    machine.save(update_fields=fields)
    return machine


# fpgas-verify (fpgas.online-test-designs) publishes `fpga-verifying` as the
# FPGA boot check starts and `fpga-verified` when it is done.
FPGA_STAGES = ("fpga-verifying", "fpga-verified")

# A per-port machine's registered short name, pi-sw<switch>-p<port>: the name the gateway's DHCP gave it on the port
# it booted on.
_PORT_HOSTNAME = re.compile(r"pi-sw[1-9][0-9]*-p([1-9][0-9]*)")
# What a machine on the setup port is marked, whatever its own check reported, and why.
SETUP_PORT_STATE, SETUP_PORT_REASON = "fail", "setup port"


def on_setup_port(hostname):
    """Whether a machine registered as `hostname` booted on the site's setup / config port (settings.SETUP_PORT, the
    same port number on every switch): its name pi-sw<s>-p<p> names that port. The gateway served that boot every
    restriction lifted (fpgas.online-infra docs/pi/setup-port.md), so it is never offered: Tim, 18 Oct 2026, "The
    device should never be shown on the front page of fpgas.online (It should always be marked as failed)."
    """
    m = _PORT_HOSTNAME.fullmatch((hostname or "").split(".")[0])
    return settings.SETUP_PORT is not None and m is not None and int(m[1]) == settings.SETUP_PORT


def setup_port_state(state, hostname):
    """The check state a page uses for a machine: SETUP_PORT_STATE on the setup port, whatever the Pi reported (its
    check running, not started, or passed), else `state`."""
    return SETUP_PORT_STATE if on_setup_port(hostname) else state


def machine_ids(machines):
    """`machines` as a list, each of them a primary key. A serial number in it is an error of the caller: the database
    would find no row for it, or another machine's, and say nothing."""
    machines = list(machines)
    wrong = [m for m in machines if not isinstance(m, int)]
    if wrong:
        raise TypeError(f"a machine is named here by its primary key, not by {wrong[0]!r}")
    return machines


def _of(queryset, machines):
    """`queryset`, of something that has a `machine`, cut to the machines of those ids (None: every machine the site
    shows, ports.rows()): the one-machine paths (one host's own page and machine.json) run the fleet's rules on that
    machine's rows alone."""
    if machines is not None:
        return queryset.filter(machine__in=machine_ids(machines))
    return queryset.filter(machine__in=ports.rows()) if ports.port_prefix_on() \
        else queryset.filter(machine__verified_port="")


def fpga_states():
    """{machine id: state} of each machine's FPGA boot check in the boot it is
    running now: "verifying" from `fpga-verifying` until an `fpga-verified`
    follows, then that event's detail["result"] ("pass", "fail",
    "missing", ...); on the setup port, SETUP_PORT_STATE (setup_port_state).
    A machine whose check has not started this boot (or that has none) is
    absent: an earlier boot's result says nothing about the board now.

    The newest event wins, newest by arrival (id), not by the Pi's
    timestamp: `fpga-verifying` goes out early in the boot, often before the
    Pi's clock is set. The broker is open on the site LAN, so a detail that
    is not a dict (or has no result) is "unknown" rather than breaking every
    page that asks."""
    states = {}
    for machine, stage, hostname, detail in _events_of_boots(boots_of(beats()), None, "machine__hostname", "detail"):
        if stage == "fpga-verifying":
            state = "verifying"
        elif isinstance(detail, dict) and detail.get("result"):
            state = str(detail["result"])
        else:
            state = "unknown"
        states[machine] = setup_port_state(state, hostname)
    return states


def newest_machines(names=None):
    """{hostname: Machine} of the machine most recently seen with each
    registered hostname (the short name: pi-sw<s>-p<p> at a VLAN-per-port
    site, so a port). A machine that left a port keeps its last
    registration, so only the newest machine on a hostname speaks for it; a
    machine that registered no hostname is on no port.

    A machine whose messages the gateway stamped with its port speaks before
    any that has no stamp, however old its word is: the other could be anybody's.
    It speaks for no other port (ports.check holds its hostname to its own).

    `names`: only those short names, from only the machines registered with
    them (every machine on the name is compared, in the same order)."""
    machines = ports.rows()
    if names is not None:
        names = {n for n in names if n}
        machines = machines.filter(Q(hostname__in=names) | Q(*(Q(hostname__startswith=f"{n}.") for n in names),
                                                             _connector=Q.OR)) if names else machines.none()
    seen_on = {}
    for machine in machines:
        host = machine.hostname.split(".")[0]
        if names is not None and host not in names:  # the query's "startswith" is not case-sensitive on sqlite
            continue
        if host and (host not in seen_on or _speaks_before(machine, seen_on[host])):
            seen_on[host] = machine
    return seen_on


def _speaks_before(machine, other):
    if bool(machine.verified_port) != bool(other.verified_port):
        return bool(machine.verified_port)
    return machine.last_seen > other.last_seen


def machine_hosts(names=None):
    """{hostname: machine id} of newest_machines()."""
    return {host: machine.pk for host, machine in newest_machines(names).items()}


def _newest_cut():
    """The time of the newest power-cycle lease record of OuterRef("pk")'s port that came after its last beat (or its
    last word, for a row with no beat recorded): the gateway's "released (power-cycle)", which comes only after the
    switch confirmed the port off (fpgas.online-poe snmp_switch/views.py). None when there is none since.

    Bounded below by the row's own last beat, in the same SELECT: only a cut since the last beat counts (Beat), and
    unbounded, the newest-first walk tested the JSON of every lease record of the machine until it met a power cycle:
    a renewal comes every few minutes, so thousands a machine, for every machine on every read (deploy 84 made the
    board list about a second slower). Machine.last_seen is never null, so every row has a bound."""
    return (GatewayRecord.objects.filter(machine=OuterRef("pk"), kind="lease",
                                         at__gt=Coalesce(OuterRef("last_beat"), OuterRef("last_seen")),
                                         doc__event="released", doc__cause="power-cycle")
            .order_by("-at").values("at")[:1])


@dataclass(frozen=True)
class Beat:
    """What one read of a machine's row says of its fleet agent and of its port's power, for checked_in, restarting
    and the check of the boot it is running, all from that one read (site issue 331).

    Every page decides a machine from several facts: whether it checks in, whether its power was cut since its last
    beat, and the check of the boot it runs. Read in separate queries, each its own snapshot (the site's database is
    SQLite, with no transaction on a request), a beat committed between two of them mixed two states: a new boot's
    first beat between the read of the check (still the old boot's "pass") and the read of "checked in" offered the
    old boot's pass, and between "checked in" and "restarting" gave "attention" (e2e run 51675285474). So the facts
    come from one SELECT (beats()), and the check is read for the boot that SELECT saw (fpga_checks(boots=)): a
    message committed after it changes nothing of the decision."""
    online: bool
    last_seen: datetime.datetime | None
    last_beat: datetime.datetime | None
    boot_id: str
    cut: datetime.datetime | None  # its port's newest power-cycle record since its last beat (_newest_cut)
    # when the boot it runs began, of that boot: status() writes it from a live beat and clears it when another boot
    # comes without one; None when unknown
    booted_at: datetime.datetime | None = None
    serial: str = ""
    hostname: str = ""
    verified_port: str = ""

    def cut_since_beat(self):
        """Whether the gateway cut its port's power since its last beat. Its last beat, not its last word: a new boot
        registers before its first beat, and the registration moves last_seen, so a cut compared with last_seen ended
        at the registration with the old boot's check and the old boot's online still on the row (site issue 331).
        A row with no beat recorded (from before the column came) is compared with when it last spoke."""
        since = self.last_beat or self.last_seen
        return self.cut is not None and since is not None and self.cut > since

    def power_cut(self):
        """When its port's power was cut since its last beat, or None (cut_since_beat)."""
        return self.cut if self.cut_since_beat() else None

    def checked_in(self, now):
        """Online, with its last status beat (the fleet agent sends one every 60 s) within CHECKED_IN_WITHIN of `now`:
        a Pi that died without its last will being heard stays `online`, but stops beating. Not while its power was
        cut since its last beat: the Pi's own word goes on counting until its will or its next boot's first beat, 30
        to 90 s on (site issue 288). Its next boot's first beat makes it checked in again."""
        return (self.online and self.last_seen is not None and self.last_seen >= now - CHECKED_IN_WITHIN
                and not self.cut_since_beat())

    def restarting(self, now):
        """Restarting after a power cut: the gateway cut its port's power since its last beat, and it last spoke
        within RESTART_WITHIN of `now`. The bound is the board page's own (pibfpgas.away.away_state) without its
        second half: a port that came up after the Pi was last heard keeps the page "restarting" past RESTART_WITHIN,
        as a long power-off ends, but a condition of a Pi that has been silent that long is ATTENTION or MISSING
        again, as before a cut was known (site issue 290)."""
        return self.cut_since_beat() and self.last_seen is not None and now - self.last_seen <= RESTART_WITHIN


def _beat_of(row):
    return Beat(online=row["online"], last_seen=row["last_seen"], last_beat=row["last_beat"],
                boot_id=row["last_boot_id"], cut=row["cut"], booted_at=row["booted_at"], serial=row["serial"],
                hostname=row["hostname"], verified_port=row["verified_port"])


def with_cut(queryset):
    """`queryset` of Machine with `cut` (_newest_cut) on each row, so one SELECT gives every fact of Beat."""
    return queryset.annotate(cut=Subquery(_newest_cut()))


def beat_of(machine):
    """The Beat of a Machine read with with_cut()."""
    return Beat(online=machine.online, last_seen=machine.last_seen, last_beat=machine.last_beat,
                boot_id=machine.last_boot_id, cut=machine.cut, booted_at=machine.booted_at, serial=machine.serial,
                hostname=machine.hostname, verified_port=machine.verified_port)


def beats(machines=None):
    """{machine id: Beat} of every machine (ports.rows()), or of those machine ids, from one SELECT."""
    asked = ports.rows() if machines is None else Machine.objects.filter(pk__in=machine_ids(machines))
    rows = with_cut(asked).values("pk", "online", "last_seen", "last_beat", "last_boot_id", "cut", "booted_at",
                                  "serial", "hostname", "verified_port")
    return {row["pk"]: _beat_of(row) for row in rows}


def boots_of(read):
    """{machine id: the boot it is running} of a beats() read, for fpga_checks(boots=)."""
    return {pk: beat.boot_id for pk, beat in read.items()}


def checked_in(machines=None, now=None):
    """The ids of the machines that check in (Beat.checked_in), from one read. `machines`: of those machine ids
    only."""
    now = now or timezone.now()
    return {pk for pk, beat in beats(machines).items() if beat.checked_in(now)}


WILL_REASON = "connection-lost"  # the will a Pi leaves with the broker (fpgas.online-setup-pi fleet-scripts/fleet_agent.py)


def is_will(payload):
    """Whether a status is a Pi's will: the broker's, sent when the Pi's session ran out, not the Pi's own word."""
    return not payload.get("online") and payload.get("reason") == WILL_REASON


def power_cut_since(machines):
    """{machine id: when its port's power was last cut} of those machines whose power was cut since their last beat
    (Beat.cut_since_beat; checked_in leaves them out), from one read."""
    return {pk: beat.cut for pk, beat in beats(machines).items() if beat.cut_since_beat()}


def restarting(last_seen, now=None):
    """The ids of the machines that are restarting after a power cut (Beat.restarting), of those in `last_seen`
    ({machine id: when it was last heard}: only its keys are used now, the times come from the same read as the
    cut). One query."""
    now = now or timezone.now()
    return {pk for pk, beat in beats(list(last_seen)).items() if beat.restarting(now)} if last_seen else set()


def network_boot_handoff(record):
    """Whether `record`, a port's link-down or the lease release it causes, is the step of a network boot in which
    the Pi's own system takes the network port over from the boot firmware (site issue 282 point 3): its machine is
    restarting after a power cut (a power-cycle release newer than its last beat, within RESTART_WITHIN: site issue
    288), and this is the first link-down after the first IPv4 address the gateway ACKed it after its port came up
    after the cut (_handoff_down). That ACK is the firmware's (it asks for the boot file); the system's driver then
    resets the port, and asks for an address again. Seen on 22 Dec 2026 on acorn-linden: link up, the firmware's DHCP
    7 s later, link down 15 s after that, link up 6 s later and the system's DHCP. Only that one: a later link-down
    before the first beat (a crash, a flap) is not a step of a boot. A link-down of a Pi that is running is never one."""
    if record.machine_id is None:
        return False
    if record.kind == "port":
        if record.doc.get("link") != "down":
            return False
    elif not (record.kind == "lease" and record.doc.get("event") == "released"
              and record.doc.get("cause") == "link-down"):
        return False
    seen = Machine.objects.filter(pk=record.machine_id).values_list("last_seen", flat=True).first()
    if seen is None or record.at - seen > RESTART_WITHIN:
        return False
    cut = power_cut_since([record.machine_id]).get(record.machine_id)
    if cut is None or cut > record.at:
        return False
    down = _handoff_down(record.machine_id, cut, record.at)
    if down is None:
        return False
    if record.kind == "port":
        return down.pk == record.pk
    # the poller's release of that link-down: after it, and before the port came up again
    return not GatewayRecord.objects.filter(machine_id=record.machine_id, kind="port", doc__link__in=["up", "bounced"],
                                            at__gte=down.at, at__lte=record.at).exists()


def _handoff_down(machine, cut, until):
    """The port record of the network boot's handoff (network_boot_handoff) of `machine` after the power cut at `cut`,
    up to `until`; or None: the first link-down after the first IPv4 ACK that came after the port's first link-up
    after the cut."""
    port = GatewayRecord.objects.filter(machine_id=machine, kind="port", at__gt=cut, at__lte=until)
    up = port.filter(doc__link__in=["up", "bounced"]).order_by("at", "id").first()
    if up is None:
        return None
    ack = (GatewayRecord.objects.filter(machine_id=machine, kind="lease", doc__family=4, doc__acked_at__isnull=False,
                                        at__gte=up.at, at__lte=until).order_by("at", "id").first())
    if ack is None:
        return None
    return port.filter(doc__link="down", at__gte=ack.at).order_by("at", "id").first()


def is_offered(state, has_checked_in):
    """Whether a machine is offered to visitors: it has checked in recently
    (checked_in) and its FPGA check passed in the boot it is running now
    (`state` as fpga_states and fpga_reports give it). The one rule for every
    page that offers a board: the /fpgas/ pages (offered_hosts,
    pibfpgas.pis.listed) and the Tiny Tapeout site (reporting_machines).
    A board whose check failed is offered nowhere, and a machine whose check
    has not started this boot offers nothing. Each of those pages leaves out a board that is held() as well."""
    return bool(has_checked_in) and state == "pass"


def held(machines=None):
    """{machine id: (the BoardHold that runs, or None) of each board of its last report that named any (last_boards)},
    of the machines that have a held board. `machines`: of those ids only. held_boards() has those boards too."""
    return {machine: marks for machine, (_, marks) in held_boards(machines).items()}


def held_boards(machines=None):
    """{machine id: (last_boards, the hold on each of them or None)} of the machines that have a held board: what
    held() gives, with the boards its holds are about. A hold is never paired with the boards of a later check that
    named none: that check says nothing of them.

    A hold is about one board: the one whose value the report names, on whatever Pi. A board whose value the check did
    not read may be it: when it is of the same kind, and the held one is what its Pi read there last, or, where its Pi
    read none, when the hold began on that Pi. A Pi that reads another board's value holds nothing. Of two holds on a
    board the one that ends last counts.

    "Last" is the order the reports arrived in, their id, never their `ts`: that is the Pi's own clock, which may be
    days off. One query reads each machine's newest report; only a machine whose newest left a board of a held kind
    unread has its earlier reports read, newest first, back to the last one that read that kind in full (_was_here)."""
    holds = list(BoardHold.objects.filter(cleared_at=None, until__gt=timezone.now()).order_by("-until", "-id"))
    if not holds:
        return {}
    memo = MEMO.get()  # within a request: worked out once (fleet.middleware)
    if memo is not None:
        wanted = None if machines is None else set(machine_ids(machines))
        if None in memo and wanted is not None and wanted <= memo[None][0]:
            return {machine: marks for machine, marks in memo[None][1].items() if machine in wanted}
        key = None if wanted is None else frozenset(wanted)
        if key not in memo:
            asked = ports.rows() if wanted is None else Machine.objects.filter(pk__in=wanted)
            memo[key] = (set(asked.values_list("pk", flat=True)), _held_boards(holds, asked))
        return memo[key][1]
    return _held_boards(holds, ports.rows() if machines is None else Machine.objects.filter(pk__in=machine_ids(machines)))


def _held_boards(holds, asked):
    """held_boards() of the machines `asked` (a queryset), with `holds` the BoardHolds that run."""
    newest = asked.annotate(last=Subquery(
        _naming_reports().filter(machine=OuterRef("pk")).order_by("-id").values("pk")[:1])).exclude(last=None)
    marked = {}
    for machine, serial, last, detail in BootEvent.objects.filter(pk__in=newest.values("last")).order_by() \
            .values_list("machine_id", "machine__serial", "id", "detail"):
        boards = _reported_boards(detail)
        read = [board_value(board) for board in boards]
        before = _Earlier(machine, last)
        marks = tuple(next((hold for hold in holds if value == hold.board or (
            not value and hold.board not in read and board["board"] in ("", hold.kind)
            and _was_here(hold, before, serial))), None) for board, value in zip(boards, read, strict=True))
        if any(marks):
            marked[machine] = (boards, marks)
    return marked


# How far back held() looks for the last report of a Pi that read a board of a held kind in full: its newest
# reports that named a board, this many. A Pi boots and checks a few times a day, so that is days; further back, a board
# whose value it cannot read now counts as held only where the hold began. A bound in reports, not time: a report's
# time is the Pi's clock. Without it a Pi that never read its board in full had every report it ever sent read for
# each page while a hold ran.
HELD_LOOKBACK = 60


class _Earlier:
    """A machine's reports that named a board, before the one with id `last`, newest first (by id), as
    _reported_boards() lists, at most HELD_LOOKBACK of them: read from the database only as far as they are asked
    for, and once."""

    CHUNK = 20

    def __init__(self, machine, last):
        self.machine, self.below, self.seen, self.done = machine, last, [], False

    def __iter__(self):
        # by index into what has been read: a walk that stops part-way (_was_here) leaves every report it fetched to
        # the next one, which goes on from there
        index = 0
        while True:
            while index < len(self.seen):
                yield self.seen[index]
                index += 1
            if self.done:
                return
            take = min(self.CHUNK, HELD_LOOKBACK - len(self.seen))
            rows = list(_naming_reports().filter(machine=self.machine, id__lt=self.below).order_by("-id")
                        .values_list("id", "detail")[:take])
            self.done = len(rows) < take or len(self.seen) + len(rows) >= HELD_LOOKBACK
            if rows:
                self.below = rows[-1][0]
            self.seen.extend(_reported_boards(detail) for _, detail in rows)


def _was_here(hold, reports, serial):
    """Whether the held board is the last of its kind that a Pi's `reports` (newest first) read in full; where they read
    none, whether the hold began on that Pi (`serial`)."""
    for boards in reports:
        values = [board_value(board) for board in boards if board["board"] in ("", hold.kind)]
        if values and all(values):
            return hold.board in values
    return serial == hold.pi_serial


_DNA = re.compile(r"0x[0-9a-f]{16}")


def board_value(board):
    """The value on the label of a board of _reported_boards() that its check read (a USB serial, a DNA, a serial), in
    one spelling; "" when it read none, or a DNA that is not all there."""
    ids = board["identity"]
    dna = ids.get("dna", "").lower()
    return ids.get("usb_serial", "").lower() or (dna if _DNA.fullmatch(dna) else "" if dna else ids.get("serial", "").lower())


def held_words(hold):
    """"held for maintenance until 11:45 UTC, in 1 h 42 min", for every page and answer."""
    hours, minutes = divmod(max(int((hold.until - timezone.now()).total_seconds()), 0) // 60, 60)
    left = " ".join([f"{hours} h"] * bool(hours) + [f"{minutes} min"] * bool(minutes or not hours))
    return f"held for maintenance until {hold.until.astimezone(datetime.UTC):%H:%M} UTC, in {left}"


# A Pi not heard from for longer than this is missing, not merely offline: it is not coming back by itself.
MISSING_AFTER = datetime.timedelta(hours=6)
# Longer than any restart, and than any boot check: a Pi is back about two minutes after a Reset, and the longest check,
# a Tiny Tapeout board's, gets three more.
RESTART_WITHIN = datetime.timedelta(minutes=15)
# How often the page of a board that is restarting or being checked loads itself again.
RELOAD_SECONDS = 30
OPERATIONAL, ATTENTION, MISSING, UNKNOWN = "operational", "attention", "missing", "unknown"
CONDITIONS = (OPERATIONAL, ATTENTION, MISSING, UNKNOWN)


# How fresh the gateway's last DHCPACK to a Pi must be for asking_for_address: a Pi that cannot finish starting asks
# at every try (a try takes a minute or two), and one that runs renews its lease every few minutes.
ASKING_WITHIN = datetime.timedelta(minutes=10)


def asking_for_address(machines=None, now=None, last_seen=None):
    """{machine id: when} of the machines that have stopped checking in while the gateway still gives them an address,
    and when it last did (fpgas.online-infra#316). Such a Pi has power and a link, so it is not missing: it restarts
    over and over, or its start stops before the fleet agent runs, or it runs and only its agent has died. Nothing
    here can tell those apart. An ACK counts only CHECKED_IN_WITHIN after the last beat, so a Pi that was switched
    off just after renewing its lease is not one; and only with a MAC, the Pi's own: a record without one is matched
    by its port's name (match_machine), so it could be anybody's on that port. The ACK's time is the gateway's clock,
    the beat's the site's."""
    now = now or timezone.now()
    acks = _of(GatewayRecord.objects.filter(kind="lease", at__gte=now - ASKING_WITHIN, mac__isnull=False,
                                            machine__isnull=False, doc__acked_at__isnull=False)
               .exclude(doc__acked_at=None), machines)
    # the newest ACK of each machine, compared with its last_seen here and not in SQL: `last_seen` ({machine id: when
    # it was last heard}) is the caller's own read of the rows, so a beat committed in between cannot mix two states
    # (site issue 331, the review of site PR 338). The newest ACK after last_seen + CHECKED_IN_WITHIN is there exactly
    # when the newest ACK is after it. Without `last_seen`, each machine's comes with its ACK, in the same SELECT.
    newest = acks.order_by().values("machine_id", "machine__last_seen").annotate(newest=Max("at"))
    return {row["machine_id"]: row["newest"] for row in newest
            if (seen := (last_seen.get(row["machine_id"]) if last_seen is not None else row["machine__last_seen"]))
            is not None and row["newest"] > seen + CHECKED_IN_WITHIN}


def busy_from(booted_at, began):
    """When a Pi began what it is doing while its board is not offered yet, from the start of the boot it runs and the
    newest start of that boot's check (either None when unknown): the later one, so a check run again later counts
    from then. None when neither is known."""
    return max((said for said in (booted_at, began) if said is not None), default=None)


def stuck(state, has_checked_in, since, now):
    """Whether a Pi is stuck (site issue 340): it checks in, the check of the boot it runs has not ended ("" not
    started, "verifying" running), and RESTART_WITHIN has passed since it began that (`since`, busy_from()): longer than
    any start and any check takes. Not when `since` is unknown. The board page says "stuck" and offers its Reset by
    this rule (pibfpgas.away), and the registry says "attention" (condition)."""
    return has_checked_in and state in ("", "verifying") and since is not None and now - since > RESTART_WITHIN


def condition(state, has_checked_in, last_seen, now=None, asking=False, restarting=False, since=None):
    """How a registered machine is doing, for the management pages (#68), by the one rule that offers it
    (is_offered): OPERATIONAL when it is offered, or would be were its board not held(); MISSING when it has not checked in for MISSING_AFTER;
    UNKNOWN when it checks in and its FPGA check has not finished this boot (not started, or running), until it is
    stuck(): RESTART_WITHIN after the boot or the check began (`since`, busy_from());
    otherwise ATTENTION: it checks in and its check failed, could not finish or sent what cannot be read, or is
    stuck, or it
    has stopped checking in within MISSING_AFTER, or longer ago while it is `asking`
    (asking_for_address). So a machine that needs attention is one that is not offered
    and should be.

    `restarting`: the gateway cut its port's power since its last beat (restarting(), site issues 290, 331), so it is UNKNOWN
    too: what it is will be known when its next boot's check ends."""
    if is_offered(state, has_checked_in):
        return OPERATIONAL
    if restarting:
        return UNKNOWN
    now = now or timezone.now()
    if not has_checked_in and not asking and (last_seen is None or now - last_seen > MISSING_AFTER):
        return MISSING
    if has_checked_in and state in ("", "verifying") and not stuck(state, has_checked_in, since, now):
        return UNKNOWN
    return ATTENTION


def offered_hosts():
    """{hostname: machine id} of the machines the /fpgas/ pages offer: the newest
    machine on each hostname (machine_hosts) that is_offered. Whether it checks in and its check are of one read
    (Beat)."""
    now = timezone.now()
    read = beats()
    checks = fpga_checks(boots=boots_of(read))
    return {host: machine for host, machine in machine_hosts().items()
            if machine in read and is_offered(checks[machine].state if machine in checks else "",
                                              read[machine].checked_in(now))}


def found_boards():
    """{machine id: [{"board", "variant", "where"}, ...]}: the boards each machine's
    FPGA check found in the boot it is running now (`fpga-board-found`, one
    per board, before any test), in the order they were found. A board seen
    again in the same place (the check run again) is the newest sighting. A
    machine that found none this boot is absent: an earlier boot's boards may
    have been unplugged since.

    The broker is open on the site LAN, so a detail that does not name a
    board as a string is left out rather than breaking every page that asks."""
    boards = {}
    events = _of(BootEvent.objects.filter(
        stage="fpga-board-found", boot_id=F("machine__last_boot_id")), None) \
        .exclude(boot_id="").values_list("machine_id", "detail").order_by("id")
    for machine, detail in events:
        if not isinstance(detail, dict) or not isinstance(detail.get("board"), str) \
                or not detail["board"]:
            continue
        board = {key: str(detail.get(key, "")) for key in ("board", "variant", "where")}
        boards.setdefault(machine, {})[board["where"]] = board
    return {machine: list(places.values()) for machine, places in boards.items()}


# `board<i>` in an fpga-verified detail. At most three digits: the broker is
# open, and int() of a key with thousands of digits raises.
_BOARD_KEY = re.compile(r"board(0|[1-9][0-9]{0,2})")
# No Pi carries more boards than this; further entries are not read.
MAX_BOARDS = 16
# No board's `board<i>_tests` is longer; the rest is not read.
MAX_TESTS = 2000
# A `board<i>` entry that is not "<board> <variant> <result>". It is kept, so
# that a Pi whose report cannot be read is not mistaken for one that
# reported no board.
UNREADABLE = {"board": "", "variant": "", "result": "", "reason": "", "tests": {}, "identity": {}}


def _reported_boards(detail):
    """The boards in one fpga-verified detail, in the check's order."""
    boards = []
    indices = sorted(int(m[1]) for key in detail if isinstance(key, str) and (m := _BOARD_KEY.fullmatch(key)))
    for index in indices[:MAX_BOARDS]:
        entry = detail[f"board{index}"]
        words = entry.split() if isinstance(entry, str) else []
        if len(words) != 3:
            boards.append(dict(UNREADABLE))
            continue
        name, variant, result = words
        prefix = f"board{index}_identity_"
        identity = {key[len(prefix):]: str(value) for key, value in detail.items()
                    if isinstance(key, str) and key.startswith(prefix)}
        reason = detail.get(f"board{index}_reason", "")
        tests = detail.get(f"board{index}_tests", "")
        tests = [word.partition("=") for word in tests[:MAX_TESTS].split()] if isinstance(tests, str) else []
        boards.append({"board": name, "variant": "" if variant == "-" else variant,
                       "result": result, "reason": reason if isinstance(reason, str) else "",
                       "tests": {name: said for name, _, said in tests if said}, "identity": identity})
    return boards


@dataclass(frozen=True)
class Check:
    """One machine's FPGA boot check in the boot it is running: `state` and `boards` as fpga_reports() gives them,
    `detail` the whole of its `fpga-verified` event ({} while it runs) and `at` that event's time, the Pi's clock.
    `serial` is the machine's, for the address of its own page, which is `serial`/`query`."""
    serial: str
    state: str
    boards: list
    detail: dict
    at: datetime.datetime
    query: str = ""  # ports.query()
    holds: tuple = ()  # offered_checks() only: the hold on each of held_boards or None, () when none is held (held())
    held_boards: tuple = ()  # offered_checks() only: the boards `holds` are about, the last report's that named any


def fpga_reports(machines=None):
    """{machine id: (state, boards)} of each machine's FPGA boot check in the boot
    it is running now, from one read of its events (for the boot one read of its row saw): `state` as fpga_states()
    gives it, and `boards` the boards its `fpga-verified` event reported
    ([] while the check is running again, or when it named none).

    Each board is {"board", "variant", "result", "reason", "tests", "identity"}:
    `reason` is the check's `board<i>_reason` ("" when it sent none), `tests` is {test: its
    result} from `board<i>_tests` ("sdk=pass wiring=fail"), in its order, and `board` is the
    name in `board<i>` (fpgas-verify's board module: "acorn", "tt", ...),
    `variant` is "" when none was decided, and `identity` holds the
    `board<i>_identity_*` fields. The identity's own `kind` is not used for
    `board`: it is rpi-hwid's name for the design found ("pcileech" on an
    Acorn card), not which module checked it. An entry that is not
    "<board> <variant> <result>" is UNREADABLE.

    This, not `fpga-board-found`, says what a Pi carries: it is the one event
    always sent (a broker that does not answer stops the progress events),
    and the variant of a board that is only identified during its check (a
    Tiny Tapeout board) is not known when `fpga-board-found` goes out.

    State and boards come from the same event, so a check that starts again
    between two reads cannot leave a Pi "passed" with no boards. `machines`:
    of those machine ids only."""
    return {machine: (check.state, check.boards) for machine, check in fpga_checks(machines).items()}


def _events_of_boots(boots, machines, *fields):
    """(machine id, stage, *fields) of the FPGA check events of each machine's boot in `boots` ({machine id: boot id},
    boots_of() of one read), oldest first: the boot that read saw, never the row's boot as it is by now (Beat).
    `machines`: as _of() takes it."""
    wanted = {boot for boot in boots.values() if boot}
    events = _of(BootEvent.objects.filter(stage__in=FPGA_STAGES, boot_id__in=wanted), machines) \
        .values_list("machine_id", "boot_id", "stage", *fields).order_by("id")
    for machine, boot, stage, *rest in events:
        if boots.get(machine) == boot:
            yield (machine, stage, *rest)


def fpga_checks(machines=None, boots=None):
    """{machine id: Check}: fpga_reports() with the event each came from, from the same one read. `boots`: {machine
    id: boot id} of the caller's own read (boots_of(beats(...))), so the check is of the boot that read saw; without
    it, of a read made here."""
    checks = {}
    boots = boots_of(beats(machines)) if boots is None else boots
    events = _events_of_boots(boots, machines, "machine__serial", "machine__hostname", "machine__verified_port",
                              "detail", "ts")
    for machine, stage, serial, hostname, port, detail, ts in events:
        if stage == "fpga-verifying":
            state, boards, detail = "verifying", [], {}
        elif isinstance(detail, dict) and detail.get("result"):
            state, boards = str(detail["result"]), _reported_boards(detail)
        else:
            state, boards, detail = "unknown", [], {}
        checks[machine] = Check(serial, setup_port_state(state, hostname), boards, detail, ts, ports.query(port))
    return checks


def busy_since(pi):
    """When the Pi of that machine id began what it is doing while its board is not offered yet: its start, or its boot
    check when that was run again later. None when it has said neither."""
    return busy_since_each([pi])[pi]


def busy_since_each(pis):
    """busy_since() of each of those machine ids, by id, in two queries: busy_from() of its booted_at and the newest
    `fpga-verifying` of the boot it runs. Of that boot only: the boot before's, with no start of this one known, made a
    Pi that had just started "stuck" (site issue 340)."""
    rows = {pk: (boot, booted_at) for pk, boot, booted_at in
            Machine.objects.filter(pk__in=pis).values_list("pk", "last_boot_id", "booted_at")}
    began = {}
    for machine, boot, ts in BootEvent.objects.filter(
            machine__in=list(rows), stage="fpga-verifying",
            boot_id__in={boot for boot, _ in rows.values() if boot}).values_list("machine", "boot_id", "ts").order_by("id"):
        if boot == rows[machine][0]:
            began[machine] = ts  # the newest by arrival, as hosts() and fpga_checks() take a boot's events
    return {pi: busy_from(rows[pi][1], began.get(pi)) if pi in rows else None for pi in pis}


LINK_DOWN = datetime.timedelta(minutes=1)  # longer than the link of a Pi that starts is down for


def link_up_since(pi, last_seen, now):
    """When the switch port of the Pi of that machine id came up, when that says that a Pi silent since `last_seen` is
    probably starting: the port came up (its power was cut and restored, usually) within RESTART_WITHIN and has not
    gone down again. None otherwise, and when the port came up in the RESTART_WITHIN before that as well: the Pi has had
    its time to start, or starts over and over."""
    return link_up_since_each({pi: last_seen}, now)[pi]


def link_up_since_each(last_seen, now):
    """link_up_since() of many Pis at once, in one query whatever their number: {machine id: when its port came up, or
    None}. `last_seen`: {machine id: when that Pi was last heard}."""
    said = {pi: [] for pi in last_seen}
    if last_seen:
        for record in GatewayRecord.objects.filter(machine__in=list(last_seen), kind="port",
                                                    at__gt=now - 2 * RESTART_WITHIN, at__lte=now).order_by("at", "id"):
            if record.at > last_seen[record.machine_id]:
                said[record.machine_id].append(record)
    return {pi: _link_up(records, now) for pi, records in said.items()}


def _link_up(said, now):
    """link_up_since() from the records of that port since the Pi was last heard, oldest first."""
    ups = [record.at for record in said if record.doc["link"] in ("up", "bounced")]
    if not ups or now - ups[0] > RESTART_WITHIN:
        return None
    return None if said[-1].doc["link"] == "down" and now - said[-1].at > LINK_DOWN else ups[0]


def verified_boards():
    """{machine id: boards} of the machines whose `fpga-verified` event of this
    boot reported boards (fpga_reports)."""
    return {machine: boards for machine, (_, boards) in fpga_reports().items() if boards}


def offered_checks(names=None):
    """{hostname: Check} of the machines the /fpgas/ pages offer
    (offered_hosts), each with the check that says it passed. `names`: of
    those hostnames only (machine_hosts)."""
    newest = machine_hosts(names)
    machines = None if names is None else set(newest.values())
    now = timezone.now()
    read = beats(machines)  # whether it checks in and its check, of one read (Beat)
    checks = fpga_checks(machines, boots=boots_of(read))
    holds = held_boards(machines)
    return {host: replace(checks[machine], held_boards=tuple(holds.get(machine, ((), ()))[0]),
                          holds=holds.get(machine, ((), ()))[1])
            for host, machine in newest.items()
            if machine in checks and machine in read and is_offered(checks[machine].state, read[machine].checked_in(now))}


def boot_event(serial, payload, port=""):
    """Record one boot-stage event ({"stage","boot_id","ts","detail"}), once: the same one again is None.

    A Pi sends an event until the broker has acknowledged it, so one can come twice, the second time after newer
    ones. Stored again it would be the newest: an old "fpga-verifying" after the result, and a board that passed is
    under test for the rest of the boot. `ts` is the Pi's own stamp, to the microsecond."""
    machine = Machine.objects.filter(serial=serial, verified_port=port).first()
    if machine is None:
        log.warning("boot event for unknown machine %s dropped", _named(serial, port))
        return None
    sent = parse_datetime(payload.get("ts") or "")
    event = {"machine": machine, "boot_id": payload.get("boot_id", ""), "stage": payload["stage"]}
    detail = payload.get("detail") or {}
    if sent and any(stored == detail for stored in
                    BootEvent.objects.filter(**event, ts=sent).values_list("detail", flat=True)):
        log.info("%s: event %.100r of %s came again, not stored twice", _named(serial, port), event["stage"], sent)
        return None
    return BootEvent.objects.create(**event, detail=detail, ts=sent or timezone.now())


def reporting_machines(machines=None):
    """What each registered machine's FPGA boot check reported, for the pages
    that follow the device the check found: a list of
    {"machine", "serial", "hostname", "checked_in", "last_seen", "state", "cut", "offered", "since",
    "boards", "last_boards", "last_report", "last_report_at", "query", "holds"}, "machine" its id,
    "query" what the address of its own page needs (ports.query) and "holds" the hold on
    each of `last_boards`, or None (held(); () when none is held). `offered` does not know them.

    `offered` is is_offered's word for the machine: the same rule the /fpgas/
    pages offer a Pi by. `cut` is when its port's power was cut since its last beat, or None
    (Beat.power_cut). `since` is busy_from() of the boot's start and its check's, for stuck(). `checked_in`, `cut`,
    `state`, `offered` and `since` are of one read (Beat).

    `hostname` is the short name the machine registered (pi-sw<s>-p<p> at a
    VLAN-per-port site: where it is now, by its own word; nothing here or in
    any catalogue says where a machine should be). `state` and `boards` are
    fpga_reports()'s for the boot the machine is running: "" and [] before
    its check has started, "verifying" and [] while it runs.

    `last_boards` are the boards of the newest `fpga-verified` event of the
    machine that named any board, from whichever boot, and `last_report` is
    that event's id (0 when there is none): arrival order across the fleet,
    so of two machines that named the same board the higher one named it
    last; `last_report_at` is its time, by the Pi's clock (None when there is
    none). A machine keeps them while it restarts, while its check runs again
    and after a check that found nothing, because a board that has hung or
    dropped off its USB port is still on that machine and is the one that
    needs its Reset. A machine that has stopped checking in is still here,
    with `checked_in` False, for the same reason.

    Only the machine most recently seen with each hostname is given
    (machine_hosts): one that left a port keeps its last registration. A
    machine that registered no hostname is left out: it cannot be reached.

    `machines`: of those machine ids only (each still only when it is the newest
    on its hostname, against every machine registered with that name)."""
    if machines is None:
        newest = set(machine_hosts().values())
    else:
        names = {h.split(".")[0] for h in Machine.objects.filter(pk__in=machine_ids(machines))
                 .values_list("hostname", flat=True)}
        newest = set(machine_hosts(names).values()) & set(machines)
    now = timezone.now()
    read = beats(newest)  # whether it checks in, its power cut and its check, of one read (Beat)
    # a check that is running: its newest event is its `fpga-verifying`, whose time is when it began
    reports = {machine: (check.state, check.boards, check.at if check.state == "verifying" else None)
               for machine, check in fpga_checks(None if machines is None else newest, boots=boots_of(read)).items()}
    named = _naming_reports().filter(machine__in=newest) \
        .values("machine_id").annotate(newest=Max("id")).values_list("newest", flat=True)
    last = {machine: (event_id, _reported_boards(detail) if isinstance(detail, dict) else [], ts)
            for machine, event_id, detail, ts in BootEvent.objects.filter(id__in=list(named))
            .values_list("machine_id", "id", "detail", "ts")}
    found = []
    holds = held(None if machines is None else newest)
    for machine, beat in read.items():
        serial, hostname, last_seen, port, live = beat.serial, beat.hostname, beat.last_seen, beat.verified_port, \
            beat.checked_in(now)
        state, boards, began = reports.get(machine, ("", [], None))
        state = setup_port_state(state, hostname)
        last_report, last_boards, last_report_at = last.get(machine, (0, [], None))
        found.append({"machine": machine, "serial": serial, "hostname": hostname.split(".")[0],
                      "checked_in": live, "last_seen": last_seen, "state": state, "cut": beat.power_cut(),
                      "offered": is_offered(state, live), "since": busy_from(beat.booted_at, began),
                      "holds": holds.get(machine, ()), "boards": boards,
                      "last_boards": last_boards, "last_report": last_report,
                      "last_report_at": last_report_at, "query": ports.query(port)})
    return found


def _naming_reports():
    """The fpga-verified events that named a board (board0): a machine's newest is its last report that named any
    board (reporting_machines' last_boards)."""
    return BootEvent.objects.filter(stage="fpga-verified", detail__has_key="board0")


def naming(texts):
    """The ids of the machines whose last report that named any board (reporting_machines' last_boards) holds
    any of `texts` (a board's USB serial) in its detail: every machine whose last report may name such a board
    (reporting_machines(machines) then reads what each one's says). One report a machine is read, its newest: an
    index seek each (BootEvent's (machine, stage) index), never the whole table of events, which is kept forever."""
    texts = [t for t in texts if t]
    if not texts:
        return set()
    newest = ports.rows().annotate(last=Subquery(
        _naming_reports().filter(machine=OuterRef("pk")).order_by("-id").values("pk")[:1])) \
        .exclude(last=None).values("last")
    events = BootEvent.objects.filter(id__in=newest).annotate(text=Cast("detail", TextField())) \
        .filter(Q(*(Q(text__contains=t) for t in texts), _connector=Q.OR))
    # no ordering: Meta.ordering's ts would be in the DISTINCT
    return set(events.order_by().values_list("machine_id", flat=True).distinct())


def holder(machines, text):
    """Which of `machines` (reporting_machines()' entries, each naming the board in its last report that named any) a
    board is on, with ports.port_prefix_on(): `text` is its USB serial, which any Pi can send. The newest report cannot
    decide it then: a Pi would take another Pi's board by naming it.

    The board stays on the machine that has named it longest, until that machine's own check finds no board (its state
    is "missing") or other boards instead, or it has been silent for MISSING_AFTER. After such a check its claim starts
    anew, so a visitor on the Pi that a board was taken from cannot call it back. A machine that only
    restarts, hangs or fails its check keeps its board. So a board that is moved is on its new Pi once the old one has
    run its check without it. When every machine has let go of it, the newest report says where it was, as without stamps.
    """
    now = timezone.now()
    keeping = [m for m in machines if m["state"] != "missing" and now - m["last_seen"] <= MISSING_AFTER]
    if len(machines) == 1 or not keeping:
        return max(machines, key=lambda m: m["last_report"])
    return min(keeping, key=lambda m: _naming_since(m["machine"], text))


def _naming_since(machine, text):
    """The id of the report with which that machine began to name `text`, with no check since that found no board or
    only others: its place in the order of arrival; infinity when no report has named it after such a check. The machine's row from before the stamps (ports.replaced) counts with it, or every
    Pi would lose its boards to one that claimed them while it registered again."""
    row = Machine.objects.get(pk=machine)
    before = Machine.objects.filter(ports.replaced(), serial=row.serial) if row.verified_port else Machine.objects.none()
    rows = [row.pk, *(m.pk for m in before if m.hostname.split(".")[0] == row.verified_port)]
    reports = BootEvent.objects.filter(Q(detail__has_key="board0") | Q(detail__result="missing"), machine__in=rows,
                                       stage="fpga-verified").annotate(text=Cast("detail", TextField())).order_by()
    without = reports.exclude(text__contains=text).aggregate(last=Max("id"))["last"] or 0
    first = reports.filter(text__contains=text, id__gt=without).aggregate(first=Min("id"))["first"]
    return math.inf if first is None else first


# --- the gateway's records (switch poller: fpgas/<site>/gw/port; dnsmasq script: fpgas/<site>/gw/lease and /netboot) ---

PORT_LINKS = ("up", "down", "bounced")
LEASE_EVENTS = ("add", "old", "del", "released")
LEASE_CAUSES = ("link-down", "power-cycle", "power-off", "down-port")
_GATEWAY_HOSTNAME = re.compile(r"pi-sw[0-9]+-p[0-9]+")


_NETBOOT_FILE = re.compile(r"[A-Za-z0-9._+-]{1,255}")
# a Pi's kernel*.img, an Orange Pi's vmlinuz
_KERNEL_FILE = re.compile(r"kernel.*\.img|vmlinuz.*")
# the first file a Pi 3 or older fetches: it begins a boot
_FIRST_FILE = "bootcode.bin"
# a file this long after the one before it belongs to another boot
NETBOOT_GAP_SECONDS = 120


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _is_aware_iso(value):
    """acked_at: an ISO 8601 time with its offset (as fpgas-lease-event writes it), or None. The registry's
    network.last_ack (site #112) compares it with the Pi's own ack, so no other shape is stored."""
    if value is None:
        return True
    if not isinstance(value, str):
        return False
    parsed = parse_datetime(value)
    return parsed is not None and not timezone.is_naive(parsed)


def _is_epoch(value):
    """expires: seconds since the epoch, as dnsmasq gives it (DNSMASQ_LEASE_EXPIRES), or None."""
    return value is None or _is_int(value) and value >= 0


def parse_gateway_record(kind, doc):
    """The validated `doc` of a gateway record of `kind` ("port", "lease" or "netboot") and its time, as (doc, at). Raises
    ValueError saying what is wrong: the record is strict (schema 1, each field its type and values), so one that is
    not is dropped by the caller, never stored in part."""
    if not _is_int(doc.get("schema")) or doc["schema"] != 1:
        raise ValueError(f"schema {doc.get('schema')!r} is not 1")
    at = parse_datetime(doc["at"]) if isinstance(doc.get("at"), str) else None
    if at is None or timezone.is_naive(at):
        raise ValueError(f"at {doc.get('at')!r} is not an ISO 8601 time with a zone")
    host = doc.get("hostname")
    if host is not None and not (isinstance(host, str) and _GATEWAY_HOSTNAME.fullmatch(host)):
        raise ValueError(f"hostname {host!r} is not pi-sw<s>-p<p>")
    for name in ("switch", "port"):
        value = doc.get(name)
        if not (_is_int(value) and value >= 0 or value is None and kind == "lease"):
            raise ValueError(f"{name} {value!r} is not a whole number")
    if host is not None and doc.get("switch") is not None and doc.get("port") is not None \
            and host != f"pi-sw{doc['switch']}-p{doc['port']}":
        raise ValueError(f"hostname {host!r} is not pi-sw{doc['switch']}-p{doc['port']}, the record's own switch "
                         f"and port")
    if kind == "port":
        if doc.get("link") not in PORT_LINKS:
            raise ValueError(f"link {doc.get('link')!r} is not one of {PORT_LINKS}")
        if host is None:
            raise ValueError("a port record needs a hostname")
        return doc, at
    if kind == "netboot":
        if not (isinstance(doc.get("file"), str) and _NETBOOT_FILE.fullmatch(doc["file"])):
            raise ValueError(f"file {doc.get('file')!r} is not a file name")
        if not (_is_int(doc.get("bytes")) and doc["bytes"] >= 0):
            raise ValueError(f"bytes {doc.get('bytes')!r} is not a whole number")
        if not isinstance(doc.get("address"), str):
            raise ValueError("address is not a string")
        ipaddress.ip_address(doc["address"])  # ValueError when it is not one
        if at > timezone.now() + FUTURE_SLACK:  # it would be its port's newest until then (netboot_file)
            raise ValueError(f"at {doc['at']!r} is in the future")
        return doc, at
    if doc.get("event") not in LEASE_EVENTS:
        raise ValueError(f"event {doc.get('event')!r} is not one of {LEASE_EVENTS}")
    if doc.get("family") not in (4, 6) or not _is_int(doc.get("family")):
        raise ValueError(f"family {doc.get('family')!r} is not 4 or 6")
    if not isinstance(doc.get("address"), str) or not doc["address"]:
        raise ValueError("address is not a string")
    for name in ("mac", "server", "interface"):
        if not (doc.get(name) is None or isinstance(doc[name], str)):
            raise ValueError(f"{name} {doc[name]!r} is not a string")
    if not (doc.get("lifetime_s") is None or _is_int(doc["lifetime_s"])):
        raise ValueError(f"lifetime_s {doc['lifetime_s']!r} is not a whole number")
    if not _is_aware_iso(doc.get("acked_at")):
        raise ValueError(f"acked_at {doc.get('acked_at')!r} is not an ISO 8601 time with an offset")
    if not _is_epoch(doc.get("expires")):
        raise ValueError(f"expires {doc.get('expires')!r} is not seconds since the epoch")
    if "cause" in doc and doc["cause"] not in LEASE_CAUSES:
        raise ValueError(f"cause {doc['cause']!r} is not one of {LEASE_CAUSES}")
    return doc, at


def _mac_key(mac):
    return mac.strip().lower().replace("-", ":")


def _machines_with(mac):
    """The machines whose latest registration document (`machine.macs`: {interface: mac}) has this MAC, in the table's
    order."""
    found = []
    for machine in ports.rows().exclude(latest_snapshot=None).select_related("latest_snapshot"):
        macs = (machine.latest_snapshot.document.get("machine") or {}).get("macs")
        if isinstance(macs, dict) and _mac_key(mac) in {_mac_key(m) for m in macs.values() if isinstance(m, str)}:
            found.append(machine)
    return found


def match_machine(mac, hostname):
    """The Machine a gateway record is about: the one whose registration has this MAC. A record with no MAC (the
    released records of a v6 lease) falls back to the newest machine registered on its hostname (newest_machines); a
    record WITH a MAC that no machine has is somebody else's (a visitor's laptop on the port) and matches none, so
    its ack is never credited to the Pi registered on that port.

    A MAC is in a registration, so it is what a Pi says, and two rows can have one: a Pi that claims another's, or one
    machine on the port it left and the port it is on. The record names its port by the gateway's own word. So with
    ports.port_prefix_on() it belongs to the row stamped with that very port; only when none there has the MAC, to a
    row with no stamp whose host name is that port: of any other, a Pi that takes over its MAC would put the machine on
    its own port."""
    if not mac:
        return newest_machines().get(hostname) if hostname else None
    found = _machines_with(mac)
    if ports.port_prefix_on():
        here = [m for m in found if m.verified_port and m.verified_port == hostname]
        if here:
            return max(here, key=lambda m: m.last_seen)
        found = [m for m in found if not m.verified_port and m.hostname.split(".")[0] == hostname]
    return found[-1] if found else None


# A lease `old` comes on every renewal (~11,500 rows a day on a 20-board site), so the table is pruned as records
# arrive, at most this often per process.
PRUNE_EVERY_SECONDS = 600
_last_prune = None  # time.monotonic() of this process's last prune


def prune_gateway_records():
    """Delete the gateway records older than settings.GATEWAY_RECORD_DAYS, except the newest (last stored) of each
    (site, kind, switch, port): two queries, whatever the number of rows."""
    cutoff = timezone.now() - datetime.timedelta(days=settings.GATEWAY_RECORD_DAYS)
    newest = GatewayRecord.objects.values("site", "kind", "switch", "port").annotate(newest=Max("id")).values("newest")
    deleted, _ = GatewayRecord.objects.filter(at__lt=cutoff).exclude(id__in=newest).delete()
    return deleted


def netboot_file(site, doc, at):
    """Keep one sent file (a validated netboot record) as its port's newest. One row a port, updated in place: its `at`
    and doc["file"] are the last file's, and doc["kernel_at"] is when a kernel was sent in that boot, or None.

    Another boot begins with bootcode.bin (a Pi 3 or older), with the first file after a DHCPACK on the port (every
    device asks for an address before its first file, and none between two files but a Pi 3, after bootcode.bin), or
    NETBOOT_GAP_SECONDS after the last file. A record older than the newest, or the same again, changes nothing."""
    port = {"site": site, "switch": doc["switch"], "port": doc["port"]}
    row = GatewayRecord.objects.filter(kind="netboot", machine=None, **port).order_by("-id").first()
    if row is not None and (at < row.at or (at == row.at and doc["file"] == row.doc["file"])):
        return row
    kernel_at = doc["at"] if _KERNEL_FILE.fullmatch(doc["file"]) else None
    if row is None:
        return GatewayRecord.objects.create(kind="netboot", hostname=doc.get("hostname") or "", at=at,
                                            doc={"file": doc["file"], "kernel_at": kernel_at}, **port)
    another_boot = (
        doc["file"] == _FIRST_FILE or (at - row.at).total_seconds() > NETBOOT_GAP_SECONDS
        or GatewayRecord.objects.filter(kind="lease", at__gt=row.at, at__lte=at, doc__acked_at__isnull=False, **port)
        .exclude(doc__acked_at=None).exists())
    row.doc = {"file": doc["file"], "kernel_at": kernel_at or (None if another_boot else row.doc["kernel_at"])}
    row.at = at
    row.save(update_fields=["at", "doc"])
    return row


def latest_netboots(**port):
    """{(switch, port): GatewayRecord} of the newest netboot file on each port (netboot_file), or on the one given
    (switch=, port=)."""
    return {(r.switch, r.port): r for r in GatewayRecord.objects.filter(kind="netboot", machine=None, **port)}


def latest_unregistered_acks(**port):
    """{(switch, port): time} of the gateway's newest DHCPACK to a device that was not registered, on each port or on
    the one given (switch=, port=)."""
    acks = (GatewayRecord.objects.filter(kind="lease", machine=None, doc__acked_at__isnull=False, **port)
            .exclude(doc__acked_at=None).order_by().values_list("switch", "port").annotate(last=Max("at")))
    return {(switch, port): last for switch, port, last in acks}


def gateway_record(site, kind, doc):
    """Validate and store one gateway record, matched to its machine; then prune the old ones (at most once per
    PRUNE_EVERY_SECONDS per process). Returns the GatewayRecord; ValueError when the record is not valid (nothing is
    stored)."""
    global _last_prune
    doc, at = parse_gateway_record(kind, doc)
    if kind == "netboot":
        record = netboot_file(site, doc, at)
    else:
        mac = doc.get("mac") or None
        hostname = doc.get("hostname")
        record = GatewayRecord.objects.create(
            site=site, kind=kind, switch=doc.get("switch"), port=doc.get("port"), hostname=hostname or "", mac=mac,
            at=at, doc=doc, machine=match_machine(mac, hostname))
    if _last_prune is None or time.monotonic() - _last_prune >= PRUNE_EVERY_SECONDS:
        _last_prune = time.monotonic()
        try:
            prune_gateway_records()
        except Exception:  # the record is stored: a failed prune must not stop it being pushed to the pages
            log.exception("the gateway records could not be pruned")
    return record


def latest_gateway_lease(machine):
    """The newest lease record the gateway published for `machine`, or None. `old` comes on every renewal, so the
    record's doc["acked_at"] is the gateway's last DHCPACK to the machine unless a later `del` or `released` ended
    the lease (doc["event"] says)."""
    return machine.gateway_records.filter(kind="lease").order_by("-at", "-id").first()


def gateway_acks():
    """Every lease record that is a DHCPACK from the gateway for an IPv4 address (doc["acked_at"] set: a new lease or
    a renewal, not a del, a release, or dnsmasq's re-read at its own start), the newest first. IPv4 only, because its
    times are shown beside the Pi's IPv4 lease (site #193)."""
    return (GatewayRecord.objects.filter(kind="lease", doc__family=4, doc__acked_at__isnull=False)
            .exclude(doc__acked_at=None).order_by("-at", "-id"))


def latest_gateway_ack(machine):
    """The newest of `machine`'s gateway_acks(), or None. Its doc["acked_at"] is the gateway's half of the registry's
    network.last_ack."""
    return gateway_acks().filter(machine=machine).first()
