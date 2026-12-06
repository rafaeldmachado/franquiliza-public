#!/usr/bin/env python3
import argparse
import json
import time
import urllib.request
import urllib.error


def check(app, auth, sha):
    def open_url(url):
        # Identify our deployment client explicitly. Cloudflare's Browser
        # Integrity Check rejects urllib's generic Python user-agent (1010).
        request = urllib.request.Request(url, headers={"User-Agent": "FranquilizaDeploy/1.0"})
        return urllib.request.urlopen(request, timeout=10)

    def fetch(url):
        with open_url(url) as r:
            return r.status, r.read()

    status, body = fetch(app + "/api/v1/health")
    assert status == 200 and json.loads(body)["release"] == sha, (
        "Wrong backend release or unhealthy dependencies"
    )
    with open_url(app + "/") as frontend:
        assert frontend.status == 200, "Frontend unavailable"
        assert frontend.headers.get("X-Franquiliza-Release") == sha, (
            "Wrong frontend release"
        )
    _, body = fetch(auth + "/realms/franquiliza/.well-known/openid-configuration")
    assert json.loads(body)["issuer"] == auth + "/realms/franquiliza", (
        "Unexpected OIDC issuer"
    )
    try:
        fetch(app + "/api/v1/me")
    except urllib.error.HTTPError as e:
        assert e.code == 401, "Unexpected authentication failure"
    else:
        raise AssertionError("Unauthenticated access unexpectedly succeeded")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--app", required=True)
    p.add_argument("--auth", required=True)
    p.add_argument("--sha", required=True)
    p.add_argument("--attempts", type=int, default=1)
    a = p.parse_args()
    for attempt in range(a.attempts):
        try:
            check(a.app, a.auth, a.sha)
            print("HTTPS, release, database/analytics readiness and OIDC checks passed")
            break
        except Exception as error:
            if attempt == a.attempts - 1:
                raise
            time.sleep(5)
