# pistat - the sockets behind each board's status log and the switch dashboard
import json

from channels.generic.websocket import AsyncWebsocketConsumer

from fleet import sentjson

MAX_MESSAGE = 200  # characters of a visitor's line
MAX_HEARTBEAT = 2**31  # a page's heartbeat counter is echoed only below this (dcws.js, site issue 308)


class PiStatConsumer(AsyncWebsocketConsumer):

    async def connect(self):
        self.pi_name = self.scope["url_route"]["kwargs"]["pi_name"]
        self.group_name = f"pistat_{self.pi_name}"

        # Join group
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        # Leave group
        await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def receive(self, text_data=None, bytes_data=None):
        """What one visitor's page sends goes to every page open on the board, said to be a visitor's: one line, cut
        short, and never with a `status`, which is what the pages act on (dcws.js).

        A page's heartbeat, {"heartbeat": n}, is answered with the same n to that page only, and goes to nobody else:
        it is how the page tells that its socket still reaches the site (site issue 308). Nothing is kept for it. A
        message with a heartbeat is never a visitor's line, and a heartbeat that is not a whole number from 0 to
        MAX_HEARTBEAT gets no answer."""
        try:
            sent = sentjson.loads(text_data)
        except (TypeError, ValueError, RecursionError):
            return
        if not isinstance(sent, dict):
            return
        if "heartbeat" in sent:
            beat = sent["heartbeat"]
            if type(beat) is int and 0 <= beat < MAX_HEARTBEAT:
                await self.send(text_data=json.dumps({"heartbeat": beat}))
            return
        message = sent.get("message")
        if isinstance(message, str) and message.strip():
            await self.channel_layer.group_send(
                self.group_name,
                {"type": "stat.message", "message": f"visitor: {' '.join(message.split())[:MAX_MESSAGE]}"})

    async def stat_message(self, event):
        """A line for the board's status log; `status` is the boot stage it reports, when it is one, `cause` why a
        lease was released, on a gateway's lease record (fleet.consumer), and `power` what happened to the port's
        power, on fpgas.online-poe's power cycle lines ({"event": "off" | "on" | "on-failed", "at", ...}: poe's
        README, "What a board page can state of a power cycle"), and `heard`, on an offline, when the Pi last spoke
        (ISO 8601, fleet.consumer._bridge)."""
        await self.send(text_data=json.dumps(
            {key: event[key] for key in ("message", "status", "cause", "power", "heard") if key in event}))


# The channel group the switch dashboard's sockets join; fleet.consumer sends each switch port's link change to it
# as {"type": "switch.event", "record": <the gw/port record>}.
SWITCH_EVENTS_GROUP = "switch_events"


class SwitchEventConsumer(AsyncWebsocketConsumer):
    """ws/switches/: the switch dashboard's push of link changes. One way only: it forwards what the gateway
    published and ignores whatever the browser sends (unlike PiStatConsumer, which relays a client's text to its
    group)."""

    async def connect(self):
        await self.channel_layer.group_add(SWITCH_EVENTS_GROUP, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        await self.channel_layer.group_discard(SWITCH_EVENTS_GROUP, self.channel_name)

    async def receive(self, text_data=None, bytes_data=None):
        pass

    async def switch_event(self, event):
        await self.send(text_data=json.dumps(event["record"]))
