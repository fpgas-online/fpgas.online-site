"""Keep the outside-links alarm issue true (site issue 366): one issue in this repository, opened when a run of the
outside-links workflow on main (a push or the daily schedule) fails, commented on while it stays open and a further run
fails, and closed with a comment when one passes. A pull request's run never touches it. Nothing is filed or sent
anywhere but this repository's issues: a failure may be another site's, but the issue is ours.

Run by .github/workflows/outside-links.yml with the result of its links job: python .github/outside_alarm.py RESULT
RUN_URL. Needs GH_TOKEN with issues: write, and GITHUB_REPOSITORY."""

import json
import os
import subprocess
import sys

TITLE = "outside links: the check of the pages the site links failed"


def decide(result, open_issue):
    """What to do, from the links job's result (GitHub's needs.<job>.result) and the open alarm issue's number or
    None. A cancelled or skipped run says nothing either way, so it changes nothing."""
    if result == "failure":
        return ("comment", open_issue) if open_issue else ("open", None)
    if result == "success":
        return ("close", open_issue) if open_issue else ("none", None)
    if result in ("cancelled", "skipped"):
        return ("none", None)
    raise SystemExit(f"unknown result {result!r}: expected success, failure, cancelled or skipped")


def gh(*args):
    # stdout only: gh's stderr (why it failed) goes to the job's log
    return subprocess.run(["gh", *args, "--repo", os.environ["GITHUB_REPOSITORY"]], check=True,
                          stdout=subprocess.PIPE, text=True).stdout


def open_issue():
    # the plain list, not --search: the search index lags, and a second run soon after the first would miss the issue
    # the first opened, and open another
    found = json.loads(gh("issue", "list", "--state", "open", "--json", "number,title", "--limit", "1000"))
    numbers = [issue["number"] for issue in found if issue["title"] == TITLE]
    if len(numbers) > 1:
        raise SystemExit(f"more than one open alarm issue: {numbers}: close all but one by hand")
    return numbers[0] if numbers else None


def main(result, run_url):
    action, number = decide(result, open_issue())
    if action == "open":
        body = (f"The outside-links workflow failed on main: {run_url}\n\nIt reads the pages of other hosts that the "
                "site links (tests marked `outside`). The run's log names each page that failed. This issue is "
                "closed by the first run that passes.")
        print(gh("issue", "create", "--title", TITLE, "--body", body).strip())
    elif action == "comment":
        gh("issue", "comment", str(number), "--body", f"Failed again: {run_url}")
        print(f"commented on #{number}")
    elif action == "close":
        gh("issue", "close", str(number), "--comment", f"Passed again: {run_url}")
        print(f"closed #{number}")
    else:
        print(f"result {result}: nothing to change")


if __name__ == "__main__":
    main(*sys.argv[1:3])
