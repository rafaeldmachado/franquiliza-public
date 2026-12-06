import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import urllib.error
import unittest
from unittest.mock import patch
import zipfile

SOURCE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SOURCE / "scripts/deploy"))


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, SOURCE / "scripts/deploy" / filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


pull = module("pull_release", "pull-release.py")
package = module("package_release", "package-release.py")
SHA = "a" * 40
REPO = "example/franquiliza"


class PullTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "incoming").mkdir()
        (self.root / ".host-kind").write_text("production\n")
        self.config = dict(GITHUB_REPOSITORY=REPO, APP_DOMAIN="app.example.com", AUTH_DOMAIN="auth.example.com")
        (self.root / "pull.env").write_text("".join(f"{k}={v}\n" for k, v in self.config.items()))
        self.run = dict(id=123, run_number=7, run_attempt=2, head_branch="main", head_sha=SHA,
                        path=pull.WORKFLOW, head_repository=dict(full_name=REPO),
                        event="push", status="completed", conclusion="success")
        self.env = dict(GITHUB_REPOSITORY=REPO, GITHUB_SHA=SHA, GITHUB_REF="refs/heads/main",
                        GITHUB_RUN_ID="123", GITHUB_RUN_NUMBER="7", GITHUB_RUN_ATTEMPT="2",
                        BACKEND_IMAGE=f"ghcr.io/{REPO}/backend@sha256:" + "b" * 64,
                        WEB_IMAGE=f"ghcr.io/{REPO}/web@sha256:" + "c" * 64,
                        APP_HOST=self.config["APP_DOMAIN"], AUTH_HOST=self.config["AUTH_DOMAIN"])
        package.package(SOURCE, self.root / "artifact", self.env)
        self.manifest = json.loads((self.root / "artifact/release.json").read_text())
        self.bundle = (self.root / "artifact/bundle.tar.gz").read_bytes()
        self.data, self.artifact = self.zip_artifact()

    def tearDown(self):
        self.temp.cleanup()

    def zip_artifact(self, manifest=None, bundle=None):
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("release.json", json.dumps(manifest or self.manifest))
            archive.writestr("bundle.tar.gz", bundle or self.bundle)
        data = output.getvalue()
        return data, dict(id=456, name="production-release-2", expired=False,
                          digest="sha256:" + hashlib.sha256(data).hexdigest())

    def client(self, run=None, head_after=None):
        test = self

        class Client:
            heads = 0

            def request(self, path, artifact=False):
                if path == "/git/ref/heads/main":
                    self.heads += 1
                    return dict(object=dict(sha=head_after if head_after and self.heads > 1 else SHA))
                if "/actions/workflows/" in path:
                    return dict(workflow_runs=[run or test.run])
                if path.startswith("/actions/runs/"):
                    return dict(artifacts=[test.artifact])
                if artifact:
                    return test.data
                raise AssertionError(path)

        return Client()

    def test_package_roundtrip_contains_only_deployment_sources(self):
        manifest = pull.unpack_artifact(self.data, self.artifact, self.run, self.config, self.root / "extracted")
        self.assertEqual(manifest["generation"], 7002)
        self.assertTrue((self.root / "extracted/scripts/deploy/activate.sh").exists())
        self.assertFalse(list((self.root / "extracted").rglob("*.env")))

    def test_only_successful_main_runs_from_expected_repo_are_eligible(self):
        for path in (pull.WORKFLOW, pull.WORKFLOW + "@main", pull.WORKFLOW + "@refs/heads/main"):
            self.assertIsNotNone(pull.select_run([{**self.run, "path": path}], REPO, SHA))
        for update in (dict(head_branch="feature"), dict(head_sha="d" * 40),
                       dict(event="pull_request"), dict(conclusion="failure"),
                       dict(status="in_progress"), dict(path=".github/workflows/pr.yml"),
                       dict(head_repository=dict(full_name="attacker/fork"))):
            self.assertIsNone(pull.select_run([{**self.run, **update}], REPO, SHA))
        newer = {**self.run, "run_number": 8, "conclusion": "failure"}
        self.assertIsNone(pull.select_run([self.run, newer], REPO, SHA))

    @patch.object(pull.urllib.request, "urlopen")
    @patch.object(pull.urllib.request, "build_opener")
    def test_artifact_redirect_does_not_forward_token(self, build_opener, download):
        build_opener.return_value.open.side_effect = urllib.error.HTTPError(
            "https://api.github.com/artifact", 302, "Found",
            {"Location": "https://storage.example.com/signed-artifact"}, None)
        download.return_value.read.return_value = b"zip"
        client = pull.GitHub(REPO, "host-only-secret")
        self.assertEqual(client.request("/actions/artifacts/456/zip", artifact=True), b"zip")
        request = build_opener.return_value.open.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer host-only-secret")
        download.assert_called_once_with("https://storage.example.com/signed-artifact", timeout=45)

    @patch.object(pull.urllib.request, "urlopen")
    @patch.object(pull.urllib.request, "build_opener")
    def test_non_https_artifact_redirect_is_rejected(self, build_opener, download):
        build_opener.return_value.open.side_effect = urllib.error.HTTPError(
            "https://api.github.com/artifact", 302, "Found",
            {"Location": "http://storage.example.com/artifact"}, None)
        with self.assertRaises(ValueError):
            pull.GitHub(REPO, "host-only-secret").request("/actions/artifacts/456/zip", artifact=True)
        download.assert_not_called()

    def test_manifest_rejects_other_run_hosts_repository_images_and_sha(self):
        for update in (dict(run_id=124), dict(run_attempt=3), dict(generation=7001),
                       dict(sha="d" * 40), dict(app_domain="evil.example.com"),
                       dict(backend=self.manifest["backend"].replace(REPO, "evil/repo"))):
            with self.assertRaises(ValueError):
                pull.validate_manifest({**self.manifest, **update}, self.run, self.config)

    def test_artifact_and_bundle_tampering_fail_before_activation(self):
        with self.assertRaises(ValueError):
            pull.unpack_artifact(self.data + b"tampered", self.artifact, self.run, self.config, self.root / "bad")
        data, artifact = self.zip_artifact(bundle=b"tampered")
        with self.assertRaises(ValueError):
            pull.unpack_artifact(data, artifact, self.run, self.config, self.root / "bad")

    def test_path_traversal_symlinks_and_duplicate_entries_are_rejected(self):
        for kind in ("traversal", "symlink", "duplicate"):
            output = io.BytesIO()
            with tarfile.open(fileobj=output, mode="w:gz") as archive:
                item = tarfile.TarInfo("../escape" if kind == "traversal" else "scripts/deploy/activate.sh")
                if kind == "symlink":
                    item.type = tarfile.SYMTYPE
                    item.linkname = "/etc/passwd"
                archive.addfile(item)
                if kind == "duplicate":
                    archive.addfile(item)
            bundle = output.getvalue()
            manifest = {**self.manifest, "bundle_sha256": hashlib.sha256(bundle).hexdigest()}
            data, artifact = self.zip_artifact(manifest=manifest, bundle=bundle)
            with self.assertRaises(ValueError):
                pull.unpack_artifact(data, artifact, self.run, self.config, self.root / kind)
        self.assertFalse((self.root / "escape").exists())

    @patch.object(pull.subprocess, "run")
    def test_poll_activates_digest_refs_once_then_skips_and_supports_reapply(self, activate):
        pull.poll(self.root, client=self.client())
        arguments = activate.call_args.args[0]
        self.assertEqual(arguments[2:], ["production", self.manifest["backend"], self.manifest["web"],
                                        "app.example.com", "auth.example.com", SHA, "7002"])
        pull.poll(self.root, client=self.client())
        self.assertEqual(activate.call_count, 1)
        pull.poll(self.root, reapply=True, client=self.client())
        self.assertEqual(activate.call_count, 2)

    @patch.object(pull.subprocess, "run")
    def test_failure_does_not_mark_processed_and_retry_activates(self, activate):
        activate.side_effect = RuntimeError("deployment failed")
        with self.assertRaises(RuntimeError):
            pull.poll(self.root, client=self.client())
        self.assertFalse((self.root / ".pull-state.json").exists())
        activate.side_effect = None
        pull.poll(self.root, client=self.client())
        self.assertTrue((self.root / ".pull-state.json").exists())

    @patch.object(pull.subprocess, "run")
    def test_failed_run_or_head_change_never_touches_host(self, activate):
        pull.poll(self.root, client=self.client(run={**self.run, "conclusion": "failure"}))
        pull.poll(self.root, client=self.client(head_after="d" * 40))
        activate.assert_not_called()
        self.assertFalse((self.root / ".pull-state.json").exists())

    @patch.object(pull.subprocess, "run")
    def test_expired_artifact_and_wrong_host_are_rejected(self, activate):
        self.artifact["expired"] = True
        with self.assertRaises(ValueError):
            pull.poll(self.root, client=self.client())
        (self.root / ".host-kind").write_text("preview\n")
        with self.assertRaises(ValueError):
            pull.poll(self.root, client=self.client())
        activate.assert_not_called()

    def test_packaging_rejects_pr_ref(self):
        with self.assertRaises(ValueError):
            package.package(SOURCE, self.root / "rejected", {**self.env, "GITHUB_REF": "refs/pull/1/merge"})

    def test_remote_push_refuses_production_before_any_ssh(self):
        result = pull.subprocess.run(["bash", str(SOURCE / "scripts/deploy/remote.sh")],
                                     env={"PATH": "/usr/bin:/bin", "SSH_HOST": "example.com", "SSH_USER": "deploy",
                                          "SSH_PRIVATE_KEY": "unused", "SSH_KNOWN_HOSTS": "unused",
                                          "DEPLOY_SCOPE": "production", "RUN_KEY": "123-1"}, capture_output=True)
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
