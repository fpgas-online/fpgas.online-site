"""Keep one board from visitors for a while, although it works (issue #256)."""

import datetime

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from fleet.models import BoardHold, BootEvent
from fleet.services import board_value, held_words, reporting_machines

from management.fpga import report_boards

MAX_MINUTES = 12 * 60
LISTED = 20


class SeveralBoards(CommandError):
    """The label names several boards that a check read: nothing is guessed, a hold that runs on one of them neither."""


def named(label):
    """(the board's value, its kind, its label, the serial of its Pi): the one board of any Pi's last report that `label` names,
    by the name on its label, by the value under it or by both, in any capitals. CommandError when none or several have it."""
    machines = [m for m in reporting_machines() if m["last_report"]]
    details = dict(BootEvent.objects.filter(pk__in=[m["last_report"] for m in machines]).values_list("pk", "detail"))
    found, without = {}, False
    for machine in sorted(machines, key=lambda m: m["last_report"]):  # a board two Pis name is on the last to do so
        shown = report_boards(details.get(machine["last_report"], {}))
        for board, read in zip(shown, machine["last_boards"], strict=True):
            if label and label.casefold() in (board["id"].casefold(), board["label"].casefold(), board["name"].casefold()):
                value = board_value(read)
                if value:
                    found[value] = (value, read["board"], board["label"], machine["serial"])
                else:
                    without = True
    if len(found) == 1 and not without:
        return next(iter(found.values()))
    if not found and without:
        raise CommandError(f"{label!r} has no value that its boot check reads, so it cannot be told from another one")
    if not found:
        raise CommandError(f"no Raspberry Pi has reported a board {label!r}: give the name or the value on its label, as /fleet/ shows them")
    raise SeveralBoards(f"{label!r} names several boards: " + ", ".join(said for _, _, said, _ in found.values()))


class Command(BaseCommand):
    help = ("Keep one board from visitors for a while, although it works. A hold takes the board off the lists and its "
            "page and upload away, through restarts and boot checks, and ends by itself. IT IS NOT A LOCK: it does not stop "
            "a power cut, nor somebody who has the ssh command, an open terminal or an open Tiny Tapeout page. The "
            "site does not power cycle its Raspberry Pi by itself meanwhile. WHO and WHY are shown on public pages. Run it "
            "as the site's own user. Where a check reads no value the board is the held one only on the Pi that read it "
            "last: on another Pi, or reported as another type, it is offered (docs/webapp/parts.md).")

    def add_arguments(self, parser):
        actions = parser.add_subparsers(dest="action", required=True)
        for name, says in (("set", "hold a board, or give the hold it has another end"), ("clear", "end a board's hold now")):
            action = actions.add_parser(name, help=says, description=self.help)
            action.add_argument("label", help="the name or the value on the board's label, or both in one argument")
            if name == "set":
                action.add_argument("--minutes", type=int, required=True, help=f"for how long, 1 to {MAX_MINUTES}")
            action.add_argument("--by", required=True, metavar="WHO", help="who asks for it: a session or a role")
            action.add_argument("--why", required=True, help="the reason")
        actions.add_parser("list", help=f"the holds that run, and the last {LISTED}")

    def handle(self, action, **options):
        getattr(self, f"_{action}")(**options)

    def _words(self, by, why):
        for name, text, longest in (("--by", by, 100), ("--why", why, 200)):
            if not text.strip() or len(text) > longest:
                raise CommandError(f"{name} must say something, in at most {longest} characters")
        return by.strip(), why.strip()

    def _running(self, board, now):
        return BoardHold.objects.filter(board=board, cleared_at=None, until__gt=now)

    @staticmethod
    def _held_as(label, now):
        """The holds that run on the board `label` names, by its value, its label or the name on it, in any capitals."""
        said = label.casefold()
        return [hold for hold in BoardHold.objects.filter(cleared_at=None, until__gt=now)
                if said in (hold.board.casefold(), hold.label.casefold(), hold.label.removesuffix(hold.board).strip().casefold())]

    def _set(self, label, minutes, by, why, **options):
        by, why = self._words(by, why)
        if not 1 <= minutes <= MAX_MINUTES:
            raise CommandError(f"--minutes must be 1 to {MAX_MINUTES}")
        now = timezone.now()
        try:
            board, kind, said, pi_serial = named(label)
        except SeveralBoards:
            raise
        except CommandError:
            # a hold that runs can be given another end although the check after it read no value (it is held all
            # the same: fleet.services.held): found among the holds, as `clear` finds it
            running = self._held_as(label, now)
            if len({hold.board for hold in running}) != 1:
                raise
            last = max(running, key=lambda hold: hold.until)
            board, kind, said, pi_serial = last.board, last.kind, last.label, last.pi_serial
        # pages give the end to the minute: the hold is never over before the minute it names begins
        # (rounded up to the whole minute: adding 59 s and cutting the seconds ended a hold made in the first second
        # of a minute up to 1 s short of its minutes)
        end = now + datetime.timedelta(minutes=minutes)
        until = end.replace(second=0, microsecond=0)
        if until < end:
            until += datetime.timedelta(minutes=1)
        with transaction.atomic():  # no moment without a hold between the old one and the new
            before = self._running(board, now).update(cleared_at=now, cleared_by=by, cleared_why="held anew")
            hold = BoardHold.objects.create(board=board, kind=kind, label=said, pi_serial=pi_serial, until=until, by=by, why=why)
        self.stdout.write(f"{said}: {held_words(hold)}, by {by}: {why}" + (" (in place of the hold it had)" if before else ""))
        self.stdout.write("It is not a lock: a power cut, the ssh command, an open terminal and a Tiny Tapeout page that "
                          "was open before still reach it.")

    def _clear(self, label, by, why, **options):
        by, why = self._words(by, why)
        now = timezone.now()
        holds = self._held_as(label, now)
        if len({hold.board for hold in holds}) != 1:
            raise CommandError(f"no hold runs on {label!r}" if not holds else f"{label!r} names several held boards: give the value")
        for hold in holds:
            hold.cleared_at, hold.cleared_by, hold.cleared_why = now, by, why
            hold.save()
        self.stdout.write(f"{holds[0].label}: not held any more, by {by}: {why}")

    def _list(self, **options):
        now = timezone.now()
        running = BoardHold.objects.filter(cleared_at=None, until__gt=now)
        for hold in running:
            self.stdout.write(f"HELD   {hold.label}: {held_words(hold)}, by {hold.by}: {hold.why}")
        if not running:
            self.stdout.write("no board is held")
        for hold in BoardHold.objects.exclude(pk__in=running).order_by("-id")[:LISTED]:
            end = f"cleared {hold.cleared_at:%Y-%m-%d %H:%M} UTC by {hold.cleared_by}: {hold.cleared_why}" if hold.cleared_at \
                else f"until {hold.until:%Y-%m-%d %H:%M} UTC"
            self.stdout.write(f"ended  {hold.label}: from {hold.since:%Y-%m-%d %H:%M} UTC, {end}; by {hold.by}: {hold.why}")
