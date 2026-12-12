"""fleet.recovery: the site power cycles an Acorn's Pi once when its boot check says the FPGA did not restart (#204)."""

import json

import pytest
from django.test import Client
from django.utils import timezone
from fleet.models import BootEvent, Machine
from pibfpgas.checks import poe_package_can_cycle_a_port
from snmp_switch import switches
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


def boots(m, *details):
    """Each detail as the report of one more boot of `m`."""
    for detail in details:
        m.boots = getattr(m, "boots", 2) + 1
        boot(m, f"b{m.boots}")
        report(m, detail, f"b{m.boots}")


def results(m):
    return [e.detail["result"] for e in m.events.filter(stage=recovery.STAGE).order_by("id")]


BROKEN = {"result": "error", "mode": "auto", "reason": "the check broke"}  # no board, no test
NOT_RUN = {**KEPT, "board0_tests": "pcie=fail"}


def test_the_pi_is_power_cycled_once_and_then_left_failed(cycled, caplog):
    m = machine("a1", "pi-sw2-p42")
    boots(m, KEPT)
    assert cycled == [(2, 42, recovery.WHY)] and results(m) == ["done"]
    assert "once already" not in caplog.text
    boots(m, KEPT)  # the power cycle did not help
    assert "has power cycled it once already" in caplog.text
    boots(m, BROKEN, KEPT, NOT_RUN, KEPT, {"result": "missing"}, KEPT)  # nothing here says the card restarted
    assert len(cycled) == 1


def test_only_a_pass_of_that_test_allows_the_next_one(cycled):
    m = machine("a1", "pi-sw2-p42")
    boots(m, KEPT, {**PASSED, "result": "fail", "board0_tests": "power-cycle=pass flash=fail"}, KEPT, KEPT)
    assert len(cycled) == 2


def test_a_pass_before_the_power_cycle_does_not_count(cycled):
    m = machine("a1", "pi-sw2-p42")
    boots(m, PASSED, KEPT, KEPT)
    assert len(cycled) == 1


def test_another_pi_has_its_own_record(cycled):
    first, second = machine("a1", "pi-sw2-p42"), machine("a2", "pi-sw2-p43")
    boots(first, KEPT)
    boots(second, KEPT)
    boots(first, PASSED)  # says nothing about the second
    boots(second, KEPT)
    assert [port for _, port, _ in cycled] == [42, 43]


def test_a_failed_attempt_does_not_use_up_the_one(monkeypatch, cycled, caplog):
    works = poe.cycle_port
    m = machine("a1", "pi-sw2-p42")

    def refuse(*port):
        raise RuntimeError("SNMP 192.0.2.1: no answer")

    monkeypatch.setattr(poe, "cycle_port", refuse)
    boots(m, KEPT)
    assert results(m) == ["failed"] and "SNMP 192.0.2.1: no answer" in caplog.text
    monkeypatch.setattr(poe, "cycle_port", works)
    boots(m, KEPT, KEPT)
    assert results(m) == ["failed", "done"] and len(cycled) == 1


def test_a_stop_in_the_middle_is_recorded_and_the_port_switched_on_at_the_next_start(monkeypatch, cycled):
    m = machine("a1", "pi-sw2-p42")

    def killed(*port):
        raise SystemExit

    monkeypatch.setattr(poe, "cycle_port", killed)
    body = json.dumps({"stage": "fpga-verified", "boot_id": "b2", "detail": KEPT}).encode()
    with pytest.raises(SystemExit):
        consumer.dispatch("fpgas/welland/pi/a1/event", body)
    assert results(m) == ["started"]
    sent, answers = [], [RuntimeError("no answer"), "on"]

    class Port:
        def set(self, on):
            sent.append(on)
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

    asked = []
    monkeypatch.setattr(switches, "requested_port", lambda body: asked.append(body))
    monkeypatch.setattr(switches, "open_port", lambda ref: Port())
    recovery.finish_interrupted()
    assert results(m) == ["started"]  # the port may still be off: the next start tries again
    recovery.finish_interrupted()
    assert results(m) == ["failed"] and sent == [True, True] and asked[0] == {"switch": 2, "port": 42}
    recovery.finish_interrupted()
    assert len(sent) == 2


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
    {"result": "fail", "last_board0": KEPT["board0"], "last_board0_tests": KEPT["board0_tests"]},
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


def test_only_the_checks_own_report_starts_one_or_counts_as_a_pass(cycled):
    m = machine("a1", "pi-sw2-p42")

    def other(detail):
        body = json.dumps({"stage": "fpga-test-finished", "boot_id": m.last_boot_id, "detail": detail}).encode()
        consumer.dispatch("fpgas/welland/pi/a1/event", body)

    other(KEPT)
    assert cycled == []
    report(m, KEPT)
    other(PASSED)
    report(m, KEPT)
    assert len(cycled) == 1


def test_a_pi_that_has_said_no_boot_id_is_not_power_cycled(cycled):
    report(machine("a1", "pi-sw2-p42", boot_id=""), KEPT, "")
    assert cycled == []


@pytest.mark.parametrize("hostname", ["", "somewhere", "pi9", "pi-sw0-p3", "pi-sw2-p42x"])
def test_a_name_that_is_no_switch_port_is_said_and_cycles_nothing(cycled, hostname, caplog):
    report(machine("a1", hostname), KEPT)
    assert cycled == [] and "no port of a switch" in caplog.text


@pytest.mark.parametrize("detail", [["power-cycle=fail"], "power-cycle=fail", None])
def test_an_earlier_report_that_is_no_object_is_no_pass(cycled, detail):
    m = machine("a1", "pi-sw2-p42")
    boots(m, KEPT)
    BootEvent.objects.create(machine=m, boot_id="x", stage="fpga-verified", detail=detail or {}, ts=timezone.now())
    boots(m, KEPT)
    assert len(cycled) == 1


def test_the_site_refuses_to_run_beside_a_poe_package_without_cycle_port(monkeypatch):
    from django.core.checks import registry

    assert poe_package_can_cycle_a_port in registry.registry.get_checks()
    assert poe_package_can_cycle_a_port(None) == []
    monkeypatch.delattr(poe, "cycle_port")
    assert [e.id for e in poe_package_can_cycle_a_port(None)] == ["pibfpgas.E002"]


@pytest.mark.parametrize("result, words", [
    ("done", "The site power cycled this Pi at "),
    ("started", "The site began to power cycle this Pi at "),
    ("failed", "The site tried to power cycle this Pi at "),
])
def test_the_hosts_page_says_what_the_site_did(settings, result, words):
    settings.DOMAIN_NAME = WELLAND
    m = machine("a1", "pi-sw2-p42")
    client = Client(HTTP_HOST=WELLAND)
    assert "site-power-cycle" not in client.get("/fleet/a1/").content.decode()
    assert client.get("/fleet/a1/machine.json").json()["machine"]["site_power_cycle"] is None
    for one in ("failed", result):  # the newest counts
        BootEvent.objects.create(machine=m, boot_id="b1", stage=recovery.STAGE, ts=timezone.now(),
                                 detail={"why": recovery.WHY, "result": one, "hostname": "pi-sw2-p42"})
    html = client.get("/fleet/a1/").content.decode()
    said = html[html.index('<p id="site-power-cycle">'):].split("</p>")[0]
    assert words in said and recovery.WHY.replace("'", "&#x27;") in said
    assert ("could not" in said) == (result == "failed")
    sent = client.get("/fleet/a1/machine.json").json()["machine"]["site_power_cycle"]
    assert (sent["result"], sent["reason"]) == (result, recovery.WHY)
