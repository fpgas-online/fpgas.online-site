"""Which Pi root image each Pi registered from (#43): the Pi table's Root column, the Pi's own page, registry.json and
machine.json, from the registration's software.nfsroot_build (fpgas.online-setup-pi, fleet-scripts/collect.py)."""

import datetime
import json
import re
from types import SimpleNamespace

import pytest
from django.test import Client
from fleet.models import HardwareSnapshot

from management import rootbuild
from tests.test_management_fpgas import REAL, pi

OLD = {"built": "2026-12-10T03:00:00+00:00", "commit": "b2ae09f"}
NEW = {"built": "2026-12-12T03:00:00+00:00", "commit": "1493440", "image": "bookworm-armhf-20261212-1493440"}
NAMES = {"pi-sw2-p33": OLD, "pi-sw2-p42": NEW, "pi-sw2-p46": None}


def register(machine, sent):
    """The machine's registration with `sent` as its nfsroot-build.json: a dict, text as it is, or None for a root
    without the file, which collect.py sends as ""."""
    text = json.dumps(sent) if isinstance(sent, dict) else sent or ""
    machine.latest_snapshot = HardwareSnapshot.objects.create(
        machine=machine, fingerprint="f", document={"software": {"nfsroot_build": text}})
    machine.save()
    return machine


def get(path):
    return Client(HTTP_HOST="welland.fpgas.online").get(path, follow=True)


def cell(html, serial):
    """(attributes, text) of the Root cell in the row of a serial."""
    row = next(r for r in html.split("<tr>") if f"/fleet/{serial}/" in r)
    found = re.search(r'<td class="mgmt-c-root([^>]*)>(.*?)</td>', row, re.S)
    return found.groups() if found else None


@pytest.fixture(autouse=True)
def site(settings):
    settings.DOMAIN_NAME = "welland.fpgas.online"
    settings.MANAGEMENT_TIME_ZONE = "Australia/Adelaide"


@pytest.fixture
def fleet(db):
    return {name: register(pi(name, REAL["pi-sw2-p46"]), sent) for name, sent in NAMES.items()}


def test_the_table_shows_each_pis_root_and_marks_one_older_than_the_newest(fleet):
    html = get("/fleet/").content.decode()
    attrs, text = cell(html, fleet["pi-sw2-p42"].serial)
    assert "mgmt-root-old" not in attrs and "2026-12-12 13:30:00 ACDT, image bookworm-armhf-20261212-1493440, commit 1493440" in attrs and "12 Dec 13:30" in text  # in the site's own zone
    attrs, text = cell(html, fleet["pi-sw2-p33"].serial)
    assert "mgmt-root-old" in attrs and "b2ae09f" in attrs and "10 Dec 13:30" in text
    assert "older than the newest root a Pi here reports (12 Dec 13:30)" in attrs and "older" in text  # not by colour alone
    attrs, text = cell(html, fleet["pi-sw2-p46"].serial)
    assert "mgmt-root-old" not in attrs and text == "–" and "its registration names no root" in attrs


def test_a_missing_pi_neither_sets_the_newest_root_nor_is_marked(db):
    """It reports nothing now: a live Pi is not old because a Pi that left once ran a newer root."""
    here = register(pi("pi-sw2-p33", REAL["pi-sw2-p46"]), OLD)
    gone = register(pi("pi-sw2-p42", REAL["pi-sw2-p46"], seen_ago=60 * 7), NEW)
    older_gone = register(pi("pi-sw2-p46", REAL["pi-sw2-p46"], seen_ago=60 * 7), {**OLD, "built": "2026-11-01T00:00:00+00:00"})
    html = get("/fleet/").content.decode()
    for m in (here, gone, older_gone):
        assert "mgmt-root-old" not in cell(html, m.serial)[0]
    assert html.count('<td colspan="11">') == 2  # the table of the missing Pis has the column too


def test_a_filter_keeps_the_mark_of_an_old_root(fleet):
    """The newest is of every Pi that is here, also one the filter hides."""
    other = register(pi("pi-sw2-p47", REAL["pi-sw2-p33"]), OLD)
    html = get("/fleet/?condition=attention").content.decode()
    assert fleet["pi-sw2-p42"].serial not in html and "mgmt-root-old" in cell(html, other.serial)[0]


def test_two_builds_of_the_same_time_are_both_the_newest(db):
    pis = [register(pi(n, REAL["pi-sw2-p46"]), {**NEW, "commit": c}) for n, c in
           (("pi-sw2-p33", "aaaaaaa"), ("pi-sw2-p42", "bbbbbbb"))]
    html = get("/fleet/").content.decode()
    assert all("mgmt-root-old" not in cell(html, m.serial)[0] for m in pis)


def test_the_root_column_sorts_by_when_the_root_was_built(fleet):
    html = get("/fleet/").content.decode()
    keys = [int(re.search(r'data-sort="(\d+)"', cell(html, fleet[n].serial)[0])[1]) for n in
            ("pi-sw2-p46", "pi-sw2-p33", "pi-sw2-p42")]
    assert keys == sorted(keys) and keys[0] == 0 < keys[1] < keys[2]


def test_no_root_column_while_no_pi_reports_a_root(db):
    """A column of dashes says nothing: no Pi root carried the file before 12 Dec 2026."""
    register(pi("pi-sw2-p42", REAL["pi-sw2-p46"]), None)
    html = get("/fleet/").content.decode()
    assert "mgmt-c-root" not in html and ">Root</th>" not in html and '<td colspan="10">' in html


def test_the_group_row_spans_the_root_column(fleet):
    html = get("/fleet/").content.decode()
    assert '<td colspan="11">' in html and ">Root</th>" in html


def test_the_pis_own_page_names_its_root(fleet):
    html = get(f"/fleet/{fleet['pi-sw2-p42'].serial}/").content.decode()
    row = re.search(r"<tr><th[^>]*><a[^>]*>Root</a></th>(.*?)</tr>", html, re.S)[1]
    assert "12 Dec 13:30" in row and "1493440" in row
    html = get(f"/fleet/{fleet['pi-sw2-p46'].serial}/").content.decode()
    assert ">–</td>" in re.search(r"<tr><th[^>]*><a[^>]*>Root</a></th>(.*?)</tr>", html, re.S)[1]


def test_both_json_documents_have_the_root(fleet):
    machines = {m["serial"]: m["root"] for m in get("/fleet/registry.json").json()["machines"]}
    for name, sent in NAMES.items():
        serial = fleet[name].serial
        expected = sent and {"image": None, **sent, "error": None}
        assert machines[serial] == expected
        assert get(f"/fleet/{serial}/machine.json").json()["machine"]["root"] == expected


@pytest.mark.django_db
@pytest.mark.parametrize("sent,why", [
    ("{not json", "not JSON"), ("[1]", "not an object"), ('{"built": "soon", "commit": "b2ae09f"}', "built"),
    ('{"built": "2026-12-12T03:00:00", "commit": "b2ae09f"}', "offset"), ('{"commit": "b2ae09f"}', "built"),
    ('{"built": "2026-12-12T03:00:00+00:00", "commit": "<b>"}', "commit"),
    ('{"built": "2026-12-12T03:00:00+00:00"}', "commit"), ('{"built": "9999-12-31T23:59:59-12:00", "commit": "b2ae09f"}',
                                                          "built")])
def test_a_root_record_that_cannot_be_read_is_said_and_the_pages_stand(sent, why):
    m = register(pi("pi-sw2-p42", {"result": "pass"}), sent)
    with pytest.raises(ValueError, match=why):
        rootbuild.of(m)
    html = get("/fleet/").content.decode()
    assert "root unreadable" in html and "<b>" not in (cell(html, m.serial) or ("", ""))[0]
    assert "cannot be read" in get(f"/fleet/{m.serial}/").content.decode()
    root = next(r["root"] for r in get("/fleet/registry.json").json()["machines"] if r["serial"] == m.serial)
    assert root["built"] is None and root["commit"] is None and why in root["error"]


@pytest.mark.django_db
@pytest.mark.parametrize("sent", [7, ["x"], {"a": 1}, True, "[" * 100_000, "\ud800", "x" * 1_000_000,
                                  '{"built": 1' + "0" * 5000 + ', "commit": "b2ae09f"}',
                                  '{"built": "2999-01-01T00:00:00+00:00", "commit": "b2ae09f"}',
                                  '{"built": "0001-01-01T00:00:00+14:00", "commit": "b2ae09f"}',
                                  '{"built": "2026-12-12T03:00:00+00:00", "commit": "b2ae09f", "image": ".-x"}',
                                  '{"built": "2026-12-12T03:00:00+00:00", "commit": "b2ae09f", "image": '
                                  + "[" * 900 + "]" * 900 + "}"],
                         # named: pytest -v prints the value itself otherwise, and a million characters took it minutes
                         ids=["number", "list", "object", "bool", "deep", "surrogate", "long", "big-number", "future",
                              "year-1", "tag", "deep-tag"])
def test_whatever_a_pi_sends_is_a_value_error_with_a_short_message(sent):
    m = SimpleNamespace(latest_snapshot=SimpleNamespace(document={"software": {"nfsroot_build": sent}}))
    with pytest.raises(ValueError, match="^root record: ") as caught:
        rootbuild.of(m)
    assert len(str(caught.value)) < 500 and rootbuild.entry(m)["error"] == str(caught.value)


@pytest.mark.django_db
def test_a_registration_without_a_software_part_names_no_root():
    m = pi("pi-sw2-p42", {"result": "pass"})
    assert rootbuild.of(m) is None
    m.latest_snapshot = HardwareSnapshot.objects.create(machine=m, fingerprint="f", document={"software": "x"})
    assert rootbuild.of(m) is None


@pytest.mark.django_db
def test_the_newest_root_is_the_newest_by_build_time():
    builds = [rootbuild.of(register(pi(n, {"result": "pass"}), s)) for n, s in NAMES.items()]
    assert rootbuild.newest(builds).commit == "1493440" and rootbuild.newest([None]) is None
    assert rootbuild.newest(builds).built == datetime.datetime(2026, 12, 12, 3, tzinfo=datetime.timezone.utc)
