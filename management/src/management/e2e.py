"""The newest browser test of this site: a run of the e2e workflow of fpgas-online/fpgas.online-e2e-tests.

That workflow (e2e.yml) tests each site in its own job: its `shared` job is a matrix over the sites the run tests, so a
run that tests both has a job named "shared (welland)" and one named "shared (ps1)", each with its own result (the run's
own conclusion is the worst of its jobs). Each site has its own clock (e2e-tests PR 138): a scheduled run tests only the
sites that are due, so it may have one site's job and not the other's, and a scheduled run that tests no site has no
matrix jobs at all, only a skipped "shared". A dispatch tests the site it names, or both; a run leaves out a site that a
deploy holds, or whose hold cannot be read, unless it is a dispatch asked to ignore deploy holds. So the newest
completed run for this site is the newest run that has a completed "shared (<site>)" job with a result of success or
failure; its job is what the row reports and links to.

The runs are read by time, not by count (site issue 344): e2e-tests runs four schedule slots an hour and most of those
runs test nothing (not due), so the newest 10 runs could all be such runs for hours. The runs created in the last
STALE_AFTER + LOOK_BACK, newest first (pages of 100, the second only when the first holds no answer); then, for each
commit those runs are on, newest run first, the check runs named "shared (<site>)" on that commit: one request per
commit, not per run (the not-due runs between two tests are nearly all on main's one commit). Each check run is a job
(the same id and page) and names its run by check suite (the run's check_suite_id); the newest run whose check run
completed with success or failure is the answer, as before. A re-run of the job in one run is read as its newest attempt
(the highest id). No run that tested the site in that time is NoTest (the row: "stopped"), not a failure to read.

Only runs of e2e-tests' default branch count, scheduled or dispatched alike (site issue 347): a run dispatched from a
development branch tests that branch's code against the site, and says nothing of the site as main's tests see it. The
branch is the repository's default_branch as GitHub answers it (no setting of the site names it): the runs list is asked
for that branch's runs, and each run is checked again to be of that branch in this repository (a fork's branch of the
same name is not), so a fresh branch run never stands in for a main that has stopped testing.

A failed job is "not observed", not "failed", only on e2e-tests' positive sign (e2e/observed.py, e2e-tests PR 61): its
step named NOTHING_OBSERVED_STEP failed and its suite step (SUITE_STEP) succeeded: live tests ran and every one skipped
(a visitor on every board of the kind, or no IPv6 route), so the job saw nothing of the site, good or bad. Any other
failed job is "failed". A failed job whose steps the answer does not carry, or carries in a shape this page does not
know, is an E2EError (fpgas.online-site issue 275: neither "not observed" nor "passed" on a guess). The steps come in
the job's own answer: one request more, for a failed job only.

Read server-side from the public GitHub API with no token (the repository is public), with a short timeout.
Unauthenticated reads are limited to 60 an hour per address, so the answer goes in the SHARED cache (the redis
"poe" cache every worker reads; the default cache is per process, so each worker would ask on its own): an answer
for CACHE_SECONDS, a failure for FAILURE_SECONDS, and GitHub refusing (Refused: HTTP 403 or 429) until the reset its
answer gives (within REFUSED_SECONDS). One read makes at most MAX_REQUESTS requests (more is its own failure,
saying so), so a site asks at most MAX_REQUESTS × 3600 / 1200 = 45 an hour of the 60: 15 is room for a
development day's commits (ten in a day on 24 Dec 2026). One worker reads at a time (an add-lock); one read, all of its
requests, ends within BUDGET_SECONDS, and the lock outlives it. A request that finds the lock taken does not ask
too: it shows the last answer read (kept LAST_SECONDS), or, when there is none, waits for the reader's answer for
up to the budget."""

import re
import time
from datetime import datetime, timedelta, timezone

import requests
from django.conf import settings
from django.core.cache import caches
from django.core.exceptions import ImproperlyConfigured

API = "https://api.github.com"
REPO = "fpgas-online/fpgas.online-e2e-tests"
WORKFLOW = "e2e.yml"
WORKFLOW_URL = f"https://github.com/{REPO}/actions/workflows/{WORKFLOW}"
JOB = "shared ({site})"
RESULTS = {"success": "passed", "failure": "failed"}
NOT_OBSERVED = "not observed"
# The steps of e2e.yml's shared job that mark "nothing observed": STEP in e2e-tests' e2e/observed.py, and the suite.
NOTHING_OBSERVED_STEP = "Nothing observed"
SUITE_STEP = "Run the suite against {site}"
RUNS_PER_PAGE = 100  # the API's most
MAX_REQUESTS = 15  # in one read: the default branch, the runs' pages, the commits' checks (a page each), a job's steps
TIMEOUT = 5  # seconds, per request
BUDGET_SECONDS = 15  # one read, every request of it; a read that needs longer is a failure saying so
CACHE_SECONDS = 1200
FAILURE_SECONDS = 1200
REFUSED_SECONDS = (60, 3600)  # a refusal is kept until GitHub's reset time, at least a minute and at most an hour
LOCK_SECONDS = BUDGET_SECONDS + 5  # outlives the read it guards
LAST_SECONDS = 86400  # the last answer, shown while another request reads a new one
WAIT_STEP = 0.25  # seconds between looks at the cache while waiting for another request's read
# e2e-tests runs four schedule slots an hour, and a run tests a site only when no scheduled run that tested that site
# started in the last 4 h 30 min (e2e-tests PR 138: each site has its own clock), so a test of a site comes about every
# 4 h 30 min to 5 h when GitHub starts its slots.
# GitHub drops slots in stretches (gaps of 8.9 h on 24 to 25 Dec 2026, a median of 8 h at the old two-hourly cron,
# and 34.8 h once). A newest completed run older than a day is a failure: the test has stopped running, and an old
# pass says nothing about the site now. A day, as e2e-tests' own alarms (run_alarm.py STALE_AFTER and
# UNTESTED_AFTER), so a stretch of dropped slots is not called one.
STALE_AFTER = timedelta(hours=24)
# The runs read are those created in the last STALE_AFTER and this much more: a run is created before its job completes.
# It assumes a run ends within the hour (the longest of e2e.yml's last 100 runs took 24 min); a re-run keeps its run's
# creation time, so a re-run of a run created more than this before is not seen.
LOOK_BACK = timedelta(hours=1)
SITE = re.compile(r"[a-z0-9][a-z0-9-]*")


class E2EError(Exception):
    """The newest run cannot be read or does not exist; the message says why."""


class NoTest(E2EError):
    """No run tested the site in the time read: the test has stopped running (or never ran)."""


class Refused(E2EError):
    """GitHub refused the read (HTTP 403 or 429): `seconds` until it will answer again, by its rate-limit reset."""

    def __init__(self, message, seconds):
        super().__init__(message)
        self.seconds = seconds


def site_name():
    """The site's name as the e2e workflow's matrix has it ("welland", "ps1"): MANAGEMENT_SITE_NAME when the site's
    settings name one, else the first label of DOMAIN_NAME (welland.fpgas.online). Neither: a mistake to say."""
    named = getattr(settings, "MANAGEMENT_SITE_NAME", "") or getattr(settings, "DOMAIN_NAME", "").split(".")[0]
    if not SITE.fullmatch(named):
        raise ImproperlyConfigured(
            f"the e2e site name {named!r} is not a site name: set MANAGEMENT_SITE_NAME (or DOMAIN_NAME)")
    return named


def _refused(response):
    """Refused, kept within REFUSED_SECONDS: for a secondary limit's retry-after when the answer gives one, else until
    GitHub's limit resets (its x-ratelimit-* headers); with neither, kept FAILURE_SECONDS."""
    headers = response.headers
    message = f"GitHub refused the read (HTTP {response.status_code})"
    low, high = REFUSED_SECONDS
    try:
        wait = int(headers["retry-after"])
    except (KeyError, TypeError, ValueError):
        pass
    else:
        return Refused(f"{message}: retry after {wait} s", max(low, min(high, wait)))
    try:
        reset = int(headers["x-ratelimit-reset"])
    except (KeyError, TypeError, ValueError):
        return Refused(message, FAILURE_SECONDS)
    left = headers.get("x-ratelimit-remaining")
    limit = headers.get("x-ratelimit-limit")
    if left is not None and limit is not None:
        message += f": {left} of {limit} requests left"
    message += f", resets at {datetime.fromtimestamp(reset, timezone.utc):%H:%M} UTC"
    return Refused(message, max(low, min(high, int(reset - time.time()))))


class _Reader:
    """The requests of one read: within BUDGET_SECONDS, and at most MAX_REQUESTS of them."""

    def __init__(self, site):
        self.site, self.deadline, self.made = site, time.monotonic() + BUDGET_SECONDS, 0

    def get(self, path, **params):
        if self.made >= MAX_REQUESTS:
            raise E2EError(f"finding the newest test of {self.site} needs more than {MAX_REQUESTS} GitHub API "
                           "requests: not read, to stay within GitHub's 60 an hour")
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise E2EError(f"GitHub API did not answer every request within {BUDGET_SECONDS} s")
        self.made += 1
        try:
            response = requests.get(f"{API}{path}", params=params, timeout=min(TIMEOUT, left),
                                    headers={"Accept": "application/vnd.github+json"})
        except requests.RequestException as exc:
            raise E2EError(f"GitHub API not reachable ({type(exc).__name__})") from exc
        if response.status_code in (403, 429):
            raise _refused(response)
        if response.status_code != 200:
            raise E2EError(f"GitHub API answered HTTP {response.status_code}")
        try:
            answer = response.json()
        except ValueError as exc:
            raise E2EError("GitHub API answered something that is not JSON") from exc
        if not isinstance(answer, dict):  # every answer read here is an object: anything else is this module's error,
            raise E2EError(f"GitHub API answered {path} with {type(answer).__name__}, not a JSON object")  # cached
        return answer


def _hours(delta):
    return f"{delta.total_seconds() / 3600:g} h"


def _checks(reader, sha, site):
    """{check suite id: the newest check run named "shared (<site>)"} on one commit, every page of them: a commit that
    stays main's for weeks gathers more than a page (a request each, within MAX_REQUESTS)."""
    found, page = [], 1
    while True:
        answer = reader.get(f"/repos/{REPO}/commits/{sha}/check-runs", check_name=JOB.format(site=site), filter="all",
                            per_page=100, page=page)
        found += answer["check_runs"]
        if len(found) >= answer["total_count"]:
            break
        if not answer["check_runs"]:
            raise E2EError(f"GitHub API's check runs of {JOB.format(site=site)} on commit {sha[:7]} ended before "
                           f"its count ({len(found)} of {answer['total_count']}): the newest cannot be told for "
                           "certain")
        page += 1
    newest = {}
    for check in found:
        suite = check["check_suite"]["id"]
        if suite not in newest or check["id"] > newest[suite]["id"]:
            newest[suite] = check
    return newest


def _default_branch(reader):
    """e2e-tests' default branch as GitHub answers it: the branch whose runs are the site's tests."""
    branch = reader.get(f"/repos/{REPO}").get("default_branch")
    if not isinstance(branch, str) or not branch:
        raise E2EError(f"GitHub API answered the repository {REPO} without its default branch ({branch!r}): which "
                       "runs are the site's tests cannot be told")
    return branch


def _ours(run, branch):
    """Whether a run is of `branch` in e2e-tests itself (not a development branch, not a fork's branch of that name)."""
    head = run["head_repository"]
    return run["head_branch"] == branch and isinstance(head, dict) and head.get("full_name") == REPO


def _fetch(site):
    reader = _Reader(site)
    window = STALE_AFTER + LOOK_BACK
    since = (datetime.now(timezone.utc) - window).strftime("%Y-%m-%dT%H:%M:%SZ")
    checked, read, ours, page = {}, 0, 0, 1  # checked: commit -> its check runs by suite; ours: runs of `branch` read
    try:
        branch = _default_branch(reader)
        while True:
            runs = reader.get(f"/repos/{REPO}/actions/workflows/{WORKFLOW}/runs", created=f">={since}",
                              branch=branch, per_page=RUNS_PER_PAGE, page=page)
            for run in runs["workflow_runs"]:
                if not _ours(run, branch):
                    continue
                ours += 1
                sha = run["head_sha"]
                if sha not in checked:
                    checked[sha] = _checks(reader, sha, site)
                check = checked[sha].get(run["check_suite_id"])
                if check is not None and check["status"] == "completed" and check["conclusion"] in RESULTS:
                    return {"result": _result(reader, check, site), "completed_at": check["completed_at"],
                            "url": check["html_url"]}
            read += len(runs["workflow_runs"])
            if not runs["workflow_runs"] or read >= runs["total_count"]:
                break
            page += 1
    except (KeyError, TypeError) as exc:
        raise E2EError(f"GitHub API answered in a shape this page does not know ({exc!r})") from exc
    raise NoTest(f"no e2e run on {branch} tested {site} in the last {_hours(window)} "
                 f"({ours} run{'' if ours == 1 else 's'} read)")


def _steps(job):
    """{step name: [conclusions]} of a completed job; E2EError when the answer has no steps or steps of a shape this
    page does not know."""
    steps = job.get("steps")
    if not isinstance(steps, list) or not steps:
        raise E2EError(f"GitHub API answered the failed job {job['html_url']} without its steps: whether it observed "
                       "anything cannot be told")
    found = {}
    for step in steps:
        if not isinstance(step, dict) or not isinstance(step.get("name"), str) or "conclusion" not in step \
                or not isinstance(step["conclusion"], (str, type(None))):
            raise E2EError(f"GitHub API answered the steps of the failed job {job['html_url']} in a shape this page "
                           f"does not know ({step!r})")
        found.setdefault(step["name"], []).append(step["conclusion"])
    return found


def _result(reader, check, site):
    """The job's result as the row says it: "passed", "failed", or "not observed" on e2e-tests' sign (the module's
    doc), from its check run, and for a failed one its job's steps (the job has the check run's id). A passed job is
    passed whatever its steps."""
    result = RESULTS[check["conclusion"]]
    if check["conclusion"] != "failure":
        return result
    job = reader.get(f"/repos/{REPO}/actions/jobs/{check['id']}")
    steps = _steps(job)
    if "failure" in steps.get(NOTHING_OBSERVED_STEP, ()) and "success" in steps.get(SUITE_STEP.format(site=site), ()):
        return NOT_OBSERVED
    return result


def latest(site):
    """{"result": "passed" | "failed" | "not observed", "completed_at": datetime, "url"} of the newest completed run for `site`.
    Raises E2EError (the reason) when it cannot be told; the answer, or the reason, is cached."""
    cache, key = caches["poe"], f"management-e2e-{site}"
    hit = cache.get(key)
    if hit is None:
        hit = _read(cache, key, site) if cache.add(f"{key}-lock", 1, LOCK_SECONDS) else _wait(cache, key)
    if "error" in hit:  # the failure as read, of its own kind (a cached refusal needs no time of its own)
        if hit.get("kind") == "refused":
            raise Refused(hit["error"], 0)
        if hit.get("kind") == "no test":
            raise NoTest(hit["error"])
        raise E2EError(hit["error"])
    return {**hit["run"], "completed_at": datetime.fromisoformat(hit["run"]["completed_at"])}


def _read(cache, key, site):
    """Read the API as the lock's holder; store the answer (and, for a run, the last answer) for the others. A
    request that stored its answer between this one's look and its lock has read already: that answer stands."""
    try:
        if (hit := cache.get(key)) is not None:
            return hit
        try:
            hit, seconds = {"run": _fetch(site)}, CACHE_SECONDS
            cache.set(f"{key}-last", hit, LAST_SECONDS)
        except Refused as exc:
            hit, seconds = {"error": str(exc), "kind": "refused"}, exc.seconds
        except NoTest as exc:
            hit, seconds = {"error": str(exc), "kind": "no test"}, FAILURE_SECONDS
        except E2EError as exc:
            hit, seconds = {"error": str(exc)}, FAILURE_SECONDS
        cache.set(key, hit, seconds)
        return hit
    finally:
        cache.delete(f"{key}-lock")


def _wait(cache, key):
    """Another request holds the lock: its last answer, else its new one when it comes, within the budget."""
    last = cache.get(f"{key}-last")
    if last is not None:
        return last
    deadline = time.monotonic() + BUDGET_SECONDS
    while time.monotonic() < deadline:
        time.sleep(WAIT_STEP)
        if (hit := cache.get(key)) is not None:
            return hit
    return {"error": f"another request's read of the GitHub API gave no answer within {BUDGET_SECONDS} s"}
