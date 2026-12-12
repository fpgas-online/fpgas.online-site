"""The setup / config port (Tim, 18 Oct 2026: "The device should never be shown on the front page of fpgas.online (It
should always be marked as failed)."; fpgas.online-infra docs/pi/setup-port.md).

A machine registered as pi-sw<s>-p<SETUP_PORT> is never offered, whatever its own check reported, and every page
that shows its check says failed, reason "setup port". These fail if any page that offers a board, or any producer of
a machine's check state, stops applying the rule, or if a site with no setup port loses its port 1.
"""

import re

import pytest
from django.test import Client
from django.utils import timezone
from fleet.models import BootEvent, Machine
from fleet.services import ATTENTION, OPERATIONAL, on_setup_port, setup_port_state
from management.views.index import _board_reason

from fleet import services
from management import fpga
from tests.fleet_pis import by_serial, machine, verified_pi, verifying

WELLAND = "welland.fpgas.online"


@pytest.fixture(autouse=True)
def site(settings):
    settings.DOMAIN_NAME = WELLAND
    settings.PI_PW = "cGFzc3dvcmQ="
    settings.MANAGEMENT_TIME_ZONE = "Australia/Adelaide"
    settings.SETUP_PORT = 1
    return settings


@pytest.mark.parametrize("hostname, want", [
    ("pi-sw1-p1", True), ("pi-sw2-p1", True), ("pi-sw2-p1.welland.fpgas.online", True),
    ("pi-sw1-p10", False), ("pi-sw1-p11", False), ("pi-sw1-p2", False), ("pi-sw1-p01", False),
    ("pi1", False), ("", False), (None, False),
])
def test_the_setup_port_is_named_by_the_port_in_the_registered_name(hostname, want):
    assert on_setup_port(hostname) is want


def test_a_site_with_no_setup_port_has_none(site):
    site.SETUP_PORT = None
    assert not on_setup_port("pi-sw1-p1")
    assert setup_port_state("pass", "pi-sw1-p1") == "pass"


@pytest.mark.parametrize("state", ["pass", "verifying", "", "fail", "missing", "unknown"])
def test_its_check_reads_failed_whatever_the_pi_reported(state):
    assert setup_port_state(state, "pi-sw2-p1") == "fail"
    assert setup_port_state(state, "pi-sw2-p2") == state


@pytest.mark.django_db
def test_a_passed_pi_on_the_setup_port_is_offered_nowhere():
    verified_pi("pi-sw1-p1", ("acorn", "cle215+"), serial="setup")
    verified_pi("pi-sw1-p2", ("acorn", "cle215+"), serial="normal")
    assert by_serial(services.offered_hosts()) == {"pi-sw1-p2": "normal"}
    assert set(services.offered_checks()) == {"pi-sw1-p2"}
    assert by_serial(services.fpga_states()) == {"setup": "fail", "normal": "pass"}
    assert by_serial(services.fpga_reports())["setup"][0] == "fail"
    reporting = {m["serial"]: m for m in services.reporting_machines()}
    assert reporting["setup"]["offered"] is False and reporting["setup"]["state"] == "fail"
    assert reporting["normal"]["offered"] is True
    # the board pages: not on the list, no page of its own
    c = Client(HTTP_HOST=WELLAND)
    listing = c.get("/fpgas/").content.decode()
    assert 'data-hostname="pi-sw1-p2"' in listing and "pi-sw1-p1<" not in listing
    assert c.get("/fpgas/pi-sw1-p1.html").status_code == 404


@pytest.mark.django_db
def test_the_dashboards_mark_it_failed_with_the_reason_setup_port():
    verified_pi("pi-sw2-p1", ("acorn", "cle215+"), serial="setup")
    (host,) = [h for h in fpga.hosts() if h.machine.serial == "setup"]
    assert host.setup_port and host.state == "fail" and host.condition == ATTENTION
    assert host.why == "setup port"
    assert _board_reason(host, None) == "setup port"
    c = Client(HTTP_HOST=WELLAND)
    page = c.get("/fleet/setup/").content.decode()
    assert 'title="needs attention: setup port"' in page  # State
    assert "> not offered: setup port</span>" in page  # Offered
    assert re.search(r"> failed, [^<]*: setup port</span>", page)  # Boot check
    fleet = c.get("/management/fpgas/", follow=True).content.decode()
    assert ": setup port" in fleet
    registry = c.get("/fleet/registry.json").json()
    (row,) = [m for m in registry["machines"] if m["serial"] == "setup"]
    assert row["offered"] is False and row["condition"] == "attention" and row["check"]["result"] == "fail"


@pytest.mark.django_db
def test_it_reads_failed_before_its_check_starts_and_while_it_runs():
    machine("quiet", "pi-sw1-p1")
    verifying(machine("busy", "pi-sw2-p1"))
    rows = {h.machine.serial: h for h in fpga.hosts()}
    for serial in ("quiet", "busy"):
        assert rows[serial].state == "fail" and rows[serial].condition == ATTENTION and rows[serial].why == "setup port"
    assert by_serial(services.fpga_states()) == {"busy": "fail"}  # "quiet" sent nothing this boot: offered by no page either
    assert {m["serial"]: m["state"] for m in services.reporting_machines()} == {"quiet": "fail", "busy": "fail"}


@pytest.mark.django_db
def test_moved_off_the_setup_port_it_is_offered_again(site):
    m = verified_pi("pi-sw1-p1", ("acorn", "cle215+"), serial="moved")
    assert services.offered_hosts() == {}
    m.hostname = "pi-sw1-p3"  # its next boot, on another port, registers that port's name
    m.save()
    assert by_serial(services.offered_hosts()) == {"pi-sw1-p3": "moved"}
    (host,) = fpga.hosts()
    assert host.condition == OPERATIONAL and not host.setup_port


@pytest.mark.django_db
def test_with_no_setup_port_port_1_is_an_ordinary_port(site):
    site.SETUP_PORT = None
    verified_pi("pi-sw1-p1", ("acorn", "cle215+"), serial="one")
    assert by_serial(services.offered_hosts()) == {"pi-sw1-p1": "one"}



@pytest.mark.django_db
def test_the_index_newest_check_row_leaves_the_setup_port_out():
    from management.views import index

    verified_pi("pi-sw1-p2", ("acorn", "cle215+"), serial="normal")
    verified_pi("pi-sw1-p1", ("acorn", "cle215+"), serial="setup")  # the newest by arrival
    assert [m.serial for m, _ in index._newest_checks()] == ["normal"]


@pytest.mark.django_db
def test_the_device_pages_boot_history_reads_failed_for_this_boot_on_the_setup_port():
    verified_pi("pi-sw1-p1", ("acorn", "cle215+"), serial="setup")
    page = Client(HTTP_HOST=WELLAND).get("/fleet/setup/").content.decode()
    history = page[page.index('<h3 id="boot-checks">Boot checks</h3>'):]
    history = history[:history.index("</table>")]
    row = [r for r in history.split("<tr")[1:] if "<td" in r and "mgmt-groups" not in r][0]  # newest first: this boot
    # the Result cell of the boot it is running: ✗ failed, setup port (its board keeps its own result)
    assert 'title="failed: setup port"' in row


@pytest.mark.django_db
def test_tinytapeout_says_setup_port_for_a_board_on_it():
    serial = "a2961e5cac65b25f"
    verified_pi("pi-sw2-p1", ("tt", "tt-fpga", {"usb_serial": serial, "chip": "fpga", "sdk": "3.1.0"}))
    c = Client(HTTP_HOST="tinytapeout.fpgas.online")
    assert "not offered: setup port" in c.get("/").content.decode()
    html = c.get(f"/board/tt-{serial}/").content.decode()
    assert "its Raspberry Pi is on the setup / config port" in html and "Somebody at the site has to move it." in html
    assert 'id="tt-commander"' not in html and 'id="tt-upload"' not in html  # no visitor controls
    assert "<dt>Boot check</dt><dd>failed: setup port; checked when its Raspberry Pi last started, <time" in html and "until its Raspberry Pi's boot check" not in html
    # a restart leaves it on that port: the same words while its next check runs
    m = Machine.objects.get(hostname="pi-sw2-p1")
    m.last_boot_id = "next"
    m.save()
    BootEvent.objects.create(machine=m, boot_id="next", stage="fpga-verifying", ts=timezone.now(), detail={})
    again = c.get(f"/board/tt-{serial}/").content.decode()
    assert "Somebody at the site has to move it." in again and "not ready" not in again
    assert "<dt>Boot check</dt><dd>failed: setup port</dd>" in again
    card = c.get("/").content.decode()
    assert "not offered: setup port" in card and "not ready" not in card


@pytest.mark.django_db
def test_registry_json_carries_setup_port():
    verified_pi("pi-sw1-p1", ("acorn", "cle215+"), serial="setup")
    verified_pi("pi-sw1-p2", ("acorn", "cle215+"), serial="normal")
    rows = {m["serial"]: m for m in Client(HTTP_HOST=WELLAND).get("/fleet/registry.json").json()["machines"]}
    assert rows["setup"]["setup_port"] is True and rows["normal"]["setup_port"] is False


@pytest.mark.parametrize("value, ok", [("1", True), ("48", True), ("", True), ("0", False), ("01", False),
                                       ("abc", False), (" 1", False), ("1000", False)])
def test_a_setup_port_that_is_not_a_port_number_stops_the_site(value, ok):
    import os
    import subprocess
    import sys

    env = {**os.environ, "FPGAS_SETUP_PORT": value}
    run = subprocess.run([sys.executable, "-c", "import pib.settings as s; print(s.SETUP_PORT)"], env=env,
                         capture_output=True, text=True)
    if ok:
        assert run.returncode == 0, run.stderr
        assert run.stdout.strip() == (value or "None")
    else:
        assert run.returncode != 0 and "is not a port number" in run.stderr
