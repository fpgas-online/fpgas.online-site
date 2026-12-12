"""Registered Pis for tests. verified_pi() is one the /fpgas/ pages offer:
registered with its port's hostname, its FPGA check passed in the boot it is
running now, with the boards it found. machine(), verifying(), verified() and
registered() build one a step at a time, with whatever result its check gave."""

import datetime

from django.utils import timezone
from fleet.models import BootEvent, Machine


def verified_pi(hostname, *boards, serial=None, boot_id="b1"):
    """`boards` are (board, variant) pairs (or with an identity dict third): sent as fpga-board-found
    events and in the fpga-verified event, as a real check does."""
    now = timezone.now()
    m = Machine.objects.create(serial=serial or hostname, site="welland", hostname=hostname,
                               last_seen=now, online=True, last_boot_id=boot_id)
    for i, (board, variant, *_identity) in enumerate(boards):
        BootEvent.objects.create(machine=m, boot_id=boot_id, stage="fpga-board-found", ts=now,
                                 detail={"board": board, "variant": variant, "where": f"1-1.{i + 2}"})
    BootEvent.objects.create(machine=m, boot_id=boot_id, stage="fpga-verified", ts=now,
                             detail={"result": "pass", "mode": "auto", **verified_detail(boards)})
    return m


def verified_detail(boards, result="pass", kind=True):
    """The per-board part of an fpga-verified event, as fpgas-verify sends it (runner.details()): `board<i>` is
    "<board> <variant> <result>", and the identity's fields follow as `board<i>_identity_*`: `board`, `kind`
    (not sent by fpgas-verify before 0.0.post1013: pass kind=False) and `variant`, then whatever the board read.
    `boards` are (board, variant) or (board, variant, {identity field: value}) tuples."""
    detail = {}
    for i, (board, variant, *identity) in enumerate(boards):
        detail[f"board{i}"] = f"{board} {variant or '-'} {result}"
        fields = {"board": board, **({"kind": board} if kind else {}), **({"variant": variant} if variant else {}),
                  **(identity[0] if identity else {})}
        for key, value in fields.items():
            detail[f"board{i}_identity_{key}"] = value
    return detail


T0 = timezone.now()


def machine(serial, hostname="", boot_id="b2"):
    # online, its status beat just in: last_seen is stamped now, not at T0,
    # which a long test run leaves minutes behind
    return Machine.objects.create(serial=serial, site="welland", hostname=hostname,
                                  last_seen=timezone.now(), online=True, last_boot_id=boot_id)


def verifying(m, boot_id="b2", minutes=0):
    BootEvent.objects.create(machine=m, boot_id=boot_id, stage="fpga-verifying",
                             detail={"started_at": "2026-09-27T06:00:00+00:00"},
                             ts=T0 + datetime.timedelta(minutes=minutes))


def verified(m, result, boot_id="b2", minutes=0):
    BootEvent.objects.create(machine=m, boot_id=boot_id, stage="fpga-verified",
                             detail={"result": result, "mode": "all-boards"},
                             ts=T0 + datetime.timedelta(minutes=minutes))


def registered(serial, hostname, result, minutes=0):
    m = machine(serial, hostname)
    m.last_seen = timezone.now() - datetime.timedelta(minutes=2) + datetime.timedelta(minutes=minutes)
    m.save()
    verified(m, result)
    return m


def by_serial(found):
    """What a function of fleet.services said by machine id, by the machines' serials: {id: value}, {hostname: id} or
    a set of ids. A KeyError for one that is not an id."""
    serial = dict(Machine.objects.values_list("pk", "serial"))
    if isinstance(found, set):
        return {serial[pk] for pk in found}
    return dict((k, serial[v]) if isinstance(v, int) else (serial[k], v) for k, v in found.items())
