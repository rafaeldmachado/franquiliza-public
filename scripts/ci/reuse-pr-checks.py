"""Reuse PR checks only for the exact repository tree being released.

GitHub run.head_sha identifies the PR head, not its tested merge commit. The
server's referenced_workflows metadata identifies checks.yml's merge revision.
pr.yml must continue invoking checks.yml without overriding source_sha.
Detached validation runs encode the pinned PR head and merge in their run name.
"""

import argparse
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

PR_WORKFLOW = ".github/workflows/pr.yml"
ATTEMPT_WORKFLOW = ".github/workflows/pr-pc.yml"
CHECKS_WORKFLOW = ".github/workflows/checks.yml"
COMPLETE_PC_STEP = "Run complete suite in disposable rootless containers"
REQUIRED_JOBS = (
    "Checks / Frontend",
    "Checks / Backend integration",
    "Checks / Deployment configuration",
    "Checks / Server stack and real OIDC",
    "Checks / Checks passed",
)


def sha(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{40}", value):
        raise ValueError("Invalid commit identity")
    return value


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GitHub:
    def __init__(self, repository):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
            raise ValueError("Invalid repository")
        self.repository = repository.lower()
        self.token = os.getenv("GH_TOKEN")
        self.opener = build_opener(NoRedirect())

    def request(self, path):
        if not self.token:
            raise ValueError("Missing GitHub API token")
        request = Request(
            f"https://api.github.com/repos/{self.repository}{path}",
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        with self.opener.open(request, timeout=20) as response:
            return json.load(response)


def same_repo(value, repository):
    return (value or {}).get("full_name", "").lower() == repository


def no_reuse(reason):
    return {"reuse": False, "reason": reason}


def attempt_identity(run, number, head):
    return re.fullmatch(
        rf"PR #{number} checks \((PC|hosted)\) {head} ([a-f0-9]{{40}})",
        run.get("display_title", ""),
    )


def find_run(client, head, number):
    query = urlencode(dict(event="workflow_dispatch", branch="main", per_page=100))
    response = client.request(f"/actions/workflows/pr-pc.yml/runs?{query}")
    detached = [
        run for run in response["workflow_runs"]
        if run.get("path", "").split("@", 1)[0] == ATTEMPT_WORKFLOW
        and run.get("event") == "workflow_dispatch"
        and run.get("head_branch") == "main"
        and same_repo(run.get("repository"), client.repository)
        and same_repo(run.get("head_repository"), client.repository)
        and attempt_identity(run, number, head)
    ]
    order = lambda run: (int(run["run_number"]), int(run["run_attempt"]))
    if detached:
        return max(detached, key=order)
    query = urlencode(dict(event="pull_request", head_sha=head, per_page=100))
    response = client.request(f"/actions/workflows/pr.yml/runs?{query}")
    runs = [
        run
        for run in response["workflow_runs"]
        if run.get("path", "").split("@", 1)[0] == PR_WORKFLOW
        and run.get("event") == "pull_request"
        and run.get("head_sha") == head
        and same_repo(run.get("repository"), client.repository)
        and same_repo(run.get("head_repository"), client.repository)
    ]
    # Never choose an older green run over a newer failure, cancellation or rerun.
    return max(runs, key=order, default=None)


def verify(client, target, wait_seconds, sleep, clock):
    target_commit = client.request(f"/git/commits/{target}")
    if target_commit.get("sha") != target:
        return no_reuse("GitHub returned a different release commit.")
    target_tree = sha(target_commit["tree"]["sha"])
    prs = client.request(f"/commits/{target}/pulls?per_page=100")
    merged = [
        pr
        for pr in prs
        if pr.get("merged_at")
        and pr.get("state") == "closed"
        and pr.get("merge_commit_sha") == target
        and pr.get("base", {}).get("ref") == "main"
        and same_repo(pr.get("base", {}).get("repo"), client.repository)
        and same_repo(pr.get("head", {}).get("repo"), client.repository)
    ]
    if len(merged) != 1:
        return no_reuse("No unambiguous same-repository PR merged at this commit.")
    pr = merged[0]
    number, head = int(pr["number"]), sha(pr["head"]["sha"])
    if number < 1:
        raise ValueError("Invalid PR identity")
    deadline = clock() + wait_seconds
    while True:
        run = find_run(client, head, number)
        if run is None:
            return no_reuse("No matching PR workflow run.")
        if run.get("status") == "completed":
            break
        remaining = deadline - clock()
        if remaining <= 0:
            return no_reuse("PR checks are still running; wait budget exhausted.")
        sleep(min(10, remaining))
    if run.get("conclusion") != "success":
        return no_reuse("The latest PR check run did not succeed.")
    run_id, attempt = int(run["id"]), int(run["run_attempt"])
    if min(run_id, attempt) < 1:
        raise ValueError("Invalid run identity")
    detail = client.request(f"/actions/runs/{run_id}")
    for key in (
        "id",
        "head_sha",
        "run_attempt",
        "path",
        "event",
        "display_title",
        "head_branch",
        "status",
        "conclusion",
    ):
        if detail.get(key) != run.get(key):
            return no_reuse("PR run changed during verification.")
    if not all(
        same_repo(detail.get(k), client.repository)
        for k in ("repository", "head_repository")
    ):
        return no_reuse("PR run belongs to a different repository.")
    attempt_identity_match = attempt_identity(detail, number, head) if detail["event"] == "workflow_dispatch" else None
    if detail["event"] == "workflow_dispatch" and attempt_identity_match is None:
        return no_reuse("GitHub did not identify the detached validation inputs.")
    expected_ref = "refs/heads/main" if attempt_identity_match else f"refs/pull/{number}/merge"
    references = [
        ref
        for ref in detail.get("referenced_workflows", [])
        if ref.get("ref") == expected_ref
        and ref.get("path")
        == (f"{client.repository}/{CHECKS_WORKFLOW}@{ref.get('sha')}")
    ]
    if len(references) != 1:
        return no_reuse("GitHub did not identify the tested PR merge revision.")
    workflow_sha = sha(references[0]["sha"])
    required = REQUIRED_JOBS
    if attempt_identity_match:
        runner, tested = attempt_identity_match.groups()
        if workflow_sha != detail["head_sha"]:
            return no_reuse("The detached suite did not use its trusted main workflow.")
        for path in (ATTEMPT_WORKFLOW, CHECKS_WORKFLOW, "scripts/deploy/preview-github.py"):
            before = client.request(f"/contents/{path}?ref={workflow_sha}")
            after = client.request(f"/contents/{path}?ref={target}")
            if sha(before["sha"]) != sha(after["sha"]):
                return no_reuse("Detached validation used different workflow code.")
        if runner == "PC":
            required = ("Checks / Mini PC check suite",)
        required += ("resolve", "report")
    else:
        tested = workflow_sha
    commit = client.request(f"/git/commits/{tested}")
    parents = [parent["sha"] for parent in commit["parents"]]
    if commit.get("sha") != tested or len(parents) != 2 or parents[1] != head:
        return no_reuse("The tested merge does not contain the final PR head.")
    if sha(commit["tree"]["sha"]) != target_tree:
        return no_reuse(
            "The release differs from the repository contents tested by the PR."
        )
    response = client.request(
        f"/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100"
    )
    jobs = response["jobs"]
    if response["total_count"] != len(jobs):
        return no_reuse("Incomplete PR job metadata.")
    for name in required:
        matches = [job for job in jobs if job.get("name") == name]
        if (
            len(matches) != 1
            or matches[0].get("status") != "completed"
            or matches[0].get("conclusion") != "success"
        ):
            return no_reuse("A required PR check is missing, skipped or unsuccessful.")
        if name == "Checks / Mini PC check suite" and not any(
            step.get("name") == COMPLETE_PC_STEP
            and step.get("status") == "completed"
            and step.get("conclusion") == "success"
            for step in matches[0].get("steps", ())
        ):
            return no_reuse("The mini PC PR run did not complete the full suite.")
    latest = find_run(client, head, number)
    if latest is None or any(
        latest.get(key) != run.get(key)
        for key in ("id", "run_attempt", "status", "conclusion")
    ):
        return no_reuse("A newer PR run or attempt superseded the verified result.")
    return dict(
        reuse=True,
        reason="All required PR checks passed for identical repository contents.",
        run_id=run_id,
        run_attempt=attempt,
        pr_number=number,
        tested_sha=tested,
        tree_sha=target_tree,
    )


def decide(client, target, wait_seconds=180, sleep=time.sleep, clock=time.monotonic):
    sha(target)
    if not 0 <= wait_seconds <= 180:
        raise ValueError("Wait budget must be between zero and 180 seconds")
    try:
        return verify(client, target, wait_seconds, sleep, clock)
    except (
        HTTPException,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        IndexError,
    ):
        # Missing permissions, changed API contracts and outages must run checks.
        # Do not print API error bodies or authentication/environment details.
        return no_reuse(
            "GitHub verification unavailable; running the complete check suite."
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", default=os.getenv("GITHUB_REPOSITORY"))
    parser.add_argument("--sha", default=os.getenv("GITHUB_SHA"))
    parser.add_argument("--wait-seconds", type=int, default=180)
    args = parser.parse_args()
    client = GitHub(args.repository or "")
    result = (
        no_reuse("Full checks explicitly requested.")
        if os.getenv("FORCE_CHECKS") == "true"
        else decide(client, args.sha, args.wait_seconds)
    )
    if os.getenv("GITHUB_OUTPUT"):
        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
            output.write(f"reuse={str(result['reuse']).lower()}\n")
    summary = result["reason"]
    if result["reuse"]:
        summary += (
            f"\n\nVerified PR #{result['pr_number']}: "
            f"https://github.com/{client.repository}/actions/runs/{result['run_id']}"
            f"/attempts/{result['run_attempt']}\n\nTree: `{result['tree_sha']}`"
        )
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a") as output:
            output.write(summary + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
