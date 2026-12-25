"""The newest browser test of this site, from the public GitHub API (management/e2e.py): the HTTP is mocked."""

import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import requests
from django.core.exceptions import ImproperlyConfigured

from management import e2e

REPO = "https://api.github.com/repos/fpgas-online/fpgas.online-e2e-tests"


NO_STEPS = object()  # job(steps=NO_STEPS): an answer without the "steps" key


def job_steps(suite, nothing_observed, site="welland"):
    """The steps of e2e.yml's shared job as the jobs API lists them: the suite's and "Nothing observed"'s conclusions."""
    return [{"name": "Set up job", "conclusion": "success"},
            {"name": f"Run the suite against {site}", "conclusion": suite},
            {"name": "Nothing observed", "conclusion": nothing_observed},
            {"name": "Upload artefacts", "conclusion": "success"}]


def job(name, conclusion, at="2026-10-11T05:34:28Z", run=1, status="completed", steps=None):
    """A job of a run; its steps by default those of a job that ended `conclusion` in its suite (nothing observed
    skipped), with the site of `name`."""
    site = name[len("shared ("):-1] if name.startswith("shared (") else "welland"
    if steps is None:
        steps = job_steps(conclusion, "skipped", site) if conclusion in ("success", "failure") else []
    found = {"name": name, "status": status, "conclusion": conclusion, "completed_at": at,
             "html_url": f"https://github.com/fpgas-online/fpgas.online-e2e-tests/actions/runs/{run}/job/{run}0"}
    if steps is not NO_STEPS:
        found["steps"] = steps
    return found


SHA = "a" * 40  # the commit every run of a test is on, unless the test says otherwise


def ago(**delta):
    return (datetime.now(timezone.utc) - timedelta(**delta)).strftime("%Y-%m-%dT%H:%M:%SZ")


E2E_REPO = "fpgas-online/fpgas.online-e2e-tests"


class Github:
    """A fake `requests.get` answering the four reads of management.e2e: the repository (its default branch), the runs
    of e2e.yml created since a time (newest first, in pages, of one branch when asked so), the check runs of one name on
    one commit, and one job with its steps. `runs` is {run id: [jobs]}, newest first; `shas` and `created` give a run's
    commit and creation time (by default SHA, and 30 minutes ago: within the time read); `conclusions` a run's own
    conclusion; `branches` its branch (by default "main") and `forks` the repository its branch is in (by default
    e2e-tests itself); `default_branch` the repository's (None: an answer without it). `branch_filter` False: the runs
    list ignores its branch parameter. A check run is made of each job, as GitHub makes one: its id finds the job
    again. `calls` records each request's URL, and `asked` its URL and parameters."""

    def __init__(self, runs, status=200, jobs_status=200, shas=None, created=None, conclusions=None, headers=None,
                 checks_total=None, branches=None, forks=None, default_branch="main", branch_filter=True):
        self.branches, self.forks, self.default_branch = branches or {}, forks or {}, default_branch
        self.branch_filter = branch_filter
        self.runs, self.status, self.jobs_status = runs, status, jobs_status
        self.shas, self.created, self.conclusions = shas or {}, created or {}, conclusions or {}
        self.headers, self.checks_total = headers or {}, checks_total
        self.calls, self.asked, self.timeouts = [], [], []
        self.jobs = {}  # job id -> (run id, job)
        for run_id, jobs in runs.items():
            for n, found in enumerate(jobs):
                self.jobs[run_id * 1000 + n] = (run_id, found)

    def _created(self, run_id):
        return self.created.get(run_id) or ago(minutes=30)

    def _answer(self, status, body):
        return SimpleNamespace(status_code=status, json=lambda: body, headers=self.headers)

    def __call__(self, url, params=None, timeout=None, headers=None):
        params = params or {}
        self.calls.append(url)
        self.asked.append((url, dict(params)))
        self.timeouts.append(timeout)
        if url == REPO:
            return self._answer(self.status, {"full_name": E2E_REPO} if self.default_branch is None
                                else {"full_name": E2E_REPO, "default_branch": self.default_branch})
        if url.endswith("/actions/workflows/e2e.yml/runs"):
            since = params["created"][len(">="):]
            listed = [n for n in self.runs if self._created(n) >= since]
            if self.branch_filter and "branch" in params:
                listed = [n for n in listed if self.branches.get(n, "main") == params["branch"]]
            size, page = params["per_page"], params.get("page", 1)
            shown = listed[(page - 1) * size:page * size]
            return self._answer(self.status, {"total_count": len(listed), "workflow_runs": [
                {"id": n, "head_sha": self.shas.get(n, SHA), "check_suite_id": n * 10 + 7, "created_at": self._created(n),
                 "conclusion": self.conclusions.get(n, "success"), "head_branch": self.branches.get(n, "main"),
                 "head_repository": {"full_name": self.forks.get(n, E2E_REPO)}} for n in shown]})
        if "/commits/" in url and url.endswith("/check-runs"):
            sha = url.split("/commits/")[1].split("/")[0]
            found = [{"id": job_id, "name": j["name"], "status": j["status"], "conclusion": j["conclusion"],
                      "completed_at": j["completed_at"], "html_url": j["html_url"],
                      "check_suite": {"id": run_id * 10 + 7}}
                     for job_id, (run_id, j) in self.jobs.items()
                     if self.shas.get(run_id, SHA) == sha and j["name"] == params["check_name"]]
            total = len(found) if self.checks_total is None else self.checks_total
            size, page = params["per_page"], params.get("page", 1)
            return self._answer(self.jobs_status, {"total_count": total,
                                                   "check_runs": found[(page - 1) * size:page * size]})
        if "/actions/jobs/" in url:
            return self._answer(self.jobs_status, self.jobs[int(url.rsplit("/", 1)[1])][1])
        raise AssertionError(f"management.e2e asked for {url}")


@pytest.fixture
def github(monkeypatch):
    def install(runs, **kw):
        fake = Github(runs, **kw)
        monkeypatch.setattr("management.e2e.requests.get", fake)
        return fake

    return install


def test_the_newest_completed_job_for_this_site_is_chosen_not_the_runs_own_conclusion(github):
    # the newest run: welland passed, ps1 failed (the run itself is "failure"); an older run had welland failing
    fake = github({3: [job("plan", "success", run=3), job("shared (welland)", "success", run=3),
                       job("shared (ps1)", "failure", run=3)],
                   2: [job("shared (welland)", "failure", run=2)]})
    run = e2e.latest("welland")
    assert run["result"] == "passed" and run["url"].endswith("/runs/3/job/30")
    assert run["completed_at"] == datetime(2026, 10, 11, 5, 34, 28, tzinfo=timezone.utc)
    assert e2e.latest("ps1")["result"] == "failed"
    assert all(t == e2e.TIMEOUT for t in fake.timeouts)


def test_runs_that_did_not_test_the_site_are_skipped(github):
    # a scheduled run that was not due has only a skipped "shared"; another is still running; another was cancelled
    github({4: [job("plan", "success"), job("shared", "skipped")],
            3: [job("shared (welland)", None, status="in_progress")],
            2: [job("shared (welland)", "cancelled")],
            1: [job("shared (welland)", "failure", run=1)]})
    run = e2e.latest("welland")
    assert run["result"] == "failed" and "/runs/1/" in run["url"]


def test_no_run_that_tested_the_site_in_the_window_is_its_own_error_with_the_reason(github):
    github({1: [job("shared", "skipped")]})
    with pytest.raises(e2e.NoTest, match=r"no e2e run on main tested welland in the last 25 h \(1 run read\)"):
        e2e.latest("welland")


@pytest.mark.parametrize("kw, reason", [({"status": 500}, "HTTP 500"), ({"jobs_status": 500}, "HTTP 500")])
def test_an_api_error_status_is_an_error_with_the_status(github, kw, reason):
    github({1: []} if "status" in kw else {1: [job("shared (welland)", "success")]}, **kw)
    with pytest.raises(e2e.E2EError, match=reason):
        e2e.latest("welland")


def test_an_unreachable_api_and_an_unexpected_answer_are_errors(monkeypatch):
    def timeout(*a, **k):
        raise requests.Timeout("slow")

    monkeypatch.setattr("management.e2e.requests.get", timeout)
    with pytest.raises(e2e.E2EError, match=r"not reachable \(Timeout\)"):
        e2e.latest("welland")
    # the repository answers as it should (its own test covers an answer without a default branch); the runs do not
    monkeypatch.setattr("management.e2e.requests.get", lambda url, *a, **k: SimpleNamespace(
        status_code=200, json=lambda: {"default_branch": "main"} if url == REPO else {"unexpected": 1}))
    from django.core.cache import caches

    caches["poe"].clear()  # the shared cache holds the failure above
    with pytest.raises(e2e.E2EError, match="shape this page does not know"):
        e2e.latest("welland")


def test_an_answer_and_a_failure_are_cached_twenty_minutes(github, monkeypatch):
    fake = github({1: [job("shared (welland)", "success")]})
    stored = {}
    from django.core.cache import caches

    real = caches["poe"]  # the SHARED cache (redis in production): every worker reads the one answer

    class Recording:
        get = staticmethod(real.get)
        add = staticmethod(real.add)
        delete = staticmethod(real.delete)

        @staticmethod
        def set(key, value, timeout=None):
            stored[key] = timeout
            real.set(key, value, timeout)

    monkeypatch.setattr(e2e, "caches", {"poe": Recording})
    e2e.latest("welland")
    asked = len(fake.calls)
    e2e.latest("welland")
    assert len(fake.calls) == asked  # the second read came from the cache
    assert stored["management-e2e-welland"] == e2e.CACHE_SECONDS == 1200
    github({})
    with pytest.raises(e2e.E2EError):
        e2e.latest("ps1")
    assert stored["management-e2e-ps1"] == e2e.FAILURE_SECONDS == 1200
    assert real.get("management-e2e-welland-lock") is None  # the lock is released after a read


class Clock:
    """time.monotonic and time.sleep for e2e: sleeping moves the clock, and `on_sleep` runs at each sleep."""

    def __init__(self, monkeypatch, on_sleep=lambda: None):
        self.now, self.on_sleep = 1000.0, on_sleep
        monkeypatch.setattr(e2e.time, "monotonic", lambda: self.now)
        monkeypatch.setattr(e2e.time, "sleep", self.sleep)

    def sleep(self, seconds):
        self.now += seconds
        self.on_sleep()


def test_while_another_request_reads_the_api_this_one_shows_the_last_answer_and_does_not_ask(github, monkeypatch):
    from django.core.cache import caches

    github({1: [job("shared (welland)", "failure")]})
    assert e2e.latest("welland")["result"] == "failed"  # read, and kept as the last answer
    caches["poe"].delete("management-e2e-welland")  # the 10 minutes are over
    fake = github({1: [job("shared (welland)", "success")]})
    caches["poe"].add("management-e2e-welland-lock", 1, 30)  # another request is reading
    Clock(monkeypatch)
    assert e2e.latest("welland")["result"] == "failed"
    assert fake.calls == []


def test_with_no_last_answer_it_waits_for_the_other_requests_answer(github, monkeypatch):
    from django.core.cache import caches

    fake = github({})
    caches["poe"].add("management-e2e-welland-lock", 1, 30)
    answer = {"run": {"result": "passed", "completed_at": "2026-10-11T05:34:28+00:00", "url": "u"}}
    clock = Clock(monkeypatch, on_sleep=lambda: clock.now > 1002 and caches["poe"].set("management-e2e-welland", answer))
    assert e2e.latest("welland")["result"] == "passed"
    assert fake.calls == [] and 1002 < clock.now < 1000 + e2e.BUDGET_SECONDS


def test_with_no_answer_within_the_budget_the_wait_is_an_error_saying_so(github, monkeypatch):
    from django.core.cache import caches

    github({})
    caches["poe"].add("management-e2e-welland-lock", 1, 30)
    clock = Clock(monkeypatch)
    with pytest.raises(e2e.E2EError, match=f"gave no answer within {e2e.BUDGET_SECONDS} s"):
        e2e.latest("welland")
    assert clock.now >= 1000 + e2e.BUDGET_SECONDS


def test_one_read_ends_within_the_budget_and_the_lock_outlives_it(github, monkeypatch):
    # every request takes 4 s: the repository, the runs list and two commits' check runs fit 15 s, the fifth is not made
    clock = Clock(monkeypatch)
    fake = github({n: [job("shared", "skipped")] for n in range(10, 0, -1)}, shas={n: f"{n:040d}" for n in range(1, 11)})
    real_call = fake.__call__

    def slow(url, params=None, timeout=None, headers=None):
        assert timeout <= e2e.TIMEOUT and clock.now + timeout <= 1000 + e2e.BUDGET_SECONDS + 1e-9
        clock.now += 4
        return real_call(url, params, timeout, headers)

    monkeypatch.setattr("management.e2e.requests.get", slow)
    with pytest.raises(e2e.E2EError, match=f"within {e2e.BUDGET_SECONDS} s"):
        e2e.latest("welland")
    assert len(fake.calls) == 4
    assert e2e.LOCK_SECONDS > e2e.BUDGET_SECONDS


def test_the_site_name_is_a_setting_else_the_first_label_of_the_domain(settings):
    settings.MANAGEMENT_SITE_NAME = ""
    settings.DOMAIN_NAME = "ps1.fpgas.online"
    assert e2e.site_name() == "ps1"
    settings.MANAGEMENT_SITE_NAME = "welland"
    assert e2e.site_name() == "welland"
    settings.MANAGEMENT_SITE_NAME = "Not A Site"
    with pytest.raises(ImproperlyConfigured):
        e2e.site_name()


def test_a_request_that_wins_the_lock_after_another_stored_its_answer_does_not_read_again(github, monkeypatch):
    from django.core.cache import caches

    fake = github({1: [job("shared (welland)", "failure")]})
    answer = {"run": {"result": "passed", "completed_at": "2026-10-11T05:34:28+00:00", "url": "u"}}
    real_add = caches["poe"].add

    def add_after_the_other_stored(key, value, timeout=None):  # the other request finished just before this lock
        caches["poe"].set("management-e2e-welland", answer)
        return real_add(key, value, timeout)

    monkeypatch.setattr(caches["poe"], "add", add_after_the_other_stored)
    assert e2e.latest("welland")["result"] == "passed"
    assert fake.calls == []


# --- "not observed" (site issue 275): e2e-tests' sign is the failed step "Nothing observed" after a suite that passed


def test_a_job_whose_nothing_observed_step_failed_after_its_suite_passed_is_not_observed(github):
    github({3: [job("shared (welland)", "failure", run=3, steps=job_steps("success", "failure")),
                job("shared (ps1)", "failure", run=3, steps=job_steps("success", "failure", site="ps1"))]})
    run = e2e.latest("welland")
    assert run["result"] == e2e.NOT_OBSERVED == "not observed" and run["url"].endswith("/runs/3/job/30")
    assert e2e.latest("ps1")["result"] == "not observed"


@pytest.mark.parametrize("given, why", [
    (job_steps("failure", "skipped"), "the suite failed: a real failure"),
    (job_steps("success", "skipped"), "the job failed elsewhere (the upload, say)"),
    (job_steps("failure", "failure"), "nothing observed failed, but so did the suite: not the sign"),
    (job_steps("success", "failure", site="ps1"), "the suite step of another site"),
    ([{"name": "Run the suite against welland", "conclusion": "success"}], "a run from before e2e-tests PR 61"),
    ([{"name": "Nothing observed", "conclusion": "failure"}], "no suite step at all"),
])
def test_a_failed_job_without_the_whole_sign_is_failed(github, given, why):
    github({1: [job("shared (welland)", "failure", steps=given)]})
    assert e2e.latest("welland")["result"] == "failed", why


def test_a_passed_job_is_passed_whatever_its_steps_say(github):
    github({1: [job("shared (welland)", "success", steps=NO_STEPS)]})
    assert e2e.latest("welland")["result"] == "passed"


@pytest.mark.parametrize("given, reason", [
    (NO_STEPS, "without its steps"),
    ([], "without its steps"),
    ("Nothing observed", "without its steps"),
    ([{"conclusion": "failure"}], "in a shape this page does not know"),
    ([{"name": "Nothing observed"}], "in a shape this page does not know"),
    ([{"name": "Nothing observed", "conclusion": 1}], "in a shape this page does not know"),
    (["Nothing observed"], "in a shape this page does not know"),
])
def test_a_failed_job_whose_steps_cannot_be_read_is_an_error_not_a_guess(github, given, reason):
    # the newest job cannot be told: neither "not observed" nor "failed", and not an older run's result instead
    fake = github({2: [job("shared (welland)", "failure", run=2, steps=given)],
                   1: [job("shared (welland)", "success", run=1)]})
    with pytest.raises(e2e.E2EError, match=reason):
        e2e.latest("welland")
    assert not any(url.endswith("/actions/jobs/1000") for url in fake.calls)  # run 1's job is never asked for


# --- Reading by time (site issue 344): under four schedule slots an hour most runs test nothing


def not_due():
    return [job("plan", "success"), job("shared", "skipped"), job("When not due: nothing tested", "success")]


def test_forty_not_due_runs_after_one_testing_run_find_it_in_three_requests(github):
    runs = {n: not_due() for n in range(41, 1, -1)}
    runs[1] = [job("shared (welland)", "success", at=ago(hours=10), run=1), job("shared (ps1)", "failure", run=1)]
    fake = github(runs, created={**{n: ago(minutes=15 * (42 - n)) for n in range(2, 42)}, 1: ago(hours=10, minutes=20)})
    run = e2e.latest("welland")
    assert run["result"] == "passed" and run["url"].endswith("/runs/1/job/10")
    assert len(fake.calls) == 3  # the repository's default branch, the runs of the window, their one commit's checks
    assert fake.asked[0] == (REPO, {})
    url, params = fake.asked[1]
    assert params["per_page"] == 100 and params["created"].startswith(">=") and params["branch"] == "main"
    since = datetime.fromisoformat(params["created"][2:].replace("Z", "+00:00"))
    assert abs(datetime.now(timezone.utc) - e2e.STALE_AFTER - e2e.LOOK_BACK - since) < timedelta(minutes=1)
    assert fake.asked[2][1]["check_name"] == "shared (welland)" and fake.asked[2][1]["filter"] == "all"


def test_not_due_runs_on_several_commits_cost_one_request_per_commit(github):
    runs = {n: not_due() for n in range(41, 1, -1)}
    runs[1] = [job("shared (welland)", "failure", run=1)]
    shas = {n: f"{n // 10:040d}" for n in range(1, 42)}  # main moved every ten runs: commits 4, 3, 2, 1, 0
    fake = github(runs, shas=shas)
    assert e2e.latest("welland")["result"] == "failed"
    assert len(fake.calls) == 1 + 1 + 5 + 1  # the repository, the runs, five commits' check runs, the failed job


def test_the_newest_run_that_tested_is_chosen_across_commits(github):
    # commit A's newest run did not test, but A has an older run that did; B's run that tested is newer than it
    fake = github({10: not_due(), 9: [job("shared (welland)", "success", run=9)],
                   2: [job("shared (welland)", "failure", run=2)]},
                  shas={10: "a" * 40, 9: "b" * 40, 2: "a" * 40})
    run = e2e.latest("welland")
    assert run["result"] == "passed" and "/runs/9/" in run["url"]
    assert not any("/actions/jobs/" in url for url in fake.calls)  # run 2's failed job is never read


def test_a_rerun_of_the_job_in_the_same_run_is_read_as_its_newest_attempt(github):
    github({1: [job("shared (welland)", "failure", run=1), job("shared (welland)", "success", run=1)]})
    assert e2e.latest("welland")["result"] == "passed"


def test_a_run_that_tested_on_the_second_page_is_found_and_the_second_page_is_read_only_then(github):
    runs = {n: not_due() for n in range(150, 1, -1)}
    runs[1] = [job("shared (welland)", "success", run=1)]
    created = {n: ago(minutes=150 - n) for n in range(1, 151)}
    fake = github(runs, created=created)
    assert e2e.latest("welland")["result"] == "passed"
    assert [params.get("page", 1) for url, params in fake.asked if url.endswith("/runs")] == [1, 2]


def test_more_requests_than_the_bound_is_its_own_error_and_no_more_are_made(github):
    fake = github({n: not_due() for n in range(17, 0, -1)}, shas={n: f"{n:040d}" for n in range(1, 18)})
    with pytest.raises(e2e.E2EError, match=f"more than {e2e.MAX_REQUESTS} GitHub API requests") as raised:
        e2e.latest("welland")
    assert not isinstance(raised.value, (e2e.NoTest, e2e.Refused))
    assert len(fake.calls) == e2e.MAX_REQUESTS == 15


def test_a_development_day_of_ten_commits_is_read_within_the_bound(github):
    # 24 Dec 2026: ten commits in the window, the newest runs not testing welland (dispatches for ps1, say)
    runs = {n: [job("shared (ps1)", "success")] for n in range(11, 1, -1)}
    runs[1] = [job("shared (welland)", "success", run=1)]
    fake = github(runs, shas={n: f"{n:040d}" for n in range(1, 12)})
    assert e2e.latest("welland")["result"] == "passed"
    assert len(fake.calls) == 1 + 1 + 11  # the repository, the runs, eleven commits' check runs


def test_the_bound_and_the_cache_times_keep_a_site_within_githubs_60_an_hour():
    reads_an_hour = 3600 / min(e2e.CACHE_SECONDS, e2e.FAILURE_SECONDS)
    assert reads_an_hour * e2e.MAX_REQUESTS <= 45  # of 60: room for a request that fails part-way, and a restart


def test_check_runs_of_one_commit_beyond_one_page_are_read_page_by_page(github):
    # a commit that has stayed main's for weeks: 120 testing runs on it, the newest passed
    runs = {n: [job("shared (welland)", "success" if n == 120 else "failure", run=n)] for n in range(120, 0, -1)}
    fake = github(runs)
    run = e2e.latest("welland")
    assert run["result"] == "passed" and "/runs/120/" in run["url"]
    assert [params.get("page", 1) for url, params in fake.asked if url.endswith("/check-runs")] == [1, 2]


def test_check_runs_that_end_before_their_count_are_an_error_not_a_guess(github):
    github({1: [job("shared (welland)", "success")]}, checks_total=101)  # says 101, gives 1 and then nothing
    with pytest.raises(e2e.E2EError, match="ended before its count"):
        e2e.latest("welland")


@pytest.mark.parametrize("status", [403, 429])
def test_github_refusing_is_its_own_error_saying_when_the_limit_resets_and_cached_until_then(github, monkeypatch, status):
    reset = int(time.time()) + 600
    github({1: []}, status=status, headers={"x-ratelimit-limit": "60", "x-ratelimit-remaining": "0",
                                           "x-ratelimit-reset": str(reset)})
    stored = recording_cache(monkeypatch)
    with pytest.raises(e2e.Refused, match=rf"GitHub refused the read \(HTTP {status}\): 0 of 60 requests left") as raised:
        e2e.latest("welland")
    assert datetime.fromtimestamp(reset, timezone.utc).strftime("%H:%M UTC") in str(raised.value)
    assert "no e2e run tested" not in str(raised.value)
    assert 590 <= stored["management-e2e-welland"] <= 600


@pytest.mark.parametrize("headers, seconds", [
    ({}, 1200),  # no rate-limit headers: the failure time
    ({"retry-after": "120", "x-ratelimit-reset": "9999999999"}, 120),  # a secondary limit's retry-after comes first
    ({"x-ratelimit-reset": "0"}, 60),  # a reset already past: at least a minute
    ({"x-ratelimit-reset": "9999999999"}, 3600),  # never more than an hour
])
def test_a_refusal_is_cached_until_the_reset_within_a_minute_and_an_hour(github, monkeypatch, headers, seconds):
    github({1: []}, status=403, headers=headers)
    stored = recording_cache(monkeypatch)
    with pytest.raises(e2e.Refused):
        e2e.latest("welland")
    assert stored["management-e2e-welland"] == seconds


def test_a_retry_after_is_said(github):
    github({1: []}, status=403, headers={"retry-after": "120"})
    with pytest.raises(e2e.Refused, match=r"GitHub refused the read \(HTTP 403\): retry after 120 s"):
        e2e.latest("welland")


def test_a_job_answer_of_an_unknown_shape_says_an_answer_not_a_run_list(github):
    github({1: [{"name": "shared (welland)", "status": "completed", "conclusion": "failure",
                 "completed_at": "2026-10-11T05:34:28Z", "html_url": "u"}]})  # the job's answer has no steps key at all
    with pytest.raises(e2e.E2EError, match="without its steps"):
        e2e.latest("welland")
    from django.core.cache import caches

    caches["poe"].clear()
    github({1: [{"name": "shared (welland)", "status": "completed", "conclusion": "failure", "completed_at": "t",
                 "html_url": "u", "steps": [{"name": "x", "conclusion": "success"}]}]}, jobs_status=200)
    real = e2e._steps
    e2e._steps = lambda job: job["missing"]  # an answer missing a key, wherever it is read
    try:
        with pytest.raises(e2e.E2EError, match="answered in a shape this page does not know"):
            e2e.latest("welland")
    finally:
        e2e._steps = real


def test_stale_is_a_day_not_a_stretch_of_dropped_slots():
    assert e2e.STALE_AFTER == timedelta(hours=24) and e2e.LOOK_BACK == timedelta(hours=1)


def recording_cache(monkeypatch):
    """The shared cache, recording each key's time to live."""
    from django.core.cache import caches

    real, stored = caches["poe"], {}

    class Recording:
        get = staticmethod(real.get)
        add = staticmethod(real.add)
        delete = staticmethod(real.delete)

        @staticmethod
        def set(key, value, timeout=None):
            stored[key] = timeout
            real.set(key, value, timeout)

    monkeypatch.setattr(e2e, "caches", {"poe": Recording})
    return stored


# Site issue 347: only runs of the repository's default branch count. A run dispatched from a development branch tests
# that branch's code against the site; it says nothing of the site as main's tests see it.

def test_a_newer_run_on_another_branch_after_a_run_on_main_is_not_the_sites_test(github):
    fake = github({3: [job("shared (welland)", "failure", run=3)], 2: [job("shared (welland)", "failure", run=2)],
                   1: [job("shared (welland)", "success", run=1)]},
                  branches={3: "visitor-board-names", 2: "boards-by-label-62"})
    run = e2e.latest("welland")
    assert run["result"] == "passed" and "/runs/1/" in run["url"]
    assert [params.get("branch") for url, params in fake.asked if url.endswith("/runs")] == ["main"]
    assert not any("/actions/jobs/" in url for url in fake.calls)  # the branches' failed jobs are never read


def test_runs_of_another_branch_are_skipped_even_when_the_list_ignores_its_branch_parameter(github):
    github({3: [job("shared (welland)", "failure", run=3)], 1: [job("shared (welland)", "success", run=1)]},
           branches={3: "simulate-hold"}, branch_filter=False)
    run = e2e.latest("welland")
    assert run["result"] == "passed" and "/runs/1/" in run["url"]


def test_a_forks_branch_of_the_same_name_is_not_the_repositorys(github):
    github({3: [job("shared (welland)", "failure", run=3)], 1: [job("shared (welland)", "success", run=1)]},
           forks={3: "someone/fpgas.online-e2e-tests"}, branch_filter=False)
    assert "/runs/1/" in e2e.latest("welland")["url"]


def test_the_branch_is_the_repositorys_default_as_github_says_it_not_a_name_in_the_code(github):
    fake = github({2: [job("shared (welland)", "failure", run=2)], 1: [job("shared (welland)", "success", run=1)]},
                  branches={2: "main", 1: "trunk"}, default_branch="trunk")
    assert "/runs/1/" in e2e.latest("welland")["url"]
    assert [params.get("branch") for url, params in fake.asked if url.endswith("/runs")] == ["trunk"]


def test_a_fresh_branch_run_does_not_stand_in_for_a_main_older_than_the_time_read(github):
    # main's newest test is 30 h old (older than STALE_AFTER + LOOK_BACK); a branch's run tested 20 minutes ago
    github({2: [job("shared (welland)", "success", run=2)], 1: [job("shared (welland)", "success", run=1)]},
           branches={2: "own-window-74"}, branch_filter=False,
           created={2: ago(minutes=20), 1: ago(hours=30)})
    with pytest.raises(e2e.NoTest, match=r"no e2e run on main tested welland in the last 25 h \(0 runs read\)"):
        e2e.latest("welland")


def test_a_fresh_branch_run_does_not_stand_in_for_a_stale_main_run_inside_the_time_read(github):
    # main's newest test completed 24 h 20 min ago (in the time read, older than STALE_AFTER); a branch run is fresh:
    # the answer is main's old run, which the row then calls stale
    github({2: [job("shared (welland)", "success", at=ago(minutes=10), run=2)],
            1: [job("shared (welland)", "success", at=ago(hours=24, minutes=20), run=1)]},
           branches={2: "terminal-text"}, branch_filter=False,
           created={2: ago(minutes=20), 1: ago(hours=24, minutes=40)})
    run = e2e.latest("welland")
    assert "/runs/1/" in run["url"]
    assert datetime.now(timezone.utc) - run["completed_at"] > e2e.STALE_AFTER


@pytest.mark.parametrize("default_branch", [None, 7, ""])
def test_a_repository_answer_without_a_default_branch_is_an_error_not_a_guess(github, default_branch):
    fake = github({1: [job("shared (welland)", "success", run=1)]}, default_branch=default_branch)
    with pytest.raises(e2e.E2EError, match="default branch") as raised:
        e2e.latest("welland")
    assert not isinstance(raised.value, (e2e.NoTest, e2e.Refused))
    assert fake.calls == [REPO]  # no runs are read without it


@pytest.mark.parametrize("which", ["repository", "job"])
@pytest.mark.parametrize("body", [[], "text", None])
def test_an_answer_that_is_not_an_object_is_an_error_of_its_own_and_cached(github, monkeypatch, which, body):
    # review of site PR 348: a 200 whose JSON is not an object was an AttributeError, never cached, so every page view
    # asked again; it is the module's own error now, cached FAILURE_SECONDS like any other
    fake = github({1: [job("shared (welland)", "failure", run=1)]})
    real_call = fake.__call__

    def odd(url, params=None, timeout=None, headers=None):
        answer = real_call(url, params, timeout, headers)
        if (which == "repository" and url == REPO) or (which == "job" and "/actions/jobs/" in url):
            return SimpleNamespace(status_code=200, json=lambda: body, headers={})
        return answer

    monkeypatch.setattr("management.e2e.requests.get", odd)
    with pytest.raises(e2e.E2EError, match="not a JSON object") as raised:
        e2e.latest("welland")
    assert not isinstance(raised.value, (e2e.NoTest, e2e.Refused))
    asked = len(fake.calls)
    with pytest.raises(e2e.E2EError, match="not a JSON object"):
        e2e.latest("welland")
    assert len(fake.calls) == asked  # the failure came from the cache


def test_the_runs_read_in_the_stopped_wording_are_only_the_default_branchs(github):
    # review of site PR 348: a list that ignores the branch parameter must not count other branches' runs as read
    github({3: [job("shared", "skipped")], 2: [job("shared", "skipped")], 1: [job("shared", "skipped")]},
           branches={3: "simulate-hold", 2: "terminal-text"}, branch_filter=False)
    with pytest.raises(e2e.NoTest, match=r"no e2e run on main tested welland in the last 25 h \(1 run read\)"):
        e2e.latest("welland")
