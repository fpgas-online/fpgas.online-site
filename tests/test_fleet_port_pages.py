"""The pages of a serial number that more than one switch port has reported (fleet.ports), and what the pages of one
machine say and link with the setting on and off."""

import re
from types import SimpleNamespace

import pytest
from fleet.models import Machine
from management.views.machine import _label_images

from fleet import ports
from tests import awkward_fleet as fleet
from tests.test_fleet_port_attack import ATTACKER, registration, say
from tests.test_fleet_rows import switches_read  # noqa: F401

ACORN = f"/fleet/{fleet.ACORN}/"
HERE = "?port=pi-sw1-p10"


def get(path, host=fleet.WELLAND):
    return fleet.get(host, path)


def text(path):
    response = get(path)
    assert response.status_code == 200, (path, response.status_code)
    return response.content.decode()


@pytest.fixture
def on(db, settings, switches_read):  # noqa: F811
    settings.FLEET_MQTT = {**settings.FLEET_MQTT, "port_prefix": True}
    fleet.build(stamped=True)


def claim(serial=fleet.ACORN, beat=True):
    assert say("registration", serial, registration(serial)) == "registration"
    if beat:
        say("status", serial, {"online": True, "boot_id": "x", "uptime_s": 5})


def test_one_row_needs_no_port(on):
    page = text(ACORN)
    assert "Reported from port" in page and f'<td>pi-sw1-p10 <a href="{ACORN}"' in page
    assert re.sub(r"\d+ (s|min) ago", "", page) == re.sub(r"\d+ (s|min) ago", "", text(ACORN + HERE))
    assert get(ACORN + "rpi-hwid.json").status_code == get(ACORN + "machine.json").status_code == 200
    for wrong in (f"?port={ATTACKER}", "?port=", "?port=x"):
        for rest in ("", "machine.json", "rpi-hwid.json", "label.png", "label.pdf"):
            assert get(ACORN + rest + wrong).status_code == 404


def test_with_two_rows_the_reader_chooses(on):
    claim()
    page = text(ACORN)
    assert "Conflict:</strong> 2 switch ports" in page
    assert [f'href="{ACORN}?port={p}"' in page for p in ("pi-sw1-p10", ATTACKER)] == [True, True]
    assert "acorn-holly" not in page and "Registrations" not in page  # no machine's data
    for rest in ("machine.json", "rpi-hwid.json", "label.png?id=x", "label.pdf?id=x"):
        answer = get(ACORN + rest)
        assert answer.status_code == 409 and "pi-sw1-p10" in answer.content.decode()
    assert get(ACORN + "machine.json").json()["ports"] == ["pi-sw1-p10", ATTACKER]
    assert get(ACORN + "machine.json" + HERE).json()["verified_port"] == "pi-sw1-p10"
    assert get(ACORN + "rpi-hwid.json" + HERE).content != get(ACORN + f"rpi-hwid.json?port={ATTACKER}").content


def test_conflict_is_said_only_of_rows_that_check_in_now(on):
    claim(beat=False)
    page = text(ACORN)
    assert "Conflict" not in page and "2 records" in page
    # still no choice made: the Pi that is silent may be the one that is meant
    assert get(ACORN + "rpi-hwid.json").status_code == 409


def test_the_row_from_before_the_stamps_is_history_and_no_conflict(on, settings):
    with fleet.clock():
        Machine.objects.create(serial=fleet.ACORN, site="welland", hostname="pi-sw1-p10", online=True,
                               last_seen=fleet.NOW)
    page = text(ACORN)
    assert page.count("mgmt-test-pass") == 2 and "mgmt-test-fail" not in page  # both check in; one is history
    assert "Conflict" not in page and page.count("<td>history</td>") == page.count("<td>current</td>") == 1
    assert get(ACORN + "rpi-hwid.json").status_code == 200  # one current row: it is meant
    assert get(ACORN + "machine.json").json()["verified_port"] == "pi-sw1-p10"
    assert [m["verified_port"] for m in get("/fleet/registry.json").json()["machines"]
            if m["serial"] == fleet.ACORN] == ["pi-sw1-p10"]
    assert get(ACORN + "?port=").status_code == 200  # the history can be read
    settings.FLEET_MQTT = {**settings.FLEET_MQTT, "port_prefix": False}
    page = text(ACORN)  # off again: the one row with no stamp
    assert "Reported from port" not in page and "records" not in page


def test_every_link_to_a_machine_names_its_port(on):
    """So that no link changes when another Pi claims the serial."""
    registered = {(m.serial, m.verified_port) for m in ports.rows()}
    linked = set()
    for host, path in ((fleet.WELLAND, "/fleet/"), (fleet.WELLAND, "/management/"), (fleet.WELLAND, "/fpgas/pi-sw1-p10.html"),
                       (fleet.WELLAND, "/fpgas/pi-sw1-p12.html"), (fleet.WELLAND, "/management/switches/")):
        page = get(path, host).content.decode()
        links = [x for x in re.findall(r'"(/fleet/[^"]+)"', page) if re.match(r"/fleet/[^/?]+/", x)]
        assert links and all("?port=" in link for link in links), path
        linked |= {(a, b) for a, b in re.findall(r"/fleet/([0-9a-f]+)/\?port=([^#&\"]*)", page)}
    assert linked <= registered and len(linked) > 20
    urls = [m["url"] for s in get("/management/switches.json").json()["switches"] for p in s["ports"] for m in p["machines"]]
    assert urls and all("/?port=" in url for url in urls)
    document = get(ACORN + "machine.json" + HERE).json()
    assert document["page"].endswith(ACORN + HERE) and document["labels"]["label_input"].endswith("rpi-hwid.json" + HERE)


def test_a_labels_address_has_its_id_after_the_port():
    made = [SimpleNamespace(title="t", id="acorn x")]
    assert _label_images(made, "/a.png", "/a.pdf") == [("t", "/a.png?id=acorn+x", "/a.pdf?id=acorn+x")]
    assert _label_images(made, "/a.png?port=p", "/a.pdf?port=p") == [
        ("t", "/a.png?port=p&id=acorn+x", "/a.pdf?port=p&id=acorn+x")]


def test_the_pages_script_finds_its_own_port_not_the_serial(on):
    """switches.json can have one serial on two ports: the script on a Pi's page looks for its own row."""
    claim()
    fleet.Broker().lease(0.5, 1, 39, mac="2c:cf:67:ff:ff:ff")
    rows = {p["port"]: p["machines"] for p in get("/management/switches.json").json()["switches"][0]["ports"]}
    assert [(m["serial"], m["verified_port"]) for port in (10, 39) for m in rows[port]] == [
        (fleet.ACORN, "pi-sw1-p10"), (fleet.ACORN, ATTACKER)]
    assert f'serial = "{fleet.ACORN}", stamp = "pi\\u002Dsw1\\u002Dp10";' in text(ACORN + HERE)
    assert "m.serial === serial && m.verified_port === stamp" in text(ACORN + HERE)


def test_with_the_setting_off_nothing_says_port_prefix(db, switches_read):  # noqa: F811
    fleet.build()
    for path in (ACORN, "/fleet/", "/management/", "/management/switches/", "/fpgas/pi-sw1-p10.html"):
        page = text(path)
        assert "?port=" not in page and "Reported from port" not in page and "verified_port" not in page
    for path in ("/fleet/registry.json", "/management/switches.json", ACORN + "machine.json"):
        assert "verified_port" not in text(path) and "?port=" not in text(path)
    assert get(ACORN + "?port=anything").status_code == 200  # not read


def test_a_root_one_port_alone_names_marks_no_other_pi_as_old(on):
    claim()
    say("registration", fleet.ACORN, registration(fleet.ACORN, software={
        "nfsroot_build": '{"built": "2026-12-11T03:00:00+00:00", "commit": "fffffff", "image": "r9"}'}))
    line = next(x for x in text("/fleet/").split("<tr>") if ACORN + HERE in x)
    assert "older than the newest root" not in line
