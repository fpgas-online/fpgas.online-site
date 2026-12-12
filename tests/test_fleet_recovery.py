"""fleet.recovery: the site power cycles an Acorn's Pi once when its boot check says the FPGA did not restart (#204)."""

import json

import pytest
from django.test import Client
from fleet.models import BootEvent, Machine
from snmp_switch import views as poe

from fleet import consumer, recovery

from .fleet_pis import machine

WELLAND = "welland.fpgas.online"
KEPT = {"result": "fail", "mode": "auto", "board0": "acorn cle-215+ fail",
        "board0_tests": "pcie=pass pcie-bar0=pass power-cycle=fail flash=pass"}
PASSED = {"result": "pass", "mode": "auto", "board0": "acorn cle-215+ pass",
          "board0_tests": "pcie=pass pcie-bar0=pass power-cycle=pass flash=pass"}

pytestmark = pytest.mark.django_db


@pytest.fixture()
def cycled(monkeypatch):
    """The ports power cycled, with the switch left out."""
    done = []
    monkeypatch.setattr(poe, "cycle_port", lambda *port: done.append(port) or ["off", "on"])
    return done


def report(m, detail, boot_id="b2", retained=False):
    body = json.dumps({"stage": "fpga-verified", "boot_id": boot_id, "detail": detail}).encode()
    assert consumer.dispatch(f"fpgas/welland/pi/{m.serial}/event", body, retained=retained) == "event"


def boot(m, boot_id):
    Machine.objects.filter(pk=m.pk).update(last_boot_id=boot_id)


def test_the_pi_is_power_cycled_once_and_then_left_failed(cycled, caplog):
    m = machine("a1", "pi-sw2-p42")
    report(m, KEPT)
    assert cycled == [(2, 42, recovery.WHY)]
    boot(m, "b3")
    report(m, KEPT, "b3")  # the power cycle did not help
    boot(m, "b4")
    report(m, KEPT, "b4")  # nor did whatever came next
    assert len(cycled) == 1
    assert "again after a power cycle" in caplog.text


def test_a_check_that_passes_in_between_allows_the_next_one(cycled):
    m = machine("a1", "pi-sw2-p42")
    report(m, KEPT)
    boot(m, "b3")
    report(m, PASSED, "b3")
    boot(m, "b4")
    report(m, KEPT, "b4")
    assert len(cycled) == 2


def test_a_second_run_in_the_same_boot_does_not_cycle_again(cycled):
    m = machine("a1", "pi-sw2-p42")
    report(m, KEPT)
    report(m, KEPT)
    assert len(cycled) == 1


@pytest.mark.parametrize("detail", [
    PASSED,
    {**PASSED, "result": "fail", "board0": "acorn cle-215+ fail", "board0_tests": "pcie=pass flash=fail"},
    {**KEPT, "board0": "arty a7-35 fail"},  # only an Acorn has this test
    {**KEPT, "board0_tests": "pcie=pass not-power-cycle=fail"},
    {"result": "missing", "mode": "auto", "reason": "power-cycle=fail"},  # a sentence is not read
    {**KEPT, "board0_tests": ["power-cycle=fail"]},
    {**KEPT, "board0": 7},
])
def test_nothing_else_is_cured_by_a_power_cycle(cycled, detail):
    report(machine("a1", "pi-sw2-p42"), detail)
    assert cycled == []


def test_a_second_board_is_read_too(cycled):
    report(machine("a1", "pi-sw2-p42"), {"result": "fail", "board0": "fomu evt3 pass", "board0_tests": "usb=pass",
                                         "board1": KEPT["board0"], "board1_tests": KEPT["board0_tests"]})
    assert len(cycled) == 1


def test_a_replayed_report_and_one_of_an_earlier_boot_start_nothing(cycled):
    m = machine("a1", "pi-sw2-p42")
    report(m, KEPT, retained=True)
    BootEvent.objects.all().delete()
    report(m, KEPT, "b1")
    report(m, KEPT, "")
    assert cycled == []


def test_a_flat_sites_pi_is_named_by_port_alone(cycled):
    report(machine("a1", "pi9.example"), KEPT)
    assert cycled == [(None, 9, recovery.WHY)]


@pytest.mark.parametrize("hostname", ["", "somewhere", "pi-sw0-p3", "pi-sw2-p42x"])
def test_a_name_that_is_no_port_is_said_and_cycles_nothing(cycled, hostname, caplog):
    report(machine("a1", hostname), KEPT)
    assert cycled == [] and "names no switch port" in caplog.text


def test_a_power_cycle_the_switch_refuses_is_recorded_and_the_consumer_goes_on(monkeypatch):
    def refuse(*port):
        raise RuntimeError("the switch did not answer")

    monkeypatch.setattr(poe, "cycle_port", refuse)
    m = machine("a1", "pi-sw2-p42")
    report(m, KEPT)
    assert recovery.last_power_cycle(m).detail == {"why": recovery.WHY, "result": "failed: the switch did not answer"}


def test_the_hosts_page_says_what_the_site_did(cycled, settings):
    settings.DOMAIN_NAME = WELLAND
    m = machine("a1", "pi-sw2-p42")
    client = Client(HTTP_HOST=WELLAND)
    assert "site-power-cycle" not in client.get("/fleet/a1/").content.decode()
    report(m, KEPT)
    boot(m, "b3")
    html = client.get("/fleet/a1/").content.decode()
    assert 'id="site-power-cycle"' in html and recovery.WHY.replace("'", "&#x27;") in html and "Result: done." in html
