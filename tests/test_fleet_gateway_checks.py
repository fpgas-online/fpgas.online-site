"""Recovery power cycles a port only after the gateway's own records (its switch poller's port records and its DHCP
server's lease records, which only the gateway publishes) show that the port restarted."""

import datetime
import json

import pytest
from django.utils import timezone
from fleet.models import GatewayRecord, Machine, SitePowerCycle
from snmp_switch import views as poe

from fleet import consumer, recovery

pytestmark = pytest.mark.django_db

KEPT = {"result": "fail", "mode": "auto", "board0": "acorn cle-215+ fail",
        "board0_tests": "pcie=pass pcie-bar0=pass power-cycle=fail flash=pass"}


@pytest.fixture()
def cycled(monkeypatch, settings, tmp_path):
    settings.FLEET_NO_POWER_CYCLE_FILE = str(tmp_path / "absent")
    done = []
    monkeypatch.setattr(poe, "cycle_port", lambda *port: done.append(port) or ["off", "on"])
    monkeypatch.setattr(recovery, "_next_try", 0)
    return done


def record(kind, port, minutes, **doc):
    return GatewayRecord.objects.create(site="welland", kind=kind, switch=2, port=port, hostname=f"pi-sw2-p{port}",
                                        at=timezone.now() - datetime.timedelta(minutes=minutes), doc=doc)


def started(port, minutes=3, acked=True):
    """The gateway saw switch 2's `port` come up that many minutes ago, and (`acked`) its Pi take an address."""
    record("port", port, minutes, link="up")
    if acked:
        record("lease", port, minutes - 0.1, event="add", acked_at=timezone.now().isoformat())


def send(serial, kind, doc):
    return consumer.dispatch(f"fpgas/welland/pi/{serial}/{kind}", json.dumps(doc).encode())


def pi(serial, hostname, boot_id="z1", uptime=30):
    """A Pi's registration and its first status beat, through the consumer."""
    send(serial, "registration", {"schema": 1, "machine": {"serial": serial},
                                  "connection": {"site": "welland", "hostname": hostname}})
    send(serial, "status", {"online": True, "boot_id": boot_id, "uptime_s": uptime})
    return Machine.objects.filter(serial=serial).first()


def check(serial, detail=KEPT, boot_id="z1"):
    assert send(serial, "event", {"stage": "fpga-verified", "boot_id": boot_id, "ts": timezone.now().isoformat(),
                                  "detail": detail}) == "event"


# --- recovery --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("gateway, power_cycled", [
    ("started", True),
    ("bounced", True),
    ("nothing", False),
    ("link down only", False),
    ("link up, no address", False),
    ("started 19 min ago", True),  # a check 15 min after a start whose network boot took 4 min
    ("started 21 min ago", False),
    ("address before the link-up record, and again after", True),
    ("address only before the link-up record", False),
    ("another port started", False),
])
def test_recovery_power_cycles_a_port_only_when_the_gateway_saw_it_start_in_the_window(cycled, gateway, power_cycled):
    if gateway == "started":
        started(42)
    elif gateway == "bounced":
        record("port", 42, 3, link="bounced")
        record("lease", 42, 2.9, event="add", acked_at=timezone.now().isoformat())
    elif gateway == "link down only":
        record("port", 42, 3, link="down")
        record("lease", 42, 2.9, event="add", acked_at=timezone.now().isoformat())
    elif gateway == "link up, no address":
        started(42, acked=False)
    elif gateway == "started 19 min ago":
        started(42, minutes=19)
    elif gateway == "started 21 min ago":
        started(42, minutes=21)
    elif gateway.startswith("address"):  # the poller's record of the link-up came after the Pi's first ACK
        record("lease", 42, 3.05, event="add", acked_at=timezone.now().isoformat())
        record("port", 42, 3, link="up")
        if gateway.endswith("and again after"):
            record("lease", 42, 2.5, event="add", acked_at=timezone.now().isoformat())
    elif gateway == "another port started":
        started(43)
    pi("a1", "pi-sw2-p42")
    check("a1")
    assert cycled == ([(2, 42, recovery.WHY)] if power_cycled else [])


def test_recovery_power_cycles_a_port_at_most_once_in_the_window_whatever_the_machine(cycled):
    started(42)
    for serial in ("a1", "a2", "a3"):
        pi(serial, "pi-sw2-p42")
        Machine.objects.filter(serial=serial).update(online=False)  # gone before the next, so its name is free
        check(serial)
    assert cycled == [(2, 42, recovery.WHY)]
    assert SitePowerCycle.objects.count() == 1


def test_a_power_cycle_the_switch_did_not_take_does_not_use_the_window(cycled, monkeypatch):
    from snmp_switch.switches import PoeRequestError

    def refused(*port):
        raise PoeRequestError("no answer")

    started(42)
    monkeypatch.setattr(poe, "cycle_port", refused)
    pi("a1", "pi-sw2-p42")
    check("a1")
    assert list(SitePowerCycle.objects.values_list("result", flat=True)) == [SitePowerCycle.NOT_SENT]
    monkeypatch.setattr(poe, "cycle_port", lambda *port: cycled.append(port) or ["off", "on"])
    Machine.objects.filter(serial="a1").update(online=False)
    pi("a2", "pi-sw2-p42")
    check("a2")
    assert cycled == [(2, 42, recovery.WHY)]


@pytest.mark.parametrize("result", [SitePowerCycle.STARTED, SitePowerCycle.FAILED, SitePowerCycle.DONE])
def test_a_site_power_cycle_that_may_have_cut_the_power_keeps_the_next_away_for_the_window(cycled, result):
    """One the switch did not confirm may have cut the power all the same: the next attempt waits for a boot check
    after the window (recovery.RESTART_SEEN_WITHIN), as a confirmed one does."""
    started(42)
    pi("a1", "pi-sw2-p42")
    check("a1")
    SitePowerCycle.objects.update(result=result)
    Machine.objects.filter(serial="a1").update(online=False)
    pi("a2", "pi-sw2-p42")
    check("a2")
    assert cycled == [(2, 42, recovery.WHY)]
