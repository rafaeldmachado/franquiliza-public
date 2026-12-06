#!/usr/bin/env python3
"""Host-only deployer: accept artifacts from successful Production runs at main HEAD."""

import argparse
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from render import domain, image, read_env

LIMIT = 8 * 1024 * 1024
WORKFLOW = ".github/workflows/main.yml"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GitHub:
    def __init__(self, repository, token):
        self.base = "https://api.github.com/repos/" + repository
        self.token = token

    def request(self, path, artifact=False):
        request = urllib.request.Request(self.base + path, headers={
            "Authorization": "Bearer " + self.token,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2026-03-10",
            "User-Agent": "franquiliza-production-puller",
        })
        opener = urllib.request.build_opener(NoRedirect)
        try:
            response = opener.open(request, timeout=45)
        except urllib.error.HTTPError as error:
            if not artifact or error.code != 302:
                raise RuntimeError(f"GitHub API returned HTTP {error.code}") from None
            location = error.headers.get("Location", "")
            target = urllib.parse.urlsplit(location)
            if target.scheme != "https" or not target.hostname or target.username or target.password:
                raise ValueError("Unsafe artifact download URL") from None
            # The signed storage URL needs no GitHub token. Never forward Authorization.
            response = urllib.request.urlopen(location, timeout=45)
        with response:
            body = response.read(LIMIT + 1)
        if len(body) > LIMIT:
            raise ValueError("GitHub response exceeded deployment limit")
        return body if artifact else json.loads(body)


def select_run(runs, repository, sha):
    # Include failed/in-progress runs: an earlier success must not bypass a newer failure.
    matching = [r for r in runs if r.get("path") in (WORKFLOW, WORKFLOW + "@main", WORKFLOW + "@refs/heads/main")
                and r.get("head_branch") == "main" and r.get("head_sha") == sha
                and r.get("head_repository", {}).get("full_name", "").lower() == repository
                and r.get("event") in ("push", "workflow_dispatch")]
    if not matching:
        return None
    run = max(matching, key=lambda r: (int(r["run_number"]), int(r["run_attempt"])))
    return run if run.get("status") == "completed" and run.get("conclusion") == "success" else None


def validate_manifest(manifest, run, config):
    expected = dict(schema=1, repository=config["GITHUB_REPOSITORY"],
                    sha=run["head_sha"], run_id=run["id"], run_attempt=run["run_attempt"],
                    generation=int(run["run_number"]) * 1000 + int(run["run_attempt"]),
                    app_domain=config["APP_DOMAIN"], auth_domain=config["AUTH_DOMAIN"])
    if any(manifest.get(k) != v for k, v in expected.items()):
        raise ValueError("Release does not match the verified workflow or host configuration")
    if not 0 < int(run["run_attempt"]) < 1000 or int(run["run_number"]) < 1:
        raise ValueError("Invalid workflow generation")
    for key, suffix in (("backend", "backend"), ("web", "web")):
        ref = image(manifest[key])
        if not ref.startswith(f"ghcr.io/{config['GITHUB_REPOSITORY']}/{suffix}@sha256:"):
            raise ValueError("Image belongs to another repository")
    if not re.fullmatch(r"[a-f0-9]{64}", manifest.get("bundle_sha256", "")):
        raise ValueError("Invalid deployment bundle digest")
    return manifest


def unpack_artifact(data, artifact, run, config, destination):
    if artifact.get("digest") != "sha256:" + hashlib.sha256(data).hexdigest():
        raise ValueError("Artifact digest mismatch")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if sorted(e.filename for e in entries) != ["bundle.tar.gz", "release.json"]:
            raise ValueError("Unexpected artifact contents")
        if sum(e.file_size for e in entries) > LIMIT:
            raise ValueError("Artifact expanded beyond deployment limit")
        manifest = validate_manifest(json.loads(archive.read("release.json")), run, config)
        bundle = archive.read("bundle.tar.gz")
    if hashlib.sha256(bundle).hexdigest() != manifest["bundle_sha256"]:
        raise ValueError("Deployment bundle digest mismatch")
    with tarfile.open(fileobj=io.BytesIO(bundle), mode="r:gz") as archive:
        members = archive.getmembers()
        if len(members) > 200 or sum(m.size for m in members) > LIMIT:
            raise ValueError("Bundle expanded beyond deployment limit")
        names = set()
        for member in members:
            path = PurePosixPath(member.name)
            allowed = (member.name == "infra/realm.json"
                       or path.parent in (PurePosixPath("scripts/deploy"), PurePosixPath("infra/deploy")))
            if (not member.isfile() or not allowed or ".." in path.parts or str(path) != member.name
                    or path.suffix not in (".py", ".sh", ".yml", ".json") or member.name in names):
                raise ValueError("Unsafe deployment bundle entry")
            names.add(member.name)
            target = destination / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.extractfile(member).read())
            target.chmod(0o600)
    if not {"scripts/deploy/activate.sh", "scripts/deploy/render.py", "infra/deploy/compose.yml", "infra/realm.json"} <= names:
        raise ValueError("Incomplete deployment bundle")
    return manifest


def poll(root, reapply=False, client=None):
    if (root / ".host-kind").read_text().strip() != "production":
        raise ValueError("Production puller refuses a preview host")
    config = read_env(root / "pull.env")
    repo = config["GITHUB_REPOSITORY"].lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*/[a-z0-9][a-z0-9._-]*", repo):
        raise ValueError("Invalid repository")
    config["GITHUB_REPOSITORY"] = repo
    domain(config["APP_DOMAIN"])
    domain(config["AUTH_DOMAIN"])
    if client is None:
        token_file = root / "github.token"
        if token_file.stat().st_mode & 0o077:
            raise ValueError("github.token must have mode 600")
        client = GitHub(repo, token_file.read_text().strip())
    sha = client.request("/git/ref/heads/main")["object"]["sha"]
    if not re.fullmatch(r"[a-f0-9]{40}", sha):
        raise ValueError("Invalid main commit")
    query = urllib.parse.urlencode(dict(branch="main", head_sha=sha, per_page=100))
    runs = client.request("/actions/workflows/main.yml/runs?" + query)["workflow_runs"]
    run = select_run(runs, repo, sha)
    if run is None:
        print("No successful Production run at current main HEAD; keeping active release", flush=True)
        return
    generation = int(run["run_number"]) * 1000 + int(run["run_attempt"])
    state_file = root / ".pull-state.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    if generation < state.get("generation", 0) or (not reapply and generation == state.get("generation")):
        print("Production release already processed", flush=True)
        return
    artifacts = client.request(f"/actions/runs/{run['id']}/artifacts?per_page=100")["artifacts"]
    matches = [a for a in artifacts if a["name"] == f"production-release-{run['run_attempt']}" and not a["expired"]]
    if len(matches) != 1:
        raise ValueError("Missing or ambiguous production artifact; rerun Production on main")
    artifact = matches[0]
    data = client.request(f"/actions/artifacts/{int(artifact['id'])}/zip", artifact=True)
    with tempfile.TemporaryDirectory(prefix="production-pull-", dir=root / "incoming") as directory:
        source = Path(directory)
        manifest = unpack_artifact(data, artifact, run, config, source)
        if client.request("/git/ref/heads/main")["object"]["sha"] != sha:
            print("Main changed during download; waiting for next poll", flush=True)
            return
        print(f"Activating production {sha}, generation {generation}", flush=True)
        subprocess.run(["bash", str(source / "scripts/deploy/activate.sh"), "production",
                        manifest["backend"], manifest["web"], manifest["app_domain"],
                        manifest["auth_domain"], sha, str(generation)],
                       env={**os.environ, "FQ_DEPLOY_ROOT": str(root)}, check=True)
    temporary = state_file.with_suffix(".tmp")
    temporary.write_text(json.dumps(dict(generation=generation, sha=sha, run_id=run["id"])) + "\n")
    temporary.chmod(0o600)
    temporary.replace(state_file)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reapply", action="store_true", help="Reapply the current verified release after host env edits")
    args = parser.parse_args()
    os.umask(0o077)
    root = Path(os.environ.get("FQ_DEPLOY_ROOT", "/srv/franquiliza")).resolve()
    with (root / ".pull.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Another production pull is active")
        try:
            poll(root, args.reapply)
        except Exception as error:
            raise SystemExit(f"Production pull failed: {error}") from None
