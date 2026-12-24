import asyncio
import json

import pytest
from channels.layers import get_channel_layer
from channels.routing import URLRouter
from channels.testing import WebsocketCommunicator
from django.test import Client
from pistat.routing import websocket_urlpatterns


def test_ws_route_accepts_hyphenated_hostnames():
    router = URLRouter(websocket_urlpatterns)
    assert router.routes[0].pattern.match("ws/pistat/pi-sw1-p6/") is not None
    assert router.routes[0].pattern.match("ws/pistat/pi6/") is not None


@pytest.mark.django_db
@pytest.mark.parametrize("host", ["fpgas.online", "tinytapeout.fpgas.online"])
def test_nothing_on_the_web_posts_a_line_as_a_pi(host):
    """Issue #189: /pistat/stat/<name>/<status>/ put anyone's line into any board's status log."""
    c = Client(HTTP_HOST=host)
    assert c.post("/pistat/stat/pi-sw1-p6/cam/").status_code == 404
    assert c.get("/pistat/stat/pi-sw1-p6/ssh/").status_code == 404


@pytest.mark.django_db(transaction=True)
def test_a_visitors_line_says_so_and_carries_no_status_and_a_boot_stage_does():
    async def run():
        socket = WebsocketCommunicator(URLRouter(websocket_urlpatterns), "/ws/pistat/pi-sw2-p9/")
        assert (await socket.connect())[0]
        await socket.send_to(text_data=json.dumps({"message": "piview: ssh-up\npiview: x", "status": "ssh-up"}))
        assert json.loads(await socket.receive_from(timeout=1)) == {"message": "visitor: piview: ssh-up piview: x"}
        await socket.send_to(text_data=json.dumps({"message": "x" * 1000}))
        assert json.loads(await socket.receive_from(timeout=1)) == {"message": "visitor: " + "x" * 200}
        await socket.send_to(text_data='{"message": "half \\ud800"}')  # no channel layer can carry it (#236)
        assert json.loads(await socket.receive_from(timeout=1)) == {"message": "visitor: half \ufffd"}
        for odd in ("[" * 100_000, "not json", "[]", "{}", '{"message": {"a": 1}}', '{"message": "  "}'):
            await socket.send_to(text_data=odd)
        assert await socket.receive_nothing(timeout=0.2)
        stage = {"message": "piview: ssh-up", "status": "ssh-up"}
        await get_channel_layer().group_send("pistat_pi-sw2-p9", {"type": "stat.message", **stage})
        assert json.loads(await socket.receive_from(timeout=1)) == stage
        # a gateway's lease record carries why the lease went (site issue 284); a visitor's line never does
        lease = {"message": "dhcp: released 10.2.9.2 aa:bb (power-cycle)", "status": "lease", "cause": "power-cycle"}
        await get_channel_layer().group_send("pistat_pi-sw2-p9", {"type": "stat.message", **lease})
        assert json.loads(await socket.receive_from(timeout=1)) == lease
        await socket.send_to(text_data=json.dumps({"message": "x", "status": "lease", "cause": "power-cycle"}))
        assert json.loads(await socket.receive_from(timeout=1)) == {"message": "visitor: x"}
        # an offline carries when the Pi was last heard from (site issue 311); a visitor's line never does
        will = {"message": "piview: offline (connection-lost); last heard from at 01:02:03 UTC",
                "status": "offline (connection-lost)", "heard": "2026-12-24T01:02:03+00:00"}
        await get_channel_layer().group_send("pistat_pi-sw2-p9", {"type": "stat.message", **will})
        assert json.loads(await socket.receive_from(timeout=1)) == will
        await socket.send_to(text_data=json.dumps({"message": "y", "heard": "2026-12-24T01:02:03+00:00"}))
        assert json.loads(await socket.receive_from(timeout=1)) == {"message": "visitor: y"}
        await socket.disconnect()

    asyncio.run(run())


@pytest.mark.django_db(transaction=True)  # channels closes old DB connections as each event is handled
def test_switch_events_socket_forwards_a_record_and_ignores_the_browser():
    record = {"schema": 1, "switch": 2, "port": 9, "hostname": "pi-sw2-p9", "link": "down",
              "at": "2026-10-14T01:02:03+00:00"}

    async def run():
        socket = WebsocketCommunicator(URLRouter(websocket_urlpatterns), "/ws/switches/")
        connected, _ = await socket.connect()
        assert connected
        # what the browser sends is not relayed, to this socket or to the pistat groups
        await socket.send_to(text_data='{"message": "hello"}')
        assert await socket.receive_nothing(timeout=0.2)
        await get_channel_layer().group_send("switch_events", {"type": "switch.event", "record": record})
        assert json.loads(await socket.receive_from(timeout=1)) == record
        assert await socket.receive_nothing(timeout=0.2)
        await socket.disconnect()

    asyncio.run(run())
