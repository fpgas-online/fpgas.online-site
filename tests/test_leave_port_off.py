"""manage.py leave_port_off: a test tool for the switch poller's power-on after a Reset, guarded by the site's own
records of the machine on the port. Most tests use stand-ins for fpgas.online-poe's functions: what is tested there is
what the site checks, and what it passes on and prints. The last ones run the real pinned poe against a switch inside
the test process, so that the keys the command reads from poe's answers are checked against poe itself (issue 299)."""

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


class ReleaseFailed(Exception):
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

    def owed_on(switch, port):
        calls.append(("owed_on", switch, port))
        return state.get("record")

    def switch_on(switch, port, why):
        calls.append(("switch_on", switch, port, why))
        return {"ref": (switch, port), "at": OFF_AT + 3, "owed": {"id": "owed-7"}}

    switches = types.SimpleNamespace(PoeNotABoardPort=type("PoeNotABoardPort", (Exception,), {}),
                                     PoeRequestError=type("PoeRequestError", (Exception,), {}),
                                     PoeConfigError=type("PoeConfigError", (Exception,), {}))
    modules = {"leave_off": types.SimpleNamespace(leave_off=leave_off, switch_on=switch_on, owed_on=owed_on,
                                                  Refused=Refused,
                                                  SwitchFailed=SwitchFailed,
                                                  ReleaseFailed=ReleaseFailed),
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


@pytest.mark.parametrize("words", [
    "switch 2 port 38 was switched off at 01:02:03 UTC and owes an on: the switch poller switches it on at about "
    "01:02:28 UTC unless it is switched on before. Its lease is released, but the record of the release was not "
    "published, so the site will not count this as a power cut: exit 3",
    "switch 2 port 38 was switched off at 01:02:03 UTC and owes an on: the switch poller switches it on at about "
    "01:02:28 UTC unless it is switched on before. But its lease release did not finish: timed out after 75 s",
])
def test_a_release_that_went_wrong_fails_loud_with_poes_words_and_the_way_back_on(poe, words):
    """poe's ReleaseFailed (fpgas.online-poe PR 53): the port is off and owes its on, but its lease release did not
    finish or was not published, so the site would not count the cut. The command ends non-zero with poe's words,
    and says how to switch the port on by hand."""
    machine("80ba29ff33528664", "pi-sw2-p38")
    poe.state["refuse"] = ReleaseFailed(words)
    with pytest.raises(CommandError) as raised:
        leave_off()
    said = str(raised.value)
    assert said.startswith("switched off, but the lease release went wrong: " + words)
    assert said.endswith("\nto switch it on by hand: manage.py leave_port_off --switch 2 --port 38 --switch-on")


def test_poes_port_errors_are_said(poe):
    machine("80ba29ff33528664", "pi-sw2-p38")
    poe.state["refuse"] = poe.switches.PoeNotABoardPort("switch 2 port 38 is an uplink")
    with pytest.raises(CommandError, match=r"not a board's port: switch 2 port 38 is an uplink"):
        leave_off()


RECORD = {"due": OFF_AT + 10, "by": "test", "id": "owed-7"}


def test_switch_on_acts_where_a_power_cycle_owes_the_port_an_on_and_says_whose_port_it_is(poe):
    machine("80ba29ff33528664", "pi-sw2-p38")
    poe.state["record"] = RECORD
    said = run("--switch", "2", "--port", "38", "--switch-on")
    assert poe.calls == [("owed_on", 2, 38), ("switch_on", 2, 38, leave_port_off.WHY)]
    assert said.splitlines() == [
        "switch 2 port 38: the site's records place 'Pi 5 1 GB 80ba29ff33528664' on it",
        "owed-on record owed-7",
        "switch 2 port 38: switched on at 00:50:11 UTC, and the switch poller's owed on removed",
    ]


def test_switch_on_needs_no_label_where_the_record_is(poe):
    poe.state["record"] = RECORD
    said = run("--switch", "2", "--port", "38", "--switch-on")
    assert "the site's records place no machine on it" in said
    assert poe.calls[-1][0] == "switch_on"


def test_switch_on_refuses_a_port_no_power_cycle_owes_an_on(poe):
    """A port a person switched off on purpose is not this tool's to switch on."""
    machine("80ba29ff33528664", "pi-sw2-p38")
    with pytest.raises(CommandError, match=r"no power cycle owes this port an on: use the management page if you mean "
                                           r"to switch it on"):
        run("--switch", "2", "--port", "38", "--switch-on", "--label", "Pi 5 1 GB 80ba29ff33528664")
    assert poe.calls == [("owed_on", 2, 38)]


def test_even_without_record_switches_on_where_the_label_matches(poe):
    machine("80ba29ff33528664", "pi-sw2-p38")
    said = run("--switch", "2", "--port", "38", "--switch-on", "--even-without-record",
               "--label", "Pi 5 1 GB 80ba29ff33528664")
    assert poe.calls == [("owed_on", 2, 38), ("switch_on", 2, 38, leave_port_off.WHY)]
    assert "no owed-on record: switched on for --even-without-record, the label matching" in said


@pytest.mark.parametrize("label, said", [
    (None, r"--even-without-record needs --label"),
    ("Pi 5 1 GB 80ba29ff33528665", r"is 'Pi 5 1 GB 80ba29ff33528664', not 'Pi 5 1 GB 80ba29ff33528665'"),
])
def test_even_without_record_refuses_without_the_matching_label(poe, label, said):
    machine("80ba29ff33528664", "pi-sw2-p38")
    with pytest.raises(CommandError, match=said):
        run("--switch", "2", "--port", "38", "--switch-on", "--even-without-record", *(("--label", label) if label else ()))
    assert poe.calls == [("owed_on", 2, 38)]


def test_even_without_record_refuses_a_port_with_no_machine_in_the_sites_records(poe):
    with pytest.raises(CommandError, match=r"is not in the site's records, not 'Pi 5 1 GB 80ba29ff33528664'"):
        run("--switch", "2", "--port", "38", "--switch-on", "--even-without-record",
            "--label", "Pi 5 1 GB 80ba29ff33528664")
    assert poe.calls == [("owed_on", 2, 38)]


def test_even_without_record_goes_only_with_switch_on(poe):
    machine("80ba29ff33528664", "pi-sw2-p38")
    with pytest.raises(CommandError, match="only with --switch-on"):
        run("--switch", "2", "--port", "38", "--leave-it-off", "--even-without-record",
            "--label", "Pi 5 1 GB 80ba29ff33528664")
    assert poe.calls == []


def test_the_record_lookups_refusal_is_said(poe):
    def refused(switch, port):
        raise Refused("switch 1 is the legacy switch")
    leave_port_off.poe("leave_off").owed_on = refused
    with pytest.raises(CommandError, match="refused, nothing was sent to the switch: switch 1 is the legacy switch"):
        run("--switch", "2", "--port", "38", "--switch-on")


def test_the_help_says_it_is_a_test_tool_and_that_the_operator_checks_first():
    help_text = leave_port_off.Command.help
    assert "TEST TOOL" in help_text
    assert "The operator first checks with the board tool that nobody uses the Pi" in help_text


def test_the_stand_ins_have_the_names_of_the_pinned_poe():
    """What the command uses of fpgas.online-poe is there in the pinned version, under the same names."""
    import inspect

    from snmp_switch import leave_off, owed, switches

    for name in ("leave_off", "switch_on", "owed_on", "Refused", "SwitchFailed"):
        assert hasattr(leave_off, name), name
    assert list(inspect.signature(leave_off.leave_off).parameters)[:3] == ["switch", "port", "why"]
    assert list(inspect.signature(leave_off.switch_on).parameters) == ["switch", "port", "why"]
    assert list(inspect.signature(leave_off.owed_on).parameters) == ["switch", "port"]
    assert isinstance(owed.FINISH_AFTER, (int, float))
    for name in ("PoeNotABoardPort", "PoeRequestError", "PoeConfigError"):
        assert hasattr(switches, name), name


# --- the real pinned fpgas.online-poe, with a switch that records what it is told (site issue 299) ----------------
# The stand-ins above fix what poe answers. Here the command runs the pinned poe's own leave_off, owed_on and switch_on
# against the site's test cache and a switch inside this process, so a key the command reads from poe's answers that
# poe renamed fails here (a KeyError) instead of on a gateway. Nothing leaves the test process: the lease release and
# the board page's line are recorded, not run or sent. The port numbers are fixture data.


@pytest.fixture
def real_poe(tmp_path, monkeypatch, settings):
    from snmp_switch import owed, release, switches, views
    from snmp_switch.switches import requested_port

    from .test_poe_policy import SWITCHES

    told = {"switch": [], "page": [], "release": []}
    powered = {}

    class RecordingSwitch:
        def __init__(self, model, host, **kwargs):
            self.host = host

        def get_poe(self):
            return [types.SimpleNamespace(port=port, admin_enabled=powered.get((self.host, port), True))
                    for port in range(1, 53)]

        def set_poe(self, port, on):
            told["switch"].append((self.host, port, on))
            powered[self.host, port] = on

    import os
    for key in list(os.environ):
        if key.startswith(("SNMP_SWITCH_", "FPGAS_SWITCH")):
            monkeypatch.delenv(key)
    cfg = tmp_path / "switches.yml"
    cfg.write_text(SWITCHES)
    monkeypatch.setenv("FPGAS_SWITCHES_CONFIG", str(cfg))
    monkeypatch.setenv("FPGAS_SWITCH_COMMUNITY", "not-a-real-community")
    monkeypatch.setattr(switches, "SyncSwitch", RecordingSwitch)
    settings.SNMP_SWITCH_LEASE_RELEASE = True

    def lease(switch, port, cause):
        told["release"].append((switch, port, cause))
        return release.Release(release.Released.RELEASED, "released (recorded by the test)")

    monkeypatch.setattr(release, "release_port_lease", lease)
    monkeypatch.setattr(views, "tell_board_page", lambda ref, line, **kw: told["page"].append(line))
    monkeypatch.setattr(leave_port_off, "pi_label", lambda m: f"Pi 5 1 GB {m.serial}")
    owed.stamp_poller([requested_port({"port": 38, "switch": 2})])  # a switch poller that has just polled port 38
    return types.SimpleNamespace(told=told, owed=owed, ref=requested_port({"port": 38, "switch": 2}))


def test_the_real_poe_leaves_the_port_off_and_the_command_prints_its_answer(real_poe):
    machine("80ba29ff33528664", "pi-sw2-p38")
    said = leave_off()
    assert real_poe.told["switch"] == [("192.0.2.2", 38, False)]
    assert real_poe.told["release"] == [(2, 38, "power-cycle")]
    record = real_poe.owed.owed(real_poe.ref)
    assert f"owed-on record {record['id']} (by {leave_port_off.WHY})." in said
    assert f"on due at {leave_port_off.clock(record['due'])};" in said
    assert "power off at " in said and "switches it on at about " in said


def test_the_real_poe_switches_the_left_port_on_and_the_command_prints_its_answer(real_poe):
    machine("80ba29ff33528664", "pi-sw2-p38")
    leave_off()
    record = real_poe.owed.owed(real_poe.ref)
    from snmp_switch.policy import release_toggle_claim
    release_toggle_claim(real_poe.ref)  # leave_off gave its claim back already; nothing holds the port
    said = run("--switch", "2", "--port", "38", "--switch-on")
    assert f"owed-on record {record['id']}" in said
    assert "switched on at " in said and "and the switch poller's owed on removed" in said
    assert real_poe.told["switch"] == [("192.0.2.2", 38, False), ("192.0.2.2", 38, True)]
    assert real_poe.owed.owed(real_poe.ref) is None


def test_the_real_poe_switches_on_without_a_record_and_the_command_says_none_was_owed(real_poe):
    machine("80ba29ff33528664", "pi-sw2-p38")
    said = run("--switch", "2", "--port", "38", "--switch-on", "--even-without-record",
               "--label", "Pi 5 1 GB 80ba29ff33528664")
    assert "(no owed on was recorded)" in said
    assert real_poe.told["switch"] == [("192.0.2.2", 38, True)]
