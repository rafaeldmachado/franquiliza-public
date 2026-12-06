import json
from datetime import date, datetime, time, timezone
from uuid import uuid4

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import text
from starlette.datastructures import Headers

from app import storefront_geo
from app.auth import identity
from app.db import Membership, Record, Session, Store, Tenant
from app.main import app
from app.storefront_analytics_worker import claim_counts, forward, posthog_client


PUBLIC = "/api/v1/public/stores/"
REPORT = "/api/v1/stores/{}/storefront/analytics"
ORIGIN = "https://store.example.test"
HEAD = {"Sec-Fetch-Site": "same-origin", "Origin": ORIGIN}


@pytest.fixture
def client(recreated_schema, monkeypatch):
    monkeypatch.setenv("STOREFRONT_ANALYTICS_STORES", "pilot,other,branch")
    monkeypatch.setenv("STOREFRONT_ANALYTICS_KEY", "test-signing-key-" * 3)
    monkeypatch.setenv("STOREFRONT_ANALYTICS_ORIGIN", ORIGIN)
    monkeypatch.delenv("STOREFRONT_IPSTACK_KEY", raising=False)
    monkeypatch.delenv("STOREFRONT_POSTHOG_ENABLED", raising=False)
    with Session.begin() as db:
        db.add_all([Tenant(id=tenant, name=tenant, modules=["catalog"]) for tenant in ("a", "b")])
        db.flush()
        for store, tenant in (("pilot", "a"), ("branch", "a"), ("other", "b"), ("disabled", "a")):
            db.add(Store(id=store, tenant_id=tenant, slug=store, name=store, settings={
                "catalog_presentation": {"primary_filter": "category", "secondary_filters": []},
            }))
            db.flush()
            db.add(Record(id=store + "-sku", tenant_id=tenant, store_id=store, source_id="erp:fixture", kind="product", data={
                "name": "Calça", "category": "Infantil", "active": True, "published": True, "stock": 4,
            }))
        for role in ("manager", "salesperson"):
            db.add(Membership(subject=role, name=role, tenant_id="a", store_id="pilot", role=role))

    def auth(request: Request):
        return {"sub": request.headers.get("x-test-role", "manager")}

    monkeypatch.setitem(app.dependency_overrides, identity, auth)
    return TestClient(app)


def endpoint(slug):
    return PUBLIC + slug + "/analytics"


def start(client, slug="pilot", *, visit=None, headers=HEAD):
    visit = visit or str(uuid4())
    result = client.post(endpoint(slug), json={"operation": "start", "consent": "storefront-v1", "visit": visit}, headers=headers)
    assert result.status_code == 200, result.text
    return {"visit": visit, "token": result.json()["token"]}


def event(seq, kind, **kwargs):
    return {"seq": seq, "kind": kind, "active_ms": 1600, "elapsed_ms": 1700, **kwargs}


def send(client, session, events, slug="pilot"):
    return client.post(endpoint(slug), json={**session, "operation": "events", "events": events}, headers=HEAD)


def test_private_allowed_fields_scope_idempotence_funnel_and_revocation(client):
    path = PUBLIC + "pilot?page=1"
    catalog = client.get(path).json()
    ref = catalog["products"][0]["analytics_ref"]
    facet = catalog["facet_options"]["category"][0]["analytics_ref"]
    assert client.get(PUBLIC + "pilot?sku=pilot-sku").json()["products"][0]["analytics_ref"] == ref
    other = client.get(PUBLIC + "other?page=1").json()["products"][0]["analytics_ref"]
    session = start(client)
    assert start(client, visit=session["visit"]) == session
    activity = [
        event(1, "filter_applied", ref=facet),
        event(2, "search_used"),
        event(3, "product_open", ref=ref, position=1, since_filter_ms=500),
        event(4, "product_scroll_pause", ref=ref, duration_ms=1500),
        event(5, "cart_add", ref=ref, source="catalog", previous=0, quantity=1),
        event(6, "cart_quantity", ref=ref, source="drawer", previous=1, quantity=2),
        event(7, "whatsapp_cart_summary", lines=1),
        event(8, "whatsapp_cart_drawer", lines=1),
        event(9, "whatsapp_product", ref=ref, position=1),
        event(10, "cart_remove", ref=ref, source="drawer", previous=2, quantity=0),
    ]
    assert send(client, session, activity).status_code == 204
    assert send(client, session, activity).status_code == 204
    assert send(client, session, activity, "other").status_code == 403
    for bad in (
        event(11, "product_open", ref=other),
        event(11, "product_open", ref="bogus." + "0" * 64),
        event(11, "search_used", term="someone@example.test"),
        event(11, "presence", elapsed_ms=7_000_000),
        event(11, "presence", active_ms=1800),
        event(11, "product_scroll_pause", ref=ref, duration_ms=300),
        event(121, "presence"),
    ):
        result = send(client, session, [bad])
        assert result.status_code == 422 and "someone@example.test" not in result.text
    assert send(client, session, [event(i, "presence") for i in range(1, 18)]).status_code == 422
    assert client.post(endpoint("pilot"), headers={**HEAD, "Content-Type": "application/json"}, content=b" " * 16_385).status_code == 413
    assert client.post(endpoint("pilot"), headers={**HEAD, "Sec-GPC": "1"}, json={"operation": "start", "consent": "storefront-v1", "visit": str(uuid4())}).status_code == 403
    assert client.post(endpoint("pilot"), headers={**HEAD, "Origin": "https://foreign.example.test"}, json={"operation": "start", "consent": "storefront-v1", "visit": str(uuid4())}).status_code == 403
    assert client.get(path).status_code == 200
    assert client.get(REPORT.format("pilot"), headers={"x-test-role": "salesperson"}).status_code == 403
    assert client.get(REPORT.format("other")).status_code == 403
    assert client.get(REPORT.format("branch")).status_code == 403
    assert client.get(REPORT.format("pilot") + "?start=2000-01-01").status_code == 422
    result = client.get(REPORT.format("pilot"))
    assert result.status_code == 200, result.text
    report = result.json()
    assert report["geo_coverage"] == {"approximate": 0, "unknown": 1}
    assert report["summary"]["visits"] == report["summary"]["cart_then_whatsapp"] == report["summary"]["whatsapp"] == 1
    assert report["summary"]["median_active_ms"] is None
    assert report["filters"] == [
        {"kind": "filter_applied", "filter": "Categoria", "label": "Infantil", "value": 1},
        {"kind": "search_used", "filter": None, "label": None, "value": 1},
    ]
    assert session["visit"] not in result.text and "pilot-sku" not in result.text
    with Session() as db:
        assert db.scalar(text("SELECT count(*) FROM storefront_activity")) == 10
    assert client.post(endpoint("pilot"), json={**session, "operation": "revoke"}, headers=HEAD).status_code == 204
    assert send(client, session, activity).status_code == 410
    assert client.get(REPORT.format("pilot")).json()["summary"]["visits"] == 0


def test_geo_trust_and_provider_failure_keep_native_events(client, monkeypatch):
    key = "synthetic-edge-key-" * 3
    monkeypatch.setenv("STOREFRONT_ANALYTICS_EDGE_KEY", key)
    monkeypatch.setenv("STOREFRONT_IPSTACK_KEY", "synthetic-geolocation-key")
    monkeypatch.setenv("STOREFRONT_IPSTACK_MONTHLY_LIMIT", "1")
    assert storefront_geo.trusted_ip(Headers({"CF-Connecting-IP": "1.2.3.4", "X-Forwarded-For": "1.2.3.4"})) is None
    assert storefront_geo.trusted_ip(Headers({"X-FQ-Analytics-Edge": "bogus", "X-FQ-Analytics-IP": "1.2.3.4"})) is None
    for address in ("0.0.0.0", "127.0.0.1", "10.5.4.3", "240.1.2.3", "192.0.2.10", "::", "::1", "2001:db8::1", "::ffff:10.1.1.1", "169.254.2.1", "1.2.3.4, 127.0.0.1", "[2001:4860::1]", "fe80::1%en0", "2a06:98c0:3600::103"):
        assert storefront_geo.public_ip(address) is None
    assert storefront_geo.public_ip("::ffff:1.2.3.4") == "1.2.3.4"
    assert storefront_geo.public_ip("2606:4700::1111") == "2606:4700::1111"

    calls = []

    def fixture(scope, address):
        calls.append(address)
        storefront_geo.mark_unavailable(scope)
        return True

    monkeypatch.setattr("app.storefront_analytics.queue_lookup", fixture)
    start(client, headers={**HEAD, "CF-Connecting-IP": "1.2.3.4"})
    headers = {**HEAD, "X-FQ-Analytics-Edge": key, "X-FQ-Analytics-IP": "::ffff:1.2.3.4"}
    session = start(client, headers=headers)
    assert start(client, visit=session["visit"], headers=headers) == session
    start(client, headers=headers)
    assert calls == ["1.2.3.4"]
    assert send(client, session, [event(1, "presence")]).status_code == 204
    with Session() as db:
        assert db.execute(text("SELECT geo_status FROM storefront_visits ORDER BY started_at")).scalars().all() == [
            "no_address", "unavailable", "quota",
        ]
    assert client.get(REPORT.format("pilot")).json()["geo_coverage"] == {"approximate": 0, "unknown": 3}


def test_new_visit_rate_uses_a_durable_store_limit_and_retries_remain_idempotent(client, monkeypatch):
    clock = datetime.now(timezone.utc)
    monkeypatch.setattr("app.storefront_analytics.now", lambda: clock)
    existing = start(client)
    for _ in range(29):
        start(client)
    result = client.post(endpoint("pilot"), headers=HEAD, json={
        "operation": "start", "visit": str(uuid4()), "consent": "storefront-v1",
    })
    assert result.status_code == 429
    assert start(client, visit=existing["visit"]) == existing
    start(client, slug="other")
    with Session() as db:
        assert db.scalar(text("SELECT count(*) FROM storefront_visits WHERE store_id = 'pilot'")) == 30


def test_ipstack_only_reads_coarse_fields_from_https_fixture():
    class Fixture:
        status = 200

        def __init__(self, host, timeout):
            assert host == "api.ipstack.com" and timeout <= 1.5

        def request(self, method, path, headers):
            assert method == "GET"
            assert path.startswith("/1.2.3.4?access_key=fixture")
            assert "country_code%2Cregion_name%2Ccity" in path

        def getresponse(self):
            return self

        def getheader(self, _, default):
            return default

        def read(self, size):
            assert size <= 4097
            return json.dumps({"country_code": "BR", "region_name": "São Paulo", "city": "São Paulo", "ip": "1.2.3.4", "longitude": 99}).encode()

        def close(self):
            pass

    assert storefront_geo.lookup("1.2.3.4", "fixture", Fixture) == ("approximate", "BR", "São Paulo", "São Paulo")
    Fixture.status = 429
    assert storefront_geo.lookup("1.2.3.4", "fixture", Fixture) == ("quota", None, None, None)
    Fixture.status = 302
    assert storefront_geo.lookup("1.2.3.4", "fixture", Fixture) == ("unavailable", None, None, None)


def test_posthog_daily_named_counts_ignore_identities_and_failed_export(client, monkeypatch):
    monkeypatch.setenv("STOREFRONT_POSTHOG_ENABLED", "true")
    for _ in range(3):
        session = start(client)
        assert send(client, session, [event(1, "search_used"), event(2, "presence")]).status_code == 204
    with Session.begin() as db:
        db.execute(text("UPDATE storefront_activity SET export_day = (now() AT TIME ZONE 'UTC')::date - 2"))
    (aggregate,) = claim_counts()
    assert aggregate.kind == "search_used" and aggregate.volume == 3
    assert claim_counts() == []
    failed = []

    delivered = []

    def fixture(key, host, messages, **kwargs):
        assert key == "phc_fixture"
        assert host == "https://eu.i.posthog.com"
        assert kwargs["timeout"] == 2 and kwargs["max_retries"] == 0
        delivered.extend(messages)
        raise OSError("synthetic provider failure")

    assert isinstance(aggregate.day, date)
    monkeypatch.setattr("posthog.client._send_v1_batch", fixture)
    provider = posthog_client("phc_fixture", "https://eu.i.posthog.com", failed)
    try:
        forward(provider, [aggregate], failed)
    finally:
        provider.shutdown()
    (message,) = delivered
    assert message["event"] == "storefront_search_used"
    assert message["distinct_id"] == "franquiliza-storefront-daily"
    assert message["options"] == {"process_person_profile": False}
    assert message["properties"] == {"count": 3, "utc_day": aggregate.day.isoformat(), "$geoip_disable": True}
    assert datetime.fromisoformat(message["timestamp"]) == datetime.combine(aggregate.day, time.min, timezone.utc)
    with Session() as db:
        assert db.scalar(text("SELECT status FROM storefront_analytics_exports")) == "unavailable"
        assert db.scalar(text("SELECT count(*) FROM storefront_activity")) == 6
