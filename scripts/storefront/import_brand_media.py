#!/usr/bin/env python3
"""Stage a brand media export and import it through Franquiliza's APIs."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

PI_PNG = re.compile(r"/catalog-media/([a-f0-9]{64})\.png")
MAX_IMAGE_BYTES = 5 * 1024 * 1024


class SourceGone(RuntimeError):
    pass


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request(url, *, token=None, content=None, content_type=None, limit=None):
    headers = {"User-Agent": "FranquilizaDeploy/1.0"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if content_type:
        headers["Content-Type"] = content_type
    req = Request(
        url,
        data=content,
        headers=headers,
        method="PUT" if content is not None else "GET",
    )
    for attempt in range(3):
        try:
            with build_opener(NoRedirects).open(req, timeout=30) as response:
                return response.read() if limit is None else response.read(limit + 1)
        except HTTPError as error:
            status = error.code
            error.close()
            if token is None and status in (404, 410):
                raise SourceGone("Source image no longer exists") from None
            if status not in (429, 500, 502, 503, 504) or attempt == 2:
                raise RuntimeError(f"HTTP {status}") from None
        except (URLError, TimeoutError):
            if attempt == 2:
                raise RuntimeError("Network request failed") from None
        sleep(2**attempt)


def mirror_source(url, profile):
    if match := PI_PNG.fullmatch(url):
        return profile["asset_origin"].rstrip("/") + url, match[1]
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("Unexpected image URL")
    if url.startswith(profile["mirror_prefix"]) or parsed.netloc in profile["remote_hosts"]:
        return url, None
    raise ValueError("Unexpected image source")


def stage(url, directory, profile):
    source, source_digest = mirror_source(url, profile)
    file = directory / (sha256(source.encode()).hexdigest() + ".image")
    data = (
        file.read_bytes() if file.exists() else request(source, limit=MAX_IMAGE_BYTES)
    )
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise RuntimeError("Source image exceeds upload size or is empty")
    if source_digest and sha256(data).hexdigest() != source_digest:
        raise RuntimeError("PiServer image differs from its published digest")
    if not file.exists():
        partial = file.with_suffix(".part")
        partial.write_bytes(data)
        partial.replace(file)
    return file


def stage_if_present(url, directory, profile):
    try:
        return stage(url, directory, profile)
    except SourceGone:
        return None


def galleries_from(export, selector_key):
    entries = {}
    for row in export["galleries"]:
        reference, color = row["reference"], row["color"]
        selector = (
            {"$barcode": color[4:]}
            if color.startswith("EAN:")
            else {selector_key: color}
        )
        identity = reference, color
        if identity in entries or not row["images"]:
            raise ValueError("Empty or duplicate source gallery")
        entries[identity] = {
            "reference": reference,
            "selector": selector,
            "images": list(dict.fromkeys(row["images"])),
            "photo_roles": row.get("photo_roles", {}),
            "provenance": "franchisor",
            "approved": True,
            "checked_at": row["checked_at"],
        }
    return entries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    parser.add_argument("--profile", required=True, type=Path)
    parser.add_argument("--stage-dir", type=Path)
    parser.add_argument(
        "--origin", help="Set only to write to an authorized Franquiliza instance"
    )
    args = parser.parse_args()
    export = json.loads(args.export.read_text())
    profile = json.loads(args.profile.read_text())
    brand = profile["brand"]
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", brand):
        parser.error("Invalid brand identifier")
    entries = galleries_from(export, profile["selector"])
    urls = {url for policy in entries.values() for url in policy["images"]}
    mirror = sorted(url for url in urls if mirror_source(url, profile))
    covered = sum(tuple(key or ()) in entries for key in export["live_keys"])
    print(
        f"{len(entries)} galleries, {covered}/{len(export['live_keys'])} live variants, "
        f"{len(urls)} unique images ({len(mirror)} to copy).",
        flush=True,
    )
    if not args.stage_dir:
        if args.origin:
            parser.error("--origin requires --stage-dir")
        return
    os.umask(0o077)
    args.stage_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=6) as pool:
        staged = dict(
            zip(
                mirror,
                pool.map(lambda url: stage_if_present(url, args.stage_dir, profile), mirror),
            )
        )
    files = {url: file for url, file in staged.items() if file is not None}
    expired = set(staged) - files.keys()
    if expired:
        for policy in entries.values():
            policy["images"] = [url for url in policy["images"] if url not in expired]
            policy["photo_roles"] = {url: role for url, role in policy["photo_roles"].items() if url not in expired}
            if not policy["images"]:
                raise RuntimeError("A missing source image leaves an empty gallery")
        print(
            f"{len(expired)} missing source images had alternatives in their galleries."
        )
    print(f"Staged {len(files)} images.", flush=True)
    if not args.origin:
        return
    parsed = urlsplit(args.origin)
    if (
        parsed.username
        or parsed.password
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
        or not (
            parsed.scheme == "https"
            or parsed.scheme == "http"
            and parsed.hostname == "127.0.0.1"
        )
    ):
        parser.error("Provide an HTTPS origin or a local loopback HTTP origin")
    token = sys.stdin.readline().strip()
    if not token:
        parser.error("Pass the platform administrator access token via stdin")
    base = args.origin.rstrip("/") + f"/api/v1/admin/storefront/brands/{brand}"
    policy_url = base + "/policies/product_media"
    json.loads(
        request(policy_url, token=token)
    )  # Check auth and release before uploading.
    managed = {}
    for index, (url, file) in enumerate(files.items(), start=1):
        response = json.loads(
            request(
                base + "/assets/image",
                token=token,
                content=file.read_bytes(),
                content_type="application/octet-stream",
            )
        )
        managed[url] = response["image"]
        if index % 25 == 0:
            print(f"Uploaded {index}/{len(files)} managed images.", flush=True)

    policies = list(entries.values())
    for policy in policies:
        policy["images"] = list(dict.fromkeys(managed[url] for url in policy["images"]))
        policy["photo_roles"] = {managed[url]: role for url, role in policy["photo_roles"].items()}
    for start in range(0, len(policies), 100):
        batch = policies[start : start + 100]
        response = json.loads(
            request(
                policy_url,
                token=token,
                content=json.dumps(batch).encode(),
                content_type="application/json",
            )
        )
        if response["galleries"] != len(batch):
            raise RuntimeError("Franquiliza reported an incomplete gallery batch")
        print(f"Verified {start + len(batch)}/{len(policies)} galleries.", flush=True)
    totals = json.loads(request(policy_url, token=token))
    print(
        f"Brand library now has {totals['galleries']} galleries and {totals['managed_images']} managed images."
    )


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, OSError) as exc:
        sys.exit(
            str(exc)
            if type(exc) is RuntimeError
            else "Invalid input or staging directory"
        )
