"""The outside-links workflow and its alarm (site issue 366): what the alarm does for each result, and that the
workflow runs only the marked tests, on main and daily, with the alarm kept off pull requests."""

import importlib.util
import pathlib

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("outside_alarm", ROOT / ".github/outside_alarm.py")
alarm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(alarm)
WORKFLOW = yaml.safe_load((ROOT / ".github/workflows/outside-links.yml").read_text())
ON = WORKFLOW[True]  # YAML 1.1 reads the key `on` as True


@pytest.mark.parametrize("result, issue, action", [
    ("failure", None, ("open", None)),
    ("failure", 7, ("comment", 7)),
    ("success", 7, ("close", 7)),
    ("success", None, ("none", None)),
    ("cancelled", 7, ("none", None)),
    ("skipped", None, ("none", None)),
])
def test_what_the_alarm_does_for_each_result(result, issue, action):
    assert alarm.decide(result, issue) == action


def test_an_unknown_result_stops_loudly():
    with pytest.raises(SystemExit, match="unknown result"):
        alarm.decide("neutral", None)


def test_the_workflow_runs_only_the_marked_tests_on_main_daily_and_on_pull_requests_that_touch_them():
    assert ON["push"]["branches"] == ["main"] and ON["schedule"]
    runs = [step.get("run", "") for step in WORKFLOW["jobs"]["links"]["steps"]]
    assert 'uv run pytest -v -m outside' in runs
    paths = ON["pull_request"]["paths"]
    for test in ("tests/test_tt_links.py", "tests/test_board_page_links.py", "tests/test_management_check_docs.py"):
        assert test in paths


def test_the_pull_request_job_leaves_the_marked_tests_out():
    lint = yaml.safe_load((ROOT / ".github/workflows/lint.yml").read_text())
    assert 'uv run pytest -v -m "not outside"' in [s.get("run", "") for s in lint["jobs"]["test"]["steps"]]


def test_the_alarm_runs_only_for_main_and_never_for_a_pull_request():
    job = WORKFLOW["jobs"]["alarm"]
    assert "github.event_name != 'pull_request'" in job["if"] and "refs/heads/main" in job["if"]
    assert job["permissions"] == {"issues": "write"} and WORKFLOW["permissions"] == {"contents": "read"}
