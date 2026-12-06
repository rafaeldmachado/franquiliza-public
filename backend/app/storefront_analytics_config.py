"""Deployment opt-in and proofs for public storefront analytics."""

import base64
import binascii
import hashlib
import hmac
import json
import os
from datetime import datetime, timezone

POSTHOG_HOSTS = ("https://us.i.posthog.com", "https://eu.i.posthog.com")


def export_support():
    return os.getenv("STOREFRONT_POSTHOG_ENABLED") == "true"


def enabled(store):
    return len(os.getenv("STOREFRONT_ANALYTICS_KEY", "")) >= 32 and store.slug in {
        slug.strip() for slug in os.getenv("STOREFRONT_ANALYTICS_STORES", "").split(",")
    }


def signature(store, purpose, payload):
    return hmac.new(
        os.environ["STOREFRONT_ANALYTICS_KEY"].encode(),
        json.dumps([store.tenant_id, store.id, purpose, payload], separators=(",", ":")).encode(),
        hashlib.sha256,
    ).hexdigest()


def proof(store, purpose, values):
    day = datetime.now(timezone.utc).date().toordinal()
    content = json.dumps([day, values], separators=(",", ":"), ensure_ascii=False).encode()
    payload = base64.urlsafe_b64encode(content).decode().rstrip("=")
    return f"{payload}.{signature(store, purpose, payload)}"


def read_proof(store, purpose, token):
    payload, _, mac = token.partition(".")
    if not mac.isascii() or not hmac.compare_digest(mac, signature(store, purpose, payload)):
        return None
    try:
        day, values = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        if datetime.now(timezone.utc).date().toordinal() - 1 <= day <= datetime.now(timezone.utc).date().toordinal():
            return values
    except (ValueError, binascii.Error):
        return None


def attach_catalog_proofs(store, products, options=None, *, quick_add=None):
    for product in products:
        variant = " · ".join(filter(None, [
            product.get("variant_summary"), *(product.get("facets") or {}).get(quick_add, []),
        ]))
        product["analytics_ref"] = proof(
            store, "product", [product["id"], product.get("group_id"), (product.get("name") or "Produto")[:90],
                                variant[:60]],
        )
        if len(product["analytics_ref"]) > 1100:
            del product["analytics_ref"]
    for field, choices in (options or {}).items():
        for choice in choices:
            choice["analytics_ref"] = proof(store, "facet", [field, choice["label"]])
