"""Which image of the Pi root a Pi registered from (#43).

The image build writes /etc/fpgas-online/nfsroot-build.json into the root, {"built": ISO 8601 time with its offset,
"commit": the fpgas.online-infra commit, "image": its tag in the registry, which a root may leave out}; the Pi sends
the file's text with its registration, as software.nfsroot_build (fpgas.online-setup-pi, fleet-scripts/collect.py),
"" for a root without the file, null for a file the Pi could not read. It names the image the root was unpacked from;
what the gateway changes in the root after that is not in it."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fleet import sentjson

COMMIT = re.compile(r"[0-9a-f]{7,40}")
IMAGE = re.compile(r"\w[\w.-]{0,127}", re.ASCII)  # what a registry takes as a tag
EARLIEST = datetime(2026, 1, 1, tzinfo=timezone.utc)  # before any root image of this fleet
SHOWN = 60  # of a value the Pi sent, in a message


@dataclass(frozen=True)
class RootBuild:
    built: datetime  # UTC
    commit: str
    image: str  # "" when the root does not say


class NotRead(ValueError):
    """The Pi could not read its root record."""


def _bad(what, value):
    """The error for a value the Pi sent: only text is quoted, anything else by its type (its own text can be endless)."""
    shown = repr(value[:SHOWN]) if isinstance(value, str) else type(value).__name__
    return ValueError(f"root record: {what}: {shown}")


def _moment(built):
    """The build time as UTC; ValueError for what is no time, has no offset, or is later than tomorrow: one wrong
    clock must not make every other Pi's root look old."""
    try:
        moment = datetime.fromisoformat(built)
        aware = moment.utcoffset() is not None
        moment = moment.astimezone(timezone.utc) if aware else moment
    except (TypeError, ValueError, OverflowError) as exc:
        raise _bad("built is not a time", built) from exc
    if not aware:
        raise _bad("built has no offset", built)
    if not EARLIEST <= moment <= datetime.now(timezone.utc) + timedelta(days=1):
        raise _bad("built is not the time of a build", built)
    return moment


def of(machine):
    """The RootBuild of a machine's newest registration, None when that names none; ValueError for one that cannot
    be read."""
    doc = machine.latest_snapshot.document if machine.latest_snapshot else None
    software = doc.get("software") if isinstance(doc, dict) else None
    sent = software.get("nfsroot_build", "") if isinstance(software, dict) else ""
    if sent is None:
        raise NotRead("root record: not read by the Pi")
    if sent == "":
        return None
    try:
        record = sentjson.loads(sent)
    except (TypeError, ValueError, RecursionError) as exc:
        raise _bad("not JSON", sent) from exc
    if not isinstance(record, dict):
        raise _bad("not an object", sent)
    built, commit, image = record.get("built"), record.get("commit"), record.get("image", "")
    moment = _moment(built)
    if not isinstance(commit, str) or not COMMIT.fullmatch(commit):
        raise _bad("commit is not a git commit", commit)
    if not isinstance(image, str) or (image and not IMAGE.fullmatch(image)):
        raise _bad("image is not a tag", image)
    return RootBuild(moment, commit, image)


def newest(builds):
    """The newest of `builds` by build time, None where no Pi names one."""
    return max((b for b in builds if b), key=lambda b: b.built, default=None)


def entry(machine):
    """The "root" of one machine in registry.json and machine.json: null when its registration names none, else
    {"built", "commit", "image" | null, "error": null}, or all null and "error" for a record that cannot be read."""
    try:
        build = of(machine)
    except ValueError as exc:
        return {"built": None, "commit": None, "image": None, "error": str(exc)}
    return build and {"built": build.built.isoformat(), "commit": build.commit, "image": build.image or None,
                      "error": None}


def words(build):
    """The image in words, for a title: its tag when the root says it, and the commit."""
    return f"image {build.image}, commit {build.commit}" if build.image else f"commit {build.commit}"
