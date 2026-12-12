"""Which image of the Pi root a Pi registered from (#43).

The image build writes /etc/fpgas-online/nfsroot-build.json into the root, {"built": ISO 8601 time with its offset,
"commit": the fpgas.online-infra commit, "image": its tag in the registry, which a root may leave out}; the Pi sends
the file's text with its registration, as software.nfsroot_build (fpgas.online-setup-pi, fleet-scripts/collect.py),
"" for a root without the file. It names the image the root was unpacked from; what the gateway changes in the root
after that is not in it."""

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone

COMMIT = re.compile(r"[0-9a-f]{7,40}")
IMAGE = re.compile(r"[\w.-]{1,128}", re.ASCII)  # what a registry takes as a tag
SHOWN = 60  # of a value the Pi sent, in a message


@dataclass(frozen=True)
class RootBuild:
    built: datetime  # UTC
    commit: str
    image: str  # "" when the root does not say


def _bad(what, value):
    return ValueError(f"root record: {what}: {str(value)[:SHOWN]!r}")


def of(machine):
    """The RootBuild of a machine's newest registration, None when that names none; ValueError for one that cannot
    be read."""
    doc = machine.latest_snapshot.document if machine.latest_snapshot else None
    software = doc.get("software") if isinstance(doc, dict) else None
    sent = software.get("nfsroot_build") if isinstance(software, dict) else None
    if sent in (None, ""):
        return None
    try:
        record = json.loads(sent)
    except (TypeError, ValueError, RecursionError) as exc:
        raise _bad("not JSON", sent) from exc
    if not isinstance(record, dict):
        raise _bad("not an object", sent)
    built, commit, image = record.get("built"), record.get("commit"), record.get("image", "")
    try:
        moment = datetime.fromisoformat(built)
        if moment.utcoffset() is None:
            raise _bad("built has no offset", built)
        moment = moment.astimezone(timezone.utc)
        if not 2000 <= moment.year < 9999:  # a page's time zone can push the edges of the calendar over them
            raise _bad("built is not a time of a build", built)
    except (TypeError, OverflowError) as exc:
        raise _bad("built is not a time", built) from exc
    except ValueError as exc:
        raise exc if str(exc).startswith("root record") else _bad("built is not a time", built) from exc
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
