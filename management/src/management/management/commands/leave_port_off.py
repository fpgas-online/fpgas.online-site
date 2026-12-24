"""A test tool for the gateway's own power-on after a Reset (fpgas.online-poe's switch poller): switch one port off as a
Reset's first half, and leave the on to the poller."""

import datetime
import importlib

from django.core.management.base import BaseCommand, CommandError
from fleet.services import newest_machines, reporting_machines

from management.fpga import pi_label

WHY = "a test of the switch poller's power-on after a Reset"


def clock(epoch):
    """"HH:MM:SS UTC" of epoch seconds, as the board page's log gives times."""
    return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).strftime("%H:%M:%S UTC")


def poe(name):
    """fpgas.online-poe's snmp_switch.<name>, looked up when the command runs."""
    return importlib.import_module(f"snmp_switch.{name}")


def label_on(switch, port):
    """The label of the machine the site's records place on the port, or None when they place none."""
    host = f"pi-sw{switch}-p{port}"
    machine = newest_machines([host]).get(host)
    return None if machine is None else pi_label(machine)


def refusal(switch, port, label):
    """Why the port may not be left off, or None: the machine the site's records place on the port must carry
    exactly `label`, and be not offered, with no boards and no hold."""
    host = f"pi-sw{switch}-p{port}"
    machine = newest_machines([host]).get(host)
    if machine is None:
        return f"the site's records place no machine on switch {switch} port {port} ({host})"
    found = pi_label(machine)
    if found != label:
        return f"the machine on switch {switch} port {port} is {found!r}, not {label!r}"
    [row] = reporting_machines([machine.pk])
    if row["offered"]:
        return f"{found} is offered to visitors"
    if any(row["holds"]):
        return f"{found} has a board on hold"
    if row["boards"] or row["last_boards"]:
        return f"{found} has reported boards"
    return None


class Command(BaseCommand):
    help = ("A TEST TOOL for the switch poller's power-on after a Reset. --leave-it-off switches the port off, as "
            "the first half of a Reset, and leaves the on to the switch poller. It refuses unless the machine that "
            "the site's records place on the port carries exactly LABEL, is not offered, has reported no boards and "
            "has none on hold. The operator first checks with the board tool that nobody uses the Pi. --switch-on "
            "switches the port on at once where a power cycle owes it an on (as --leave-it-off leaves it): the way "
            "out of a test. With no such record it refuses, unless --even-without-record is given with --label and "
            "the label matches, for a record that was lost after a --leave-it-off.")

    def add_arguments(self, parser):
        parser.add_argument("--switch", type=int, required=True, help="the switch's index, e.g. 2")
        parser.add_argument("--port", type=int, required=True, help="the port's number on that switch")
        parser.add_argument("--label", help="the Pi's label, as the site shows it (\"Pi 5 1 GB 80ba29ff33528664\")")
        action = parser.add_mutually_exclusive_group(required=True)
        action.add_argument("--leave-it-off", action="store_true", help="switch the port off and leave the on to "
                                                                        "the switch poller")
        action.add_argument("--switch-on", action="store_true", help="switch the port on now, where a power "
                                                                     "cycle owes it an on")
        parser.add_argument("--even-without-record", action="store_true",
                            help="with --switch-on and --label: switch it on though no power cycle owes it an on (the "
                                 "record was lost after a --leave-it-off)")

    def handle(self, switch, port, label, leave_it_off, switch_on, even_without_record, **options):
        on_line = f"manage.py leave_port_off --switch {switch} --port {port} --switch-on"
        if even_without_record and not switch_on:
            raise CommandError("--even-without-record goes only with --switch-on")
        if switch_on:
            found = label_on(switch, port)
            self.stdout.write(f"switch {switch} port {port}: the site's records place "
                              + (repr(found) if found else "no machine") + " on it")
            record = self._poe(lambda m: m.owed_on(switch, port))
            if record is not None:
                self.stdout.write(f"owed-on record {record['id']}")
            elif not even_without_record:
                raise CommandError("nothing was sent to the switch: no power cycle owes this port an on: use the "
                                   "management page if you mean to switch it on")
            elif not label:
                raise CommandError("nothing was sent to the switch: --even-without-record needs --label")
            elif found != label:
                raise CommandError(f"nothing was sent to the switch: the machine on switch {switch} port {port} is "
                                   + (repr(found) if found else "not in the site's records") + f", not {label!r}")
            else:
                self.stdout.write("no owed-on record: switched on for --even-without-record, the label matching")
            done = self._poe(lambda m: m.switch_on(switch, port, WHY))
            owed = "and the switch poller's owed on removed" if done.get("owed") else "(no owed on was recorded)"
            self.stdout.write(f"switch {switch} port {port}: switched on at {clock(done['at'])}, {owed}")
            return
        if not label:
            raise CommandError("--leave-it-off needs --label: the Pi's label, as the site shows it")
        refused = refusal(switch, port, label)
        if refused:
            raise CommandError(f"nothing was sent to the switch: {refused}")
        done = self._poe(lambda m: m.leave_off(switch, port, WHY), on_line)
        finish = poe("owed").FINISH_AFTER
        self.stdout.write("\n".join((
            f"{label}, switch {switch} port {port}: the operator checked with the board tool, just before, that "
            "nobody uses it.",
            f"power off at {clock(done['off_at'])}; on due at {clock(done['due'])}; if it is not on by then, the "
            f"switch poller switches it on at about {clock(done['due'] + finish)}.",
            f"owed-on record {done['id']} (by {done['by']}).",
            f"to switch it on by hand: {on_line}",
        )))

    @staticmethod
    def _poe(call, on_line=None):
        """`call`(snmp_switch.leave_off); a refusal or a switch that did not confirm as a CommandError. A port that was
        switched off whose lease release did not finish, or whose record was not published (poe's ReleaseFailed: its
        words say which, and when the poller switches it on), fails loud too: the site does not count it as a power
        cut. The port is off, so the line that switches it on by hand is said (`on_line`)."""
        module = poe("leave_off")
        switches = poe("switches")
        try:
            return call(module)
        except module.Refused as e:
            raise CommandError(f"refused, nothing was sent to the switch: {e}") from e
        except module.SwitchFailed as e:
            raise CommandError(f"the switch did not confirm: {e}") from e
        except module.ReleaseFailed as e:
            by_hand = f"\nto switch it on by hand: {on_line}" if on_line else ""
            raise CommandError(f"switched off, but the lease release went wrong: {e}{by_hand}") from e
        except switches.PoeNotABoardPort as e:
            raise CommandError(f"not a board's port: {e}") from e
        except (switches.PoeRequestError, switches.PoeConfigError) as e:
            raise CommandError(str(e)) from e
