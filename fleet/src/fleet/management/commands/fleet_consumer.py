"""Long-running MQTT consumer: subscribes the Pis' topics (fpgas/+/pi/+/...) and
fpgas/+/gw/+ (the gateway's switch, DHCP and netboot records), with
FLEET_MQTT["port_prefix"] also the forms stamped with a port, and feeds every
message through fleet.consumer.dispatch. Run under systemd (Restart=always);
paho's loop_forever handles broker reconnects itself.

The broker keeps this client's session (CLIENT_ID, no clean session): what
comes while it is away, at a restart of the site or of the broker, waits for
it. Without that the broker acknowledges a Pi's event and drops it, and the
Pi does not send it again: the result of a board's check would be lost."""

import logging

import paho.mqtt.client as mqtt
from django.conf import settings
from django.core.management.base import BaseCommand

from fleet import consumer, ports, recovery

log = logging.getLogger(__name__)

# One per broker: a second client of this name makes the broker end the first one's connection
CLIENT_ID = "fpgas-site-fleet-consumer"
# (topic, QoS). QoS 1 waits at the broker while the consumer is away, in a queue of 1000 messages that drops what comes
# when it is full. So only what is rare and said once waits there. Not a status: every Pi sends one a minute, an old one
# would be taken for a sign of life, and the broker has each Pi's newest retained. Not the gateway's records: thousands
# of leases a day would push the check results out. A registration is retained too, but must come before the events that
# follow it: one of a machine that is not registered is dropped.
TOPICS = (("fpgas/+/pi/+/registration", 1), ("fpgas/+/pi/+/event", 1), ("fpgas/+/pi/+/status", 0), ("fpgas/+/gw/+", 0))
# paho's own limit is 120 s between two tries to connect
RECONNECT_MAX_SECONDS = 10
# With the port the gateway's broker stamped (fleet.ports). Only a Pi that forges one sends the gateway's: it is refused,
# and logged. The broker keeps these subscriptions after the setting is turned off; fleet.consumer ignores them then.
STAMPED_TOPICS = tuple((f"port/+/{topic}", qos) for topic, qos in TOPICS)


def on_message(client, userdata, msg):
    """One message to fleet.consumer.dispatch, with its retain flag (a stored copy replayed at subscribe)."""
    try:
        recovery.finish_interrupted()
    except Exception:
        log.exception("finishing an interrupted power cycle failed")
    try:
        handled = consumer.dispatch(msg.topic, msg.payload, retained=bool(msg.retain))
        log.debug("%s -> %s", msg.topic, handled)
    except Exception:
        log.exception("dispatch failed for %s", msg.topic)


class Command(BaseCommand):
    help = "Consume fleet registration/status/event and gateway port/lease/netboot messages from MQTT"

    def handle(self, *args, **options):
        recovery.finish_interrupted()
        cfg = settings.FLEET_MQTT
        topics = TOPICS + STAMPED_TOPICS if ports.port_prefix_on() else TOPICS
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=CLIENT_ID, clean_session=False)
        client.reconnect_delay_set(max_delay=RECONNECT_MAX_SECONDS)

        def on_connect(client, userdata, flags, reason_code, properties):
            log.info("connected to %(host)s:%(port)s", cfg)
            client.subscribe(list(topics))

        client.on_connect = on_connect
        client.on_message = on_message
        client.connect(cfg["host"], cfg["port"])
        client.loop_forever(retry_first_connection=True)
