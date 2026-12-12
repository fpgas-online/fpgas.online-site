"""What the site does by itself about a failed boot check: one thing, for one reason.

An Acorn that runs our design fails its boot check's `power-cycle` test when its FPGA did not restart with its Pi, so
what it holds is not what its flash would give it. The cure needs no judgement: cut the power of the Pi's switch port
and give it back. The site does it once (issue #204). It does not do it again until that test has passed, because a
card that keeps its configuration through a power cycle is fed from somewhere else, and a person has to look.

What was done is kept as a STAGE event of the boot that failed, written before the port is touched. That record, not
the Pi's reports, says whether it was done already.
"""

import logging
import re

from django.utils import timezone

from .models import BootEvent

log = logging.getLogger(__name__)

# fpgas-verify (fpgas.online-test-designs, runner.details()): `board<i>` is "<board> <variant> <result>" and
# `board<i>_tests` is "<test>=<result> ...", in the order they ran.
BOARD, TEST = "acorn", "power-cycle"
WHY = "the Acorn's FPGA did not restart with its Pi"
STAGE = "site-power-cycle"
# the record's `result`: STARTED until the switch has answered
STARTED, DONE, FAILED = "started", "done", "failed"

_BOARD_KEY = re.compile(r"board[0-9]{1,3}")
# per-port-VLAN switches only: at a flat site (pi<port>) this service has no switch settings
_HOSTNAME = re.compile(r"pi-sw(?P<switch>[1-9][0-9]*)-p(?P<port>[1-9][0-9]*)")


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


def last_power_cycle(machine):
    """The newest STAGE event of `machine`, or None."""
    return machine.events.filter(stage=STAGE).order_by("-id").first()


def already_cycled(machine):
    """Whether the site has power cycled this Pi and the test has not passed since. An attempt that failed does not
    count: the port was not cycled."""
    record = machine.events.filter(stage=STAGE).exclude(detail__result=FAILED).order_by("-id").first()
    if record is None:
        return False
    since = machine.events.filter(stage="fpga-verified", id__gt=record.id)
    return not any(card_restarted(detail) for detail in since.values_list("detail", flat=True))


def power_cycle_once(event):
    """Power cycle the port of the Pi that sent `event`, when the event is the check of the boot it is running, says
    that the FPGA did not restart, and the site has not done it already. Returns the STAGE event, or None.

    The caller passes live events only: a stored copy the broker replays is no news."""
    machine = event.machine
    if event.stage != "fpga-verified" or not event.boot_id or event.boot_id != machine.last_boot_id:
        return None
    if card_restarted(event.detail) is not False:
        return None
    who = f"{machine.serial} ({machine.hostname})"
    if already_cycled(machine):
        log.error("%s: %s, and the site has power cycled it once already: the board stays failed", who, WHY)
        return None
    m = _HOSTNAME.fullmatch((machine.hostname or "").split(".")[0])
    if m is None:
        log.error("%s: %s, but its name is no port of a switch this site can power cycle", who, WHY)
        return None

    from snmp_switch.views import cycle_port  # the fpgas-online-poe package (pibfpgas.checks E002)

    record = BootEvent.objects.create(machine=machine, boot_id=event.boot_id, stage=STAGE, ts=timezone.now(),
                                      detail={"why": WHY, "result": STARTED, "hostname": m[0]})
    try:
        cycle_port(int(m["switch"]), int(m["port"]), WHY)
    except Exception:  # the switch's answer must not stop the consumer; the page says that it failed
        log.exception("%s: %s, and the power cycle failed", who, WHY)
        return _finish(record, FAILED)
    return _finish(record, DONE)


def finish_interrupted():
    """For the consumer's start: a power cycle that a stop of this service cut short may have left its port off, so
    switch that port on. It counts as a failed attempt."""
    from snmp_switch.switches import open_port, requested_port

    for record in BootEvent.objects.filter(stage=STAGE, detail__result=STARTED).select_related("machine"):
        m = _HOSTNAME.fullmatch(record.detail["hostname"])
        log.error("%s (%s): the power cycle of %s was cut short; switching the port on", record.machine.serial, m[0],
                  record.ts)
        try:
            open_port(requested_port({"switch": int(m["switch"]), "port": int(m["port"])})).set(True)
        except Exception:  # left as it is: the next start tries again
            log.exception("%s: the port could not be switched on and may be off", m[0])
            continue
        _finish(record, FAILED)


def _finish(record, result):
    record.detail = {**record.detail, "result": result}
    record.save(update_fields=["detail"])
    return record
