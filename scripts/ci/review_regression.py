"""Fail closed when deciding whether main can reuse a full PR regression run.

Only the original GitHub Actions workflow, a merged same-repository PR and
the exact checked-out Git tree are accepted. Missing evidence always means
run the full regression again. No deployment or production access.
"""
import json
import os
import re
import subprocess


WORKFLOW = ".github/workflows/review-workbench.yml"
MARKER = "Full regression passed for tree "
REQUIRED = {
    "Verify CI reuse decision logic",
    "Record checked-out tree",
    "Install backend dependencies",
    "Verify owner examples and safe review workflows",
    "Verify question VIN display and resync",
    "Verify simultaneous PostgreSQL editing",
    "Verify complete backend suite on disposable SQLite",
    "Install frontend dependencies",
    "Verify frontend recovery and autosave",
    "Build frontend",
}


def sha(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}", value) is not None


def github_api(path):
    result = subprocess.run(
        ["gh", "api", "--method", "GET", path],
        check=True, capture_output=True, text=True, timeout=15,
    )
    return json.loads(result.stdout)


def choose_run(api, repo, commit, tree):
    """Return a successful run ID only for a proven exact merge tree."""
    if not sha(commit) or not sha(tree):
        return None
    root = f"repos/{repo}"
    prs = api(f"{root}/commits/{commit}/pulls?per_page=100")
    matches = [
        p for p in prs
        if p.get("merged_at") and p.get("merge_commit_sha") == commit
        and p["base"]["ref"] == "main"
        and p["base"]["repo"]["full_name"] == repo
        and p["head"]["repo"]["full_name"] == repo
        and sha(p["head"]["sha"])
    ]
    if len(matches) != 1:
        return None
    pr = matches[0]
    head = pr["head"]["sha"]
    runs = api(
        f"{root}/actions/workflows/review-workbench.yml/runs"
        f"?event=pull_request&head_sha={head}&per_page=100"
    )["workflow_runs"]
    matching = [
        run for run in runs
        if run.get("event") == "pull_request"
        and run.get("head_sha") == head
        and run.get("path", "").split("@", 1)[0] == WORKFLOW
        and (run.get("head_repository") or {}).get("full_name") == repo
        and any(p.get("number") == pr["number"] for p in run.get("pull_requests", []))
    ]
    # Do not silently select an old passing run over a newer failing one.
    if not matching:
        return None
    run = max(matching, key=lambda row: (row["created_at"], row["id"]))
    if run.get("status") != "completed" or run.get("conclusion") != "success":
        return None
    if not isinstance(run.get("run_attempt"), int) or run["run_attempt"] < 1:
        return None
    jobs = api(
        f"{root}/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs?per_page=100"
    )["jobs"]
    verify = [job for job in jobs if job.get("name") == "verify"]
    if len(verify) != 1:
        return None
    job = verify[0]
    if job.get("status") != "completed" or job.get("conclusion") != "success":
        return None
    steps = job["steps"]
    expected = REQUIRED | {MARKER + tree}
    for name in expected:
        found = [step for step in steps if step.get("name") == name]
        if len(found) != 1 or found[0].get("status") != "completed" or found[0].get("conclusion") != "success":
            return None
    return run["id"]


def main():
    run_id = None
    try:
        if os.environ.get("GITHUB_EVENT_NAME") == "push" and os.environ.get("GITHUB_REF") == "refs/heads/main":
            commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
            tree = subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], text=True).strip()
            if commit == os.environ.get("GITHUB_SHA"):
                run_id = choose_run(github_api, os.environ["GITHUB_REPOSITORY"], commit, tree)
    except Exception as exc:
        # API permissions, deleted branches, partial metadata and timeouts all
        # disable optimization. Do not log response bodies or credentials.
        print(f"Full regression fallback: {type(exc).__name__}")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write("reuse=" + ("true" if run_id is not None else "false") + "\n")
    message = (
        f"Identical full PR regression verified in run {run_id}; repeat only the short checks."
        if run_id is not None else "No exact successful PR tree proof; run the full regression."
    )
    print(message)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(message + "\n")


if __name__ == "__main__":
    main()
