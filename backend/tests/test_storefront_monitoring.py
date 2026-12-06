from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
from threading import Event

import httpx
from sqlalchemy import select

from app import storefront_monitoring as monitoring
from app.db import Record, Session, Tenant, now
from test_operations import HEAD, client, data  # noqa: F401

ORIGIN = "https://app.example.com"


def provider(handler):
    return httpx.Client(
        base_url="https://api.uptimerobot.com/v3",
        transport=httpx.MockTransport(handler),
    )


def saved(store_id):
    with Session() as db:
        row = db.scalar(
            select(Record).where(
                Record.kind == monitoring.KIND,
                Record.store_id == store_id,
            )
        )
        return row.data if row else None


def disable(*tenant_ids):
    with Session.begin() as db:
        for tenant_id in tenant_ids:
            db.get(Tenant, tenant_id).modules = []


def test_new_tenant_monitor_is_created_after_provisioning():
    disable("a", "b")
    response = client.post(
        "/api/v1/admin/tenants",
        headers=HEAD,
        json={
            "name": "Loja nova",
            "store_name": "Centro",
            "slug": "loja-centro",
            "owner_subject": "new-owner",
            "owner_name": "Nova proprietária",
        },
    )
    assert response.status_code == 200
    store_id = response.json()["store_id"]
    assert saved(store_id) is None
    url = f"{ORIGIN}/lojas/loja-centro"

    def handle(request):
        assert request.url.path == "/v3/monitors"
        if request.method == "GET":
            assert request.url.params["url"] == url
            return httpx.Response(200, json={"data": [], "nextLink": None})
        assert request.method == "POST"
        assert json.loads(request.content) == {
            "type": "KEYWORD",
            "friendlyName": "Franquiliza · Vitrine · loja-centro",
            "url": url,
            "interval": 300,
            "timeout": 20,
            "keywordType": "ALERT_NOT_EXISTS",
            "keywordCaseType": "CaseSensitive",
            "keywordValue": monitoring.MARKER,
            "assignedAlertContacts": [
                {"alertContactId": 42, "threshold": 0, "recurrence": 0}
            ],
        }
        return httpx.Response(201, json={"id": 450, "apiKey": "never-store-me"})

    with provider(handle) as robot:
        monitoring.reconcile_one(robot, ORIGIN, 42)
    assert saved(store_id)["monitor_id"] == 450
    assert "apiKey" not in saved(store_id)
    assert monitoring.next_target(ORIGIN) is None


def test_adopts_exact_manual_monitor_and_follows_publication():
    disable("b")
    url = f"{ORIGIN}/lojas/a"
    existing = {
        "id": 88,
        "type": "KEYWORD",
        "status": "UP",
        "url": url + "/",
        "keywordValue": "Loja indisponível",
        "keywordType": "ALERT_EXISTS",
        "assignedAlertContacts": [{"alertContactId": 77}],
    }
    calls = []

    def handle(request):
        path = request.url.path
        calls.append((request.method, path))
        if path == "/v3/monitors":
            assert request.method == "GET"
            return httpx.Response(
                200,
                json={
                    "data": [existing, {**existing, "id": 89, "url": url + "-outra"}]
                },
            )
        if request.method == "PATCH":
            assert path == "/v3/monitors/88"
            changes = json.loads(request.content)
            assert changes == {
                "url": url,
                "keywordValue": monitoring.MARKER,
                "keywordType": "ALERT_NOT_EXISTS",
            }
            existing.update(changes)
        if path.endswith("/pause"):
            existing["status"] = "PAUSED"
        if path.endswith("/start"):
            existing["status"] = "STARTED"
        return httpx.Response(200, json=existing)

    def modules(values):
        response = client.put(
            "/api/v1/admin/tenants/a/modules", headers=HEAD, json={"modules": values}
        )
        assert response.status_code == 200

    with provider(handle) as robot:
        monitoring.reconcile_one(robot, ORIGIN, 42)
        assert saved("a")["monitor_id"] == 88
        assert existing["assignedAlertContacts"] == [{"alertContactId": 77}]
        modules([])
        monitoring.reconcile_one(robot, ORIGIN, 42)
        assert existing["status"] == "PAUSED"
        assert monitoring.next_target(ORIGIN) is None
        modules(["catalog"])
        monitoring.reconcile_one(robot, ORIGIN, 42)
        assert existing["status"] == "STARTED"
    assert calls == [
        ("GET", "/v3/monitors"),
        ("PATCH", "/v3/monitors/88"),
        ("GET", "/v3/monitors/88"),
        ("POST", "/v3/monitors/88/pause"),
        ("GET", "/v3/monitors/88"),
        ("POST", "/v3/monitors/88/start"),
    ]


def test_retries_reconcile_with_remote_creation_after_timeout(monkeypatch):
    disable("b")
    clock = now()
    monkeypatch.setattr(monitoring, "now", lambda: clock)
    remote = []
    calls = []

    def handle(request):
        calls.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json={"data": remote})
        assert request.method == "POST"
        remote.append({**json.loads(request.content), "id": 11, "status": "UP"})
        raise httpx.ReadTimeout("response lost after write", request=request)

    with provider(handle) as robot:
        monitoring.reconcile_one(robot, ORIGIN, 42)
        assert saved("a")["error"] == "provider_unreachable"
        assert monitoring.next_target(ORIGIN) is None
        clock += timedelta(seconds=61)
        monitoring.reconcile_one(robot, ORIGIN, 42)
    assert calls == ["GET", "POST", "GET"]
    assert saved("a")["monitor_id"] == 11
    assert "error" not in saved("a")


def test_reconciliation_respects_provider_cooldown_and_keeps_errors_safe():
    disable("b")

    with provider(
        lambda _: httpx.Response(
            429, headers={"Retry-After": "120"}, json={"message": "provider details"}
        )
    ) as robot:
        assert monitoring.reconcile_one(robot, ORIGIN, 42) == 120
    assert saved("a")["error"] == "provider_http_429"
    assert "provider details" not in json.dumps(saved("a"))


def test_multiple_monitors_for_one_store_are_a_conflict():
    disable("b")
    url = f"{ORIGIN}/lojas/a"

    def handle(request):
        assert request.method == "GET"
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": 51, "type": "KEYWORD", "url": url},
                    {"id": 52, "type": "KEYWORD", "url": url + "/"},
                    {"id": 53, "type": "HTTP", "url": f"{ORIGIN}/api/v1/health"},
                ]
            },
        )

    with provider(handle) as robot:
        monitoring.reconcile_one(robot, ORIGIN, 42)
    assert saved("a")["error"] == "duplicate_monitor_url"


def test_competing_workers_do_not_create_duplicate_monitors():
    disable("b")
    started = Event()
    release = Event()
    methods = []

    def handle(request):
        methods.append(request.method)
        if request.method == "GET":
            started.set()
            assert release.wait(timeout=5)
            return httpx.Response(200, json={"data": []})
        return httpx.Response(201, json={"id": 91})

    with provider(handle) as robot, ThreadPoolExecutor(2) as pool:
        first = pool.submit(monitoring.reconcile_one, robot, ORIGIN, 42)
        try:
            assert started.wait(timeout=5)
            second = pool.submit(monitoring.reconcile_one, robot, ORIGIN, 42)
            assert second.result(timeout=5) == monitoring.INTERVAL
        finally:
            release.set()
        assert first.result(timeout=5) == monitoring.INTERVAL
    assert methods == ["GET", "POST"]
    assert saved("a")["monitor_id"] == 91


def test_monitor_config_is_production_only(monkeypatch):
    monkeypatch.setenv("UPTIMEROBOT_API_KEY", "synthetic")
    monkeypatch.setenv("UPTIMEROBOT_ALERT_CONTACT_ID", "42")
    monkeypatch.setenv("STOREFRONT_MONITOR_ORIGIN", ORIGIN)
    monkeypatch.setenv("FQ_ENV", "preview")
    assert monitoring.settings() is None
    monkeypatch.setenv("FQ_ENV", "production")
    assert monitoring.settings() == ("synthetic", ORIGIN, 42)
