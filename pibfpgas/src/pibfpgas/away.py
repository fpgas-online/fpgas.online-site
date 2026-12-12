"""The page at a board's address while the board is not offered there (issue #217).

A board's page, with its controls, exists only while its Pi has checked in and its boot check has passed
(fleet.services.is_offered). Just after a Reset that is not so for some minutes, and a visitor who reloads then needs to
read that the board is restarting, not that the address does not exist. The answer stays a 404 for a program."""

import datetime

from django.conf import settings
from django.shortcuts import render
from django.utils import timezone
from fleet.models import BootEvent
from fleet.services import machine_hosts, on_setup_port, reporting_machines
from fleet.timeago import ago_time
from management.fpga import report_boards

from .labels import label
from .pis import Pi, is_tiny_tapeout, shown_here

# What can be said about a registered Pi whose board has no page now.
RESTARTING = "restarting"  # stopped checking in a short while ago: a Reset does that
GONE = "gone"  # stopped checking in longer ago than a restart takes
STARTING = "starting"  # checks in, its boot check has not begun
CHECKING = "checking"  # its boot check is running
FAILED = "failed"  # its boot check did not pass
SETUP = "setup"  # on the site's setup port: never offered
ELSEWHERE = "elsewhere"  # its board is on the Tiny Tapeout site, never on this one

# The states that end by themselves: their page loads itself again until the board is back.
WAITING = (RESTARTING, STARTING, CHECKING)
RELOAD_SECONDS = 30

# Longer than any restart: a Pi is back about two minutes after a Reset.
RESTART_WITHIN = datetime.timedelta(minutes=15)


def away_state(machine, now=None):
    """The state of one of fleet.services.reporting_machines() that no board page is made for."""
    boards = machine["last_boards"]
    if on_setup_port(machine["hostname"]):
        return SETUP
    if not any(shown_here(board) for board in boards) and any(is_tiny_tapeout(board) for board in boards):
        return ELSEWHERE
    if not machine["checked_in"]:
        return RESTARTING if (now or timezone.now()) - machine["last_seen"] <= RESTART_WITHIN else GONE
    # "pass": the check ended between the question whether the board is offered and this one, so the next load has it
    return {"": STARTING, "verifying": CHECKING, "pass": CHECKING}.get(machine["state"], FAILED)


def board_names(machine):
    """(the names of the Pi's boards as their labels give them, the address of the first one's page on the Tiny Tapeout
    site or ""), by the newest of its reports that named a board: from before it restarted, usually. The boards this
    site shows, as its page names them; all of them when it shows none."""
    if not machine["last_report"]:
        return "", ""
    reports = report_boards(BootEvent.objects.get(pk=machine["last_report"]).detail)
    shown = [report for report, board in zip(reports, machine["last_boards"], strict=True) if shown_here(board)]
    labels = [label(board) for board in shown or reports]
    return (" + ".join(board.name for board in labels if board.name),
            next((board.tt_url for board in labels if board.tt_url), ""))


def away(request, hostname, uploading=False):
    """The 404 answer for the address of a board that is not offered: which board it is, what its Pi is doing and how
    long that takes; or that no board has this address. `uploading`: the visitor sent a file, so it says first that
    the file went nowhere."""
    serial = machine_hosts([hostname]).get(hostname)
    if serial is None or Pi.from_hostname(hostname) is None:
        return render(request, "visitor/no_board.html", {"uploading": uploading}, status=404)
    (machine,) = reporting_machines([serial])
    state = away_state(machine)
    name, tt_url = board_names(machine)
    return render(request, "visitor/away.html",
            {
                "state": state,
                "name": name or hostname,
                "hostname": hostname,
                "serial": serial,
                "last_seen": ago_time(machine["last_seen"]) if state in (RESTARTING, GONE) else "",
                "reload_seconds": RELOAD_SECONDS if state in WAITING else None,
                "tt_url": tt_url or f"https://{settings.TTSITE_HOST}/",
                "uploading": uploading,
                },
            status=404)
