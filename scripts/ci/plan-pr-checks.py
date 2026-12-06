"""Select the mini PC checks from the trusted policy and the pinned PR merge."""

import argparse
from fnmatch import fnmatchcase
import os
from pathlib import Path
import subprocess


DOCS = ("AGENTS.md", "README.md", "frontend/AGENTS.md", "docs/*.md", "docs/*.png")
FRONTEND = (
    "frontend/app/*",
    "frontend/components/*",
    "frontend/design-system/*",
    "frontend/lib/storefront.ts",
    "frontend/lib/storefront-pricing.ts",
    "frontend/public/*",
)
SHARED_FRONTEND = (
    "frontend/app/api/*",
    "frontend/app/auth/*",
    "frontend/app/route.*",
    "frontend/app/*/route.*",
    "frontend/app/globals.css",
    "frontend/app/layout.tsx",
    "frontend/components/arc/*",
    "frontend/components/system/*",
    "frontend/components/workspace/app-shell.tsx",
    "frontend/components/workspace/workspace.tsx",
    "frontend/design-system/tokens.css",
)
BACKEND = {
    "crm": (
        (
            "backend/app/crm_*.py",
            "backend/tests/crm_fixture.py",
        ),
        ("test_whatsapp_crm.py",),
    ),
    "erp": (
        (
            "backend/app/integrations/adapters.py",
            "backend/app/integrations/api.py",
            "backend/app/integrations/client.py",
            "backend/app/integrations/health.py",
            "backend/app/integrations/varejonline.py",
            "backend/app/worker.py",
        ),
        ("test_erp.py", "test_integration_health.py", "test_webhooks.py"),
    ),
    "storefront": (
        (
            "backend/app/integrations/catalog.py",
            "backend/app/storefront*.py",
        ),
        (
            "test_erp_industries.py",
            "test_storefront.py",
            "test_storefront_merchandising.py",
            "test_storefront_monitoring.py",
        ),
    ),
    "workforce": (
        (
            "backend/app/queue.py",
            "backend/app/workforce*.py",
        ),
        ("test_queue.py", "test_workforce.py"),
    ),
    "receiving": (
        (
            "backend/app/reconciliation/*.py",
            "backend/tests/fixtures/reconciliation/*",
        ),
        ("test_reconciliation.py", "test_reconciliation_comparison.py"),
    ),
    "seasonal": (
        ("backend/app/seasonal/*.py",),
        ("test_seasonal.py", "test_seasonal_forecast.py"),
    ),
}


def matches(path, patterns):
    return any(fnmatchcase(path, pattern) for pattern in patterns)


def git(*args):
    return subprocess.check_output(["git", *args])


def plan(expected_head):
    _, *parents = git("rev-list", "--parents", "-n", "1", "HEAD").decode().split()
    if len(parents) != 2 or parents[1] != expected_head:
        return "full", False, ()
    base = parents[0]
    records = git("diff", "--raw", "--no-abbrev", "-z", "--no-renames", base, "HEAD", "--")
    fields = records.rstrip(b"\0").split(b"\0") if records else []
    paths = set()
    for header, path in zip(fields[::2], fields[1::2], strict=True):
        old, new, _, _, status = header[1:].split()
        if {old, new} - {b"000000", b"100644"} or status not in {b"A", b"D", b"M"}:
            return "full", False, ()
        path = os.fsdecode(path)
        if not matches(path, DOCS):
            paths.add(path)
    if not paths:
        return "docs", False, ()
    if len(paths) > 16:
        return "full", False, ()
    changes = git("diff", "--numstat", "-z", "--no-renames", base, "HEAD", "--")
    lines = 0
    for record in changes.rstrip(b"\0").split(b"\0"):
        added, removed, path = record.split(b"\t", 2)
        if os.fsdecode(path) in paths:
            if not added.isdigit() or not removed.isdigit():
                return "full", False, ()
            lines += int(added) + int(removed)
    if lines > 1200:
        return "full", False, ()
    frontend = False
    suites = set()
    for path in paths:
        if matches(path, SHARED_FRONTEND) or path.endswith("_models.py"):
            return "full", False, ()
        unit_test = path.count("/") == 2 and fnmatchcase(path, "frontend/tests/*.test.mjs")
        if matches(path, FRONTEND) or unit_test:
            frontend = True
            continue
        domain = next(
            (
                name
                for name, (patterns, tests) in BACKEND.items()
                if matches(path, patterns)
                or any(path == "backend/tests/" + test for test in tests)
            ),
            None,
        )
        if domain is None:
            return "full", False, ()
        suites.add(domain)
    if len(suites) > 1:
        return "full", False, ()
    tests = BACKEND[next(iter(suites))][1] if suites else ()
    if any(not Path("backend/tests", test).is_file() for test in tests):
        return "full", False, ()
    return "focused", frontend, tests


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("head")
    args = parser.parse_args()
    mode, frontend, tests = plan(args.head)
    outputs = (
        f"mode={mode}\n"
        f"frontend={str(frontend).lower()}\n"
        f"backend_tests={' '.join('tests/' + test for test in tests)}\n"
    )
    print(outputs, end="")
    if output := os.getenv("GITHUB_OUTPUT"):
        with open(output, "a") as stream:
            stream.write(outputs)
