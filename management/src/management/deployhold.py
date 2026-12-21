"""Whether a deploy is in progress at this site (fpgas.online-site issue 277; the reader: fpgas.online-e2e-tests issue
66, whose browser test does not test a site while it is).

Derived, never set: from the two facts a root update leaves in the boards' NFS root, read with the fleet watchdog's
own code (fpgas.online-poe, fleet_watchdog.root.read_root) and its own configuration (settings.FLEET_WATCHDOG_CONFIG,
read with fleet_watchdog.config.load_config): the root's directory and the wave window (root_update_hold). So the
site and the watchdog agree on what "a deploy is in progress" means, and no deploy has anything to set or clear.

Three states:

* HELD: the root's update lock is there (until: null, it ends when the lock goes), or its generation marker is
  younger than the wave window (until: the marker's time plus the window). `alarm` when the watchdog alarms too: a
  lock stuck for more than 24 hours or that does not say since when, a marker from the future.
* NOT_HELD: neither.
* UNKNOWN: it cannot be told: the configuration is missing, unreadable or not one the watchdog would load, the
  root is not a root, or the lock or the marker cannot be read (Root.unreadable). Never "not held"."""

from dataclasses import dataclass
from datetime import datetime, timezone

import yaml
from django.conf import settings
from fleet_watchdog.config import load_config
from fleet_watchdog.root import RootUnusable, read_root

HELD, NOT_HELD, UNKNOWN = "held", "not held", "unknown"


@dataclass(frozen=True)
class DeployHold:
    state: str
    until: datetime | None = None
    why: str | None = None  # the watchdog's own words for the hold
    alarm: bool = False
    error: str | None = None  # why it cannot be told (UNKNOWN only)
    wave_seconds: float | None = None  # None when the configuration could not be read

    @property
    def held(self):
        """True, False, or None when it cannot be told."""
        return {HELD: True, NOT_HELD: False}.get(self.state)


def configured():
    """Whether this site has a watchdog to read: without one, there is nothing to publish (404, not "not held")."""
    return bool(getattr(settings, "FLEET_WATCHDOG_CONFIG", ""))


def read(now):
    """The DeployHold at `now` (an aware datetime). Only for a configured() site."""
    path = settings.FLEET_WATCHDOG_CONFIG
    try:
        config = load_config(path)
    except (OSError, ValueError, yaml.YAMLError) as exc:  # ConfigError is a ValueError
        return DeployHold(UNKNOWN, error=f"cannot read the fleet watchdog's configuration {path}: {exc}")
    wave = config.root_update_hold
    try:
        root = read_root(config.nfs_root, now.timestamp(), wave)
    except RootUnusable as exc:
        return DeployHold(UNKNOWN, error=str(exc), wave_seconds=wave)
    except TypeError as exc:  # load_config checks that nfs_root is there, not what it is (`nfs_root: 5`)
        return DeployHold(UNKNOWN, error=f"the fleet watchdog's configuration {path} names no path as the boards' root "
                                         f"({config.nfs_root!r}): {exc}", alarm=True, wave_seconds=wave)
    except (ValueError, OverflowError) as exc:  # read_root's own text cannot show a time beyond any date
        return DeployHold(UNKNOWN, error=_no_date(wave, exc), alarm=True, wave_seconds=wave)
    if root.unreadable:
        return DeployHold(UNKNOWN, error=root.hold, alarm=root.alarm, wave_seconds=wave)
    if root.hold is None:
        return DeployHold(NOT_HELD, wave_seconds=wave)
    try:
        until = None if root.generation is None else datetime.fromtimestamp(root.generation + wave, timezone.utc)
    except (ValueError, OverflowError, OSError) as exc:  # a marker or a window beyond any date
        return DeployHold(UNKNOWN, error=_no_date(wave, exc), alarm=True, wave_seconds=wave)
    return DeployHold(HELD, until=until, why=root.hold, alarm=root.alarm, wave_seconds=wave)


def _no_date(wave, exc):
    return f"the boards' root's generation marker, or it plus the wave window ({wave} s), is beyond any date: {exc}"


def entry(hold, now):
    """/fleet/deploy-hold.json's document."""
    return {"state": hold.state, "held": hold.held, "until": hold.until.isoformat() if hold.until else None,
            "why": hold.why, "alarm": hold.alarm, "error": hold.error, "wave_seconds": hold.wave_seconds,
            "checked_at": now.isoformat()}
