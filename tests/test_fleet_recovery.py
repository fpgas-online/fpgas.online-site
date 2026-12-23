"""fleet.recovery: the site power cycles an Acorn's Pi once when its boot check says the FPGA did not restart (#204)."""

import datetime
import json
import re

import pytest
from django.core.management import call_command
from django.test import Client
from django.utils import timezone
from fleet.management.commands import fleet_consumer
from fleet.models import BoardHold, BootEvent, GatewayRecord, Machine, SitePowerCycle
from pibfpgas.checks import poe_package_can_cycle_a_port
from snmp_switch import switches
from snmp_switch import views as poe

from fleet import consumer, recovery

from .fleet_pis import machine as registered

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
    monkeypatch.setattr(recovery, "_next_try", 0)
    return done


def machine(serial, hostname="", boot_id="b2"):
    """A Pi that has just started, as the gateway saw it: its port came up and it took an address."""
    m = registered(serial, hostname, boot_id)
    started(m, 3)
    gateway_start(m)
    return m


def gateway_start(m, minutes=3):
    """The gateway's records of `m`'s start that many minutes ago: its switch port came up, then the Pi took an
    address (services.port_restarted)."""
    found = re.fullmatch(r"pi-sw([0-9]+)-p([0-9]+)", m.hostname.split(".")[0])
    if found is None:
        return
    where = int(found[1]), int(found[2])
    at = timezone.now() - datetime.timedelta(minutes=minutes)
    common = {"site": "welland", "switch": where[0], "port": where[1], "hostname": m.hostname.split(".")[0]}
    GatewayRecord.objects.create(kind="port", at=at, doc={"link": "up"}, **common)
    GatewayRecord.objects.create(kind="lease", at=at + datetime.timedelta(seconds=7), mac="2c:cf:67:00:00:01",
                                 doc={"event": "add", "acked_at": at.isoformat()}, **common)


def started(m, minutes):
    """`m` started that many minutes ago (None: not known)."""
    m.booted_at = None if minutes is None else timezone.now() - datetime.timedelta(minutes=minutes)
    m.save(update_fields=["booted_at"])


def report(m, detail, boot_id="b2", retained=False, ago=0):
    ts = (timezone.now() - datetime.timedelta(seconds=ago)).isoformat()
    body = json.dumps({"stage": "fpga-verified", "boot_id": boot_id, "ts": ts, "detail": detail}).encode()
    assert consumer.dispatch(f"fpgas/welland/pi/{m.serial}/event", body, retained=retained) == "event"


def boot(m, boot_id):
    Machine.objects.filter(pk=m.pk).update(last_boot_id=boot_id)


def boots(m, *details):
    """Each detail as the report of one more boot of `m`, each in a window of its own: the site's earlier power
    cycles are moved back past RESTART_SEEN_WITHIN, as the boots of a Pi are minutes apart."""
    for detail in details:
        SitePowerCycle.objects.filter(machine__isnull=False).update(
            at=timezone.now() - recovery.RESTART_SEEN_WITHIN - datetime.timedelta(minutes=1))
        m.boots = getattr(m, "boots", 2) + 1
        boot(m, f"b{m.boots}")
        report(m, detail, f"b{m.boots}")


def results(m):
    return [record.result for record in m.site_power_cycles.order_by("id")]


BROKEN = {"result": "error", "mode": "auto", "reason": "the check broke"}  # no board, no test
NOT_RUN = {**KEPT, "board0_tests": "pcie=fail"}


def test_the_pi_is_power_cycled_once_and_then_left_failed(cycled, caplog):
    m = machine("a1", "pi-sw2-p42")
    boots(m, KEPT)
    assert cycled == [(2, 42, recovery.WHY)] and results(m) == ["done"]
    assert "what it can about it already" not in caplog.text
    boots(m, KEPT)  # the power cycle did not help
    assert "has done what it can about it already" in caplog.text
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


def fails(monkeypatch, error):
    asked = []

    def cycle_port(*port):
        asked.append(port)
        raise error

    monkeypatch.setattr(poe, "cycle_port", cycle_port)
    return asked


@pytest.mark.parametrize("error", [
    poe.CycleHeld("port 42", 30), switches.PoeConfigError("no switch settings"), switches.PoeNotABoardPort("a trunk"),
    switches.PoeRequestError("no switch 9"),
])
def test_an_attempt_that_sent_nothing_does_not_count(monkeypatch, cycled, caplog, error):
    works = poe.cycle_port
    m = machine("a1", "pi-sw2-p42")
    fails(monkeypatch, error)
    boots(m, *[KEPT] * 4)
    assert results(m) == ["not-sent"] * 4 and "nothing was sent" in caplog.text
    recovery.finish_interrupted()  # and leaves nothing to finish
    monkeypatch.setattr(poe, "cycle_port", works)
    boots(m, KEPT, KEPT)
    assert results(m)[4:] == ["done"] and len(cycled) == 1


def test_attempts_that_the_switch_does_not_confirm_have_an_end(monkeypatch, cycled, caplog):
    """The switch may have cut the power and only its answer gone missing: that must not go on for ever."""
    m = machine("a1", "pi-sw2-p42")
    asked = fails(monkeypatch, poe.CycleFailed("no answer"))
    boots(m, *[KEPT] * 6)
    assert results(m) == ["started"] * 3 and len(asked) == 3 and "no answer" in caplog.text
    boots(m, PASSED, KEPT)  # the card restarted: what went before is over
    assert len(asked) == 4


def test_the_port_of_a_failed_one_is_switched_on_once_the_switch_answers(monkeypatch, cycled):
    first, second = machine("a1", "pi-sw2-p42"), machine("a2", "pi-sw2-p43")
    fails(monkeypatch, poe.CycleFailed("the switch did not confirm switching it back on"))
    boots(first, KEPT)
    boots(second, KEPT)
    port = Port(RuntimeError("no answer"), "on")  # the first one's trouble does not keep the second waiting
    monkeypatch.setattr(switches, "requested_port", port.asked.append)
    monkeypatch.setattr(switches, "open_port", lambda ref: port)
    recovery.finish_interrupted()
    assert results(first) == ["started"] and results(second) == ["failed"]
    assert port.asked == [{"switch": 2, "port": 42}, {"switch": 2, "port": 43}] and port.sent == [True, True]


class Port:
    """A switch port that gives `answers` in turn."""

    def __init__(self, *answers):
        self.answers, self.sent, self.asked = list(answers), [], []

    def set(self, on):
        self.sent.append(on)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture()
def cut_short(monkeypatch, cycled):
    """A Pi whose power cycle a stop of the consumer cut short, and a way to say what its port answers next."""
    m = machine("a1", "pi-sw2-p42")

    def killed(*port):
        raise SystemExit

    monkeypatch.setattr(poe, "cycle_port", killed)
    body = json.dumps({"stage": "fpga-verified", "boot_id": "b2", "detail": KEPT}).encode()
    with pytest.raises(SystemExit):
        consumer.dispatch("fpgas/welland/pi/a1/event", body)
    assert results(m) == ["started"]

    def answers(*those):
        port = Port(*those)
        monkeypatch.setattr(switches, "requested_port", port.asked.append)
        monkeypatch.setattr(switches, "open_port", lambda ref: port)
        return port

    m.answers = answers
    return m


class Message:
    topic, payload, retain = "fpgas/welland/pi/zz/event", b"not json", False


def test_the_port_of_one_cut_short_is_switched_on_while_the_consumer_runs(monkeypatch, cut_short):
    port = cut_short.answers(RuntimeError("no answer"), "off", "on")
    now = [1000.0]
    monkeypatch.setattr(recovery.time, "monotonic", lambda: now[0])
    recovery.finish_interrupted()  # as the consumer starts
    fleet_consumer.on_message(None, None, Message)
    assert port.sent == [True] and results(cut_short) == ["started"]  # the next try has its time
    now[0] += 59
    fleet_consumer.on_message(None, None, Message)
    assert port.sent == [True]
    for expected in ("started", "failed", "failed"):
        now[0] += 60
        fleet_consumer.on_message(None, None, Message)
        assert results(cut_short) == [expected]
    assert port.sent == [True] * 3 and port.asked[0] == {"switch": 2, "port": 42}


def test_the_consumer_looks_for_one_cut_short_as_it_starts(monkeypatch, settings, cut_short):
    port = cut_short.answers("on")
    settings.FLEET_MQTT = {"host": "127.0.0.1", "port": 1883, "username": "fpgas-gateway", "password": "the-gateways-own", "client_id": "fpgas-site-this-gateways-own"}

    class Broker:
        def __init__(self, *args, **kwargs):
            assert port.sent == [True]  # before any message

        def reconnect_delay_set(self, **kwargs):
            pass

        def username_pw_set(self, *args):
            pass

        def connect(self, *args):
            pass

        def loop_forever(self, **kwargs):
            pass

    monkeypatch.setattr(fleet_consumer.mqtt, "Client", Broker)
    call_command("fleet_consumer")
    assert results(cut_short) == ["failed"]


@pytest.mark.parametrize("hours, result, sent", [(23, "failed", [True]), (25, "abandoned", [])])
def test_after_a_day_it_is_closed_and_its_port_left_as_it_is(cut_short, hours, result, sent):
    port = cut_short.answers("on")
    cut_short.site_power_cycles.update(at=timezone.now() - datetime.timedelta(hours=hours))
    recovery.finish_interrupted()
    assert results(cut_short) == [result] and port.sent == sent


def test_trouble_with_an_unfinished_one_does_not_stop_the_messages(monkeypatch, caplog):
    def broken():
        raise RuntimeError("the database is locked")

    seen = []
    monkeypatch.setattr(recovery, "finish_interrupted", broken)
    monkeypatch.setattr(consumer, "dispatch", lambda *args, **kwargs: seen.append(args))
    fleet_consumer.on_message(None, None, Message)
    assert len(seen) == 1 and "the database is locked" in caplog.text


def test_what_the_broker_brings_is_never_taken_for_the_sites_own_record(settings, cycled):
    """Anyone on the Pis' network can send an event of any stage."""
    settings.DOMAIN_NAME = WELLAND
    m = machine("a1", "pi-sw2-p42")
    for result in ("started", "done"):
        body = json.dumps({"stage": "site-power-cycle", "boot_id": "b2", "detail": {"result": result, "hostname": "x"}})
        consumer.dispatch("fpgas/welland/pi/a1/event", body.encode())
    recovery.finish_interrupted()
    client = Client(HTTP_HOST=WELLAND)
    assert client.get("/fleet/a1/machine.json").json()["machine"]["site_power_cycle"] is None
    assert 'id="site-power-cycle"' not in client.get("/fleet/a1/").content.decode()
    boots(m, KEPT)
    assert len(cycled) == 1


@pytest.mark.parametrize("minutes, times", [(14, 1), (16, 0), (None, 0)])
def test_only_a_pi_that_has_just_started_is_power_cycled(cycled, caplog, minutes, times):
    """A check run later is somebody's, who is using the board. The log says that the site left it."""
    m = machine("a1", "pi-sw2-p42")
    started(m, minutes)
    report(m, KEPT)
    assert len(cycled) == times
    assert ("no power cycle" in caplog.text) == (times == 0)


@pytest.mark.parametrize("first", [PASSED, BROKEN])
def test_a_check_run_again_in_the_same_boot_starts_nothing(cycled, first):
    """The first report is the boot's own check; the board was offered after it passed."""
    m = machine("a1", "pi-sw2-p42")
    report(m, first)
    report(m, KEPT)
    assert cycled == []


def test_an_operator_can_switch_it_off_without_a_restart(settings, cycled, tmp_path, caplog):
    off = tmp_path / "no-site-power-cycle"
    settings.FLEET_NO_POWER_CYCLE_FILE = str(off)
    m = machine("a1", "pi-sw2-p42")
    off.touch()
    boots(m, KEPT)
    assert cycled == [] and results(m) == [] and str(off) in caplog.text
    off.unlink()
    boots(m, KEPT)
    assert len(cycled) == 1


WILLOW = "0x0054b48664b04854"


@pytest.mark.parametrize("end", [{"until": -1}, {"cleared": True}])
def test_a_check_that_fails_while_the_board_is_held_is_not_made_up_for_when_the_hold_ends(cycled, caplog, end):
    """Site issue #256: from the end of a hold on, the site does what it does for any board, and nothing late."""
    m = machine("acorn", "pi-sw2-p4")
    kept = {**KEPT, "board0_identity_dna": WILLOW}
    now = timezone.now()
    hold = BoardHold.objects.create(board=WILLOW, kind="acorn", label="acorn-willow", pi_serial=m.serial, by="x", why="y",
                                    until=now + datetime.timedelta(minutes=1))
    report(m, kept)
    assert cycled == [] and results(m) == [] and "its board is held" in caplog.text
    if "until" in end:
        hold.until = now + datetime.timedelta(seconds=end["until"])
    else:
        hold.cleared_at = now
    hold.save()
    consumer.dispatch(f"fpgas/welland/pi/{m.serial}/status", b"online", retained=False)
    recovery.finish_interrupted()
    report(m, kept)  # the same start, checked again by hand
    assert cycled == [] and results(m) == []
    boots(m, kept)  # its next start fails too: as for any board, once
    assert cycled == [(2, 4, recovery.WHY)] and results(m) == ["done"]
    boots(m, kept)
    assert len(cycled) == 1


@pytest.mark.parametrize("end", [{"until": -1}, {"cleared": True}])
def test_a_boot_that_began_during_a_hold_and_reports_after_it_is_judged_like_any_other(cycled, end):
    """A hold covers reports that arrive while it is set, not a boot that reports after it ended (fo-coordinator,
    17 Dec): that boot's failed check is power cycled as for any board, once."""
    m = machine("acorn", "pi-sw2-p4")  # started 3 minutes ago, while the hold below ran; no report yet
    kept = {**KEPT, "board0_identity_dna": WILLOW}
    now = timezone.now()
    hold = BoardHold.objects.create(board=WILLOW, kind="acorn", label="acorn-willow", pi_serial=m.serial, by="x", why="y",
                                    until=now + datetime.timedelta(minutes=1))
    if "until" in end:
        hold.until = now + datetime.timedelta(seconds=end["until"])
    else:
        hold.cleared_at = now
    hold.save()
    report(m, kept)  # the first report of that start, after the end
    assert cycled == [(2, 4, recovery.WHY)] and results(m) == ["done"]
    boots(m, kept)
    assert len(cycled) == 1


def test_a_port_the_site_switched_off_before_the_hold_is_switched_on_during_it(cut_short):
    port = cut_short.answers("on")
    BoardHold.objects.create(board=WILLOW, kind="acorn", label="acorn-willow", pi_serial=cut_short.serial, by="x", why="y",
                             until=timezone.now() + datetime.timedelta(minutes=9))
    recovery.finish_interrupted()
    assert port.sent == [True] and results(cut_short) == ["failed"]


def test_a_switch_off_file_that_cannot_be_looked_at_counts_as_there(settings, cycled, tmp_path, caplog):
    (tmp_path / "file").touch()
    settings.FLEET_NO_POWER_CYCLE_FILE = str(tmp_path / "file" / "under-it")
    boots(machine("a1", "pi-sw2-p42"), KEPT)
    assert cycled == [] and "counts as being there" in caplog.text


def test_the_switch_off_file_is_where_the_operators_page_says():
    """fpgas.online-infra docs/network/power-cycle.md names it."""
    from django.conf import settings

    assert settings.FLEET_NO_POWER_CYCLE_FILE == "/etc/fpgas/no-site-power-cycle"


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


def test_of_two_acorns_the_one_that_failed_decides(cycled):
    two = {**KEPT, "board1": "acorn cle-101 pass", "board1_tests": PASSED["board0_tests"]}
    report(machine("a1", "pi-sw2-p42"), two)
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


@pytest.mark.parametrize("hostname", ["", "somewhere", "pi9", "pi-sw0-p3", "pi-sw2-p42x", "pi-sw99999-p42",
                                      "pi-sw2-p99999"])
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


@pytest.mark.parametrize("result, words, then, port_may_be_off", [
    ("done", "The site power cycled this Pi at ", "It does so once: if the same check fails again, somebody has", False),
    ("started", "The site began to power cycle this Pi at ", "the site tries once a minute", True),
    ("failed", "The site tried to power cycle this Pi at ", "The port was switched on afterwards", False),
    ("abandoned", "The site tried to power cycle this Pi at ", "did not confirm within a day", True),
    ("not-sent", "The site was about to power cycle this Pi at ", "sent nothing to the switch", False),
])
def test_the_hosts_page_says_what_the_site_did(settings, result, words, then, port_may_be_off):
    settings.DOMAIN_NAME = WELLAND
    m = machine("a1", "pi-sw2-p42")
    client = Client(HTTP_HOST=WELLAND)
    assert "site-power-cycle" not in client.get("/fleet/a1/").content.decode()
    assert client.get("/fleet/a1/machine.json").json()["machine"]["site_power_cycle"] is None
    event = BootEvent.objects.create(machine=m, boot_id="b1", stage="fpga-verified", ts=timezone.now(), detail=KEPT)
    for one in ("done" if result != "done" else "failed", result):  # the newest counts
        SitePowerCycle.objects.create(machine=m, event=event, switch=2, port=42, reason=recovery.WHY, result=one,
                                      at=timezone.now())
    html = client.get("/fleet/a1/").content.decode()
    said = html[html.index('<p id="site-power-cycle">'):].split("</p>")[0]
    assert words in said and recovery.WHY.replace("'", "&#x27;") in said
    assert then in said and ("The port may be off" in said) == port_may_be_off
    sent = client.get("/fleet/a1/machine.json").json()["machine"]["site_power_cycle"]
    assert (sent["result"], sent["reason"]) == (result, recovery.WHY)


@pytest.mark.parametrize("ago, ports", [(60, [(2, 9)]), (180, [])])
def test_a_report_that_waited_at_the_broker_for_long_cycles_nothing(cycled, caplog, ago, ports):
    """The Pi may have started again and passed since; the site learns of that start only after this report."""
    m = machine("1000000000000009", "pi-sw2-p9")
    started(m, 5)
    report(m, KEPT, ago=ago)
    assert [port[:2] for port in cycled] == ports
    assert ("may have started again since" in caplog.text) == (not ports)
