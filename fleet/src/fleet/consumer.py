"""Topic routing for the fleet MQTT consumer.

`dispatch` is pure routing over (topic, payload bytes) so it is testable
without a broker; the `fleet_consumer` management command feeds paho
messages into it. Foreign topics (e.g. sensors2mqtt shares the broker) and
malformed payloads are ignored, never raised.

A topic that begins `port/<port>/` carries the gateway's stamp (fleet.ports).
It is as foreign as any other while FLEET_MQTT["port_prefix"] is off.
"""

import datetime
import logging
import re

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from pistat.consumers import SWITCH_EVENTS_GROUP

from . import ports, recovery, sentjson, services

log = logging.getLogger(__name__)

KINDS = ("registration", "status", "event")
# The gateway's own records (the switch poller's, dnsmasq's script's): fpgas/<site>/gw/<kind>
GATEWAY_KINDS = ("port", "lease", "netboot")

# A Pi's short hostname, in its one spelling (as pibfpgas.pis reads it):
# pi-sw<s>-p<p>, or pi<p> at a flat site.
_HOSTNAME_RE = re.compile(r"pi(?:-sw[1-9][0-9]*-p)?[1-9][0-9]*")


def _widget_group(hostname):
    """Channel group the board page for this Pi listens on: pistat_<its
    short hostname> (dcws.js), or
    None for a hostname that names no Pi."""
    short = (hostname or "").split(".")[0]
    return f"pistat_{short}" if _HOSTNAME_RE.fullmatch(short) else None


def _bridge(hostname, stage, heard=None):
    """Mirror a stage into the board page's status log widget (resolved
    D-5). Must never break ingest: any failure is logged and swallowed.

    `heard`: with an offline, when the Pi last spoke (Machine.last_seen), as the page cannot know it: the will comes
    about 90 s later (site issue 311)."""
    try:
        group = _widget_group(hostname)
        layer = get_channel_layer()
        if group is None or layer is None:
            return
        message = {"type": "stat.message", "status": stage,
                   "message": f"piview: {stage}"}
        if heard is not None:
            at = heard.astimezone(datetime.timezone.utc)
            message["heard"] = at.isoformat(timespec="seconds")  # the page shows whole seconds
            message["message"] += f"; last heard from at {at:%H:%M:%S} UTC"
        async_to_sync(layer.group_send)(group, message)
    except Exception:
        log.exception("widget bridge failed for %.100r (%.100r)", hostname, stage)


def _send(group, message):
    """Send to a channel group; never breaks ingest: a failure is logged and swallowed."""
    try:
        layer = get_channel_layer()
        if layer is not None:
            async_to_sync(layer.group_send)(group, message)
    except Exception:
        log.exception("channel send to %s failed", group)


HANDOFF_NOTE = "(the Pi's own system takes over its network port: an expected step of a network boot)"


def _gateway_text(record):
    """The line a gateway record adds to the board page's status log. The link-down in which a restarting Pi's own
    system takes over its port, and the release it causes, say so (services.network_boot_handoff): a visitor reads
    a bare "link down" in the middle of a boot as the board failing (site issue 282 point 3)."""
    doc = record.doc
    if record.kind == "port":
        text = f"switch: link {doc['link']}"
    else:
        text = f"dhcp: {doc['event']} {doc['address']} {doc.get('mac') or ''}".rstrip()
        text = f"{text} ({doc['cause']})" if doc.get("cause") else text
    try:
        handoff = services.network_boot_handoff(record)
    except Exception:  # the record is stored: a failed look must not cost the page its line
        log.exception("could not tell whether %s is a network boot's handoff", record.pk)
        handoff = False
    return f"{text} {HANDOFF_NOTE}" if handoff else text


def _bridge_gateway(record):
    """Mirror a stored gateway record into the board page's status log, and a port record into the switch
    dashboard's group. A netboot record goes to neither: one boot sends tens of files, and the dashboard reads them."""
    if record.kind == "netboot":
        return
    group = _widget_group(record.hostname)
    if group is not None:
        text = _gateway_text(record)
        message = {"type": "stat.message", "status": record.kind, "message": text}
        if record.kind == "lease" and record.doc.get("cause"):
            message["cause"] = record.doc["cause"]  # one of services.LEASE_CAUSES: the page acts on "power-cycle"
        _send(group, message)
    if record.kind == "port":
        _send(SWITCH_EVENTS_GROUP, {"type": "switch.event", "record": record.doc})


def _gateway(topic, kind, site, payload):
    try:
        doc = sentjson.loads(payload)
    except (ValueError, UnicodeDecodeError):
        log.warning("malformed JSON on %.100r ignored", topic)
        return "ignored"
    if not isinstance(doc, dict):
        log.warning("non-object payload on %.100r ignored", topic)
        return "ignored"
    try:
        record = services.gateway_record(site, kind, doc)
    except ValueError as exc:
        log.warning("invalid gateway record on %.100r ignored: %.300r", topic, str(exc))
        return "ignored"
    _bridge_gateway(record)
    return f"gw/{kind}"


def _stamped(topic, payload, retained):
    """Route a message that the broker's listener for one port stamped. What is refused is logged with %r: the sender
    chose everything after the stamp; cut short, as a topic can be long."""
    _, port, *rest = topic.split("/")
    if len(rest) == 4 and rest[0] == "fpgas" and rest[2] == "gw":
        log.warning("%.100r refused: a record of the gateway does not come from a Pi's port", topic)
        return "refused"
    if len(rest) != 5 or rest[0] != "fpgas" or rest[2] != "pi" or rest[4] not in KINDS:
        return "ignored"
    _, site, _, serial, kind = rest
    try:
        ports.check_topic(port, site, serial)
        doc = ports.load(payload)
        ports.check(kind, port, serial, doc)
    except ValueError as exc:
        log.warning("%.100r refused: %.300r", topic, str(exc))
        return "refused"
    return _handle(kind, serial, doc, retained, port)


def dispatch(topic, payload, retained=False):
    """Route one message. Returns the handler that ran, "ignored", or "refused" for a stamped message that is not what
    a Pi on that port sends.

    `retained`: MQTT's retain flag as delivered, set only on a stored copy the
    broker hands over at subscribe (MQTT 3.1.1 section 3.3.1.3, the protocol the
    consumer's client speaks), never on a message forwarded live; such a copy updates state but is no sign the Pi is
    alive now (services.status, register_document; site #119)."""
    if topic.startswith("port/") and ports.port_prefix_on():
        return _stamped(topic, payload, retained)
    parts = topic.split("/")
    if len(parts) == 4 and parts[0] == "fpgas" and parts[2] == "gw" and parts[3] in GATEWAY_KINDS:
        return _gateway(topic, parts[3], parts[1], payload)
    if len(parts) != 5 or parts[0] != "fpgas" or parts[2] != "pi":
        return "ignored"
    _, _site, _, serial, kind = parts
    if kind not in KINDS:
        return "ignored"
    try:
        doc = sentjson.loads(payload)
    except (ValueError, UnicodeDecodeError):
        log.warning("malformed JSON on %.100r ignored", topic)
        return "ignored"
    if not isinstance(doc, dict):
        log.warning("non-object payload on %.100r ignored", topic)
        return "ignored"
    if kind == "registration":
        if (doc.get("machine") or {}).get("serial") != serial:
            log.warning("registration serial mismatch on %.100r ignored", topic)
            return "ignored"
        if not serial.strip("0"):  # every Pi without one would share the record
            log.warning("registration with no serial on %.100r ignored", topic)
            return "ignored"
    return _handle(kind, serial, doc, retained)


def _handle(kind, serial, doc, retained, port=""):
    """One message of a Pi to the row it is about: the one of its serial on the port it was stamped with."""
    if kind == "registration":
        services.register_document(doc, retained=retained, port=port)
        return "registration"
    if kind == "status":
        machine = services.status(serial, doc, retained=retained, port=port)
        if machine is not None and not retained:  # a replayed old status is no news for the board page
            stage = "online" if machine.online \
                else f"offline ({doc.get('reason', 'unknown')})"
            _bridge(machine.hostname, stage, None if machine.online else machine.last_seen)
        return "status"
    event = services.boot_event(serial, doc, port)
    if event is not None:
        _bridge(event.machine.hostname, event.stage)
        if not retained:  # a replayed old report is no reason to restart the Pi
            recovery.power_cycle_once(event)
    return "event"
