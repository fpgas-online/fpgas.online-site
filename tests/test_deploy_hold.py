"""Whether a deploy is in progress (management/deployhold.py, /fleet/deploy-hold.json, the line on /fleet/; site issue
277). Real files: a watchdog configuration and a boards' root in tmp_path, read with the fleet watchdog's own code."""

from datetime import datetime, timedelta, timezone

import pytest
from django.test import Client

from management import deployhold, localtime

NOW = datetime(2026, 12, 22, 3, 0, tzinfo=timezone.utc)
T = int(NOW.timestamp())


@pytest.fixture
def site(tmp_path, settings):
    """A boards' root with its etc/nfsroot-watchdog, and the watchdog's configuration naming it. `site.lock(text)`,
    `site.marker(text)` write the two facts; `site.config(**keys)` rewrites the configuration."""

    class Site:
        root = tmp_path / "root"
        directory = root / "etc" / "nfsroot-watchdog"
        path = tmp_path / "watchdog.yml"

        def config(self, extra="", **keys):
            body = {"switches_config": "/etc/fpgas/switches.yml", "pib_network": "10.21.0.0/16",
                    "ssh_key": "/home/x/.ssh/id_rsa", "known_hosts": "/etc/fpgas/watchdog_known_hosts",
                    "state_dir": "/var/lib/fleet-watchdog", "nfs_root": str(self.root), **keys}
            self.path.write_text("".join(f"{k}: {v}\n" for k, v in body.items() if v is not None) + extra)

        def lock(self, text):
            (self.directory / "update.lock").write_text(text + "\n")

        def marker(self, text):
            (self.directory / "generation").write_text(text + "\n")

    s = Site()
    s.directory.mkdir(parents=True)
    s.config()
    settings.FLEET_WATCHDOG_CONFIG = str(s.path)
    return s


def test_no_lock_and_no_marker_is_not_held(site):
    hold = deployhold.read(NOW)
    assert (hold.state, hold.held, hold.until, hold.why, hold.error, hold.wave_seconds) == \
        ("not held", False, None, None, None, 3600.0)


def test_a_marker_older_than_the_wave_is_not_held(site):
    site.marker(f"{T - 3601} update")
    assert deployhold.read(NOW).state == "not held"


def test_a_marker_younger_than_the_wave_is_held_until_its_end(site):
    site.marker(f"{T - 600} update")
    hold = deployhold.read(NOW)
    assert (hold.state, hold.held, hold.alarm, hold.error) == ("held", True, False, None)
    assert hold.until == NOW + timedelta(seconds=3000)
    assert "the boards' root was updated" in hold.why


def test_the_wave_is_the_watchdogs_own_setting(site):
    site.config(root_update_hold=300)
    site.marker(f"{T - 600} update")
    hold = deployhold.read(NOW)
    assert (hold.state, hold.wave_seconds) == ("not held", 300.0)
    site.marker(f"{T - 100} update")
    assert deployhold.read(NOW).until == NOW + timedelta(seconds=200)


def test_the_update_lock_is_held_with_no_end(site):
    site.lock(f"{T - 60} update")
    site.marker(f"{T - 7200} update")  # an old marker does not end a lock
    hold = deployhold.read(NOW)
    assert (hold.state, hold.until, hold.alarm) == ("held", None, False)
    assert "the boards' root is being updated" in hold.why


@pytest.mark.parametrize("lock, words", [
    (f"{T - 25 * 3600} update", "the update is stuck"),
    ("update", "does not say since when"),
])
def test_a_stuck_or_timeless_lock_is_held_with_an_alarm_not_unknown(site, lock, words):
    site.lock(lock)
    hold = deployhold.read(NOW)
    assert (hold.state, hold.alarm, hold.error) == ("held", True, None)
    assert words in hold.why


def test_a_marker_from_the_future_is_held_with_an_alarm(site):
    site.marker(f"{T + 3600} update")
    hold = deployhold.read(NOW)
    assert (hold.state, hold.alarm) == ("held", True)


def _unreadable(path):
    """A file that exists and cannot be read, also by root: a directory in its place."""
    path.mkdir()


@pytest.mark.parametrize("break_it, words", [
    (lambda s: s.path.unlink(), "cannot read the fleet watchdog's configuration"),
    (lambda s: s.config(extra="fail_treshold: 9\n"), "unknown key"),
    (lambda s: s.config(nfs_root=None), "required key 'nfs_root' is missing"),
    (lambda s: s.config(extra="root_update_hold: [\n"), "cannot read the fleet watchdog's configuration"),
    (lambda s: s.config(nfs_root=s.root / "etc"), "not the directory of the boards' root"),
    (lambda s: _unreadable(s.directory / "update.lock"), "cannot tell whether the boards' root is being updated"),
    (lambda s: _unreadable(s.directory / "generation"), "cannot tell when the boards' root was updated"),
    (lambda s: s.marker("yesterday"), "its marker says"),
    (lambda s: s.marker(""), "its marker says"),
    # values the watchdog's own code reads but that are no time or no root (the review of site PR 278)
    (lambda s: s.marker("9" * 14 + " update"), "generation marker, or it plus the wave window (3600.0 s), is beyond"),
    (lambda s: s.marker("9" * 400 + " update"), "generation marker, or it plus the wave window (3600.0 s), is beyond"),
    (lambda s: (s.config(root_update_hold=".inf"), s.marker(f"{T - 60} update")), "the wave window (inf s), is beyond"),
    (lambda s: s.config(nfs_root=5), "names no path as the boards' root (5)"),
    (lambda s: s.config(nfs_root=""), "names no path as the boards' root (None)"),
])
def test_what_cannot_be_told_is_unknown_never_not_held(site, break_it, words):
    break_it(site)
    hold = deployhold.read(NOW)
    assert (hold.state, hold.held, hold.until) == ("unknown", None, None)
    assert words in hold.error


@pytest.mark.django_db
def test_the_json_answers_each_state(site):
    c = Client(HTTP_HOST="welland.fpgas.online")
    doc = c.get("/fleet/deploy-hold.json").json()
    assert {k: doc[k] for k in ("state", "held", "until", "why", "alarm", "error", "wave_seconds")} == \
        {"state": "not held", "held": False, "until": None, "why": None, "alarm": False, "error": None,
         "wave_seconds": 3600.0}
    assert doc["site"] == "welland" and doc["checked_at"]
    site.lock(f"{int(datetime.now(timezone.utc).timestamp()) - 60} update")
    doc = c.get("/fleet/deploy-hold.json").json()
    assert (doc["state"], doc["held"], doc["until"]) == ("held", True, None)
    site.path.unlink()
    response = c.get("/fleet/deploy-hold.json")
    assert response.status_code == 200  # unknown is an answer with its reason, not an error page
    doc = response.json()
    assert (doc["state"], doc["held"], doc["wave_seconds"]) == ("unknown", None, None)
    assert "cannot read the fleet watchdog's configuration" in doc["error"]


@pytest.mark.django_db
def test_a_held_marker_gives_its_end_in_utc(site):
    now = int(datetime.now(timezone.utc).timestamp())
    site.marker(f"{now - 600} update")
    doc = Client(HTTP_HOST="welland.fpgas.online").get("/fleet/deploy-hold.json").json()
    assert datetime.fromisoformat(doc["until"]) == datetime.fromtimestamp(now + 3000, timezone.utc)
    assert doc["until"].endswith("+00:00")


@pytest.mark.django_db
def test_a_site_without_a_watchdog_has_no_deploy_hold(settings):
    settings.FLEET_WATCHDOG_CONFIG = ""
    c = Client(HTTP_HOST="welland.fpgas.online")
    assert c.get("/fleet/deploy-hold.json").status_code == 404
    assert 'id="deploy-hold"' not in c.get("/fleet/").content.decode()


@pytest.mark.django_db
def test_the_fleet_page_says_it_in_a_line(site):
    c = Client(HTTP_HOST="welland.fpgas.online")
    html = c.get("/fleet/").content.decode()
    assert 'id="deploy-hold" class="mgmt-filter">No deploy in progress' in html
    assert '<a href="/fleet/deploy-hold.json">deploy-hold.json</a>' in html
    now = int(datetime.now(timezone.utc).timestamp())
    site.marker(f"{now - 600} update")
    html = c.get("/fleet/").content.decode()
    end = datetime.fromtimestamp(now + 3000, localtime.zone()).strftime("%H:%M")  # the page's times are the site's
    assert f'class="mgmt-filter mgmt-problem">Deploy in progress until {end}: the boards&#x27; root was updated' in html
    site.marker("9" * 14 + " update")  # a hold the site cannot read is said, and the page still answers
    html = c.get("/fleet/").content.decode()
    assert 'class="mgmt-filter mgmt-problem">Whether a deploy is in progress is unknown: the boards&#x27; root&#x27;s generation marker' in html
    site.path.unlink()
    html = c.get("/fleet/").content.decode()
    assert 'class="mgmt-filter mgmt-problem">Whether a deploy is in progress is unknown: cannot read' in html
