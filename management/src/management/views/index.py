"""The management index: the state of this installation at a glance (Tim, 11 Oct 2026).

One table, rows grouped by area, failures first (severity, then area). Each row is a short value with a link to the
page that shows the detail. The areas:

* Boards: the Pis as a count per condition (fleet.services.condition, the rule the Pi table uses), each linking the
  Pi table (/fleet/) filtered to it, where every Pi is a row with its checks (Tim, 15 Oct 2026: "Why do both
  exist?": the Pis are listed on one page only);
* Switches: per switch, a row per kind of failure (management.inventory_check; the failures of a known cause in a row
  of their own, so a new fault does not hide behind it), or one row saying it is as the inventory says; a switch that
  does not answer is a failure row;
* Boot checks: the newest check across the fleet (a Pi whose check failed is a Boards row);
* Browser test: the newest completed run of the e2e workflow for this site (management.e2e); one older
  than e2e.STALE_AFTER, or none in the time read (e2e.NoTest), is a failure: the test stopped running. A run
  that observed nothing (every live test skipped, e2e.NOT_OBSERVED) is a failure row marked ⊘ "not observed":
  not a pass, and not "failed" (site issue 275).

Fail loud: a value the code does not know (a condition, a check name, a boot check result, a time in the future) is an
exception with the reason; the exception becomes a failure row naming it, never an "unknown" cell. An area whose
data cannot be read at all is one failure row for the area."""

import logging
import re
from dataclasses import dataclass
from datetime import datetime

from django.db.models import Max
from django.shortcuts import render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from fleet.models import BootEvent
from fleet.services import ATTENTION, CONDITIONS, MISSING, OPERATIONAL, SETUP_PORT_REASON, UNKNOWN, _of, on_setup_port
from fleet.timeago import ago_time, duration

from fleet import ports

from .. import e2e, fpga, inventory_check, localtime, states
from . import switches as switch_page

logger = logging.getLogger(__name__)

# State words (a word, or nothing to explain): the first column.
OK, FAILING, MISSING_WORD, WAITING = "ok", "failing", "missing", "waiting"
# Severity: the order of the failures at the top; the ok rows follow all of them.
ERROR, SWITCH_DOWN, BOARD_MISSING, BOARD_FAILING, SWITCH_PORTS, CHECK_FAILED, E2E_FAILED, BOARD_WAITING, FINE = range(9)
AREAS = ("Raspberry Pis", "Switches", "Boot checks", "Browser test")
# The names of a board's tests ("sdk", "dip-switches", "pin-id", "uart"): a word the code can show as it is.
CHECK_NAME = re.compile(r"[a-z0-9][a-z0-9_.-]{0,39}")
# Results of a boot check (fpga-verified detail["result"]) that mean the Pi is not offered and why.
BAD_RESULTS = {"fail": "failed", "error": "could not finish", "missing": "found no board", "unknown": "unreadable"}
# A boot check result as the Value column says it: the words the browser test row uses too ("passed", "failed").
RESULT_WORDS = {"pass": "passed", **BAD_RESULTS}
MAX_VALUE = 200  # characters of a row's value; the rest is in its title
TITLE_PORTS = 20  # failing ports named in a switch row's title
# A switch row's item for each kind of failure (management.inventory_check.KINDS).
KIND_WORDS = {"pvid": "PVID not the port's VLAN", "untagged": "untagged VLANs not as the inventory says",
              "trunk": "gateway trunk lacks board VLANs", "unread": "not read"}


@dataclass
class Row:
    severity: int
    state: str
    area: str
    item: str
    value: str
    link: str = ""
    title: str = ""
    seen: str = ""  # <time> html from fleet.timeago.ago_time, or ""
    sort_seen: int = 0  # the time as a number, for the sortable column
    value_cls: str = ""  # a value that is a result is a mark (✓ ✗ ⊘, management.states), its class here (#131)

    @property
    def failing(self):
        return self.severity < FINE

    @property
    def css(self):
        """The row's state as a condition key: the same marks and words as the Pis' (management.states, #131)."""
        return {OK: "operational", FAILING: "attention", MISSING_WORD: "missing", WAITING: "unknown"}[self.state]

    @property
    def mark(self):
        return states.MARKS[self.css]

    @property
    def word(self):
        return states.WORDS[self.css]


def _url(request, name, *args):
    """The page's address on this host, or "" when it does not exist here (not built yet, or not on this host)."""
    try:
        return reverse(name, args=args, urlconf=getattr(request, "urlconf", None))
    except NoReverseMatch:
        return ""


def _machine_url(request, name, machine):
    """_url() of a page about one machine: its serial, and its port where the gateway names it (fleet.ports.query)."""
    url = _url(request, name, machine.serial)
    return url and url + ports.query(machine.verified_port)


def _short(text):
    return text if len(text) <= MAX_VALUE else text[:MAX_VALUE - 1] + "…"


def _row(severity, state, area, item, value, link="", title="", moment=None):
    """One row. A time the page cannot show (further in the future than clocks differ) makes this item's row a
    failure naming it, and only this item's: the area's other rows stand. `value` is a count ("18 Pis"), a mark of a
    result (_mark: ✓ ✗ ⊘, its words the title), or for a failure of the page's own a reason that names it."""
    try:
        seen = ago_time(moment)
    except ValueError as exc:
        return Row(ERROR, FAILING, area, item, _short(str(exc)), link, str(exc))
    if isinstance(value, tuple):  # a result: (mark, css class)
        (mark, cls) = value
        return Row(severity, state, area, item, mark, link, title, seen, int(moment.timestamp()) if moment else 0,
                   f"mgmt-mark {cls}")
    return Row(severity, state, area, item, _short(value), link, title or (value if len(value) > MAX_VALUE else ""),
               seen, int(moment.timestamp()) if moment else 0)


def _error_row(area, exc, link=""):
    """An area (or one item of it) that could not be worked out: a failure row naming the reason."""
    reason = f"{type(exc).__name__}: {exc}" if not isinstance(exc, (e2e.E2EError, switch_page._Unavailable)) else str(exc)
    return _row(ERROR, FAILING, area, "this page", reason, link, reason)


# --- Boards ---------------------------------------------------------------------------------------------------


def _board_reason(host, now):
    """The short reason a Pi is not offered, as a value; ValueError for what the code does not know."""
    if host.condition not in CONDITIONS:
        raise ValueError(f"unknown condition {host.condition!r}")
    if host.condition == MISSING:
        return f"missing {duration(now - host.machine.last_seen)}"
    if host.restarting:  # UNKNOWN whatever its last boot's check said (fleet.services.restarting)
        return "restarting after a power cut"
    if host.condition == UNKNOWN:
        if host.state == "verifying":
            return "boot check running"
        if host.state == "":
            return "boot check not started"
        raise ValueError(f"waiting with boot check result {host.state!r}")
    if host.condition != ATTENTION:
        raise ValueError(f"condition {host.condition!r} is not a reason")
    if host.setup_port:
        return SETUP_PORT_REASON
    if not host.checked_in:
        return "asks for an address, does not check in" if host.asking_at else "stopped checking in"
    if host.stuck_since is not None:  # its check has not ended (fleet.services.stuck)
        return f"boot check not ended after {fpga.STUCK_MINUTES} min"
    names = list(dict.fromkeys(name for board in host.boards for name in board["failing"]))
    for name in names:
        if not CHECK_NAME.fullmatch(name):
            raise ValueError(f"check name {name!r} is not one the page knows how to show")
    if names:
        return ", ".join(names)
    if host.state not in BAD_RESULTS:
        raise ValueError(f"boot check result {host.state!r} is not one the page knows")
    return f"boot check {BAD_RESULTS[host.state]}"


def _pis(n):
    return f"{n} Pi" if n == 1 else f"{n} Pis"


# Each condition's row: (severity, state word) when it counts some Pis; a condition counting none is fine, except that
# no Pi offered is a failure.
COUNT_STATES = {OPERATIONAL: (FINE, OK), ATTENTION: (BOARD_FAILING, FAILING), MISSING: (BOARD_MISSING, MISSING_WORD),
                UNKNOWN: (BOARD_WAITING, WAITING)}
TITLE_PIS = 20  # Pis named in a count row's title


def _boards(request, now):
    """A row per condition with the number of Pis in it, linking the Pi table filtered to it; a Pi with a value the
    code does not know is a failure row of its own, naming it."""
    table = _url(request, "fleet-list") or _url(request, "management-fpgas")
    rows, counted = [], {c: [] for c in CONDITIONS}
    for host in fpga.hosts(now):
        try:
            if host.condition not in CONDITIONS:
                raise ValueError(f"unknown condition {host.condition!r}")
            why = "" if host.condition == OPERATIONAL else _board_reason(host, now)
        except ValueError as exc:
            item = f"{fpga.pi_label(host.machine)} on {fpga.port_text(host.machine)}"
            rows.append(_row(ERROR, FAILING, "Raspberry Pis", item, str(exc), _machine_url(request, "fleet-detail", host.machine),
                             str(exc), host.machine.last_seen))
            continue
        counted[host.condition].append(f"{fpga.pi_label(host.machine)}" + (f": {why}" if why else ""))
    for condition in CONDITIONS:
        pis = counted[condition]
        if pis:
            severity, state = COUNT_STATES[condition]
        elif condition == OPERATIONAL:
            severity, state = BOARD_FAILING, FAILING  # no Pi offered
        else:
            # no Pi in this condition: no row (the review of #133: "missing: 0 Pis" beside a green "operational" mark
            # read as two answers); the operational count is always shown, a row of none is a failure
            continue
        title = "; ".join(pis[:TITLE_PIS]) + (f"; and {len(pis) - TITLE_PIS} more" if len(pis) > TITLE_PIS else "")
        link = f"{table}?condition={condition}" if table and pis else ""
        rows.append(_row(severity, state, "Raspberry Pis", fpga.CONDITION_TITLES[condition], _pis(len(pis)), link, title))
    return rows


# --- Switches -------------------------------------------------------------------------------------------------


def _read_time(iso):
    """The reader's ISO 8601 read time as a datetime (None when it gave none); ValueError for one without an offset
    or not ISO 8601."""
    if not iso:
        return None
    moment = datetime.fromisoformat(iso)  # ValueError names the text
    if timezone.is_naive(moment):
        raise ValueError(f"switch read time {iso!r} has no offset")
    return moment


def _switches(request, now):
    page = _url(request, "management-switches")
    try:
        views = sorted(switch_page._read(), key=lambda v: (v.index is None, v.index or 0))
    except switch_page._Unavailable as exc:
        return [_row(SWITCH_DOWN, FAILING, "Switches", "all switches", states.FAILED, page, exc.message)]
    inventory = switch_page._inventory()
    rows = []
    for view in views:
        number = f"Switch {view.index}" if view.index is not None else "Switch"
        link = f"{page}#switch-{view.index}" if page and view.index is not None else page
        try:
            read = _read_time(view.read_at)
        except ValueError as exc:
            rows.append(_row(ERROR, FAILING, "Switches", number, str(exc), link, str(exc)))
            continue
        if not view.reachable:
            reason = view.error or "not answering"
            rows.append(_row(SWITCH_DOWN, FAILING, "Switches", number, states.FAILED, link, f"not answering: {reason}",
                             read))
            continue
        spec = switch_page._spec(inventory, view.index)
        if spec is None or spec is switch_page.NO_INVENTORY:
            why = "the switch inventory does not describe this switch, so its ports cannot be checked"
            rows.append(_row(SWITCH_PORTS, FAILING, "Switches", number, states.FAILED, link, f"not in the inventory: {why}",
                             read))
            continue
        failures = inventory_check.check(spec, view)
        if not failures:
            rows.append(_row(FINE, OK, "Switches", f"{number}: ports not as the inventory says",
                             "0 ports", link, "board ports have their own PVID and are untagged in it only; the "
                             "gateway trunk carries every board VLAN", read))
            continue
        # a row per kind of failure, and the failures of a known cause in a row of their own: a new fault does not
        # hide behind a known one
        groups = {}
        for failure in failures:
            known = inventory_check.KNOWN_CAUSES.get(failure.vlan)
            groups.setdefault((failure.kind, known), []).append(failure)
        # an unexplained fault above the known ones
        for (kind, known), group in sorted(groups.items(), key=lambda g: g[0][1] is not None):
            vlans = ", ".join(str(v) for v in sorted({f.vlan for f in group}))
            words = f"also untagged in VLAN {vlans} ({known[0]})" if known is not None else KIND_WORDS[kind]
            shown = "; ".join(f.text for f in group[:TITLE_PORTS])
            title = shown + (f"; and {len(group) - TITLE_PORTS} more" if len(group) > TITLE_PORTS else "")
            if known is not None:
                title += "; " + known[1]
            # the value is how many (#123: a count, the phrase is the title): ports, or the trunk's missing VLANs
            count = sum(f.count for f in group)
            unit = ("VLAN" if kind == "trunk" else "port") + ("" if count == 1 else "s")
            rows.append(_row(SWITCH_PORTS, FAILING, "Switches", f"{number}: {words}", f"{count} {unit}",
                             link, title, read))
    return rows


# --- Boot checks ----------------------------------------------------------------------------------------------


def _newest_checks():
    """[(machine, event)] the newest `fpga-verified` event of each machine (by arrival, as fleet.services does), in
    two queries however many machines there are. A machine on the setup / config port is left out: its own result is
    not the site's (it reads failed, reason "setup port", in the Boards rows), and the row says whether the fleet's
    checks are running."""
    newest = _of(BootEvent.objects.filter(stage="fpga-verified"), None).values("machine_id").annotate(last=Max("id")) \
        .values_list("last", flat=True)
    return [(event.machine, event) for event in
            BootEvent.objects.filter(id__in=list(newest)).select_related("machine").order_by("id")
            if not on_setup_port(event.machine.hostname)]


def _result(event):
    detail = event.detail
    if not isinstance(detail, dict) or not isinstance(detail.get("result"), str) or not detail["result"]:
        raise ValueError(f"the boot check event {event.id} of {event.machine.hostname or event.machine.serial} "
                         "has no result")
    return detail["result"]


def _boot_checks(request, now):
    checks = _newest_checks()
    if not checks:
        raise ValueError("no boot check has been reported by any Pi")
    results = [(machine, event, _result(event)) for machine, event in checks]
    machine, event, result = results[-1]  # the newest by arrival
    name = f"{fpga.pi_label(machine)} on {fpga.port_text(machine)}"
    # the newest check only: whether checks are running at all. A Pi whose check failed is counted in Boards already.
    # The value is the result, a value; which Pi it was is its title, and its link the Pi's page.
    return [_row(FINE if result == "pass" else CHECK_FAILED, OK if result == "pass" else FAILING, "Boot checks",
                 "newest check", states.PASSED if result == "pass" else states.FAILED,
                 _machine_url(request, "fleet-detail", machine), f"{RESULT_WORDS.get(result, f'gave {result}')}: {name}",
                 event.ts)]


# --- Browser test ---------------------------------------------------------------------------------------------


def _browser_test(request, now):
    site = e2e.site_name()
    item = f"{site} shared job of {e2e.WORKFLOW}"  # which job and site the row reads (the coordinator, 11 Oct)
    try:
        run = e2e.latest(site)
    except e2e.NoTest as exc:  # it read fine, and no run tested this site in that time: the test stopped running
        return [_row(E2E_FAILED, FAILING, "Browser test", item, states.NOT_RUN, e2e.WORKFLOW_URL, f"stopped: {exc}")]
    except e2e.E2EError as exc:
        return [_row(E2E_FAILED, FAILING, "Browser test", item, states.FAILED, e2e.WORKFLOW_URL,
                     f"cannot be read: {exc}")]
    if now - run["completed_at"] > e2e.STALE_AFTER:  # the test stopped running: an old result says nothing now
        why = f"no completed run for {duration(now - run['completed_at'])} (the last {run['result']})"
        return [_row(E2E_FAILED, FAILING, "Browser test", item, states.NOT_RUN, e2e.WORKFLOW_URL, f"stopped: {why}",
                     run["completed_at"])]
    if run["result"] == e2e.NOT_OBSERVED:  # it ran and saw nothing of the site: not a pass, and not a fault it saw
        return [_row(E2E_FAILED, FAILING, "Browser test", item, states.NOT_RUN, run["url"],
                     "not observed: every live test skipped", run["completed_at"])]
    passed = run["result"] == "passed"
    return [_row(FINE if passed else E2E_FAILED, OK if passed else FAILING, "Browser test", item,
                 states.PASSED if passed else states.FAILED, run["url"], run["result"], run["completed_at"])]


# --- The page -------------------------------------------------------------------------------------------------

BUILDERS = (("Raspberry Pis", _boards), ("Switches", _switches), ("Boot checks", _boot_checks),
            ("Browser test", _browser_test))


def rows(request, now=None):
    """Every row of the page, failures first: by severity, then by area, then as the area gave them."""
    now = now or timezone.now()
    found = []
    for area, build in BUILDERS:
        try:
            found.extend(build(request, now))
        except Exception as exc:  # the area's data could not be worked out: a failure row, never a silent gap
            logger.exception("management index: %s could not be worked out", area)
            found.append(_error_row(area, exc))
    return sorted(found, key=lambda r: (r.severity, AREAS.index(r.area)))


def index(request):
    # every time on the page in the installation's own zone (override, not activate: the worker's next request keeps
    # the site's own zone)
    with timezone.override(localtime.zone()):
        table = rows(request)
    return render(request, "management/index.html", {"rows": table})
