#!/usr/bin/env python3
"""Persistent host-side preview leases; cleanup runs independently of GitHub."""

import argparse
import os
from pathlib import Path
import re
import subprocess
import time

TTL = 2 * 60 * 60


def stack_path(root, scope):
    if not re.fullmatch(r"pr-[1-9][0-9]{0,7}", scope):
        raise ValueError("Expiry only accepts a pr-N scope")
    if (root / ".host-kind").read_text().strip() != "preview":
        raise ValueError("Expiry only runs on an isolated preview host")
    stack = root / "stacks" / scope
    if stack.is_symlink() or (stack / ".preview").read_text().strip() != scope:
        raise ValueError("Invalid preview marker")
    return stack


def deadline(stack):
    try:
        value = (stack / ".expires-at").read_text().strip()
        return int(value) if re.fullmatch(r"[1-9][0-9]*", value) else 0
    except FileNotFoundError:
        return 0


def grant(root, scope, now=None):
    # Call only while holding the deployment lock, before first start and after successful refresh.
    stack = stack_path(root, scope)
    expires = int(time.time() if now is None else now) + TTL
    temporary = stack / ".expires-at.tmp"
    temporary.write_text(str(expires) + "\n")
    temporary.chmod(0o600)
    temporary.replace(stack / ".expires-at")
    return expires


def expired(root, scope, now=None):
    return deadline(stack_path(root, scope)) <= int(time.time() if now is None else now)


def reap(root, now=None):
    if (root / ".host-kind").read_text().strip() != "preview":
        raise ValueError("Expiry refuses a production host")
    failed = False
    for stack in sorted((root / "stacks").glob("pr-*")):
        try:
            if expired(root, stack.name, now):
                # Cleanup acquires the deployment lock and rechecks expiry, avoiding refresh races.
                subprocess.run(["bash", str(root / "tools/cleanup-preview.sh"), stack.name, "--expired-only"],
                               env={**os.environ, "FQ_DEPLOY_ROOT": str(root)}, check=True)
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            print(f"Preview expiry failed for {stack.name}: {error}", flush=True)
            failed = True
    if failed:
        raise RuntimeError("Some preview cleanups failed; the next timer execution will retry")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("grant", "check", "reap"))
    parser.add_argument("scope", nargs="?")
    args = parser.parse_args()
    os.umask(0o077)
    root = Path(os.environ.get("FQ_DEPLOY_ROOT", "/srv/franquiliza")).resolve()
    if args.action == "grant":
        print(grant(root, args.scope))
    elif args.action == "check":
        raise SystemExit(0 if expired(root, args.scope) else 1)
    else:
        reap(root)
