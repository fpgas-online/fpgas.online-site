"""Long-running MQTT consumer: subscribes fpgas/+/pi/+/+ (the Pis) and
fpgas/+/gw/+ (the gateway's switch, DHCP and netboot records) and feeds every
message through fleet.consumer.dispatch. Run under systemd (Restart=always);
paho's loop_forever handles broker reconnects itself."""

import logging

import paho.mqtt.client as mqtt
from django.conf import settings
from django.core.management.base import BaseCommand

from fleet import consumer, recovery

log = logging.getLogger(__name__)

TOPICS = ("fpgas/+/pi/+/+", "fpgas/+/gw/+")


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
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)

        def on_connect(client, userdata, flags, reason_code, properties):
            log.info("connected to %(host)s:%(port)s", cfg)
            for topic in TOPICS:
                client.subscribe(topic, qos=1)

        client.on_connect = on_connect
        client.on_message = on_message
        client.connect(cfg["host"], cfg["port"])
        client.loop_forever(retry_first_connection=True)
