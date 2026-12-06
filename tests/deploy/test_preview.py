import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SOURCE / "scripts/deploy"))


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, SOURCE / "scripts/deploy" / filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


expiry = module("preview_expiry", "preview-expiry.py")
github = module("preview_github", "preview-github.py")
HEAD, MERGE = "a" * 40, "b" * 40
REPO = "example/franquiliza"


class PreviewExpiryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / ".host-kind").write_text("preview\n")
        (self.root / "tools").mkdir()
        self.stack = self.root / "stacks/pr-12"
        self.stack.mkdir(parents=True)
        (self.stack / ".preview").write_text("pr-12\n")

    def tearDown(self):
        self.temp.cleanup()

    def test_expiry_is_exactly_two_hours_and_survives_another_process(self):
        self.assertEqual(expiry.grant(self.root, "pr-12", now=1000), 8200)
        self.assertFalse(expiry.expired(self.root, "pr-12", now=8199))
        self.assertTrue(expiry.expired(self.root, "pr-12", now=8200))
        reloaded = module("expiry_after_restart", "preview-expiry.py")
        self.assertEqual(reloaded.deadline(self.stack), 8200)
        self.assertEqual((self.stack / ".expires-at").stat().st_mode & 0o777, 0o600)

    def test_successful_refresh_gets_a_new_two_hour_lease(self):
        expiry.grant(self.root, "pr-12", now=1000)
        expiry.grant(self.root, "pr-12", now=2000)
        self.assertFalse(expiry.expired(self.root, "pr-12", now=8200))
        self.assertTrue(expiry.expired(self.root, "pr-12", now=9200))

    def test_local_runner_wrapper_reports_host_expiry_and_rejects_production(self):
        control = self.root / "control/scripts/deploy"
        control.mkdir(parents=True)
        shutil.copyfile(SOURCE / "scripts/deploy/local-preview.sh", control / "local-preview.sh")
        shutil.copyfile(SOURCE / "scripts/deploy/runtime.sh", control / "runtime.sh")
        (control / "activate.sh").write_text('#!/bin/bash\nprintf "%s\\n" "$@" > "$TEST_ARGUMENTS"\necho FQ_PREVIEW_EXPIRES_AT=9000\n')
        output, arguments = self.root / "output", self.root / "arguments"
        env = {**os.environ, "DEPLOY_SCOPE": "pr-12", "BACKEND_IMAGE": "backend", "WEB_IMAGE": "web",
               "APP_HOST": "app.example.com", "AUTH_HOST": "auth.example.com", "RELEASE_SHA": MERGE,
               "RELEASE_GENERATION": "7", "RUN_KEY": "123-2", "GITHUB_OUTPUT": str(output),
               "TEST_ARGUMENTS": str(arguments)}
        command = ["bash", str(control / "local-preview.sh")]
        subprocess.run(command, env=env, check=True, capture_output=True)
        self.assertEqual(output.read_text(), "expires_at=9000\n")
        self.assertEqual(arguments.read_text().splitlines()[-2:], [MERGE, "7002"])
        arguments.unlink()
        result = subprocess.run(command, env={**env, "DEPLOY_SCOPE": "production"}, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(arguments.exists())

    def test_production_wrong_marker_and_symlink_are_rejected(self):
        with self.assertRaises(ValueError):
            expiry.grant(self.root, "production", now=1)
        (self.root / ".host-kind").write_text("production\n")
        with self.assertRaises(ValueError):
            expiry.reap(self.root, now=1)
        (self.root / ".host-kind").write_text("preview\n")
        (self.stack / ".preview").write_text("production\n")
        with self.assertRaises(ValueError):
            expiry.grant(self.root, "pr-12", now=1)
        (self.root / "stacks/pr-13").symlink_to(self.stack, target_is_directory=True)
        with self.assertRaises(ValueError):
            expiry.grant(self.root, "pr-13", now=1)

    @patch.object(expiry.subprocess, "run")
    def test_reaper_only_requests_due_scopes_and_cleanup_rechecks_deadline(self, cleanup):
        expiry.grant(self.root, "pr-12", now=1000)
        expiry.reap(self.root, now=8199)
        cleanup.assert_not_called()
        expiry.reap(self.root, now=8200)
        self.assertEqual(cleanup.call_args.args[0][-2:], ["pr-12", "--expired-only"])

    @patch.object(expiry.subprocess, "run")
    def test_missing_or_corrupt_lease_is_reaped_and_failed_cleanup_retries(self, cleanup):
        for contents in (None, "invalid\n"):
            if contents:
                (self.stack / ".expires-at").write_text(contents)
            cleanup.side_effect = subprocess.CalledProcessError(1, "cleanup")
            with self.assertRaises(RuntimeError):
                expiry.reap(self.root, now=1000)
            self.assertTrue(self.stack.exists())
            cleanup.side_effect = None
            expiry.reap(self.root, now=1000)
        self.assertEqual(cleanup.call_count, 4)

    def cleanup_fixture(self):
        for name in ("preview-expiry.py", "cleanup-preview.sh", "runtime.sh"):
            shutil.copyfile(SOURCE / "scripts/deploy" / name, self.root / "tools" / name)
        release = self.stack / "releases/1"
        release.mkdir(parents=True)
        (release / "compose.yml").write_text("services: {}\n")
        (self.stack / "current").symlink_to(release, target_is_directory=True)
        production = self.root / "stacks/production"
        production.mkdir()
        (production / "important").write_text("keep")
        (self.root / "edge/sites").mkdir(parents=True)
        (self.root / "edge/sites/pr-12.caddy").write_text("test")
        fake_bin = self.root / "bin"
        fake_bin.mkdir()
        docker = fake_bin / "docker"
        docker.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$DOCKER_TEST_LOG"\n')
        docker.chmod(0o700)
        log = self.root / "docker.log"
        env = {**os.environ, "FQ_DEPLOY_ROOT": str(self.root), "DOCKER_TEST_LOG": str(log),
               "PATH": str(fake_bin) + os.pathsep + os.environ["PATH"]}
        command = ["bash", str(self.root / "tools/cleanup-preview.sh"), "pr-12"]
        return command, env, log, production

    @unittest.skipUnless(shutil.which("flock"), "Linux flock required; exercised in the Linux validation container")
    def test_real_cleanup_keeps_renewed_preview_and_deletes_only_expired_scope(self):
        command, env, log, production = self.cleanup_fixture()
        command.append("--expired-only")
        expiry.grant(self.root, "pr-12")
        subprocess.run(command, env=env, check=True)
        self.assertTrue(self.stack.exists())
        self.assertFalse(log.exists())
        (self.stack / ".expires-at").write_text("1\n")
        subprocess.run(command, env=env, check=True)
        self.assertFalse(self.stack.exists())
        self.assertTrue((production / "important").exists())
        self.assertFalse((self.root / "edge/sites/pr-12.caddy").exists())
        self.assertIn("down --volumes --remove-orphans", log.read_text())
        self.assertNotIn("franquiliza-production", log.read_text())

    @unittest.skipUnless(shutil.which("flock"), "Linux flock required; exercised in the Linux validation container")
    def test_merge_cleanup_removes_unexpired_preview_and_is_idempotent(self):
        command, env, log, production = self.cleanup_fixture()
        expiry.grant(self.root, "pr-12")
        self.assertFalse(expiry.expired(self.root, "pr-12"))
        (self.stack / ".env").write_text("preview-only-test-secret\n")
        backup = self.root / "backups/pr-12"
        backup.mkdir(parents=True)
        (backup / "test.dump").write_text("disposable\n")
        other = self.root / "stacks/pr-13"
        other.mkdir()
        (other / "keep").write_text("another preview\n")

        subprocess.run(command, env=env, check=True, capture_output=True)
        self.assertFalse(self.stack.exists())
        self.assertFalse(backup.exists())
        self.assertFalse((self.root / "edge/sites/pr-12.caddy").exists())
        self.assertTrue((production / "important").exists())
        self.assertTrue((other / "keep").exists())
        first_log = log.read_text()
        self.assertIn("-p franquiliza-pr-12", first_log)
        self.assertIn("down --volumes --remove-orphans", first_log)
        self.assertNotIn("franquiliza-production", first_log)
        self.assertNotIn("franquiliza-pr-13", first_log)
        # An already-expired or already-disposed preview is a successful no-op.
        subprocess.run(command, env=env, check=True, capture_output=True)
        self.assertEqual(log.read_text(), first_log)


class FakeGitHub:
    repo = REPO

    def __init__(self):
        self.pr = dict(state="open", draft=False, mergeable=True, merge_commit_sha=MERGE,
                       head=dict(sha=HEAD, repo=dict(full_name=REPO)), base=dict(ref="main"),
                       user=dict(login="owner"))
        self.comments, self.statuses, self.writes = [], [], []

    def request(self, path, method="GET", data=None):
        if method != "GET":
            self.writes.append((path, method, data))
            if path == "/statuses/" + HEAD:
                self.statuses.insert(0, data)
            return {"id": 123}
        if path.startswith("/pulls/"):
            return self.pr
        if "/comments?" in path:
            return self.comments
        if path == f"/commits/{HEAD}/statuses?per_page=100":
            return self.statuses
        raise AssertionError(path)


class PreviewGitHubTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeGitHub()

    def test_resolve_binds_checks_and_builds_to_exact_merge_and_head(self):
        self.assertEqual(github.resolve(self.client, "12"), dict(source_sha=MERGE, head_sha=HEAD))
        self.assertTrue(github.current(self.client.pr, REPO, HEAD, MERGE))
        self.assertFalse(github.current(self.client.pr, REPO, HEAD, "c" * 40))
        self.assertFalse(github.current(self.client.pr, REPO, "c" * 40, MERGE))

    def test_stacked_pr_validates_its_merge_into_the_parent_branch(self):
        self.client.pr["base"] = dict(ref="parent")
        self.assertEqual(github.resolve(self.client, "12"), dict(source_sha=MERGE, head_sha=HEAD))
        github.request_checks(self.client, "12", dict(EXPECTED_HEAD=HEAD, GITHUB_RUN_ID="100"))
        self.assertEqual(self.client.writes[-1][0], "/actions/workflows/pr-pc.yml/dispatches")

    def test_pr_validation_stays_pending_until_retry_passes(self):
        github.request_checks(self.client, "12", dict(EXPECTED_HEAD=HEAD, GITHUB_RUN_ID="100"))
        self.assertEqual(self.client.statuses[0]["state"], "pending")
        self.assertEqual(self.client.writes[-1], (
            "/actions/workflows/pr-pc.yml/dispatches", "POST",
            dict(ref="main", inputs=dict(pr_number="12", expected_head=HEAD,
                 expected_source=MERGE, request_id="100", use_pc=False)),
        ))
        env = dict(EXPECTED_HEAD=HEAD, EXPECTED_SOURCE=MERGE, VALIDATION_REQUEST="100",
                   GITHUB_RUN_ID="101", CHECK_RESULT="failure", BILLING_BLOCKED="true",
                   USE_PC="false", FULL_SUITE="true")
        github.report_checks(self.client, "12", env)
        self.assertTrue(self.client.writes[-2][2]["inputs"]["use_pc"])
        self.assertTrue(self.client.writes[-2][2]["inputs"]["full_suite"])
        self.assertEqual([status["state"] for status in self.client.statuses], ["pending", "pending"])
        github.report_checks(self.client, "12", dict(env, GITHUB_RUN_ID="102", CHECK_RESULT="success", USE_PC="true"))
        self.assertEqual(self.client.statuses[0]["state"], "success")
        self.assertEqual(self.client.statuses[0]["context"], "PR validation")
        self.assertTrue(self.client.statuses[0]["target_url"].endswith("/102"))

    def test_focused_validation_identifies_its_scope(self):
        github.request_checks(self.client, "12", dict(EXPECTED_HEAD=HEAD, GITHUB_RUN_ID="100"))
        github.report_checks(self.client, "12", dict(EXPECTED_HEAD=HEAD, EXPECTED_SOURCE=MERGE,
            VALIDATION_REQUEST="100", GITHUB_RUN_ID="101", CHECK_RESULT="success",
            USE_PC="true", PC_CHECK_MODE="focused"))
        self.assertEqual(self.client.statuses[0]["description"], "Focused checks passed on the mini PC")

    def test_pr_validation_reports_a_real_test_failure_without_retry(self):
        github.request_checks(self.client, "12", dict(EXPECTED_HEAD=HEAD, GITHUB_RUN_ID="100"))
        github.report_checks(self.client, "12", dict(EXPECTED_HEAD=HEAD, EXPECTED_SOURCE=MERGE,
            VALIDATION_REQUEST="100", GITHUB_RUN_ID="101", CHECK_RESULT="failure",
            BILLING_BLOCKED="false", USE_PC="false"))
        self.assertEqual(len(self.client.writes), 3)
        self.assertEqual(self.client.statuses[0]["state"], "failure")

    def test_hosted_success_reports_the_same_validation_check(self):
        github.request_checks(self.client, "12", dict(EXPECTED_HEAD=HEAD, GITHUB_RUN_ID="100"))
        github.report_checks(self.client, "12", dict(EXPECTED_HEAD=HEAD, EXPECTED_SOURCE=MERGE,
            VALIDATION_REQUEST="100", GITHUB_RUN_ID="101", CHECK_RESULT="success", USE_PC="false"))
        self.assertEqual(len(self.client.writes), 3)
        self.assertEqual(self.client.statuses[0]["context"], "PR validation")
        self.assertEqual(self.client.statuses[0]["state"], "success")

    def test_pr_validation_older_request_or_head_cannot_report_success(self):
        github.request_checks(self.client, "12", dict(EXPECTED_HEAD=HEAD, GITHUB_RUN_ID="100"))
        github.request_checks(self.client, "12", dict(EXPECTED_HEAD=HEAD, GITHUB_RUN_ID="102"))
        env = dict(EXPECTED_HEAD=HEAD, EXPECTED_SOURCE=MERGE, VALIDATION_REQUEST="100",
                   GITHUB_RUN_ID="101", CHECK_RESULT="success", USE_PC="false")
        github.report_checks(self.client, "12", env)
        self.client.pr["head"]["sha"] = "c" * 40
        github.report_checks(self.client, "12", dict(env, VALIDATION_REQUEST="102"))
        self.assertEqual(len(self.client.writes), 4)
        self.assertEqual(self.client.statuses[0]["state"], "pending")

    def test_pr_validation_merge_change_requires_new_checks(self):
        github.request_checks(self.client, "12", dict(EXPECTED_HEAD=HEAD, GITHUB_RUN_ID="100"))
        self.client.pr["merge_commit_sha"] = "c" * 40
        github.report_checks(self.client, "12", dict(EXPECTED_HEAD=HEAD, EXPECTED_SOURCE=MERGE,
            VALIDATION_REQUEST="100", GITHUB_RUN_ID="101", CHECK_RESULT="success", USE_PC="false"))
        self.assertEqual(self.client.statuses[0]["state"], "error")

    @patch.object(github.time, "sleep")
    @patch.object(github.urllib.request, "urlopen")
    def test_api_contract_retains_merge_sha_for_resolution_and_activation(self, urlopen, sleep):
        # Captured API behavior: the newer contract omits merge_commit_sha even
        # when mergeable is true. Exercise the real HTTP client, not FakeGitHub.
        def response(request, timeout):
            pr = copy.deepcopy(self.client.pr)
            if request.get_header("X-github-api-version") != "2022-11-28":
                pr.pop("merge_commit_sha")
            return io.BytesIO(json.dumps(pr).encode())

        urlopen.side_effect = response
        client = github.GitHub(REPO, "test-only")
        resolved = github.resolve(client, "12")
        self.assertEqual(resolved, dict(source_sha=MERGE, head_sha=HEAD))
        self.assertTrue(github.current(client.request("/pulls/12"), REPO, HEAD, MERGE))
        sleep.assert_not_called()

    def test_closed_fork_draft_and_conflicts_cannot_deploy(self):
        original = copy.deepcopy(self.client.pr)
        for update in (dict(state="closed"), dict(draft=True), dict(mergeable=False), dict(head=dict(sha=HEAD, repo=dict(full_name="fork/repo")))):
            self.client.pr = {**original, **update}
            with self.assertRaises(ValueError):
                github.resolve(self.client, "12")
            self.assertFalse(github.current(self.client.pr, REPO, HEAD, MERGE))

    @patch.object(github.time, "sleep")
    def test_unprepared_merge_is_not_silently_replaced_with_main(self, sleep):
        self.client.pr["mergeable"] = None
        self.client.pr["merge_commit_sha"] = None
        with self.assertRaises(ValueError):
            github.resolve(self.client, "12")
        self.assertEqual(sleep.call_count, 5)

    def test_comment_contains_workflow_link_and_pr_input_instructions(self):
        github.update_comment(self.client, "12", "offer", {})
        path, method, data = self.client.writes[0]
        self.assertEqual((path, method), ("/issues/12/comments", "POST"))
        self.assertIn("actions/workflows/preview.yml", data["body"])
        self.assertIn("PR number **12**", data["body"])
        self.assertIn("2 hours after activation", data["body"])

    def test_only_own_bot_comment_is_updated_and_offer_preserves_expiry(self):
        self.client.comments = [dict(id=1, user=dict(login="human"), body=github.MARKER),
                                dict(id=2, user=dict(login="github-actions[bot]"),
                                     body=github.body(REPO, "12", "Active until 15:00 UTC"))]
        github.update_comment(self.client, "12", "offer", {})
        path, method, data = self.client.writes[0]
        self.assertEqual((path, method), ("/issues/comments/2", "PATCH"))
        self.assertIn("Active until 15:00 UTC", data["body"])

    def test_ready_report_uses_host_deadline_and_mentions_stale_head(self):
        self.client.pr["head"]["sha"] = "c" * 40
        github.update_comment(self.client, "12", "report", dict(PREVIEW_RESULT="ready", PREVIEW_EXPIRES_AT="8200",
            PREVIEW_DOMAIN="preview.example.com", HEAD_SHA=HEAD, SOURCE_SHA=MERGE, GITHUB_RUN_ID="123"))
        content = self.client.writes[0][2]["body"]
        self.assertIn("https://pr-12.preview.example.com", content)
        self.assertIn("1970-01-01 02:16 UTC", content)
        self.assertIn("earlier PR revision", content)

    def test_failed_refresh_preserves_previous_deadline(self):
        self.client.comments = [dict(id=2, user=dict(login="github-actions[bot]"),
                                     body=github.body(REPO, "12", "Active until 15:00 UTC"))]
        github.update_comment(self.client, "12", "report", dict(PREVIEW_RESULT="unavailable", GITHUB_RUN_ID="123"))
        content = self.client.writes[0][2]["body"]
        self.assertIn("Active until 15:00 UTC", content)
        self.assertIn("previous expiry", content)

    def test_initial_failure_reports_run_without_resolved_shas(self):
        github.update_comment(self.client, "12", "report",
                              dict(PREVIEW_RESULT="", GITHUB_RUN_ID="123"))
        content = self.client.writes[0][2]["body"]
        self.assertIn("Latest request did not deploy", content)
        self.assertIn("/actions/runs/123", content)
        self.assertNotIn("No preview has been requested yet", content)

    def test_merge_and_close_reports_remove_active_preview_link_and_expiry(self):
        for merged in (True, False):
            with self.subTest(merged=merged):
                self.client.pr.update(state="closed", merged=merged)
                self.client.comments = [dict(id=2, user=dict(login="github-actions[bot]"),
                    body=github.body(REPO, "12", "[Open preview](https://pr-12.example.com) expires 15:00 UTC"))]
                github.update_comment(self.client, "12", "closed", {})
                content = self.client.writes[-1][2]["body"]
                self.assertIn("PR merged into main; preview removed." if merged else "PR closed; preview removed.", content)
                self.assertNotIn("[Open preview]", content)
                self.assertNotIn("expires 15:00 UTC", content)

    def test_invalid_pr_number_is_rejected_before_api(self):
        for value in ("0", "012", "#12", "12;id", "../production"):
            with self.assertRaises(ValueError):
                github.number(value)


if __name__ == "__main__":
    unittest.main()
