"""What the site does by itself about a failed boot check: one thing, for one reason.

An Acorn that runs our design fails its boot check's `power-cycle` test when its FPGA did not restart with its Pi, so
what it holds is not what its flash would give it. The cure needs no judgement: cut the power of the Pi's switch port
and give it back. The site does it once (issue #204). It does not do it again until that test has passed, because a
card that keeps its configuration through a power cycle is fed from somewhere else, and a person has to look.

It acts only on a boot's own check: the first report of a boot that began minutes ago. A check that somebody runs
later, by hand and with a design of their own in the card, never costs them their Pi. And it does nothing while the file
settings.FLEET_NO_POWER_CYCLE_FILE exists, or while somebody holds a board of that Pi (services.held):
nothing asks again when the hold ends, so the board stays failed until somebody resets it.

Each one is kept as a SitePowerCycle, written before the port is touched. That record, not the Pi's reports, says
whether it was done already.

In the consumer (manage.py fleet_consumer) the switch work runs in a thread of its own, the Worker (site issue 297): a
cycle's off lasts SNMP_SWITCH_ON_AFTER_OFF where poe's finisher runs, and the consumer handles no message while it
waits. Only where the cycle runs changes. Everything that decides it, and the record, stays in the consumer thread and
in the order it had. The worker runs its jobs one at a time, so two cycles never run at once, and it also runs
finish_interrupted(), so that never switches on a port in the middle of a cycle's off. Just before the cut the worker
checks the switch-off file and the holds again: a person who puts either down while a job waits sees no cut after it.
What bounds its queue is the rule of one site power cycle per port in RESTART_SEEN_WITHIN: the record is written before
the job is queued, so at most one job per port waits. A job still queued when the consumer stops has a record that says
"started" though nothing was sent: at the next start finish_interrupted() switches its port on (it is on: a known state)
and records it FAILED. It counts as one of MAX_ATTEMPTS, so it errs towards fewer cycles, never more. Without the worker
(any other caller, and the tests of the rules) a cycle runs where it is decided, as before.

New with the worker: anything that ends the consumer's main thread ends the process with a cycle perhaps in its off
(the worker is a daemon thread). The port then stays off until the first of: the consumer's next start, which systemd
makes RestartSec=10 s later (fpgas.online-infra, roles/site/templates/fleet-consumer.service.j2) and which runs
finish_interrupted() before anything else; or poe's switch poller, which switches on the on that the cycle recorded
before its off (snmp_switch.views._cycle, owed.record), owed.FINISH_AFTER (15 s) after it was due, polling every
SWITCH_POLL_SECONDS (2 s): with the off of SNMP_SWITCH_ON_AFTER_OFF (10 s) about 25 to 27 s after the off. A switch that
does not answer keeps it off longer: finish_interrupted() tries every RETRY_SECONDS, the poller until GIVE_UP_AFTER.
"""

import datetime
import logging
import os
import queue
import re
import threading
import time

from django.conf import settings
from django.db import close_old_connections
from django.utils import timezone

from . import services
from .models import SitePowerCycle

log = logging.getLogger(__name__)

# fpgas-verify (fpgas.online-test-designs, runner.details()): `board<i>` is "<board> <variant> <result>" and
# `board<i>_tests` is "<test>=<result> ...", in the order they ran.
BOARD, TEST = "acorn", "power-cycle"
WHY = "the Acorn's FPGA did not restart with its Pi"

# One that the switch did not confirm may have cut the power all the same, so those have an end too.
MAX_ATTEMPTS = 3
# How long after a Pi's start its boot check has reported.
BOOT_CHECK_WITHIN = datetime.timedelta(minutes=15)
# How far back the gateway's records must show the port's restart, and how long one site power cycle of a port keeps
# the next away: a boot check comes within BOOT_CHECK_WITHIN of the Pi's start, whose link came up up to a few minutes
# before that (its network boot).
RESTART_SEEN_WITHIN = BOOT_CHECK_WITHIN + datetime.timedelta(minutes=5)
# How old a report may be, by its own time. One can wait, on the Pi or at the broker, while the site is away, and an older
# one may be of a boot that is over. Few Pis start again and have their boards checked in less time than this.
REPORT_WITHIN = datetime.timedelta(minutes=2)
# How often to try to switch on a port that an unfinished power cycle may have left off, and the age at which it is
# left as it is: by then somebody may have switched it off on purpose.
RETRY_SECONDS, TOO_OLD = 60, datetime.timedelta(days=1)

_BOARD_KEY = re.compile(r"board[0-9]{1,3}")
# per-port-VLAN switches only: at a flat site (pi<port>) this service has no switch settings
_HOSTNAME = re.compile(r"pi-sw(?P<switch>[1-9][0-9]{0,3})-p(?P<port>[1-9][0-9]{0,3})")


def card_restarted(detail):
    """What an `fpga-verified` detail says of its Acorn: True when the `power-cycle` test passed, False when it
    failed, None when no Acorn ran it. With two Acorns, one that failed decides."""
    results = set()
    if isinstance(detail, dict):
        for key, value in detail.items():
            tests = detail.get(f"{key}_tests")
            if _BOARD_KEY.fullmatch(key) and isinstance(value, str) and isinstance(tests, str) \
                    and value.split()[:1] == [BOARD]:
                results |= {t for t in tests.split() if t.rpartition("=")[0] == TEST}
    if f"{TEST}=fail" in results:
        return False
    return True if f"{TEST}=pass" in results else None


def used_up(machine):
    """Whether the site has done for `machine` what it does: one power cycle, or MAX_ATTEMPTS that the switch did not
    confirm, and the test has not passed since."""
    attempts = 0
    for record in machine.site_power_cycles.exclude(result=SitePowerCycle.NOT_SENT).order_by("-id"):
        since = machine.events.filter(stage="fpga-verified", id__gt=record.event_id)
        if any(card_restarted(detail) for detail in since.values_list("detail", flat=True)):
            return False
        attempts += 1
        if record.result == SitePowerCycle.DONE or attempts >= MAX_ATTEMPTS:
            return True
    return False


def is_boot_check(event):
    """Whether `event` is the report of the check that its Pi ran as it started: the first one of the boot the Pi is
    running, that boot began minutes ago (by the gateway's clock; unknown counts as no), and the report is fresh (by
    the Pi's)."""
    machine = event.machine
    if event.stage != "fpga-verified" or not event.boot_id or event.boot_id != machine.last_boot_id:
        return False
    if machine.events.filter(stage=event.stage, boot_id=event.boot_id, id__lt=event.id).exists():
        return False
    if machine.booted_at is None or timezone.now() - machine.booted_at > BOOT_CHECK_WITHIN:
        log.error("%.100r (%.100r): the first check of this start says %r, but the start was at %s, more than %s ago or not"
                  " known: no power cycle", machine.serial, machine.hostname, WHY, machine.booted_at, BOOT_CHECK_WITHIN)
        return False
    if timezone.now() - event.ts > REPORT_WITHIN:
        log.error("%.100r (%.100r): the first check of this start says %r, but it is of %s, more than %s ago: the Pi may have"
                  " started again since, no power cycle", machine.serial, machine.hostname, WHY, event.ts, REPORT_WITHIN)
        return False
    return True


def switched_off():
    """Whether an operator has told the site not to power cycle anything by itself."""
    try:
        os.stat(settings.FLEET_NO_POWER_CYCLE_FILE)
    except FileNotFoundError:
        return False
    except OSError:
        log.exception("%s cannot be looked at, which counts as being there", settings.FLEET_NO_POWER_CYCLE_FILE)
    return True


def power_cycle_once(event):
    """Power cycle the port of the Pi that sent `event`, when the event is that Pi's boot check, says that the FPGA did
    not restart, and the site has not done it already. Returns the SitePowerCycle, or None.

    The caller passes live events only: a stored copy the broker replays is no news."""
    machine = event.machine
    if card_restarted(event.detail) is not False or not is_boot_check(event):
        return None
    who = f"{machine.serial!r:.100} ({machine.hostname!r:.100})"  # as the messages gave them
    if switched_off():
        log.error("%s: %s, and %s says to leave it", who, WHY, settings.FLEET_NO_POWER_CYCLE_FILE)
        return None
    hold = next(filter(None, services.held([machine.pk]).get(machine.pk, ())), None)  # the cut would hit every board
    if hold is not None:
        log.error("%s: %s, and its board is held: %s", who, WHY, hold)
        return None
    if used_up(machine):
        log.error("%s: %s, and the site has done what it can about it already: the board stays failed", who, WHY)
        return None
    m = _HOSTNAME.fullmatch((machine.hostname or "").split(".")[0])
    if m is None:
        log.error("%s: %s, but its name is no port of a switch this site can power cycle", who, WHY)
        return None
    switch, port, now = int(m["switch"]), int(m["port"]), timezone.now()
    if not services.port_restarted(switch, port, now - RESTART_SEEN_WITHIN):
        log.error("%s: %s, but the gateway's records show no start of switch %s port %s in the last %s: no power"
                  " cycle", who, WHY, switch, port, RESTART_SEEN_WITHIN)
        return None
    if SitePowerCycle.objects.filter(switch=switch, port=port, at__gt=now - RESTART_SEEN_WITHIN).exclude(
            result=SitePowerCycle.NOT_SENT).exists():
        log.error("%s: %s, but the site power cycled switch %s port %s less than %s ago: no power cycle", who, WHY,
                  switch, port, RESTART_SEEN_WITHIN)
        return None

    with _queueing:  # written and queued as one step, to finish_interrupted()
        record = SitePowerCycle.objects.create(machine=machine, event=event, switch=int(m["switch"]),
                                               port=int(m["port"]), reason=WHY, at=timezone.now())
        if _worker is not None:
            _worker.submit(record.pk)
            return record
    return _cycle(record)


def _cycle(record):
    """The switch work of a power cycle that was decided and recorded: in the worker, or where it was decided."""
    machine = record.machine
    who = f"{machine.serial!r:.100} ({machine.hostname!r:.100})"  # as the messages gave them
    # Again, at the cut: a job may have waited behind other cycles (in the worker), and a person who put the file
    # down, or held a board, meanwhile means it. Where it was decided a moment ago these find what they found then.
    if switched_off():
        log.error("%s: %s, but %s was put down while it waited: nothing was sent to its switch", who, WHY,
                  settings.FLEET_NO_POWER_CYCLE_FILE)
        return _finish(record, SitePowerCycle.NOT_SENT)
    hold = next(filter(None, services.held([machine.pk]).get(machine.pk, ())), None)
    if hold is not None:
        log.error("%s: %s, but its board was held while it waited: nothing was sent to its switch: %s", who, WHY, hold)
        return _finish(record, SitePowerCycle.NOT_SENT)

    # the fpgas-online-poe package (pibfpgas.checks E002)
    from snmp_switch.switches import PoeConfigError, PoeNotABoardPort, PoeRequestError
    from snmp_switch.views import CycleHeld, cycle_port

    try:
        cycle_port(record.switch, record.port, WHY)
    except (CycleHeld, PoeConfigError, PoeNotABoardPort, PoeRequestError):
        log.exception("%s: %s, and nothing was sent to its switch", who, WHY)
        return _finish(record, SitePowerCycle.NOT_SENT)
    except Exception:  # the switch's answer must not stop the consumer. The port may be off: finish_interrupted()
        log.exception("%s: %s, and the power cycle failed", who, WHY)
        return record
    return _finish(record, SitePowerCycle.DONE)


_worker = None  # the consumer's Worker, once start_worker() has run
_pending = set()  # ids of the SitePowerCycle records whose jobs wait or run in this process's worker
# Held while power_cycle_once() writes a record and queues its job, and while finish_interrupted() reads the records
# still "started": so it never takes one that is written but not yet queued for one a stop cut short.
_queueing = threading.Lock()


class Worker:
    """One thread that runs the switch work of the site's power cycles, one job at a time, and finish_interrupted()
    between them and at least once every RETRY_SECONDS. A job that raises is logged and the next one runs. Anything
    that ends the thread itself stops the consumer (fleet_consumer.on_message asks alive())."""

    _STOP = object()

    def __init__(self):
        self.jobs = queue.Queue()
        self.thread = threading.Thread(target=self._run, name="fleet-recovery", daemon=True)

    def submit(self, record_id):
        _pending.add(record_id)
        self.jobs.put(record_id)

    def stop(self):
        self.jobs.put(self._STOP)

    def alive(self):
        return self.thread.is_alive()

    def _run(self):
        while True:
            try:
                job = self.jobs.get(timeout=RETRY_SECONDS)
            except queue.Empty:
                job = None
            try:
                if job is self._STOP:
                    return
                if job is not None:
                    try:
                        _cycle(SitePowerCycle.objects.select_related("machine").get(pk=job))
                    finally:
                        _pending.discard(job)
                finish_interrupted()
            except Exception:
                log.exception("the site's power cycle worker: a job failed; it goes on with the next one")
            finally:
                close_old_connections()  # its connection is its own: a broken one is not kept for the next job
                if job is not None:
                    self.jobs.task_done()


def start_worker():
    """Start the consumer's Worker: from then on power_cycle_once() queues the switch work for it."""
    global _worker
    _worker = Worker()
    _worker.thread.start()
    return _worker


def worker_runs():
    return _worker is not None


def worker_died():
    return _worker is not None and not _worker.alive()


_next_try = 0.0  # time.monotonic()


def finish_interrupted():
    """A power cycle that failed, or that a stop of the consumer cut short, may have left its port off: switch that
    port on. For the consumer's start and for every message after it, as the switch may not answer at once; it does
    its work once every RETRY_SECONDS."""
    global _next_try
    if time.monotonic() < _next_try:
        return
    _next_try = time.monotonic() + RETRY_SECONDS
    from snmp_switch.switches import open_port, requested_port

    # a record whose job waits or runs in this process's worker is not one that was cut short
    with _queueing:
        records = list(SitePowerCycle.objects.filter(result=SitePowerCycle.STARTED).exclude(pk__in=set(_pending))
                       .select_related("machine"))
    for record in records:
        what = f"{record.machine.serial!r:.100} (switch {record.switch} port {record.port})"
        if timezone.now() - record.at > TOO_OLD:
            log.error("%s: the power cycle of %s was never finished; its port is left as it is", what, record.at)
            _finish(record, SitePowerCycle.ABANDONED)
            continue
        log.error("%s: the power cycle of %s was not finished; switching the port on", what, record.at)
        try:
            state = open_port(requested_port({"switch": record.switch, "port": record.port})).set(True)
            if state == "off":
                raise RuntimeError("the switch still reports the port off")
        except Exception:
            log.exception("%s: the port could not be switched on and may be off; trying again in %d s", what,
                          RETRY_SECONDS)
            continue
        _finish(record, SitePowerCycle.FAILED)


def _finish(record, result):
    record.result = result
    record.save(update_fields=["result"])
    return record
