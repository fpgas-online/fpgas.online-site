"""The switch port a message came from, and the rows it makes (fpgas.online-infra#196).

Every visitor has root on a Pi, so a serial number, a host name and everything else in a message is what its sender
likes. The one thing a Pi cannot choose is the switch port it is on. The gateway's broker has a listener for each port,
which puts `port/<port's host name>/` before every topic its Pi publishes: the stamp.

With settings.FLEET_MQTT["port_prefix"] on, a machine is one row per (stamp, serial): a stamped message reads and writes
only the row of its own port (Machine.verified_port), and a message with no stamp only rows with none. Off, as long as
the broker has no such listeners, a stamp is something anybody can publish: no such message is taken, and rows made by
one earlier are not shown (rows()).

What a stamp is worth: it protects only once the Pis cannot reach the broker's plain listener, where a message has no
stamp at all. Until then rows without a stamp can be forged as before, the gateway's own records too."""

import json
import math
import re

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db.models import BooleanField, Exists, ExpressionWrapper, F, OuterRef, Q, Value
from django.db.models.functions import Concat, Length, Substr
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from . import sentjson
from .models import Machine

PORT = re.compile(r"pi-sw(?P<switch>[1-9][0-9]{0,3})-p(?P<port>[1-9][0-9]{0,3})")
# what a stamped message may name, strictly: each ends up in addresses, log lines and the database's columns
_SERIAL = re.compile(r"[0-9A-Za-z][0-9A-Za-z._-]{0,31}")
_SITE = re.compile(r"[0-9A-Za-z][0-9A-Za-z._-]{0,31}")
_DOMAIN = re.compile(r"(\.[0-9A-Za-z-]+)*")
MAX_HOSTNAME, MAX_BOOT_ID, MAX_STAGE, MAX_REASON = 64, 40, 64, 100
MAX_UPTIME = 2 ** 31 - 1  # the column's
YEARS = range(1970, 2101)  # a Pi stamps its first events before its clock is set
# a registration is some 20 kB and six deep; every page that lists the Pis reads every Pi's newest
MAX_BYTES, MAX_DEPTH = 256 * 1024, 32


def port_prefix_on():
    """Whether the gateway's broker stamps each Pi's messages with its port, so that a stamp can be believed."""
    on = settings.FLEET_MQTT.get("port_prefix", False)
    if not isinstance(on, bool):
        raise ImproperlyConfigured(f'FLEET_MQTT["port_prefix"] is {on!r}, neither True nor False')
    return on


def is_site_port(name):
    """Whether `name` is the host name of a port that can have a board: an access port of a switch in the switches
    file, or of any switch where this process has no such file."""
    from snmp_switch.switches import configured_specs, is_access_port  # the fpgas-online-poe package (recovery.py)

    m = PORT.fullmatch(name)
    if m is None:
        return False
    specs = configured_specs()
    return not specs or any(spec.index == int(m["switch"]) and is_access_port(spec, int(m["port"])) for spec in specs)


# --- the rows ---------------------------------------------------------------------------------------------------------

def replaced():
    """The rows with no stamp whose serial has a stamped row on the port its host name says: each is then that
    machine's own history, from before the stamps. A stamped row on another port says nothing about it: any Pi can
    claim any serial, and must not hide a row by that."""
    dot = Value(".")
    same = Machine.objects.filter(serial=OuterRef("serial")).exclude(verified_port="") \
        .annotate(at=Substr(Concat(OuterRef("hostname"), dot), 1, Length("verified_port") + 1)) \
        .filter(at=Concat(F("verified_port"), dot))
    return Q(Exists(same), verified_port="")


def rows():
    """The machines the site knows: what every listing starts from. Setting off: the rows with no stamp, all of them.
    On: also the stamped ones, and not a row that a stamped one has replaced (replaced)."""
    if not port_prefix_on():
        return Machine.objects.filter(verified_port="")
    return Machine.objects.exclude(replaced())


def places(serial):
    """Every row of that serial number, the replaced one too, by port: what /fleet/<serial>/ chooses from. With
    the setting on, each has `replaced`; with it off there is one."""
    found = Machine.objects.filter(serial=serial).order_by("verified_port")
    if not port_prefix_on():
        return found.filter(verified_port="")
    return found.annotate(replaced=ExpressionWrapper(replaced(), BooleanField()))


class Several(Exception):
    """A serial number that more than one port has reported, asked for without a port: which machine is meant is not
    for the site to choose, as any Pi can claim any serial. `ports` names them ("" for a row with no stamp)."""

    def __init__(self, found):
        self.ports = [m.verified_port for m in found]
        super().__init__("more than one switch port has reported this serial number; say which one with ?port=: "
                         + ", ".join(port or "(empty: from before the gateway named ports)" for port in self.ports))


def one(serial, port=None):
    """The machine that an address with this serial number and `?port=` (None: not given) means, with its
    latest_snapshot, or None. Several when it could be more than one: a row that a stamped one has replaced is not
    counted, a Pi that is silent is. With the setting off, `port` is not read."""
    found = places(serial).select_related("latest_snapshot")
    if not port_prefix_on():
        return next(iter(found), None)
    if port is not None:
        return next((m for m in found if m.verified_port == port), None)
    current = [m for m in found if not m.replaced]
    if len(current) > 1:
        raise Several(current)
    return current[0] if current else None


def query(verified_port):
    """What the address of a machine's own page needs after it to mean that row: "" with the setting off, else
    "?port=<its stamp>", also when it is the only row: an address must not change because another Pi claims the
    serial."""
    return f"?port={verified_port}" if port_prefix_on() else ""


# --- a stamped message ------------------------------------------------------------------------------------------------

def _refuse(value):
    raise ValueError(f"{value} is not a number a Pi sends")


def _int(text):
    value = int(text)  # ValueError for thousands of digits
    return value if abs(value) < 2 ** 63 else _refuse("a whole number of more than 64 bits")


def _float(text):
    value = float(text)
    return value if math.isfinite(value) else _refuse(repr(text[:20]))


def _deep(value, left=MAX_DEPTH):
    inside = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    return left == 0 or any(_deep(v, left - 1) for v in inside)


def load(payload):
    """A stamped message's JSON object; ValueError for anything else, also for what JSON allows and the database or a
    page that shows every Pi would fail on: NaN, numbers without bound, endless nesting. Half a surrogate pair is
    replaced (sentjson): a USB device of an honest Pi can have one in its name."""
    if len(payload) > MAX_BYTES:
        raise ValueError(f"it is {len(payload)} bytes long")
    try:
        doc = json.loads(payload, parse_constant=_refuse, parse_int=_int, parse_float=_float)
        deep = _deep(doc)
    except RecursionError:
        deep = True
    if deep:
        raise ValueError("it is nested too deep")
    if not isinstance(doc, dict):
        raise ValueError("it is no JSON object")
    return sentjson.whole(doc)


def _words(value, name, longest):
    """A short printable string, or ValueError."""
    if not (isinstance(value, str) and len(value) <= longest and value.isprintable()):
        raise ValueError(f"its {name} is {value!r:.100}")


def _registration(doc, port, serial):
    machine, connection = doc.get("machine"), doc.get("connection")
    if not isinstance(machine, dict) or machine.get("serial") != serial:
        raise ValueError("it is not about the serial number of its topic")
    if not isinstance(connection, dict):
        raise ValueError("it has no connection")
    # null: the Pi could not read it (services.register_document); the stamp says the port all the same
    host, site = connection.get("hostname", ""), connection.get("site", "")
    if host is not None and not (isinstance(host, str) and len(host) <= MAX_HOSTNAME and host.startswith(port)
            and _DOMAIN.fullmatch(host[len(port):])):
        raise ValueError(f"it names the host {host!r:.100}, not its own port's")
    if site is not None and not (isinstance(site, str) and _SITE.fullmatch(site)):
        raise ValueError(f"its site is {site!r:.100}")


def _status(doc, port, serial):
    if not isinstance(doc.get("online"), bool):
        raise ValueError(f"online is {doc.get('online')!r:.100}")
    if "boot_id" in doc:
        _words(doc["boot_id"], "boot_id", MAX_BOOT_ID)
    if "reason" in doc:
        _words(doc["reason"], "reason", MAX_REASON)
    uptime = doc.get("uptime_s", 0)
    if not isinstance(uptime, int) or isinstance(uptime, bool) or not 0 <= uptime <= MAX_UPTIME:
        raise ValueError(f"uptime_s is {uptime!r:.100}")


def _event(doc, port, serial):
    _words(doc.get("stage") or None, "stage", MAX_STAGE)
    _words(doc.get("boot_id", ""), "boot_id", MAX_BOOT_ID)
    if not isinstance(doc.get("detail"), dict | None):
        raise ValueError(f"its detail is {doc['detail']!r:.100}")
    if doc.get("ts") is not None:
        ts = parse_datetime(doc["ts"]) if isinstance(doc["ts"], str) else None  # ValueError for a 31 February
        if ts is None or timezone.is_naive(ts) or ts.year not in YEARS:
            raise ValueError(f"its ts is {doc['ts']!r:.100}")


_CHECKS = {"registration": _registration, "status": _status, "event": _event}


def check_topic(port, site, serial):
    """ValueError, saying what is wrong, for a stamped topic whose stamp is no port of the site, or that names no
    plain site and serial number."""
    if not _SITE.fullmatch(site):
        raise ValueError("its site is not plainly one")
    if not _SERIAL.fullmatch(serial) or not serial.strip("0"):  # zeros: what a Pi without one says
        raise ValueError("its serial number is not plainly one")
    if not is_site_port(port):
        raise ValueError("its stamp is no port of this site")


def check(kind, port, serial, doc):
    """The same for the message: of `kind`, and what a Pi on `port` sends."""
    _CHECKS[kind](doc, port, serial)
