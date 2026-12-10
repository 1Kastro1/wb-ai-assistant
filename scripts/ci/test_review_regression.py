"""Exercise the fail-closed reuse gate without network or production data."""
import copy
import unittest
from unittest.mock import patch
from review_regression import MARKER, REQUIRED, WORKFLOW, choose_run, main


REPO = "owner/assistant"
COMMIT, HEAD, TREE = "a"*40, "b"*40, "c"*40


class RegressionReuseTests(unittest.TestCase):
    def setUp(self):
        self.pr = {
            "number": 123, "merged_at": "2026-01-01T00:10:00Z",
            "merge_commit_sha": COMMIT,
            "base": {"ref": "main", "repo": {"full_name": REPO}},
            "head": {"sha": HEAD, "repo": {"full_name": REPO}},
        }
        self.run = {
            "id": 42, "event": "pull_request", "head_sha": HEAD,
            "path": WORKFLOW, "head_repository": {"full_name": REPO},
            "pull_requests": [{"number": 123}], "created_at": "2026-01-01T00:00:00Z",
            "status": "completed", "conclusion": "success", "run_attempt": 2,
        }
        self.job = {
            "name": "verify", "status": "completed", "conclusion": "success",
            "steps": [
                {"name": name, "status": "completed", "conclusion": "success"}
                for name in sorted(REQUIRED | {MARKER + TREE})
            ],
        }
        self.prs, self.runs, self.jobs = [self.pr], [self.run], [self.job]

    def api(self, path):
        if path == f"repos/{REPO}/commits/{COMMIT}/pulls?per_page=100":
            return self.prs
        if path == f"repos/{REPO}/actions/workflows/review-workbench.yml/runs?event=pull_request&head_sha={HEAD}&per_page=100":
            return {"workflow_runs": self.runs}
        if path == f"repos/{REPO}/actions/runs/42/attempts/2/jobs?per_page=100":
            return {"jobs": self.jobs}
        raise AssertionError(f"Unexpected API path: {path}")

    def check(self, tree=TREE):
        return choose_run(self.api, REPO, COMMIT, tree)

    def test_exact_success(self):
        self.assertEqual(self.check(), 42)

    def test_tree_mismatch(self):
        self.assertIsNone(self.check("d"*40))

    def test_direct_push_or_other_merge(self):
        self.prs = []
        self.assertIsNone(self.check())
        self.prs = [self.pr]
        self.pr["merge_commit_sha"] = "e"*40
        self.assertIsNone(self.check())

    def test_unmerged_and_fork(self):
        self.pr["merged_at"] = None
        self.assertIsNone(self.check())
        self.pr["merged_at"] = "2026-01-01T00:10:00Z"
        self.pr["head"]["repo"]["full_name"] = "fork/assistant"
        self.assertIsNone(self.check())

    def test_wrong_workflow_event_head_or_pr(self):
        for key, value in [
            ("path", ".github/workflows/other.yml"),
            ("event", "workflow_dispatch"),
            ("head_sha", "f"*40),
            ("pull_requests", [{"number": 987}]),
            ("head_repository", {"full_name": "fork/assistant"}),
        ]:
            with self.subTest(key=key):
                old = self.run[key]
                self.run[key] = value
                self.assertIsNone(self.check())
                self.run[key] = old

    def test_running_failed_or_skipped_run(self):
        for status, conclusion in [("in_progress", None), ("completed", "failure"), ("completed", "skipped")]:
            with self.subTest(status=status, conclusion=conclusion):
                self.run.update(status=status, conclusion=conclusion)
                self.assertIsNone(self.check())

    def test_newer_failure_does_not_use_old_success(self):
        newer = copy.deepcopy(self.run)
        newer.update(id=43, created_at="2026-01-01T00:01:00Z", conclusion="failure")
        self.runs.append(newer)
        self.assertIsNone(self.check())

    def test_missing_marker_or_skipped_full_suite(self):
        self.job["steps"] = [s for s in self.job["steps"] if s["name"] != MARKER + TREE]
        self.assertIsNone(self.check())
        self.job["steps"].append({"name": MARKER + TREE, "status": "completed", "conclusion": "success"})
        for step in self.job["steps"]:
            if step["name"] == "Verify complete backend suite on disposable SQLite":
                step["conclusion"] = "skipped"
        self.assertIsNone(self.check())

    def test_failed_or_missing_verify_job(self):
        self.job["conclusion"] = "failure"
        self.assertIsNone(self.check())
        self.jobs = []
        self.assertIsNone(self.check())

    def test_bad_sha(self):
        self.assertIsNone(self.check("not-a-tree"))

    def test_api_error_falls_back_to_full(self):
        import os
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "output"
            env = {"GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/main",
                   "GITHUB_SHA": COMMIT, "GITHUB_REPOSITORY": REPO, "GITHUB_OUTPUT": str(path),
                   "GITHUB_STEP_SUMMARY": ""}
            with patch.dict(os.environ, env), patch("review_regression.subprocess.check_output", side_effect=[COMMIT, TREE]), patch("review_regression.choose_run", side_effect=RuntimeError("private")):
                main()
            self.assertEqual(path.read_text(), "reuse=false\n")

    def test_manual_dispatch_never_reuses(self):
        import os
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "output"
            with patch.dict(os.environ, {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_OUTPUT": str(path), "GITHUB_STEP_SUMMARY": ""}), patch("review_regression.choose_run") as choose:
                main()
            choose.assert_not_called()
            self.assertEqual(path.read_text(), "reuse=false\n")


if __name__ == "__main__":
    unittest.main()
