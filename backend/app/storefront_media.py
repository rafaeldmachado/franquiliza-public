"""Match approved brand media to a store's own catalog identifiers."""

import re
from collections import defaultdict
from functools import lru_cache
from urllib.parse import quote, unquote, urlsplit

from sqlalchemy import select

from .catalog_configuration import MediaPolicy
from .db import StorefrontBrandMedia

BRAND_IMAGE_BASE = "/api/v1/public/brands"
BRAND_IMAGE_PATH = re.compile(
    rf"{BRAND_IMAGE_BASE}/([a-z0-9]+(?:-[a-z0-9]+)*)/images/([a-f0-9]{{64}})\.webp"
)
STORE_GALLERY_PATH = re.compile(
    r"/api/v1/public/stores/([^/]+)/gallery/([a-f0-9]{64})\.webp"
)
BARCODE = "$barcode"


def public_photo(url):
    return isinstance(url, str) and url.startswith(
        ("https://", "/api/v1/public/stores/", "/api/v1/public/brands/")
    )


def image_path(url):
    try:
        parsed = urlsplit(url)
        return parsed.netloc.lower(), unquote(parsed.path)
    except ValueError:
        return None


@lru_cache(maxsize=128)
def excluded_paths(paths):
    return frozenset(map(image_path, paths))


def excluded_photo(url, policy):
    return bool(
        policy.excluded_image_paths
        and isinstance(url, str)
        and url.startswith("https://")
        and image_path(url) in excluded_paths(tuple(policy.excluded_image_paths))
    )


def store_gallery_base(slug):
    return f"/api/v1/public/stores/{quote(slug, safe='')}/gallery"


def store_gallery_image(url, slug):
    if match := STORE_GALLERY_PATH.fullmatch(url):
        if unquote(match[1]) == slug:
            return match[2]
    return None


def sku_parts(sku, formats):
    value = (sku or "").strip().upper()
    for format_ in formats:
        parts = value.rsplit(format_.separator, 2)
        if len(parts) != 3 or not all(parts):
            continue
        reference, variant, suffix = parts
        if format_.numeric_reference:
            if (
                reference.isascii()
                and reference.isdecimal()
                and re.fullmatch(r"[A-Z0-9]+", variant)
                and re.fullmatch(r"[A-Z0-9 ]+", suffix)
            ):
                return reference, variant
        elif re.fullmatch(r"[A-Z0-9][A-Z0-9_.-]*", reference) and re.fullmatch(
            r"[A-Z0-9][A-Z0-9 _-]*", variant
        ):
            return reference, variant
    return None, None


def configured_image(url, policy):
    if not isinstance(url, str):
        return False
    try:
        parsed = urlsplit(url)
        path = unquote(parsed.path)
        if any(part in {".", ".."} for part in path.replace("\\", "/").split("/")):
            return False
        return any(
            parsed.scheme == "https"
            and parsed.netloc == origin.netloc
            and path.startswith(origin.path)
            and len(path) > len(origin.path)
            for origin in map(urlsplit, policy.image_paths)
        )
    except ValueError:
        return False


def catalog_media_identity(policy, reference, attributes, *, sku=None, barcode=None):
    reference = (reference or "").strip().upper()
    attrs = dict(attributes)
    if barcode:
        attrs[BARCODE] = str(barcode).strip()
    if policy.sku_selector:
        model, variant = sku_parts(sku, policy.sku_formats)
        if model:
            attrs[policy.sku_selector] = variant
            return model, attrs
    return reference, attrs


def brand_galleries(db, brand_id, references):
    galleries = defaultdict(list)
    if brand_id and references:
        for policy in db.scalars(
            select(StorefrontBrandMedia)
            .where(
                StorefrontBrandMedia.brand_id == brand_id,
                StorefrontBrandMedia.reference.in_(references),
            )
            .order_by(StorefrontBrandMedia.selector_key)
        ):
            if policy.data["approved"]:
                galleries[policy.reference].append(policy.data)
    return galleries


def matching_media(policies, attributes):
    matches = [
        item
        for item in policies
        if all(
            key in attributes and str(attributes[key]) == value
            for key, value in item.get("selector", {}).items()
        )
    ]
    matches.sort(
        key=lambda item: (
            len(item.get("selector", {})),
            BARCODE in item.get("selector", {}),
        ),
        reverse=True,
    )
    gallery = next((item for item in matches if item.get("images")), {})
    return (
        gallery.get("images", []),
        next((item["videos"] for item in matches if item.get("videos")), []),
        gallery.get("photo_roles", {}),
    )


ROLE_PRIORITY = {"model": 0, "complete": 1, "part": 3}


def photo_priority(url, roles, policy):
    if role := roles.get(url):
        return ROLE_PRIORITY[role]
    try:
        segments = set(re.split(r"[/_ .-]+", unquote(urlsplit(url).path).casefold()))
    except ValueError:
        return 2
    for role, priority in ROLE_PRIORITY.items():
        if any(tag.casefold() in segments for tag in policy.photo_tags.get(role, ())):
            return priority
    return 2


def order_photos(images, roles=None, policy=None):
    policy = policy or MediaPolicy()
    priority = {
        url: photo_priority(url, roles or {}, policy) for url in dict.fromkeys(images)
    }
    return sorted(priority, key=priority.__getitem__), priority
