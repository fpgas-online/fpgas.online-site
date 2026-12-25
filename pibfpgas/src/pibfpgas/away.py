"""The page at a board's address while the board is not offered there (issue #217).

A board's page, with its controls, exists only while its Pi has checked in and its boot check has passed
(fleet.services.is_offered). Just after a Reset that is not so for some minutes, and a visitor who reloads then needs to
read that the board is restarting, not that the address does not exist. The answer stays a 404 for a program."""

import logging
from datetime import datetime, timedelta
from datetime import timezone as tz

from django.shortcuts import render
from django.utils import timezone
from fleet.models import BootEvent, GatewayRecord, Machine
from fleet.services import (
    RELOAD_SECONDS,
    RESTART_WITHIN,
    held,
    held_words,
    link_up_since_each,
    machine_hosts,
    on_setup_port,
    reporting_machines,
    stuck,
)
from fleet.timeago import said_ago_time
from management.fpga import report_boards

from .labels import label
from .pis import Pi, page_hold, shown_here

log = logging.getLogger(__name__)

# What can be said about a registered Pi whose board has no page now.
RESTARTING = "restarting"  # stopped checking in a short while ago: a Reset does that
GONE = "gone"  # stopped checking in longer ago than a restart takes
STARTING = "starting"  # checks in, its boot check has not begun
CHECKING = "checking"  # its boot check is running
STUCK = "stuck"  # started longer ago than that takes, and its check has not ended
FAILED = "failed"  # its boot check did not pass
HIDDEN = "hidden"  # its check passed and found nothing that this site has a page for
HELD = "held"  # it may work: somebody keeps it from visitors until a time (fleet.services.held)
SETUP = "setup"  # on the site's setup port: never offered
ELSEWHERE = "elsewhere"  # its board is on the Tiny Tapeout site, never on this one

# The states that end by themselves: their page loads itself again until the board is back, or until a time below ends
# the state.
WAITING = (RESTARTING, STARTING, CHECKING)
HELD_RELOAD_SECONDS = 300
# The states a power cycle may end, and nothing else a visitor can do: their page has a Reset (issue #249).
RESETTABLE = (GONE, STUCK, FAILED)


def away_state(machine, since, tt_url, now=None, link_up=None):
    """The state of one of fleet.services.reporting_machines() that no board page is made for. `since`: busy_since() of
    it (reporting_machines' "since"); `tt_url`: its board's page on the Tiny Tapeout site, or ""; `link_up`:
    link_up_since() of it."""
    now = now or timezone.now()
    if on_setup_port(machine["hostname"]):
        return SETUP
    if tt_url and not any(shown_here(board) for board in machine["last_boards"]):
        return ELSEWHERE
    if page_hold(machine["last_boards"], machine["holds"]) is not None:
        return HELD
    if not machine["checked_in"]:
        return RESTARTING if link_up is not None or now - machine["last_seen"] <= RESTART_WITHIN else GONE
    if machine["state"] == "pass":
        # A check that passed offers its Pi, and pibfpgas.pis.listed leaves out only one with nothing to show. Anything
        # else: the check ended between the question whether the board is offered and this one, so the next load has it
        return HIDDEN if machine["boards"] and not any(shown_here(board) for board in machine["boards"]) else CHECKING
    if machine["state"] not in ("", "verifying"):
        return FAILED
    if stuck(machine["state"], machine["checked_in"], since, now):  # the registry's "attention" by the same rule
        return STUCK
    return CHECKING if machine["state"] else STARTING


def away_states(machines, now):
    """[(state, link_up)] of those machines, each a (machine, since, tt_url) as away_state() takes them; `link_up`: when
    its port came up (link_up_since()), where its page says so, else None. A board's page and the list of boards both
    ask here, so that they cannot say different things of one board. One query for the ports of all of them.

    A Pi counts as checked in for some minutes after its power was cut (CHECKED_IN_WITHIN); the switch knows at once. So
    for one that is STUCK or FAILED, a port that came up after the Pi was last heard is a new start: RESTARTING, and a
    Reset now would cut it short."""
    ups = link_up_since_each({machine["machine"]: machine["last_seen"] for machine, _, _ in machines}, now)
    found = []
    for machine, since, tt_url in machines:
        link_up = ups[machine["machine"]]
        state = away_state(machine, since, tt_url, now, None if machine["checked_in"] else link_up)
        if state in (STUCK, FAILED) and link_up is not None:
            state = RESTARTING
        found.append((state, link_up if state == RESTARTING or not machine["checked_in"] else None))
    return found


def board_names(machine):
    """(the names of the Pi's boards as their labels give them, the address of the first one's page on the Tiny Tapeout
    site or ""), by the newest of its reports that named a board: from before it restarted, usually. The boards this
    site shows, as its page names them; when it shows none, those that have a page on the Tiny Tapeout site. ("", "")
    when neither does: an entry that could not be read has no name to call it by."""
    if not machine["last_report"]:
        return "", ""
    return names_in(machine, BootEvent.objects.get(pk=machine["last_report"]).detail)


def names_in(machine, detail):
    """board_names(), from the detail of that report; None: there is none."""
    if detail is None:
        return "", ""
    reports = report_boards(detail)
    found = [(label(report), shown_here(board)) for report, board in zip(reports, machine["last_boards"], strict=True)]
    shown = [board for board, here in found if here]
    named = shown or [board for board, _ in found if board.tt_url]
    return " + ".join(board.name for board in named if board.name), "" if shown or not named else named[0].tt_url


def not_ready(cards):
    """The boards that will probably be offered again within minutes, for the list of boards: {"name", "hostname",
    "state", "cut", "held"} of each, by name; `state` is one of WAITING, or HELD with "held" until when; "cut": its
    power was cut since its Pi's last beat (reporting_machines' "cut"), so its page says that it is restarting.
    Somebody who pressed Reset looks for theirs there. `cards`: the boards the list offers; one that was moved is left
    to the Pi it is on now.

    A Pi that was silent for longer than a restart takes comes in once it checks in; its page knows earlier, by the
    records of its port. Each board is in the state its page gives it (away_states()).

    The number of queries does not depend on how many boards there are."""
    now = timezone.now()
    lately = set(Machine.objects.filter(last_seen__gte=now - RESTART_WITHIN).values_list("pk", flat=True)) | set(held())
    # a hostname is what a Pi says of itself: only one that names a port can be an address here. An offered Pi is
    # not ready only when its page is held: a hold on its Tiny Tapeout board alone leaves the page offered
    waiting = [machine for machine in reporting_machines(lately)
               if (not machine["offered"] or page_hold(machine["last_boards"], machine["holds"]) is not None)
               and Pi.from_hostname(machine["hostname"])]
    details = dict(BootEvent.objects.filter(pk__in=[machine["last_report"] for machine in waiting])
                   .values_list("pk", "detail"))
    offered = {card.title for card in cards if card.ids}
    named = [(machine, *names_in(machine, details.get(machine["last_report"]))) for machine in waiting]
    states = away_states([(machine, machine["since"], tt_url) for machine, _, tt_url in named], now)
    # the restarting ones whose power was cut since their last beat: the list says "restarting", as their pages do;
    # the cut is of the same read as the rest of the entry (reporting_machines, site issue 331)
    found = []
    for (machine, name, _), (state, _) in zip(named, states, strict=True):
        if name and name not in offered and state in (*WAITING, HELD):
            hold = page_hold(machine["last_boards"], machine["holds"]) if state == HELD else None
            found.append({"name": name, "hostname": machine["hostname"], "state": state,
                          "cut": state == RESTARTING and machine["cut"] is not None,
                          "held": held_words(hold) if hold else "", "hold": hold, "last": machine["last_report"]})
    last = {board["hold"]: board["last"] for board in sorted(found, key=lambda board: board["last"]) if board["hold"]}
    found = [board for board in found if board["last"] == last.get(board.pop("hold"), board["last"])]
    return sorted(found, key=lambda board: (board["name"], board["hostname"]))


# Who switched a port's power on again, by fpgas.online-poe's name for it (snmp_switch.owed.BY_*), in the words of the
# port's own status log lines (poe's README, "What a board page can state of a power cycle").
SWITCHED_ON_BY = {
    "reset": "by the Reset",
    "cycle": "by the site's power cycle",
    "poller": "by the switch poller",
    "hand": "by hand",
}
# A power-cycle lease release this long after a kept cycle's on is a later cut: the kept on is then not the port's last,
# and is not said. The cycle's own release comes after its off, which is before its on, or, where the on comes in the
# same request, a moment after it (poe releases the lease in the background).
LATER_CUT_AFTER = timedelta(seconds=30)


def power_cycle_records(pi):
    """(owed, last_cycle) of `pi`'s port, as fpgas.online-poe keeps them (snmp_switch.owed): the on a power cycle still
    owes the port ({"due", ...}) and the last poe cycle that ended within its KEEP_FINISHED ({"on_at", "by", ...}),
    each None when there is none. (None, None), logged, when they cannot be read: the page then says nothing of the
    port's power, which is never untrue."""
    from snmp_switch import owed
    from snmp_switch.switches import PoeConfigError, PoeNotABoardPort, PoeRequestError, requested_port

    try:
        ref = requested_port({"port": pi.port, "switch": pi.switch})
        records = owed.owed(ref), owed.last_cycle(ref)
    except (PoeConfigError, PoeNotABoardPort, PoeRequestError) as e:
        log.warning("%s: the power cycle records could not be read: %s", pi.hostname, e)
        return None, None
    if any(r is not None and not isinstance(r, dict) for r in records):
        # poe writes only dicts: anything else in the store is not its record, and neither record is then trusted
        log.warning("%s: the power cycle records could not be read: not poe's records: %r", pi.hostname, records)
        return None, None
    return records


def epoch_time(value):
    """A datetime of `value`, seconds since the epoch as poe keeps its times; None for anything else."""
    if type(value) not in (int, float) or not 0 < value < 2**40:
        return None
    return datetime.fromtimestamp(value, tz.utc)


def utc_clock(moment):
    """"HH:MM:SS UTC", as the board page's status log gives every clock."""
    return moment.strftime("%H:%M:%S UTC")


def power_words(machine_id, pi, now):
    """What the page of a board that is restarting says of its port's power (site issue 303), from poe's records only,
    so it never says a cut or an on that the switch did not confirm. Each record says so by its "off_at", set only once
    the switch confirmed the off (snmp_switch.owed.reschedule; a kept cycle whose off was not answered has none: site
    issue 310), and nothing is said from a record without it:
    - while a power cycle owes the port an on: when that on is due ("power_due"), and whether that time has passed;
    - after the on: when the power was switched on again and by whom ("power_on", "power_by"), from the cycle poe
      kept, unless the gateway recorded a later cut of the port (a power-cycle lease release LATER_CUT_AFTER past it):
      that cycle is then not the port's last;
    - nothing else, also when the records cannot be read."""
    pending, done = power_cycle_records(pi)
    if pending is not None:
        due = epoch_time(pending.get("due"))
        if due is None or epoch_time(pending.get("off_at")) is None:
            return {}  # the off is still being sent, or was never confirmed
        return {"power_due": utc_clock(due), "power_due_passed": due <= now}
    if done is None:
        return {}
    on_at = epoch_time(done.get("on_at"))
    by = SWITCHED_ON_BY.get(done.get("by"))
    if on_at is None or by is None or epoch_time(done.get("off_at")) is None:
        return {}  # an off the switch did not answer: whether the power was cut is not known
    later = GatewayRecord.objects.filter(machine=machine_id, kind="lease", doc__event="released",
                                         doc__cause="power-cycle", at__gt=on_at + LATER_CUT_AFTER).exists()
    return {} if later else {"power_on": said_ago_time(on_at), "power_by": by}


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
    since = machine["since"]  # of the same read as the rest of the entry (reporting_machines)
    now = timezone.now()
    [(state, link_up)] = away_states([(machine, since, tt_url)], now)
    hold = page_hold(machine["last_boards"], machine["holds"]) if state == HELD else None
    # the gateway's record that its power was cut since its last beat (fleet.services.checked_in leaves it out), of
    # the same read as the rest of the entry (reporting_machines, site issue 331)
    cut = machine["cut"] if state == RESTARTING else None
    power = power_words(machine["machine"], Pi.from_hostname(hostname), now) if state in WAITING else {}
    reload_seconds = None
    if state in WAITING:
        reload_seconds = RELOAD_SECONDS
    elif state == HELD:  # at its end; now and then before that, as it can be cleared
        reload_seconds = min(max(int((hold.until - now).total_seconds()) + 1, RELOAD_SECONDS), HELD_RELOAD_SECONDS)
    return render(request, "visitor/away.html",
            {
                "state": state,
                "held": held_words(hold) if hold else "",
                "waiting": state in WAITING,
                "name": name or hostname,
                "hostname": hostname,
                "serial": machine["serial"],
                "query": machine["query"],
                "last_seen": said_ago_time(machine["last_seen"]) if state in (RESTARTING, GONE) else "",
                "link_up": said_ago_time(link_up) if link_up is not None else "",
                "cut_at": said_ago_time(cut) if cut is not None else "",
                "since": said_ago_time(since) if state == STUCK else "",
                "reload_seconds": None if uploading else reload_seconds,
                "tt_url": tt_url,
                "uploading": uploading,
                "pi": Pi.from_hostname(hostname) if state in RESETTABLE else None,
                "again_seconds": RELOAD_SECONDS,
                **power,
                },
            status=404)
