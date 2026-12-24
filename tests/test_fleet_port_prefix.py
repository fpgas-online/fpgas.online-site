"""Messages stamped with the switch port they came from (fleet.ports): the gateway's listener for a port puts
`port/<port>/` before every topic its Pi publishes, so the stamp is the one thing a Pi cannot choose. A machine is a row
per (stamp, serial). Messages go through consumer.dispatch, and what the /fpgas/ pages offer is read through
pibfpgas.pis.offered_pi.

Carried over from the first version (fpgas.online-site PR 53). tests/test_fleet_port_attack.py compares whole sites."""

import datetime
import json
import logging
from types import SimpleNamespace

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone
from fleet.models import BootEvent, GatewayRecord, Machine
from management.views import index
from pibfpgas.pis import offered_pi
from pibfpgas.poe import registered_on, registered_ports

from fleet import consumer, ports, services
from management import network
from tests import awkward_fleet

SITE = "fpgas/welland/pi/"
A, B, C = "pi-sw2-p46", "pi-sw2-p47", "pi-sw2-p48"


def switch(settings, on):
    settings.FLEET_MQTT = {**settings.FLEET_MQTT, "port_prefix": on}


@pytest.fixture(autouse=True)
def prefix_on(settings):
    switch(settings, True)


def publish(topic, doc, port=None, **kwargs):
    """Publish one message as the broker would deliver it, stamped with the port the Pi is on when `port` is given.
    Returns what dispatch did."""
    return consumer.dispatch(topic if port is None else f"port/{port}/{topic}", json.dumps(doc).encode(), **kwargs)


def send(serial, kind, doc, port=None, **kwargs):
    return publish(f"{SITE}{serial}/{kind}", doc, port, **kwargs)


def register(serial, hostname, port=None, **machine):
    return send(serial, "registration", {"schema": 1, "machine": {"serial": serial, **machine},
                                         "connection": {"site": "welland", "hostname": hostname}}, port)


def beat(serial, port=None, boot_id="b1", online=True, **kwargs):
    return send(serial, "status", {"online": online, "boot_id": boot_id}, port, **kwargs)


def verified(serial, result, port=None, boot_id="b1", board=None):
    named = {"board0": f"{board} - {result}", "board0_identity_board": board} if board else {}
    return send(serial, "event", {"stage": "fpga-verified", "boot_id": boot_id, "detail": {"result": result, **named}},
                port)


def honest_board(serial, port, board="acorn", boot_id="b1"):
    """A Pi on `port` that registers, beats and passes its check, all through its own port's listener."""
    assert register(serial, port, port) == "registration"
    beat(serial, port, boot_id)
    verified(serial, "pass", port, boot_id, board)


def lease(port, mac, hostname=None, **more):
    """The gateway's own record of a DHCPACK on a port: it comes with no stamp."""
    _, switch_, number = port.replace("-sw", "-").replace("-p", "-").split("-")
    now = timezone.now().isoformat()
    return publish("fpgas/welland/gw/lease", {
        "schema": 1, "at": now, "event": "old", "family": 4, "address": "10.21.2.9", "mac": mac, "switch": int(switch_),
        "port": int(number), "hostname": hostname or port, "acked_at": now, **more})


def row(serial, port=""):
    return Machine.objects.get(serial=serial, verified_port=port)


def listed(port):
    pi = offered_pi(port)
    return pi.boards if pi else None


def stored():
    return [list(model.objects.order_by("pk").values()) for model in (Machine, BootEvent, GatewayRecord)]


# --- the setting ------------------------------------------------------------------------------------------------------

@pytest.mark.django_db
def test_with_the_setting_off_a_stamped_topic_is_foreign(settings, caplog):
    """Today's open broker lets any Pi publish a stamped topic itself."""
    switch(settings, False)
    assert register("serial-a", A) == "registration"
    beat("serial-a")
    verified("serial-a", "pass", board="acorn")
    before = stored()
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        assert register("serial-a", A, A) == "ignored"
        assert register("serial-x", B, B) == "ignored"
        assert beat("serial-a", A, online=False) == "ignored"
        assert verified("serial-a", "fail", A) == "ignored"
        assert consumer.dispatch("port/not a port/" + SITE + "s/status", b"{}") == "ignored"
        assert publish("fpgas/welland/gw/lease", {}, A) == "ignored"
    assert stored() == before and not caplog.records
    assert listed(A) == "Acorn"


def test_the_setting_defaults_to_off():
    from pib import settings as module
    assert module.FLEET_MQTT["port_prefix"] is False


def test_a_site_whose_own_settings_do_not_name_it_has_it_off(settings):
    settings.FLEET_MQTT = {"host": "10.21.0.1", "port": 1883}  # as the gateway's local_settings.py says it
    assert ports.port_prefix_on() is False


@pytest.mark.parametrize("value", ["False", "on", 1, None])
def test_the_setting_is_true_or_false(settings, value):
    switch(settings, value)
    with pytest.raises(ImproperlyConfigured):
        ports.port_prefix_on()


PLAIN = [("fpgas/+/pi/+/registration", 1), ("fpgas/+/pi/+/event", 1), ("fpgas/+/pi/+/status", 0), ("fpgas/+/gw/+", 0)]


@pytest.mark.parametrize("on, topics", [(False, PLAIN), (True, PLAIN + [(f"port/+/{topic}", qos) for topic, qos in PLAIN])])
def test_the_command_subscribes_to_the_stamped_form_only_when_on(monkeypatch, settings, on, topics):
    import paho.mqtt.client as mqtt
    from fleet.management.commands import fleet_consumer
    subscribed = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def reconnect_delay_set(self, **kwargs):
            pass

        def username_pw_set(self, username, password):
            pass

        def subscribe(self, topics):
            subscribed.extend(topics)

        def connect(self, host, port):
            pass

        def loop_forever(self, retry_first_connection):
            self.on_connect(self, None, None, mqtt.ReasonCode(mqtt.PacketTypes.CONNACK, identifier=0), None)

    # the gateway's login and client id, without which the consumer does not start (issue 258)
    settings.FLEET_MQTT = {**settings.FLEET_MQTT, "username": "fpgas-gateway", "password": "the-gateways-own",
                           "client_id": "fpgas-site-this-gateways-own"}
    switch(settings, on)
    monkeypatch.setattr(fleet_consumer.mqtt, "Client", FakeClient)
    monkeypatch.setattr(fleet_consumer.recovery, "finish_interrupted", lambda: None)
    fleet_consumer.Command().handle()
    assert subscribed == topics


@pytest.mark.django_db
def test_turned_off_again_the_stamped_rows_hide_no_board(settings):
    """The broker is put back as it was: the Pis' messages have no stamp again, and the rows of the time with stamps
    are there, newer and older than them."""
    register("serial-a", A)
    beat("serial-a")
    verified("serial-a", "pass", board="acorn")
    honest_board("serial-a", A)
    honest_board("serial-b", A, board="arty")
    switch(settings, False)
    assert listed(A) == "Acorn"
    (machine,) = services.reporting_machines()
    assert services.newest_machines() == {A: row("serial-a")} and machine["machine"] == row("serial-a").pk
    stamped = set(Machine.objects.exclude(verified_port="").values_list("pk", flat=True))
    assert not stamped & (services.checked_in() | set(services.fpga_checks()) | set(services.fpga_states()))
    switch(settings, True)
    assert listed(A) == "Arty A7"


# --- stamped messages -------------------------------------------------------------------------------------------------

@pytest.mark.django_db
def test_an_honest_stamped_board_is_listed_and_remembers_its_port():
    honest_board("serial-a", A)
    assert listed(A) == "Acorn"
    assert row("serial-a", A).hostname == A


@pytest.mark.django_db
def test_the_payload_may_name_the_full_host_name_of_its_port():
    assert register("serial-a", A + ".welland.fpgas.online", A) == "registration"


@pytest.mark.django_db
@pytest.mark.parametrize("hostname", [A, "", 7, ["pi-sw2-p46"], {"a": 1}, B + "1", B + "-x", B + "\n", B.upper(),
                                      B + "." + "x" * 64, "laptop"])
def test_a_registration_naming_another_host_than_its_stamp_is_refused_and_logged(hostname, caplog):
    honest_board("serial-a", A)
    before = stored()
    with caplog.at_level(logging.WARNING):
        assert register("serial-b", hostname, B) == "refused"
    assert stored() == before and listed(A) == "Acorn"
    assert "serial-b" in caplog.text and B in caplog.text and len(caplog.records) == 1


@pytest.mark.django_db
def test_a_serial_claimed_from_another_port_is_a_row_of_its_own():
    """The reboot window: B registers A's serial before A's first beat. Nothing of A's changes."""
    assert register("serial-a", A, A, model="real") == "registration"
    assert register("serial-a", B, B, model="forged") == "registration"
    beat("serial-a", B)
    beat("serial-a", A, online=False)
    assert row("serial-a", A).online is False and row("serial-a", B).online is True
    real, forged = row("serial-a", A), row("serial-a", B)
    assert real.latest_snapshot.document["machine"]["model"] == "real"
    assert forged.latest_snapshot.document["machine"]["model"] == "forged"
    assert real.snapshots.count() == forged.snapshots.count() == 1
    honest_board("serial-a", A)
    assert listed(A) == "Acorn" and listed(B) is None


@pytest.mark.django_db
def test_forged_results_for_a_serial_go_to_the_forgers_own_row():
    honest_board("serial-a", A)
    verified("serial-a", "fail", B)            # B has no row for it: dropped
    beat("serial-a", B, online=False)
    assert Machine.objects.count() == 1 and not BootEvent.objects.filter(detail__result="fail").exists()
    register("serial-a", B, B)                 # now B has its own row for it
    beat("serial-a", B, online=False)
    verified("serial-a", "fail", B, board="netv2")
    assert listed(A) == "Acorn" and listed(B) is None
    assert row("serial-a", A).online is True
    assert not BootEvent.objects.filter(machine=row("serial-a", A), detail__result="fail").exists()


@pytest.mark.django_db
def test_the_whole_fleet_claimed_from_one_port_hides_nothing():
    honest_board("serial-a", A)
    honest_board("serial-b", B, board="arty")
    claimed = [f"serial-{n}" for n in range(30)] + ["serial-a", "serial-b"]
    for serial in claimed:
        assert register(serial, C, C) == "registration"
        beat(serial, C)
        verified(serial, "fail", C)
    assert Machine.objects.filter(verified_port=C).count() == len(claimed)
    assert set(Machine.objects.exclude(verified_port=C).values_list("serial", "verified_port")) == {
        ("serial-a", A), ("serial-b", B)}
    assert listed(A) == "Acorn" and listed(B) == "Arty A7"


@pytest.mark.django_db
@pytest.mark.parametrize("stamp", ["pi-sw2-p09", "pi-sw2", "tweed", "PI-SW2-P4", "pi-sw2-p4%20", "", " ", "pi7", "#", "+",
                                   "pi-sw2-p4.welland.fpgas.online", "pi-sw2-p4\n", "pi-sw2-p" + "9" * 5000])
def test_a_stamp_that_is_no_port_is_refused_and_logged(stamp, caplog):
    with caplog.at_level(logging.WARNING):
        assert register("serial-a", "pi-sw2-p4", stamp) == "refused"
    assert not Machine.objects.exists()
    (said,) = caplog.records
    assert "its stamp is no port of this site" in said.getMessage() and "\n" not in said.getMessage()


@pytest.mark.django_db
def test_a_stamp_is_held_to_the_sites_own_switches(monkeypatch):
    """The switches file has two switches: their access ports alone are ports of the site."""
    specs = [SimpleNamespace(index=i, access_ports=46, gateway_trunk_port=1, downstream_trunk_ports=(2,),
                             house_uplink_port=3) for i in (1, 2)]
    monkeypatch.setattr("snmp_switch.switches.configured_specs", lambda: specs)
    took = [p for p in ("pi-sw1-p1", "pi-sw1-p2", "pi-sw2-p3", "pi-sw2-p4", "pi-sw2-p46", "pi-sw2-p47", "pi-sw3-p4")
            if register("serial-a", p, p) == "registration"]
    assert took == ["pi-sw2-p4", "pi-sw2-p46"]


@pytest.mark.django_db
def test_stamped_topics_of_another_shape_are_foreign():
    for topic in ("port", "port/pi-sw2-p4/sensors/x", "port/not a port/sensors/x", f"port/pi-sw2-p4/{SITE}s/other",
                  f"port/pi-sw2-p4/extra/{SITE}s/event", f"port/{A}/port/{B}/{SITE}s/event", f"port/{A}", "port//",
                  f"ports/{A}/{SITE}s/event"):
        assert consumer.dispatch(topic, b"{}") == "ignored", topic


@pytest.mark.django_db
@pytest.mark.parametrize("kind", ["port", "lease", "netboot", "anything"])
def test_a_record_of_the_gateway_from_a_pis_port_is_refused_and_logged(kind, caplog):
    doc = {"schema": 1, "at": timezone.now().isoformat(), "hostname": A, "switch": 2, "port": 46, "link": "down",
           "event": "old", "family": 4, "address": "10.21.2.46", "mac": None, "file": "kernel8.img", "bytes": 1}
    if kind != "anything":
        assert publish(f"fpgas/welland/gw/{kind}", doc) == f"gw/{kind}"  # the same from the gateway is taken
        GatewayRecord.objects.all().delete()
    with caplog.at_level(logging.WARNING):
        assert publish(f"fpgas/welland/gw/{kind}", doc, A) == "refused"
    assert not GatewayRecord.objects.exists() and A in caplog.text and "refused" in caplog.text


DOC = {"schema": 1, "machine": {"serial": "serial-a"}, "connection": {"site": "welland", "hostname": A}}
DEEP = "[" * 40 + "]" * 40


@pytest.mark.django_db
@pytest.mark.parametrize("kind, payload", [
    *((kind, p) for kind in consumer.KINDS for p in (
        b"", b"{nope", b"[]", b"1", b"null", b'"x"', b"\xff\xfe", b"[" * 100_000, b'{"a": NaN}', b'{"a": 1e999}',
        b'{"a": ' + b"9" * 5000 + b"}", b'{"a": 9223372036854775808}', b'{"a": %s}' % DEEP.encode(),
        b'{"a": "' + b"x" * ports.MAX_BYTES + b'"}')),
    *(("registration", json.dumps(DOC | over).encode()) for over in (
        {"machine": None}, {"machine": []}, {"machine": "serial-a"}, {"machine": {}}, {"machine": {"serial": "serial-b"}},
        {"machine": {"serial": ["serial-a"]}}, {"connection": None}, {"connection": [A]}, {"connection": {}},
        {"connection": {"hostname": A}}, {"connection": {"hostname": A, "site": 7}},
        {"connection": {"hostname": A, "site": "x" * 33}}, {"connection": {"hostname": A, "site": "<b>"}})),
    *(("status", json.dumps(doc).encode()) for doc in (
        {}, {"online": "yes"}, {"online": None}, {"online": True, "boot_id": None}, {"online": True, "boot_id": ["b"]},
        {"online": True, "boot_id": "b" * 41}, {"online": True, "boot_id": "b\n"}, {"online": True, "uptime_s": -1},
        {"online": True, "uptime_s": "5"}, {"online": True, "uptime_s": 1.5}, {"online": True, "uptime_s": True},
        {"online": True, "uptime_s": 2 ** 31}, {"online": False, "reason": {"a": 1}},
        {"online": False, "reason": "x" * 101}, {"online": False, "reason": "a\nb"})),
    *(("event", json.dumps({"stage": "ssh-up", "boot_id": "b"} | over).encode()) for over in (
        {"stage": None}, {"stage": ""}, {"stage": 7}, {"stage": "x" * 65}, {"stage": "a\nb"}, {"boot_id": None},
        {"boot_id": 7}, {"detail": "x"}, {"detail": [1]}, {"ts": 7}, {"ts": "soon"}, {"ts": "2026-02-31T00:00:00Z"},
        {"ts": "2026-12-12T00:00:00"}, {"ts": "0001-01-01T00:00:00+14:00"}, {"ts": "9999-12-31T23:59:59Z"})),
])
def test_a_stamped_payload_that_is_not_what_it_should_be_is_refused_and_logged(kind, payload, caplog):
    honest_board("serial-a", A)
    before = stored()
    with caplog.at_level(logging.WARNING):
        assert consumer.dispatch(f"port/{A}/{SITE}serial-a/{kind}", payload) == "refused"
    assert stored() == before
    (said,) = caplog.records
    assert said.getMessage().startswith(f"'port/{A}/") and "refused: " in said.getMessage()
    assert "\n" not in said.getMessage() and len(said.getMessage()) < 400


@pytest.mark.django_db
def test_what_the_fleet_agent_sends_is_taken():
    """The messages of fpgas.online-setup-pi's fleet_agent.py and fleet_event.py, key for key."""
    now = timezone.now().isoformat()
    assert register("serial-a", A, A, macs={"eth0": "2c:cf:67:00:00:01"}, mem_total_kb=2000000) == "registration"
    for kind, doc in (("status", {"online": True, "boot_id": "8c1f0c2e-6b4d-4a3e-9f9b-0d5c1f2a3b4c", "uptime_s": 7,
                                  "fingerprint": "ab" * 32, "ts": now}),
                      ("status", {"online": False, "reason": "connection-lost"}),
                      ("status", {"online": False, "reason": "shutdown"}),
                      ("event", {"stage": "shutdown", "boot_id": "b", "ts": now, "detail": {}}),
                      ("event", {"stage": "ssh-up", "boot_id": "b", "ts": "1970-01-01T00:00:09+00:00", "detail": {}})):
        assert send("serial-a", kind, doc, A) == kind
    assert row("serial-a", A).last_uptime_s == 7 and row("serial-a", A).events.count() == 2


@pytest.mark.django_db
@pytest.mark.parametrize("serial", ["serial\nWARNING forged line", "x" * 33, "", "..", "a b", "<b>", "é", "a?b"])
def test_a_topic_cannot_name_an_odd_serial_or_forge_a_log_line(serial, caplog):
    with caplog.at_level(logging.DEBUG):
        assert beat(serial, A) == "refused"
        assert register(serial, A, A) == "refused"
        assert publish(f"fpgas/wel\nland/pi/{serial}/status", {"online": True}, A) == "refused"
    assert len(caplog.records) == 3 and all("\n" not in r.getMessage() for r in caplog.records)
    assert not Machine.objects.exists()


@pytest.mark.django_db
def test_status_before_registration_is_dropped_then_follows_it(caplog):
    assert beat("serial-a", A) == "status"
    assert f"'serial-a' of port {A} dropped" in caplog.text
    assert not Machine.objects.exists()
    honest_board("serial-a", A)
    assert listed(A) == "Acorn"


# --- messages with no stamp, until the last step ----------------------------------------------------------------------

@pytest.mark.django_db
def test_a_stamped_beat_for_an_unstamped_machine_goes_to_no_row():
    register("serial-a", A)
    assert beat("serial-a", A) == "status"
    assert verified("serial-a", "pass", A) == "event"
    assert row("serial-a").online is False and not BootEvent.objects.exists()


@pytest.mark.django_db
def test_a_stamped_registration_never_adopts_the_unstamped_row():
    register("serial-a", A)
    beat("serial-a")
    register("serial-a", A, A)
    assert row("serial-a").online is True and row("serial-a", A).online is False
    beat("serial-a", online=False)         # the old form touches only its own row
    beat("serial-a", A)
    assert row("serial-a").online is False and row("serial-a", A).online is True


@pytest.mark.django_db
def test_an_unstamped_forgery_cannot_displace_a_stamped_board():
    honest_board("serial-a", A)
    register("serial-x", A)                # any Pi, the old form: a newer machine on A's host name that beats and passes
    beat("serial-x")
    verified("serial-x", "pass", board="tt")
    register("serial-a", B)                # and A's own serial
    beat("serial-a", online=False)
    verified("serial-a", "fail", board="netv2")
    assert listed(A) == "Acorn" and listed(B) is None
    assert row("serial-a", A).online is True
    beat("serial-a", A, online=False)      # it restarts: the other still does not speak for the port
    assert listed(A) is None and services.newest_machines()[A] == row("serial-a", A)


@pytest.mark.django_db
def test_a_stamped_row_does_not_speak_for_or_hide_an_unstamped_board_on_another_port():
    """While the Pis register again one by one, some have no stamp yet."""
    register("serial-y", B)
    beat("serial-y")
    verified("serial-y", "pass", board="arty")
    honest_board("serial-y", C)            # C claims its serial
    assert listed(B) == "Arty A7" and listed(C) == "Acorn"
    assert set(ports.rows()) == {row("serial-y"), row("serial-y", C)}


@pytest.mark.django_db
@pytest.mark.parametrize("name", [A, A + ".welland.example"])
def test_once_stamped_on_its_own_port_the_unstamped_row_is_history(name):
    register("serial-a", name)
    register("serial-b", "pi-sw2-p460")    # a name that only begins the same
    for serial in ("serial-a", "serial-b"):
        register(serial, A, A)
    assert set(ports.rows()) == {row("serial-a", A), row("serial-b"), row("serial-b", A)}
    assert [(m.verified_port, m.replaced) for m in ports.places("serial-a")] == [("", True), (A, False)]


@pytest.mark.django_db
@pytest.mark.parametrize("on", [False, True])
def test_operation_without_any_stamp_is_unchanged(settings, on):
    switch(settings, on)
    assert register("serial-a", A) == "registration"
    assert beat("serial-a") == "status"
    assert verified("serial-a", "pass", board="acorn") == "event"
    assert listed(A) == "Acorn"
    register("serial-z", A)                # as today, the newest machine on a host name speaks for it
    beat("serial-z")
    verified("serial-z", "fail")
    assert listed(A) is None
    assert set(Machine.objects.values_list("verified_port", flat=True)) == {""}


# --- moves ------------------------------------------------------------------------------------------------------------

@pytest.mark.django_db
def test_a_board_that_moved_ports_is_listed_at_once_and_leaves_history():
    honest_board("serial-a", A)
    honest_board("serial-a", B, boot_id="b2")  # it boots on B while A's last will has not been heard yet
    assert listed(B) == "Acorn"
    assert row("serial-a", A).events.count() > 0
    beat("serial-a", A, online=False)          # A's row stops being listed when its beats stop, here by its last will
    assert listed(A) is None and listed(B) == "Acorn"


@pytest.mark.django_db
def test_a_newer_board_on_the_same_port_replaces_the_older_as_today():
    honest_board("serial-a", A)
    honest_board("serial-n", A, board="arty")
    assert listed(A) == "Arty A7"


# --- the gateway's leases ---------------------------------------------------------------------------------------------

MAC = "2c:cf:67:00:00:01"


@pytest.mark.django_db
def test_a_lease_is_of_the_row_on_the_port_the_gateway_names():
    """One MAC in three rows: the Pi on A, a Pi on B that claims serial and MAC, and the row from before the stamps."""
    for port in (None, A, B):
        register("serial-a", A if port is None else port, port, macs={"eth0": MAC})
    for port, its in ((A, A), (B, B)):
        assert lease(port, MAC.upper()) == "gw/lease"
        assert GatewayRecord.objects.last().machine == row("serial-a", its)
    lease(C, MAC)                              # on a port with no such row: nobody's
    lease(A, "02:00:00:00:00:99")              # another device on A
    assert [r.machine for r in GatewayRecord.objects.order_by("-pk")[:2]] == [None, None]
    lease(A, None)                             # no MAC: the port's own machine, as before
    assert GatewayRecord.objects.last().machine == row("serial-a", A)


@pytest.mark.django_db
def test_a_pi_that_takes_a_mac_does_not_move_a_machine_with_no_stamp_yet():
    register("serial-a", A, macs={"eth0": MAC})
    register("serial-b", B, B)
    lease(A, MAC)
    assert GatewayRecord.objects.last().machine == row("serial-a")
    lease(B, MAC)                              # the Pi on B uses A's MAC
    assert GatewayRecord.objects.last().machine is None
    register("serial-a", A, A, macs={"eth0": MAC})
    lease(B, MAC)
    assert GatewayRecord.objects.last().machine is None


@pytest.mark.django_db
def test_of_two_machines_with_one_mac_on_one_port_the_newest_has_the_lease():
    register("serial-a", A, A, macs={"eth0": MAC})
    register("serial-b", A, A, macs={"eth0": MAC})
    beat("serial-a", A)
    lease(A, MAC)
    assert GatewayRecord.objects.last().machine == row("serial-a", A)


# --- null in a registration: what the Pi could not read ----------------------------------------------------------------

def test_a_host_name_not_read_is_the_stamps_port_and_keeps_the_one_known(db):
    doc = {"machine": {"serial": "serial-a"}, "connection": {"site": None, "hostname": None}}
    assert send("serial-a", "registration", doc, port=A) == "registration"
    row = Machine.objects.get(serial="serial-a")
    assert (row.hostname, row.site, row.verified_port) == (A, "", A)
    assert register("serial-a", f"{A}.example.org", port=A) == "registration"
    assert send("serial-a", "registration", doc, port=A) == "registration"
    assert Machine.objects.get(serial="serial-a").hostname == f"{A}.example.org"


@pytest.mark.parametrize("serial", ["0", "0000000000000000"])
def test_a_pi_with_no_serial_is_refused_with_a_stamp_too(db, serial):
    assert send(serial, "registration", {"machine": {"serial": serial}, "connection": {"site": "s", "hostname": A}},
                port=A) == "refused"
    assert not Machine.objects.exists()


@pytest.mark.django_db
def test_half_a_surrogate_pair_is_replaced_in_a_stamped_message_as_in_any_other():
    usb = [{"product": "half \ud800", "\udc00": "\ud83d\ude00"}]
    for port in (A, None):
        assert send("serial-a", "registration", DOC | {"peripherals": {"usb": usb}}, port) == "registration"
        stored_usb = row("serial-a", port or "").latest_snapshot.document["peripherals"]["usb"]
        assert stored_usb == [{"product": "half \ufffd", "\ufffd": "\U0001f600"}]


@pytest.mark.django_db
@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("empty", [None, "", 0, False, [], {}])
def test_a_new_machine_with_an_empty_name_is_stored_with_none(empty, on, settings):
    switch(settings, on)
    assert send("serial-a", "registration", DOC | {"connection": {"site": empty, "hostname": empty}}) == "registration"
    assert (row("serial-a").site, row("serial-a").hostname) == ("", "")


# --- rules that only these tests guard (review of 12 December 2026) ----------------------------------------------------

def event(serial, port, detail, stage="fpga-verified", boot_id="b1"):
    return send(serial, "event", {"stage": stage, "boot_id": boot_id, "ts": "2026-12-12T08:00:00.123456+00:00",
                                  "detail": detail}, port)


@pytest.mark.django_db
def test_an_event_that_another_port_sent_first_is_not_taken_for_a_repeat():
    for port in (A, B):
        register("serial-a", port, port)
        for _ in range(2):  # the second is a repeat
            event("serial-a", port, {"result": "pass"})
    assert [m.events.count() for m in (row("serial-a", A), row("serial-a", B))] == [1, 1]


@pytest.mark.django_db
def test_turned_off_again_no_stamped_row_is_one_the_site_knows(settings):
    honest_board("serial-a", A)
    register("serial-b", B)
    assert set(ports.rows().values_list("serial", "verified_port")) == {("serial-a", A), ("serial-b", "")}
    assert registered_on(2, 46) and registered_ports(2) == {46, 47}
    switch(settings, False)
    assert set(ports.rows().values_list("serial", "verified_port")) == {("serial-b", "")}
    assert not registered_on(2, 46) and registered_ports(2) == {47}  # pibfpgas.poe


@pytest.mark.django_db
def test_the_network_and_the_newest_checks_are_of_the_rows_the_site_knows(settings):
    """Where a Pi has a record from before the stamps: one entry for it, not two. Off again: that record's."""
    for port in (None, A):
        register("serial-a", A, port)
        beat("serial-a", port)
        verified("serial-a", "pass", port, board="acorn")
        event("serial-a", port, awkward_fleet.network_state(0, "serial-a"), "network-state")
    old, new = row("serial-a").pk, row("serial-a", A).pk
    assert list(network.newest()) == [new] and [m.pk for m, _ in index._newest_checks()] == [new]
    switch(settings, False)
    assert list(network.newest()) == [old] and [m.pk for m, _ in index._newest_checks()] == [old]


@pytest.mark.django_db
def test_a_mac_two_rows_of_a_port_share_goes_to_the_pi_that_spoke_last_not_to_a_late_will():
    """match_machine gives a gateway record to the row of the port with the newest last_seen. A Pi taken off the port
    leaves its will, which comes after the next Pi on the port spoke: the will is not word from it (site issue 315)."""
    mac = "98:fe:54:13:e0:75"
    assert register("serial-a", A, A, macs={"eth0": mac}) == "registration"
    beat("serial-a", A, "b-a")
    assert register("serial-b", A, A, macs={"eth0": mac}) == "registration"
    beat("serial-b", A, "b-b")
    Machine.objects.filter(serial="serial-a").update(last_seen=timezone.now() - datetime.timedelta(seconds=100))
    Machine.objects.filter(serial="serial-b").update(last_seen=timezone.now() - datetime.timedelta(seconds=30))
    send("serial-a", "status", {"online": False, "reason": "connection-lost", "boot_id": "b-a"}, A)
    assert services.match_machine(mac, A).serial == "serial-b"
