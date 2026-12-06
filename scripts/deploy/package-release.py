#!/usr/bin/env python3
"""Publish only deployment code and immutable image references, never local secrets."""

import hashlib
import json
import os
from pathlib import Path
import re
import tarfile

from render import domain, image


def package(source, output, env):
    repo = env["GITHUB_REPOSITORY"].lower()
    sha = env["GITHUB_SHA"]
    if env["GITHUB_REF"] != "refs/heads/main" or not re.fullmatch(r"[a-f0-9]{40}", sha):
        raise ValueError("Only main can publish production releases")
    attempt = int(env["GITHUB_RUN_ATTEMPT"])
    number = int(env["GITHUB_RUN_NUMBER"])
    run_id = int(env["GITHUB_RUN_ID"])
    if not 0 < attempt < 1000 or min(number, run_id) < 1:
        raise ValueError("Invalid workflow identity")
    output.mkdir(parents=True, exist_ok=True)
    bundle = output / "bundle.tar.gz"
    with tarfile.open(bundle, "w:gz") as archive:
        for name in ("infra/deploy", "infra/realm.json", "scripts/deploy"):
            path = source / name
            files = sorted(path.rglob("*")) if path.is_dir() else [path]
            for item in files:
                if item.is_file() and item.suffix in (".py", ".sh", ".yml", ".json"):
                    if item.is_symlink():
                        raise ValueError("Deployment bundles cannot contain symlinks")
                    archive.add(item, arcname=str(item.relative_to(source)), recursive=False)
    manifest = dict(
        schema=1, repository=repo, sha=sha, run_id=run_id, run_attempt=attempt,
        generation=number * 1000 + attempt,
        backend=image(env["BACKEND_IMAGE"]), web=image(env["WEB_IMAGE"]),
        app_domain=domain(env["APP_HOST"]), auth_domain=domain(env["AUTH_HOST"]),
        bundle_sha256=hashlib.sha256(bundle.read_bytes()).hexdigest(),
    )
    (output / "release.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    package(Path(__file__).resolve().parents[2], Path("release-artifact"), os.environ)
