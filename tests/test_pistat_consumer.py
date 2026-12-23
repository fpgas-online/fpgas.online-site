"""pistat.consumers.PiStatConsumer: the socket behind a board page's status log (dcws.js), through a real
WebsocketCommunicator and the in-memory channel layer (conftest.py)."""

import asyncio
import json

import pytest
from channels.layers import get_channel_layer
from channels.testing import WebsocketCommunicator
from pistat.consumers import MAX_HEARTBEAT, PiStatConsumer

# channels closes old database connections as each event is handled, as tests/test_pistat_routing.py says: without
# this a connection an earlier test left open in the worker thread makes that check fail.
pytestmark = pytest.mark.django_db(transaction=True)

PI = "pi-sw2-p41"


def page():
    return WebsocketCommunicator(PiStatConsumer.as_asgi(), f"/ws/pistat/{PI}/")


def opened(communicator):
    communicator.scope["url_route"] = {"kwargs": {"pi_name": PI}}
    return communicator


async def two_pages():
    a, b = opened(page()), opened(page())
    assert (await a.connect())[0] and (await b.connect())[0]
    return a, b


def run(coroutine):
    return asyncio.run(coroutine)


def test_a_heartbeat_is_answered_to_its_page_only():
    async def go():
        a, b = await two_pages()
        await a.send_to(text_data=json.dumps({"heartbeat": 7}))
        assert json.loads(await a.receive_from(timeout=1)) == {"heartbeat": 7}
        assert await b.receive_nothing(timeout=0.2), "another page gets nothing"
        assert await a.receive_nothing(timeout=0.2), "one answer, nothing to the group"
        await a.disconnect()
        await b.disconnect()
    run(go())


@pytest.mark.parametrize("beat", [-1, MAX_HEARTBEAT, 10**40, 1.5, "7", True, None, [7], {"n": 7}])
def test_a_heartbeat_that_is_not_a_small_whole_number_gets_no_answer(beat):
    async def go():
        a, b = await two_pages()
        await a.send_to(text_data=json.dumps({"heartbeat": beat}))
        assert await a.receive_nothing(timeout=0.2)
        assert await b.receive_nothing(timeout=0.2), "and it is not a visitor's line either"
        await a.disconnect()
        await b.disconnect()
    run(go())


def test_the_largest_heartbeat_is_answered():
    async def go():
        a, b = await two_pages()
        await a.send_to(text_data=json.dumps({"heartbeat": MAX_HEARTBEAT - 1}))
        assert json.loads(await a.receive_from(timeout=1)) == {"heartbeat": MAX_HEARTBEAT - 1}
        await a.disconnect()
        await b.disconnect()
    run(go())


def test_a_message_with_a_heartbeat_is_a_heartbeat_only():
    async def go():
        a, b = await two_pages()
        await a.send_to(text_data=json.dumps({"heartbeat": 3, "message": "hello"}))
        assert json.loads(await a.receive_from(timeout=1)) == {"heartbeat": 3}
        assert await b.receive_nothing(timeout=0.2), "no visitor's line"
        await a.disconnect()
        await b.disconnect()
    run(go())


def test_a_visitors_line_still_goes_to_every_page():
    async def go():
        a, b = await two_pages()
        await a.send_to(text_data=json.dumps({"message": "pressed Reset"}))
        for p in (a, b):
            assert json.loads(await p.receive_from(timeout=1)) == {"message": "visitor: pressed Reset"}
        await a.disconnect()
        await b.disconnect()
    run(go())


@pytest.mark.parametrize("text", ["not json", "[1, 2]", "7", '"message"', "{}"])
def test_what_is_neither_a_line_nor_a_heartbeat_is_dropped(text):
    async def go():
        a, b = await two_pages()
        await a.send_to(text_data=text)
        assert await a.receive_nothing(timeout=0.2)
        assert await b.receive_nothing(timeout=0.2)
        await a.disconnect()
        await b.disconnect()
    run(go())


def test_a_power_cycle_line_reaches_the_page_with_what_happened_to_the_power():
    # fpgas.online-poe sends these to the board's group (snmp_switch.views.tell_board_page)
    off = {"event": "off", "at": 1798150156.2, "due": 1798150166.2}

    async def go():
        a = opened(page())
        assert (await a.connect())[0]
        await get_channel_layer().group_send(f"pistat_{PI}", {
            "type": "stat.message", "message": "snmp: set power off at 20:09:16 UTC; on due at 20:09:26 UTC",
            "power": off, "other": "not passed on"})
        got = json.loads(await a.receive_from(timeout=1))
        assert got == {"message": "snmp: set power off at 20:09:16 UTC; on due at 20:09:26 UTC", "power": off}
        await a.disconnect()
    run(go())
