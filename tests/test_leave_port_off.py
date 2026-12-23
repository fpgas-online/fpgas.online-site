"""manage.py leave_port_off: a test tool for the switch poller's power-on after a Reset, guarded by the site's own
records of the machine on the port. fpgas.online-poe's functions are stand-ins here: what is tested is what the site
checks, and what it passes on and prints."""

import datetime
import types

import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone
from fleet.models import BoardHold, Machine
from management.management.commands import leave_port_off

from .fleet_pis import machine, verified_pi

pytestmark = pytest.mark.django_db

OFF_AT = datetime.datetime(2026, 12, 24, 0, 50, 8, tzinfo=datetime.timezone.utc).timestamp()
DNA = "0x0054b48664b04854"


class Refused(Exception):
    pass


class SwitchFailed(Exception):
    pass


@pytest.fixture
def poe(monkeypatch):
    """Stand-ins for snmp_switch.leave_off, .owed and .switches; `calls` holds what they were asked."""
    calls = []
    state = {"refuse": None}

    def leave_off(switch, port, why):
        calls.append(("leave_off", switch, port, why))
        if state["refuse"]:
            raise state["refuse"]
        return {"ref": (switch, port), "off_at": OFF_AT, "due": OFF_AT + 10, "id": "owed-7", "by": "test"}

    def switch_on(switch, port, why):
        calls.append(("switch_on", switch, port, why))
        return {"ref": (switch, port), "at": OFF_AT + 3, "owed": {"id": "owed-7"}}

    switches = types.SimpleNamespace(PoeNotABoardPort=type("PoeNotABoardPort", (Exception,), {}),
                                     PoeRequestError=type("PoeRequestError", (Exception,), {}),
                                     PoeConfigError=type("PoeConfigError", (Exception,), {}))
    modules = {"leave_off": types.SimpleNamespace(leave_off=leave_off, switch_on=switch_on, Refused=Refused,
                                                  SwitchFailed=SwitchFailed),
               "owed": types.SimpleNamespace(FINISH_AFTER=15), "switches": switches}
    monkeypatch.setattr(leave_port_off, "poe", modules.__getitem__)
    monkeypatch.setattr(leave_port_off, "pi_label", lambda m: f"Pi 5 1 GB {m.serial}")
    return types.SimpleNamespace(calls=calls, state=state, switches=switches)


def run(*args):
    out = []
    call_command("leave_port_off", *args, stdout=types.SimpleNamespace(write=out.append, flush=lambda: None))
    return "".join(out)


def leave_off(label="Pi 5 1 GB 80ba29ff33528664", port=38):
    return run("--switch", "2", "--port", str(port), "--label", label, "--leave-it-off")


def test_an_idle_pi_with_no_board_is_left_off_and_the_times_are_printed_in_utc(poe):
    machine("80ba29ff33528664", "pi-sw2-p38")
    said = leave_off()
    assert poe.calls == [("leave_off", 2, 38, leave_port_off.WHY)]
    assert "checked with the board tool, just before, that nobody uses it" in said
    assert "power off at 00:50:08 UTC; on due at 00:50:18 UTC" in said
    assert "switches it on at about 00:50:33 UTC" in said
    assert "owed-on record owed-7 (by test)" in said
    assert "manage.py leave_port_off --switch 2 --port 38 --switch-on" in said


def refused_with(poe, words, **leave):
    with pytest.raises(CommandError, match=words):
        leave_off(**leave)
    assert poe.calls == [], "nothing was sent to the switch"


def test_a_port_with_no_machine_in_the_sites_records_is_refused(poe):
    refused_with(poe, r"nothing was sent to the switch: the site's records place no machine on switch 2 port 38")


def test_another_label_is_refused(poe):
    machine("80ba29ff33528664", "pi-sw2-p38")
    refused_with(poe, r"is 'Pi 5 1 GB 80ba29ff33528664', not 'Pi 5 1 GB 80ba29ff33528665'",
                 label="Pi 5 1 GB 80ba29ff33528665")


def test_the_label_is_matched_exactly(poe):
    machine("80ba29ff33528664", "pi-sw2-p38")
    refused_with(poe, r"not 'pi 5 1 gb 80ba29ff33528664'", label="pi 5 1 gb 80ba29ff33528664")


def test_the_label_of_the_machine_that_speaks_for_the_port_counts_not_an_older_one(poe):
    old = machine("80ba29ff33528664", "pi-sw2-p38")
    Machine.objects.filter(pk=old.pk).update(last_seen=timezone.now() - datetime.timedelta(hours=1))
    machine("1111111111111111", "pi-sw2-p38")
    refused_with(poe, r"is 'Pi 5 1 GB 1111111111111111'")


def test_an_offered_pi_is_refused(poe):
    verified_pi("pi-sw2-p38", serial="80ba29ff33528664")
    refused_with(poe, r"is offered to visitors")


def test_a_pi_that_reported_boards_is_refused_though_it_is_not_offered(poe):
    m = verified_pi("pi-sw2-p38", ("arty", "a7-35"), serial="80ba29ff33528664")
    Machine.objects.filter(pk=m.pk).update(online=False)
    refused_with(poe, r"has reported boards")


def test_a_pi_with_a_board_on_hold_is_refused(poe):
    m = verified_pi("pi-sw2-p38", ("acorn", "cle-215+", {"dna": DNA}), serial="80ba29ff33528664")
    Machine.objects.filter(pk=m.pk).update(online=False)
    BoardHold.objects.create(board=DNA, kind="acorn", label="acorn-willow", pi_serial=m.serial, by="x", why="y",
                             until=timezone.now() + datetime.timedelta(minutes=10))
    refused_with(poe, r"has a board on hold")


def test_leave_it_off_needs_the_label(poe):
    machine("80ba29ff33528664", "pi-sw2-p38")
    with pytest.raises(CommandError, match="needs --label"):
        run("--switch", "2", "--port", "38", "--leave-it-off")
    assert poe.calls == []


def test_one_action_is_needed(poe):
    with pytest.raises(CommandError):
        run("--switch", "2", "--port", "38", "--label", "x")


@pytest.mark.parametrize("error, said", [
    (Refused("the switch poller has not finished a poll for 42 s"), r"refused, nothing was sent to the switch: the switch poller"),
    (SwitchFailed("the port may be off"), r"the switch did not confirm: the port may be off"),
])
def test_poes_refusals_and_failures_are_said(poe, error, said):
    machine("80ba29ff33528664", "pi-sw2-p38")
    poe.state["refuse"] = error
    with pytest.raises(CommandError, match=said):
        leave_off()


def test_poes_port_errors_are_said(poe):
    machine("80ba29ff33528664", "pi-sw2-p38")
    poe.state["refuse"] = poe.switches.PoeNotABoardPort("switch 2 port 38 is an uplink")
    with pytest.raises(CommandError, match=r"not a board's port: switch 2 port 38 is an uplink"):
        leave_off()


def test_switch_on_needs_no_label_and_no_records(poe):
    said = run("--switch", "2", "--port", "38", "--switch-on")
    assert poe.calls == [("switch_on", 2, 38, leave_port_off.WHY)]
    assert said == "switch 2 port 38: switched on at 00:50:11 UTC, and the switch poller's owed on removed\n"


def test_the_help_says_it_is_a_test_tool_and_that_the_operator_checks_first():
    help_text = leave_port_off.Command.help
    assert "TEST TOOL" in help_text
    assert "The operator first checks with the board tool that nobody uses the Pi" in help_text
