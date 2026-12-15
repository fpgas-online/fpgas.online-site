"""Long-running MQTT consumer: subscribes the Pis' topics (fpgas/+/pi/+/...) and
fpgas/+/gw/+ (the gateway's switch, DHCP and netboot records) and feeds every
message through fleet.consumer.dispatch. Run under systemd (Restart=always);
paho's loop_forever handles broker reconnects itself.

The broker keeps this client's session (its client id, no clean session):
what comes while it is away, at a restart of the site or of the broker, waits
for it. Without that the broker acknowledges a Pi's event and drops it, and
the Pi does not send it again: the result of a board's check would be lost.

The client id is FLEET_MQTT["client_id"], which each gateway makes for itself
(fpgas.online-infra, roles/site). A second client that connects with the same
id ends this one's connection and takes its session, so the id must not be one
anybody can read here (issue 258): without one the consumer does not start."""

import logging

import paho.mqtt.client as mqtt
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from fleet import consumer, recovery

log = logging.getLogger(__name__)

# (topic, QoS). QoS 1 waits at the broker while the consumer is away, in a queue of 1000 messages that drops what comes
# when it is full. So only what is rare and said once waits there. Not a status: every Pi sends one a minute, an old one
# would be taken for a sign of life, and the broker has each Pi's newest retained. Not the gateway's records: thousands
# of leases a day would push the check results out. A registration is retained too, but must come before the events that
# follow it: one of a machine that is not registered is dropped.
TOPICS = (("fpgas/+/pi/+/registration", 1), ("fpgas/+/pi/+/event", 1), ("fpgas/+/pi/+/status", 0), ("fpgas/+/gw/+", 0))
# paho's own limit is 120 s between two tries to connect
RECONNECT_MAX_SECONDS = 10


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
        client_id = cfg.get("client_id")
        if not client_id:
            raise CommandError(
                'FLEET_MQTT has no "client_id": the gateway makes one for the site (fpgas.online-infra, roles/site); '
                "a fixed one would let any client of the broker take this consumer's session (issue 258)"
            )
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, clean_session=False)
        client.reconnect_delay_set(max_delay=RECONNECT_MAX_SECONDS)

        def on_connect(client, userdata, flags, reason_code, properties):
            log.info("connected to %(host)s:%(port)s", cfg)
            client.subscribe(list(TOPICS))

        client.on_connect = on_connect
        client.on_message = on_message
        client.connect(cfg["host"], cfg["port"])
        client.loop_forever(retry_first_connection=True)
