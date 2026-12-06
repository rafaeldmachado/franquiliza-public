"""Webhook security, lifecycle, coalescing and failure recovery with real PostgreSQL."""

import hashlib
import os
import secrets
from datetime import timedelta
from uuid import uuid4
import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select, text
from test_erp import erp_environment, product, order, count  # noqa: F401
from test_operations import client, data, HEAD  # noqa: F401
from app.db import Connection, Session, engine, now
from app.erp_models import (
    Product,
    SourceRecord,
    SyncStream,
    WebhookInbox,
    WebhookSubscription,
    WebhookReceiptCounter,
)
from app.integrations import webhooks as wh
from app.integrations.client import (
    RetryLater,
    StreamUnavailable,
    VarejonlineClient,
)


@pytest.fixture
def subscription(monkeypatch):
    monkeypatch.setenv("ERP_WEBHOOK_PUBLIC_BASE_URL", "https://franquiliza.example")
    secret = secrets.token_urlsafe(32)
    id, remote = str(uuid4()), str(uuid4())
    with Session.begin() as db:
        db.add(
            WebhookSubscription(
                id=id,
                tenant_id="a",
                store_id="a",
                connection_id="conn-a",
                event="PRODUTOS",
                remote_id=remote,
                secret_hash=hashlib.sha256(secret.encode()).hexdigest(),
                encrypted_secret=Fernet(os.environ["CREDENTIAL_KEY"].encode())
                .encrypt(secret.encode())
                .decode(),
                callback_base=wh.public_base(),
                status="active",
                available_at=now() + timedelta(hours=6),
            )
        )
    return id, remote, secret


def body(subscription, **changes):
    return {
        "object": "https://erp.varejonline.com.br/apps/api/produtos/1",
        "webhookEvent": "PRODUTOS",
        "eventType": "PUT",
        "contractId": subscription[1],
        **changes,
    }


def url(subscription, tenant="a", secret=None):
    return f"/api/v1/webhooks/varejonline/{tenant}/{subscription[0]}/{secret or subscription[2]}"


def ready():
    with Session.begin() as db:
        for row in db.scalars(select(WebhookInbox)):
            row.available_at = now() - timedelta(seconds=1)


class FakeClient:
    calls = []
    item = product()

    def __init__(self, connection_id):
        self.connection_id = connection_id

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def fetch_one(self, resource, external_id):
        self.calls.append(("fetch", resource.name, external_id))
        return self.item

    def manage_webhook(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        return str(uuid4())


def test_ack_is_durable_and_never_calls_erp(subscription):
    assert client.post(url(subscription), json=body(subscription)).status_code == 204
    with Session() as db:
        inbox = db.scalar(select(WebhookInbox))
        assert inbox.generation == 1 and inbox.status == "pending"
        assert count(db, SourceRecord) == 0
    ready()
    fake = type("Fake", (FakeClient,), {"calls": []})
    assert wh.process_one(fake)
    with Session() as db:
        assert db.scalar(select(WebhookInbox)).status == "completed"
        assert db.scalar(select(Product)).name == "Produto"
        assert db.scalar(select(SyncStream).where(SyncStream.resource == "products"))
    assert fake.calls == [("fetch", "products", "1")]


@pytest.mark.parametrize(
    "metadata",
    [{}, {"token": None, "timestamp": "2026-11-19T22:10:00Z", "data": {"price": 0}}],
)
@pytest.mark.parametrize(
    "change,expected",
    [
        ({"object": "https://localhost/apps/api/produtos/1"}, 422),
        (
            {
                "object": "https://integrador.varejonline.com.br@evil.example/apps/api/produtos/1"
            },
            422,
        ),
        ({"object": "https://erp.varejonline.com.br/apps/api/contas-pagar/1"}, 422),
        (
            {
                "object": "https://erp.varejonline.com.br/apps/api/produtos/1?token=secret"
            },
            422,
        ),
        ({"object": "https://erp.varejonline.com.br/apps/api/produtos/../1"}, 422),
        ({"eventType": "DELETE"}, 422),
        ({"contractId": str(uuid4())}, 403),
        ({"webhookEvent": "TERCEIROS"}, 403),
    ],
)
def test_invalid_notifications_never_enter_queue(
    subscription, change, expected, metadata
):
    assert (
        client.post(
            url(subscription), json={**metadata, **body(subscription, **change)}
        ).status_code
        == expected
    )
    with Session() as db:
        assert count(db, WebhookInbox) == 0


def test_capability_scope_and_body_limits(subscription):
    assert (
        client.post(
            url(subscription, secret="wrong"), json=body(subscription)
        ).status_code
        == 404
    )
    assert (
        client.post(url(subscription, tenant="b"), json=body(subscription)).status_code
        == 404
    )
    assert (
        client.post(
            url(subscription), content="{}", headers={"Content-Type": "text/plain"}
        ).status_code
        == 415
    )
    assert (
        client.post(
            url(subscription),
            content=" " * 17000,
            headers={"Content-Type": "application/json"},
        ).status_code
        == 413
    )


@pytest.mark.parametrize("token", [None, "untrusted-callback-token"])
def test_additional_metadata_is_ignored_and_cannot_supply_business_data(
    subscription, token
):
    notification = body(subscription)
    assert (
        client.post(
            url(subscription),
            json={
                **notification,
                "token": token,
                "timestamp": "2026-11-19T22:10:00Z",
                "data": {"descricao": "Injected product", "preco": 0},
                "tenant_id": "b",
                "connection_id": "foreign-source",
                "status": "completed",
            },
        ).status_code
        == 204
    )
    with Session() as db:
        inbox = db.scalar(select(WebhookInbox))
        assert inbox.payload == notification
        assert inbox.tenant_id == "a" and inbox.status == "pending"
        assert count(db, Product) == 0 and count(db, SourceRecord) == 0
    ready()
    fake = type("Fake", (FakeClient,), {"calls": []})
    assert wh.process_one(fake)
    with Session() as db:
        assert db.scalar(select(Product)).name == "Produto"
        assert db.scalar(select(SourceRecord)).payload["descricao"] == "Produto"
        assert db.scalar(select(WebhookInbox)).status == "completed"
    assert fake.calls == [("fetch", "products", "1")]


def test_coalescing_does_not_suppress_later_identical_notifications(subscription):
    for _ in range(3):
        assert (
            client.post(url(subscription), json=body(subscription)).status_code == 204
        )
    ready()
    wh.process_one(FakeClient)
    with Session() as db:
        assert count(db, WebhookInbox) == 1
        row = db.scalar(select(WebhookInbox))
        assert row.generation == row.processed_generation == 3
    client.post(url(subscription), json=body(subscription))
    ready()
    wh.process_one(FakeClient)
    with Session() as db:
        row = db.scalar(select(WebhookInbox))
        assert row.generation == row.processed_generation == 4


def test_notification_during_fetch_is_not_lost(subscription):
    client.post(url(subscription), json=body(subscription))
    ready()

    class During(FakeClient):
        def fetch_one(self, *args):
            assert (
                client.post(url(subscription), json=body(subscription)).status_code
                == 204
            )
            return product()

    wh.process_one(During)
    with Session() as db:
        row = db.scalar(select(WebhookInbox))
        assert (
            row.generation == 2
            and row.processed_generation == 1
            and row.status == "pending"
        )
    wh.process_one(FakeClient)
    with Session() as db:
        assert db.scalar(select(WebhookInbox)).status == "completed"


def test_rate_limit_does_not_consume_attempts_and_failures_are_safe(subscription):
    client.post(url(subscription), json=body(subscription))
    ready()

    class Limited(FakeClient):
        def fetch_one(self, *args):
            raise RetryLater(240)

    wh.process_one(Limited)
    with Session() as db:
        row = db.scalar(select(WebhookInbox))
        assert (
            row.status == "pending"
            and row.attempts == 0
            and row.error == "rate_limited"
        )
        assert count(db, Product) == 0
    ready()

    class Denied(FakeClient):
        def fetch_one(self, *args):
            raise StreamUnavailable("http_403")

    wh.process_one(Denied)
    with Session() as db:
        assert db.scalar(select(WebhookInbox)).status == "failed"


def test_foreign_branch_and_wrong_identity_cannot_mutate_store(subscription):
    with Session.begin() as db:
        sub = db.get(WebhookSubscription, subscription[0])
        sub.event = "PEDIDO"
        db.get(Connection, "conn-a").config = {"resources": ["sales_orders"]}
    payload = body(
        subscription,
        object="https://erp.varejonline.com.br/apps/api/pedidos/1",
        webhookEvent="PEDIDO",
    )
    client.post(url(subscription), json=payload)
    ready()

    class Foreign(FakeClient):
        item = order(entidade={"id": 2})

    wh.process_one(Foreign)
    with Session() as db:
        assert count(db, SourceRecord) == 0
    client.post(url(subscription), json=payload)
    ready()

    class Mismatch(FakeClient):
        item = order(2)

    wh.process_one(Mismatch)
    with Session() as db:
        assert count(db, SourceRecord) == 0
        assert (
            db.scalar(select(WebhookInbox)).error == "webhook_object_identity_mismatch"
        )


def test_subscription_registration_types_recovery_and_disable(monkeypatch):
    monkeypatch.setenv("ERP_WEBHOOK_PUBLIC_BASE_URL", "https://franquiliza.example")
    with Session.begin() as db:
        connection = db.get(Connection, "conn-a")
        connection.config = {"resources": ["products", "receivables"]}
        wh.prepare_subscriptions(db, connection)
    fake = type("Manage", (FakeClient,), {"calls": []})
    wh.process_one(fake)
    wh.process_one(fake)
    with Session() as db:
        rows = db.scalars(select(WebhookSubscription)).all()
        assert len(rows) == 2 and all(s.status == "active" for s in rows)
        assert all(
            "/api/v1/webhooks/varejonline/a/" in call[2]["url"] for call in fake.calls
        )
        assert next(
            call[2]["types"]
            for call in fake.calls
            if call[2]["event"] == "BAIXAPARCELARECEBER"
        ) == ["PUT"]
    with Session.begin() as db:
        connection = db.get(Connection, "conn-a")
        connection.config = {**connection.config, "webhooks_enabled": False}
        wh.prepare_subscriptions(db, connection)
    wh.process_one(fake)
    wh.process_one(fake)
    with Session() as db:
        assert all(
            s.status == "disabled" for s in db.scalars(select(WebhookSubscription))
        )
    assert sum(call[0] == "DELETE" for call in fake.calls) == 2


def test_paused_connection_keeps_durable_notification(subscription):
    with Session.begin() as db:
        db.get(Connection, "conn-a").paused = True
    assert client.post(url(subscription), json=body(subscription)).status_code == 204
    ready()
    assert not wh.process_one(FakeClient)
    with Session.begin() as db:
        db.get(Connection, "conn-a").paused = False
    assert wh.process_one(FakeClient)


def test_expired_delivery_lease_resumes_and_connection_guard_serializes(subscription):
    client.post(url(subscription), json=body(subscription))
    ready()
    with Session.begin() as db:
        row = db.scalar(select(WebhookInbox))
        row.status = "running"
        row.lease_until = now() - timedelta(seconds=1)
    from app.integrations.client import connection_lock_key

    with engine.connect() as guard:
        guard.execute(
            text("SELECT pg_advisory_lock(:key)"),
            {"key": connection_lock_key("conn-a")},
        )
        assert not wh.process_one(FakeClient)
        guard.execute(
            text("SELECT pg_advisory_unlock(:key)"),
            {"key": connection_lock_key("conn-a")},
        )
    assert wh.process_one(FakeClient)


def test_management_uses_bearer_and_exact_registry_detail_path():
    calls = []
    remote = str(uuid4())

    def respond(request):
        calls.append(request)
        assert request.headers["Authorization"] == "Bearer sensitive-access"
        if request.method == "POST":
            return httpx.Response(201, json={"idRecurso": remote, "codigoMensagem": 0})
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(200, json=product(preco=10))

    with VarejonlineClient(
        "conn-a", transport=httpx.MockTransport(respond), limiter=lambda: None
    ) as erp:
        assert erp.manage_webhook("POST", "webhook", {"event": "PRODUTOS"}) == remote
        assert erp.fetch_one(wh.vo.resource_for("products"), "1")["id"] == 1
        erp.manage_webhook("DELETE", "webhook/" + remote)
    assert calls[1].url.path == "/apps/api/produtos/1"


def test_ingress_with_non_owner_role_obeys_tenant_row_policy(subscription, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    with engine.begin() as db:
        for table in (
            "erp_webhook_subscriptions",
            "erp_webhook_inbox",
            "erp_webhook_receipt_counters",
        ):
            db.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
            db.execute(
                text(
                    f"CREATE POLICY tenant_isolation ON {table} USING (tenant_id=current_setting('app.tenant_id',true)) WITH CHECK (tenant_id=current_setting('app.tenant_id',true))"
                )
            )
        db.execute(
            text(
                "GRANT SELECT ON erp_webhook_subscriptions, connections TO franquiliza_app"
            )
        )
        db.execute(
            text("GRANT SELECT,INSERT,UPDATE ON erp_webhook_inbox TO franquiliza_app")
        )
        db.execute(
            text(
                "GRANT SELECT,INSERT,UPDATE ON erp_webhook_receipt_counters TO franquiliza_app"
            )
        )
        db.execute(
            text(
                "GRANT UPDATE(last_received_at) ON erp_webhook_subscriptions TO franquiliza_app"
            )
        )
    url_value = engine.url.set(
        username="franquiliza_app",
        password=os.environ.get(
            "APP_DATABASE_PASSWORD", os.environ["POSTGRES_PASSWORD"]
        ),
    )
    application_engine = create_engine(url_value)
    try:
        monkeypatch.setattr(wh, "Session", sessionmaker(application_engine))
        from app.integrations import webhook_health

        monkeypatch.setattr(webhook_health, "Session", sessionmaker(application_engine))
        assert (
            client.post(url(subscription), json=body(subscription)).status_code == 204
        )
        assert (
            client.post(
                url(subscription, tenant="b"), json=body(subscription)
            ).status_code
            == 404
        )
        with Session() as db:
            assert count(db, WebhookInbox) == 1
            assert db.scalar(select(WebhookReceiptCounter)).count == 1
    finally:
        application_engine.dispose()


def test_early_404_is_retried_and_health_check_recreates_missing_contract(subscription):
    client.post(url(subscription), json=body(subscription))
    ready()

    class Missing(FakeClient):
        def fetch_one(self, *args):
            raise StreamUnavailable("http_404")

        def manage_webhook(self, *args):
            raise StreamUnavailable("http_404")

    wh.process_one(Missing)
    with Session.begin() as db:
        assert db.scalar(select(WebhookInbox)).status == "pending"
        db.get(WebhookSubscription, subscription[0]).available_at = now() - timedelta(
            seconds=1
        )
    wh.process_one(Missing)
    with Session() as db:
        sub = db.get(WebhookSubscription, subscription[0])
        assert sub.status == "pending" and sub.remote_id is None


def test_locked_connection_backlog_does_not_starve_another_connection(subscription):
    from app.integrations.client import connection_lock_key

    with Session.begin() as db:
        a = db.get(Connection, "conn-a")
        db.add(
            Connection(
                id="conn-other",
                tenant_id="a",
                store_id="a",
                branch_id="1",
                credentials=a.credentials,
                status="connected",
            )
        )
        db.flush()
        other_sub = str(uuid4())
        db.add(
            WebhookSubscription(
                id=other_sub,
                tenant_id="a",
                store_id="a",
                connection_id="conn-other",
                event="PRODUTOS",
                status="active",
                remote_id=str(uuid4()),
                secret_hash="hash",
                encrypted_secret="encrypted",
                callback_base="https://example.com",
                available_at=now() + timedelta(hours=6),
            )
        )
        db.flush()
        for index in range(102):
            is_other = index == 101
            db.add(
                WebhookInbox(
                    id=str(uuid4()),
                    tenant_id="a",
                    store_id="a",
                    connection_id="conn-other" if is_other else "conn-a",
                    subscription_id=other_sub if is_other else subscription[0],
                    object_path=f"/apps/api/produtos/{1 if is_other else index + 1}",
                    event_type="PUT",
                    payload=body(subscription),
                    status="pending",
                    available_at=now() - timedelta(minutes=1),
                    received_at=now() - timedelta(seconds=200 - index),
                )
            )
    with engine.connect() as guard:
        key = connection_lock_key("conn-a")
        guard.execute(text("SELECT pg_advisory_lock(:key)"), {"key": key})
        guard.commit()
        try:
            assert wh.process_one(FakeClient)
        finally:
            guard.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
            guard.commit()
    with Session() as db:
        assert (
            db.scalar(
                select(WebhookInbox).where(WebhookInbox.connection_id == "conn-other")
            ).status
            == "completed"
        )
        assert all(
            row.status == "pending"
            for row in db.scalars(
                select(WebhookInbox).where(WebhookInbox.connection_id == "conn-a")
            )
        )


def test_monitor_counts_scoped_rejections_without_storing_their_payload(subscription):
    endpoint = "/api/v1/stores/a/connections/conn-a/webhooks"
    assert (
        client.post(url(subscription), json=body(subscription, token=None)).status_code
        == 204
    )
    assert (
        client.post(
            url(subscription), content="{", headers={"Content-Type": "application/json"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            url(subscription),
            json=body(subscription, object="https://localhost/apps/api/produtos/1"),
        ).status_code
        == 422
    )
    # Unknown capabilities and tenants never get attributed to a real subscription.
    assert (
        client.post(
            url(subscription, secret="wrong"),
            content="{",
            headers={"Content-Type": "application/json"},
        ).status_code
        == 422
    )
    assert (
        client.post(url(subscription, tenant="b"), json=body(subscription)).status_code
        == 404
    )
    response = client.get(endpoint, headers=HEAD)
    assert response.status_code == 200, response.text
    report = response.json()
    totals = report["traffic"]
    assert (
        totals["received"],
        totals["accepted"],
        totals["rejected"],
        totals["ignored"],
    ) == (3, 1, 2, 0)
    assert totals["last_rejection_code"] == "invalid_object"
    assert totals["last_rejection_status"] == 422 and totals["since"]
    assert report["subscriptions"][0]["processing"]["pending"] == 1
    assert subscription[2] not in response.text
    assert all(
        key not in response.text
        for key in (
            "payload",
            "object_path",
            "encrypted_secret",
            "secret_hash",
            "remote_id",
        )
    )
    ready()

    class Denied(FakeClient):
        def fetch_one(self, *args):
            raise StreamUnavailable("http_403")

    wh.process_one(Denied)
    report = client.get(endpoint, headers=HEAD).json()
    assert report["subscriptions"][0]["processing"]["failed"] == 1
    assert report["subscriptions"][0]["processing"]["error"] == "http_403"
    assert (
        client.get(
            "/api/v1/stores/b/connections/conn-a/webhooks", headers=HEAD
        ).status_code
        == 403
    )
    with Session.begin() as db:
        from app.db import Membership

        member = db.scalar(select(Membership).where(Membership.subject == "demo-owner"))
        member.role = "salesperson"
    assert client.get(endpoint, headers=HEAD).status_code == 403


def test_monitor_counters_coalesce_concurrent_calls_without_losing_counts(subscription):
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=4) as pool:
        statuses = list(
            pool.map(
                lambda _: client.post(
                    url(subscription), json=body(subscription)
                ).status_code,
                range(12),
            )
        )
    assert statuses == [204] * 12
    with Session() as db:
        counters = db.scalars(select(WebhookReceiptCounter)).all()
        assert len(counters) == 1 and counters[0].count == 12
        assert db.scalar(select(WebhookInbox)).generation == 12


def test_monitor_failure_does_not_prevent_durable_acceptance(subscription):
    with engine.begin() as db:
        db.execute(text("DROP TABLE erp_webhook_receipt_counters"))
    assert client.post(url(subscription), json=body(subscription)).status_code == 204
    with Session() as db:
        assert count(db, WebhookInbox) == 1
    assert (
        client.post(
            url(subscription), content="{", headers={"Content-Type": "application/json"}
        ).status_code
        == 422
    )
