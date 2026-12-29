"""Long-running MQTT consumer: subscribes the Pis' topics (fpgas/+/pi/+/...) and
fpgas/+/gw/+ (the gateway's switch, DHCP and netboot records), with
FLEET_MQTT["port_prefix"] also the forms stamped with a port, and feeds every
message through fleet.consumer.dispatch. Run under systemd (Restart=always);
paho's loop_forever handles broker reconnects itself.

The broker keeps this client's session (its client id, no clean session):
what comes while it is away, at a restart of the site or of the broker, waits
for it. Without that the broker acknowledges a Pi's event and drops it, and
the Pi does not send it again: the result of a board's check would be lost.

The broker lets anonymous clients, the Pis, publish their Pi records and
nothing else; the consumer logs in, with FLEET_MQTT["username"] and
["password"], the gateway's services' login (fpgas.online-infra,
roles/mqtt_credentials). Its client id is FLEET_MQTT["client_id"], which each
gateway makes for itself (roles/site): a second client that connects with the
same id ends this one's connection and takes its session, so the id must not
be one anybody can read here (issue 258). Without all three the consumer does
not start."""

import logging

import paho.mqtt.client as mqtt
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from fleet import consumer, ports, recovery

log = logging.getLogger(__name__)

# (topic, QoS). QoS 1 waits at the broker while the consumer is away, in a queue of 1000 messages that drops what comes
# when it is full. So only what is rare and said once waits there. Not a status: every Pi sends one a minute, an old one
# would be taken for a sign of life, and the broker has each Pi's newest retained. Not the gateway's records: thousands
# of leases a day would push the check results out. A registration is retained too, but must come before the events that
# follow it: one of a machine that is not registered is dropped.
TOPICS = (("fpgas/+/pi/+/registration", 1), ("fpgas/+/pi/+/event", 1), ("fpgas/+/pi/+/status", 0), ("fpgas/+/gw/+", 0))
# The keys of FLEET_MQTT this command reads: fpgas.online-infra checks for "username" before it gives the site the broker
# login, so that a gateway never runs a consumer that would connect anonymously and be sent nothing (issue 258).
FLEET_MQTT_KEYS = ("host", "port", "username", "password", "client_id")
# What each of them is, for the message when one is missing
NEEDS = {
    "client_id": "a fixed one would let any client of the broker take this consumer's session",
    "username": "an anonymous client may only publish Pi records, and is sent nothing",
    "password": "an anonymous client may only publish Pi records, and is sent nothing",
}
# paho's own limit is 120 s between two tries to connect
RECONNECT_MAX_SECONDS = 10
# With the port the gateway's broker stamped (fleet.ports). Only a Pi that forges one sends the gateway's: it is refused,
# and logged. The broker keeps these subscriptions after the setting is turned off; fleet.consumer ignores them then.
STAMPED_TOPICS = tuple((f"port/+/{topic}", qos) for topic, qos in TOPICS)


def on_message(client, userdata, msg):
    """One message to fleet.consumer.dispatch, with its retain flag (a stored copy replayed at subscribe). A power
    cycle's switch work, and finishing one cut short, are the worker's (fleet.recovery.Worker); a worker that has
    stopped stops the consumer, loudly: systemd starts it again, and finish_interrupted() at its start sees to the
    ports."""
    if recovery.worker_died():
        raise SystemExit("the site's power cycle worker has stopped: the consumer stops too (see the log above)")
    if not recovery.worker_runs():
        try:
            recovery.finish_interrupted()
        except Exception:
            log.exception("finishing an interrupted power cycle failed")
    try:
        handled = consumer.dispatch(msg.topic, msg.payload, retained=bool(msg.retain))
        log.debug("%.100r -> %s", msg.topic, handled)
    except Exception:
        log.exception("dispatch failed for %.100r", msg.topic)


class Command(BaseCommand):
    help = "Consume fleet registration/status/event and gateway port/lease/netboot messages from MQTT"

    def handle(self, *args, **options):
        cfg = settings.FLEET_MQTT
        for key, why in NEEDS.items():
            if not cfg.get(key):
                raise CommandError(
                    f'FLEET_MQTT has no "{key}": the gateway writes it (fpgas.online-infra, roles/site and '
                    f"roles/mqtt_credentials, infra pull request 388); {why} (issue 258)"
                )
        recovery.finish_interrupted()
        recovery.start_worker()
        topics = TOPICS + STAMPED_TOPICS if ports.port_prefix_on() else TOPICS
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=cfg["client_id"], clean_session=False)
        client.username_pw_set(cfg["username"], cfg["password"])
        client.reconnect_delay_set(max_delay=RECONNECT_MAX_SECONDS)

        def on_connect(client, userdata, flags, reason_code, properties):
            if reason_code.is_failure:
                # a refused login does not get better by trying again: stop, and say so (systemd starts it again)
                raise CommandError(f"the broker at {cfg['host']}:{cfg['port']} refused the consumer: {reason_code}")
            log.info("connected to %(host)s:%(port)s", cfg)
            client.subscribe(list(topics))

        client.on_connect = on_connect
        client.on_message = on_message
        client.connect(cfg["host"], cfg["port"])
        client.loop_forever(retry_first_connection=True)
