"""Coarse ipstack enrichment, with raw IP confined to the API process."""

from concurrent.futures import ThreadPoolExecutor
import hmac
from http.client import HTTPSConnection, HTTPException
from ipaddress import IPv6Address, ip_address
import json
import os
import re
from threading import BoundedSemaphore
from urllib.parse import quote, urlencode

from sqlalchemy import text

from .db import Session, now
from .storefront_analytics_limits import spend


def public_ip(raw):
    if not raw or len(raw) > 45 or "%" in raw:
        return None
    try:
        address = ip_address(raw)
    except ValueError:
        return None
    if isinstance(address, IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    if not address.is_global or address.is_reserved or address.is_multicast:
        return None
    # Cloudflare's Pseudo IPv4 uses class E. Also skip IPv6 transition addresses.
    if isinstance(address, IPv6Address) and (address.sixtofour or address.teredo):
        return None
    if address == IPv6Address("2a06:98c0:3600::103"):  # Cloudflare cross-zone Worker placeholder
        return None
    return str(address)


def trusted_ip(headers):
    key = os.getenv("STOREFRONT_ANALYTICS_EDGE_KEY", "")
    supplied = headers.getlist("x-fq-analytics-edge")
    candidates = headers.getlist("x-fq-analytics-ip")
    if len(key) < 32 or len(supplied) != 1 or len(candidates) != 1:
        return None
    if not hmac.compare_digest(supplied[0].encode(), key.encode()):
        return None
    return public_ip(candidates[0])


def geo_budget():
    value = os.getenv("STOREFRONT_IPSTACK_MONTHLY_LIMIT", "")
    return min(int(value), 10_000) if re.fullmatch(r"[0-9]{1,6}", value) else 0


def configured():
    return bool(os.getenv("STOREFRONT_IPSTACK_KEY") and geo_budget()
                and len(os.getenv("STOREFRONT_ANALYTICS_EDGE_KEY", "")) >= 32)


def geo_status(db, address):
    if not configured():
        return "disabled"
    if not address:
        return "no_address"
    month = now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return "pending" if spend(db, "geo:month", month, geo_budget()) else "quota"


def place(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or len(value) > 80 or not any(char.isalpha() for char in value):
        return None
    if not all(char.isalpha() or char.isspace() or char in "-’'." for char in value):
        return None
    return " ".join(value.split())


def lookup(address, key, connection_factory=HTTPSConnection):
    address = public_ip(address)
    if not address or not key:
        return "no_address", None, None, None
    conn = connection_factory("api.ipstack.com", timeout=1.25)
    path = "/" + quote(address, safe=":") + "?" + urlencode({
        "access_key": key, "fields": "country_code,region_name,city",
    })
    try:
        conn.request("GET", path, headers={"Accept": "application/json", "Connection": "close"})
        response = conn.getresponse()
        if response.status == 429:
            return "quota", None, None, None
        if response.status != 200:
            return "unavailable", None, None, None
        # A declared length is required to bound application reads of this tiny response.
        size = response.getheader("Content-Length", "")
        if size and (not size.isdecimal() or int(size) > 4096):
            return "unavailable", None, None, None
        payload = response.read(4097)
        if len(payload) > 4096:
            return "unavailable", None, None, None
        data = json.loads(payload)
        if not isinstance(data, dict):
            return "unavailable", None, None, None
        if data.get("success") is False or "error" in data:
            error = data.get("error")
            code = error.get("code") if isinstance(error, dict) else None
            return ("quota" if code in (104, 429) else "unavailable"), None, None, None
        country = data.get("country_code")
        if not isinstance(country, str) or not re.fullmatch(r"[A-Z]{2}", country):
            return "unknown", None, None, None
        return "approximate", country, place(data.get("region_name")), place(data.get("city"))
    except (OSError, ValueError, HTTPException):
        return "unavailable", None, None, None
    finally:
        conn.close()


_slots = BoundedSemaphore(2)
_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="storefront-geo")


def _record(scope, result=None):
    with Session.begin() as db:
        db.execute(text("SELECT set_config('app.tenant_id', :tenant, true), set_config('app.store_id', :store, true)"), scope)
        if result is None:
            return db.scalar(text("""
                SELECT true FROM storefront_visits
                WHERE tenant_id = :tenant AND store_id = :store AND id = :visit
                  AND NOT revoked AND geo_status = 'pending'
            """), scope)
        status, country, region, city = result
        db.execute(text("""
            UPDATE storefront_visits SET geo_status = :status, country = :country, region = :region, city = :city
            WHERE tenant_id = :tenant AND store_id = :store AND id = :visit
              AND NOT revoked AND geo_status = 'pending'
        """), dict(scope, status=status, country=country, region=region, city=city))


def queue_lookup(scope, address):
    if not _slots.acquire(blocking=False):
        return False

    def run():
        try:
            if _record(scope):
                _record(scope, lookup(address, os.getenv("STOREFRONT_IPSTACK_KEY")))
        finally:
            _slots.release()

    try:
        _executor.submit(run)
    except RuntimeError:
        _slots.release()
        return False
    return True


def mark_unavailable(scope):
    _record(scope, ("unavailable", None, None, None))
