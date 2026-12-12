"""The page at a board's address while the board is not offered there (issue #217).

A board's page, with its controls, exists only while its Pi has checked in and its boot check has passed
(fleet.services.is_offered). Just after a Reset that is not so for some minutes, and a visitor who reloads then needs to
read that the board is restarting, not that the address does not exist. The answer stays a 404 for a program."""

import datetime

from django.shortcuts import render
from django.utils import timezone
from fleet.models import BootEvent, Machine
from fleet.services import machine_hosts, on_setup_port, reporting_machines
from fleet.timeago import said_ago_time
from management.fpga import report_boards

from .labels import label
from .pis import Pi, shown_here

# What can be said about a registered Pi whose board has no page now.
RESTARTING = "restarting"  # stopped checking in a short while ago: a Reset does that
GONE = "gone"  # stopped checking in longer ago than a restart takes
STARTING = "starting"  # checks in, its boot check has not begun
CHECKING = "checking"  # its boot check is running
STUCK = "stuck"  # started longer ago than that takes, and its check has not ended
FAILED = "failed"  # its boot check did not pass
HIDDEN = "hidden"  # its check passed and found nothing that this site has a page for
SETUP = "setup"  # on the site's setup port: never offered
ELSEWHERE = "elsewhere"  # its board is on the Tiny Tapeout site, never on this one

# The states that end by themselves: their page loads itself again until the board is back, or until a time below ends
# the state.
WAITING = (RESTARTING, STARTING, CHECKING)
RELOAD_SECONDS = 30

# Longer than any restart, and than any boot check: a Pi is back about two minutes after a Reset, and the longest check,
# a Tiny Tapeout board's, gets three more.
RESTART_WITHIN = datetime.timedelta(minutes=15)


def busy_since(pi):
    """When the Pi of that machine id began what it is doing while its board is not offered yet: its start, or its boot
    check when that was run again later. None when it has said neither."""
    check = BootEvent.objects.filter(machine=pi, stage="fpga-verifying").order_by("-id").first()
    times = [Machine.objects.get(pk=pi).booted_at, check and check.ts]
    return max((time for time in times if time is not None), default=None)


def away_state(machine, since, tt_url, now=None):
    """The state of one of fleet.services.reporting_machines() that no board page is made for. `since`: busy_since() of
    it; `tt_url`: its board's page on the Tiny Tapeout site, or ""."""
    now = now or timezone.now()
    if on_setup_port(machine["hostname"]):
        return SETUP
    if tt_url and not any(shown_here(board) for board in machine["last_boards"]):
        return ELSEWHERE
    if not machine["checked_in"]:
        return RESTARTING if now - machine["last_seen"] <= RESTART_WITHIN else GONE
    if machine["state"] == "pass":
        # A check that passed offers its Pi, and pibfpgas.pis.listed leaves out only one with nothing to show. Anything
        # else: the check ended between the question whether the board is offered and this one, so the next load has it
        return HIDDEN if machine["boards"] and not any(shown_here(board) for board in machine["boards"]) else CHECKING
    if machine["state"] not in ("", "verifying"):
        return FAILED
    if since is not None and now - since > RESTART_WITHIN:
        return STUCK
    return CHECKING if machine["state"] else STARTING


def board_names(machine):
    """(the names of the Pi's boards as their labels give them, the address of the first one's page on the Tiny Tapeout
    site or ""), by the newest of its reports that named a board: from before it restarted, usually. The boards this
    site shows, as its page names them; when it shows none, those that have a page on the Tiny Tapeout site. ("", "")
    when neither does: an entry that could not be read has no name to call it by."""
    if not machine["last_report"]:
        return "", ""
    reports = report_boards(BootEvent.objects.get(pk=machine["last_report"]).detail)
    found = [(label(report), shown_here(board)) for report, board in zip(reports, machine["last_boards"], strict=True)]
    shown = [board for board, here in found if here]
    named = shown or [board for board, _ in found if board.tt_url]
    return " + ".join(board.name for board in named if board.name), "" if shown or not named else named[0].tt_url


def away(request, hostname, uploading=False):
    """The 404 answer for the address of a board that is not offered: which board it is, what its Pi is doing and how
    long that takes; or that no board has this address. `uploading`: the visitor sent a file, so it says first that
    the file went nowhere, and stands until it is read."""
    pi = machine_hosts([hostname]).get(hostname)
    # none also when the Pi registered again, with another name or another Pi with its name, since the line above
    machines = reporting_machines([pi]) if pi is not None and Pi.from_hostname(hostname) else []
    if not machines:
        return render(request, "visitor/no_board.html", {"uploading": uploading}, status=404)
    machine = machines[0]
    name, tt_url = board_names(machine)
    since = busy_since(pi)
    state = away_state(machine, since, tt_url)
    return render(request, "visitor/away.html",
            {
                "state": state,
                "waiting": state in WAITING,
                "name": name or hostname,
                "hostname": hostname,
                "serial": machine["serial"],
                "query": machine["query"],
                "last_seen": said_ago_time(machine["last_seen"]) if state in (RESTARTING, GONE) else "",
                "since": said_ago_time(since) if state == STUCK else "",
                "reload_seconds": RELOAD_SECONDS if state in WAITING and not uploading else None,
                "tt_url": tt_url,
                "uploading": uploading,
                },
            status=404)
