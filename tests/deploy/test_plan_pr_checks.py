from contextlib import chdir
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "plan_pr_checks", SOURCE / "scripts/ci/plan-pr-checks.py"
)
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)


class PlanTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.hooksPath", "/dev/null")
        self.write("backend/tests/test_whatsapp_crm.py", "# tests\n")
        self.write("scripts/ci/check.sh", "# CI\n")
        self.commit("Base")
        self.git("switch", "-c", "candidate")

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", self.repo, *args], capture_output=True, text=True, check=True
        ).stdout.strip()

    def write(self, path, content):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)

    def commit(self, message):
        self.git("add", "--all")
        self.git("commit", "-m", message)
        return self.git("rev-parse", "HEAD")

    def plan(self, *, expected_head=None):
        head = self.commit("PR change")
        self.git("switch", "main")
        self.git("merge", "--no-ff", "candidate", "-m", "Synthetic merge")
        with chdir(self.repo):
            return policy.plan(expected_head or head)

    def test_documentation_uses_only_the_diff_check(self):
        self.write("docs/runbooks/example.md", "Use the preview account.\n")
        self.assertEqual(self.plan(), ("docs", False, ()))

    def test_frontend_and_one_backend_domain_run_their_checks(self):
        self.write("frontend/components/workspace/crm/plan.tsx", "export {};\n")
        self.write("backend/app/crm_plan.py", "# plan\n")
        self.assertEqual(self.plan(), ("focused", True, ("test_whatsapp_crm.py",)))

    def test_shared_change_requires_full_suite(self):
        self.write("backend/app/crm_plan.py", "# plan\n")
        self.write("backend/app/auth.py", "# auth\n")
        self.assertEqual(self.plan(), ("full", False, ()))

    def test_large_change_requires_full_suite(self):
        self.write("frontend/components/workspace/crm/plan.tsx", "// change\n" * 1201)
        self.assertEqual(self.plan(), ("full", False, ()))

    def test_mismatched_head_requires_full_suite(self):
        self.write("AGENTS.md", "# Test\n")
        self.assertEqual(self.plan(expected_head="a" * 40), ("full", False, ()))

    def test_rename_out_of_ci_is_still_a_ci_change(self):
        (self.repo / "docs").mkdir()
        (self.repo / "scripts/ci/check.sh").rename(self.repo / "docs/check.md")
        self.assertEqual(self.plan(), ("full", False, ()))

    def test_deleting_a_required_test_requires_full_suite(self):
        (self.repo / "backend/tests/test_whatsapp_crm.py").unlink()
        self.assertEqual(self.plan(), ("full", False, ()))

    def test_a_test_outside_the_focused_suite_requires_full_checks(self):
        self.write("backend/tests/test_whatsapp_crm_new.py", "# new suite\n")
        self.assertEqual(self.plan(), ("full", False, ()))

    def test_symlink_is_never_a_focused_change(self):
        (self.repo / "README.md").symlink_to("scripts/ci/check.sh")
        self.assertEqual(self.plan(), ("full", False, ()))
