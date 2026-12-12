"""What the site does by itself about a failed boot check: one thing, for one reason.

An Acorn fails its boot check's `power-cycle` test when its FPGA did not restart with its Pi, and so may still hold a
visitor's design. The cure needs no judgement: cut the power of the Pi's switch port and give it back. It is done once
(site issue #204): when the check after it fails for the same reason, the card is fed from somewhere else, and the
board stays failed for a person to look at.
"""

import logging
import re

from django.utils import timezone

from .models import BootEvent

log = logging.getLogger(__name__)

# fpgas-verify (fpgas.online-test-designs, runner.details()): `board<i>` is "<board> <variant> <result>" and
# `board<i>_tests` is "<test>=<result> ...", in the order they ran.
BOARD, TEST_FAILED = "acorn", "power-cycle=fail"
WHY = "the Acorn's FPGA did not restart with its Pi"
# The event the site itself adds to the Pi's boot, so that its page shows what was done and why.
STAGE = "site-power-cycle"

_BOARD_KEY = re.compile(r"board[0-9]{1,3}")
_HOSTNAME = re.compile(r"pi(?:-sw(?P<switch>[1-9][0-9]*)-p)?(?P<port>[1-9][0-9]*)")


def card_kept_its_design(detail):
    """Whether an `fpga-verified` detail says that an Acorn's FPGA did not restart with its Pi."""
    for key, value in detail.items():
        tests = detail.get(f"{key}_tests")
        if not (_BOARD_KEY.fullmatch(key) and isinstance(value, str) and isinstance(tests, str)):
            continue
        if value.split()[:1] == [BOARD] and TEST_FAILED in tests.split():
            return True
    return False


def last_power_cycle(machine):
    """The newest STAGE event of `machine`, or None: what its page says the site did."""
    return machine.events.filter(stage=STAGE).order_by("-id").first()


def power_cycle_once(event):
    """Power cycle the port of the Pi that sent `event`, when the event is its present boot's check, failed because
    the Acorn's FPGA did not restart, and the check before it did not fail for that too. Returns the event that
    records what was done, or None when there was nothing to do.

    The caller passes live events only: a stored copy the broker replays is no news."""
    machine = event.machine
    if event.stage != "fpga-verified" or not event.boot_id or event.boot_id != machine.last_boot_id:
        return None
    if not card_kept_its_design(event.detail):
        return None
    before = machine.events.filter(stage="fpga-verified", id__lt=event.id).order_by("-id").first()
    if before is not None and card_kept_its_design(before.detail):
        log.error("%s (%s): %s, again after a power cycle: the board stays failed", machine.serial, machine.hostname, WHY)
        return None
    m = _HOSTNAME.fullmatch((machine.hostname or "").split(".")[0])
    if m is None:
        log.error("%s: %s, but %r names no switch port to power cycle", machine.serial, WHY, machine.hostname)
        return None

    from snmp_switch.views import cycle_port  # the fpgas-online-poe package, which the site's settings install

    try:
        cycle_port(int(m["switch"]) if m["switch"] else None, int(m["port"]), WHY)
    except Exception as e:  # recorded below: the switch's answer must not stop the consumer
        log.exception("%s (%s): the power cycle failed", machine.serial, machine.hostname)
        result = f"failed: {e}"
    else:
        result = "done"
    return BootEvent.objects.create(machine=machine, boot_id=event.boot_id, stage=STAGE, ts=timezone.now(),
                                    detail={"why": WHY, "result": result})
