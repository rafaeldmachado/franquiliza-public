"""Integration tests against an isolated PostgreSQL database, not mocks."""

import os

os.environ["ALLOW_DEMO_AUTH"] = "true"
os.environ["DEMO_TOKEN"] = "integration-test-token"
import tempfile

os.environ["ANALYTICS_DATA_DIR"] = tempfile.mkdtemp(prefix="franquiliza-test-")
import pytest
from datetime import datetime, timedelta, timezone, date
from fastapi.testclient import TestClient
from sqlalchemy import text
from app.db import engine, Session, Tenant, Store, Membership, Record, Event
from app.main import app
from app.analytics import dashboard
from app.auth import authorize

client = TestClient(app)
HEAD = {"Authorization": "Bearer integration-test-token"}


@pytest.fixture(autouse=True)
def data(recreated_schema):
    with Session.begin() as db:
        db.add_all([Tenant(id="a", name="A"), Tenant(id="b", name="B")])
        db.flush()
        db.add_all(
            [
                Store(id="a", tenant_id="a", name="A", slug="a"),
                Store(id="b", tenant_id="b", name="B", slug="b"),
            ]
        )
        db.flush()
        db.add_all(
            [
                Membership(
                    subject="demo-owner",
                    name="Owner",
                    tenant_id="a",
                    store_id="a",
                    role="owner",
                ),
                Membership(
                    subject="seller",
                    name="Seller",
                    tenant_id="a",
                    store_id="a",
                    role="salesperson",
                ),
            ]
        )


def post(path, body, key="test-key-123"):
    return client.post(
        "/api/v1/stores/a/" + path, json=body, headers={**HEAD, "Idempotency-Key": key}
    )


def test_isolation_and_auth():
    assert client.get("/api/v1/me").status_code == 401
    assert client.get("/api/v1/stores/b/products", headers=HEAD).status_code == 403
    assert authorize({"sub": "seller"}, "a", "attendance:write").own_only
    with pytest.raises(Exception):
        authorize({"sub": "seller"}, "a", "catalog:write")


def test_queue_idempotency_and_transitions():
    assert post("queue", {"action": "checkin"}).status_code == 200
    assert post("queue", {"action": "checkin"}).status_code == 200
    assert post("queue", {"action": "checkin"}, "second-key").status_code == 409
    assert post("queue", {"action": "pause"}, "pause-key").status_code == 200
    assert post("queue", {"action": "sale"}, "sale-key").status_code == 409
    assert post("queue", {"action": "resume"}, "resume-key").status_code == 200
    assert len(client.get("/api/v1/stores/a/queue", headers=HEAD).json()["people"]) == 1
    with Session() as db:
        assert len(db.query(Event).all()) == 3


def test_attendance_sequence_and_original_immutable():
    assert post("attendance", {"action": "end"}).status_code == 409
    for action in ("start", "break", "return", "end"):
        assert (
            post("attendance", {"action": action}, "punch-" + action).status_code == 200
        )
    assert post("attendance", {"action": "end"}, "punch-end").status_code == 200
    assert (
        post(
            "attendance", {"action": "start", "subject": "seller"}, "impersonation"
        ).status_code
        == 403
    )


def test_shift_overlap_and_overnight():
    start = datetime(2026, 11, 16, 22, tzinfo=timezone.utc)
    payload = {
        "subject": "seller",
        "start": start.isoformat(),
        "end": (start + timedelta(hours=8)).isoformat(),
    }
    assert post("shifts", payload).status_code == 200
    assert post("shifts", payload, "another-shift").status_code == 409
    payload["end"] = start.isoformat()
    assert post("shifts", payload, "invalid-shift").status_code == 422


def test_stock_visibility_and_no_private_leak():
    with Session.begin() as db:
        r = Record(
            id="product",
            tenant_id="a",
            store_id="a",
            kind="product",
            source_id="p",
            data={
                "name": "Dress",
                "published": False,
                "secret": "private",
                "price": 10,
            },
        )
        db.add(r)
    assert client.get("/api/v1/public/stores/a").json()["products"] == []
    assert (
        client.put(
            "/api/v1/stores/a/products/product", json={"published": True}, headers=HEAD
        ).status_code
        == 200
    )
    assert client.get("/api/v1/public/stores/a").json()["products"] == []
    with Session.begin() as db:
        record = db.get(Record, "product")
        record.data = {**record.data, "stock": 2}
    p = client.get("/api/v1/public/stores/a").json()["products"][0]
    assert "secret" not in p
    assert (
        client.put(
            "/api/v1/stores/b/products/product", json={"published": True}, headers=HEAD
        ).status_code
        == 403
    )


def test_metrics_and_tenant_filter():
    with Session.begin() as db:
        for store, amount in [("a", 100), ("a", 200), ("b", 9000)]:
            db.add(
                Record(
                    tenant_id=store,
                    store_id=store,
                    kind="sale",
                    source_id=str(amount),
                    data={
                        "date": "2026-11-16",
                        "net": amount,
                        "units": 2,
                        "customer": "c",
                        "seller": "seller",
                    },
                )
            )
    m = dashboard("a", "a", date(2026, 11, 1), date(2026, 11, 30))
    assert m["revenue"] == 300 and m["ticket"] == 150 and m["pa"] == 2
    assert (
        dashboard("a", "a", date(2026, 11, 1), date(2026, 11, 30), "other")["revenue"]
        == 0
    )


def test_row_policy_blocks_cross_tenant_and_append_only():
    with engine.begin() as db:
        db.execute(text("ALTER TABLE records ENABLE ROW LEVEL SECURITY"))
        db.execute(
            text(
                "CREATE POLICY tenant_isolation ON records USING (tenant_id = current_setting('app.tenant_id',true)) WITH CHECK (tenant_id = current_setting('app.tenant_id',true))"
            )
        )
        db.execute(text("GRANT SELECT, INSERT ON records TO franquiliza_app"))
        db.execute(
            text(
                "INSERT INTO records(id,tenant_id,store_id,kind,source_id,data,updated_at) VALUES ('private','b','b','product','private','{}',now())"
            )
        )
    with engine.begin() as db:
        db.execute(text("SET LOCAL ROLE franquiliza_app"))
        db.execute(text("SELECT set_config('app.tenant_id','a',true)"))
        assert db.scalar(text("SELECT count(*) FROM records")) == 0
        with pytest.raises(Exception):
            db.execute(
                text(
                    "INSERT INTO records(id,tenant_id,store_id,kind,source_id,data,updated_at) VALUES ('intruder','b','b','product','intruder','{}',now())"
                )
            )


def test_queue_concurrent_checkin():
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda n: (
                    post(
                        "queue", {"action": "checkin"}, "concurrent-" + str(n)
                    ).status_code
                ),
                range(2),
            )
        )
    assert sorted(results) == [200, 409]


def test_salesperson_cannot_plan_other_employees():
    from app.auth import identity

    app.dependency_overrides[identity] = lambda: {"sub": "seller"}
    try:
        t = datetime.now(timezone.utc)
        assert (
            post(
                "shifts",
                {
                    "subject": "demo-owner",
                    "start": t.isoformat(),
                    "end": (t + timedelta(hours=8)).isoformat(),
                },
            ).status_code
            == 403
        )
        assert (
            client.put(
                "/api/v1/stores/a/queue/config", headers=HEAD, json={"strategy": "fifo"}
            ).status_code
            == 403
        )
    finally:
        app.dependency_overrides.clear()


def test_analytics_keeps_last_snapshot_after_source_failure(monkeypatch):
    from app import analytics
    from unittest.mock import patch

    with Session.begin() as db:
        db.add(
            Record(
                tenant_id="a",
                store_id="a",
                kind="sale",
                source_id="fallback",
                data={"date": "2026-11-16", "net": 12, "units": 1},
            )
        )
    path = analytics.snapshot("a", "a", force=True)
    previous = path.read_bytes()
    with patch.object(
        analytics, "Session", side_effect=RuntimeError("database unavailable")
    ):
        assert analytics.snapshot("a", "a", force=True) == path
    assert path.read_bytes() == previous


def test_member_management_and_immediate_revocation():
    from app.auth import identity

    response = client.get("/api/v1/stores/a/members", headers=HEAD)
    assert response.status_code == 200
    member = next(m for m in response.json() if m["subject"] == "seller")
    payload = {
        "subject": "seller",
        "name": "Updated Seller",
        "role": "salesperson",
        "permissions": ["store:read"],
    }
    assert (
        client.put("/api/v1/stores/a/members", headers=HEAD, json=payload).status_code
        == 200
    )
    app.dependency_overrides[identity] = lambda: {"sub": "seller"}
    try:
        assert client.get("/api/v1/stores/a/details", headers=HEAD).status_code == 200
        assert client.get("/api/v1/stores/a/members", headers=HEAD).status_code == 403
        assert (
            client.put(
                "/api/v1/stores/a/members", headers=HEAD, json=payload
            ).status_code
            == 403
        )
    finally:
        app.dependency_overrides.clear()
    assert (
        client.delete(
            "/api/v1/stores/a/members/" + member["id"], headers=HEAD
        ).status_code
        == 200
    )
    app.dependency_overrides[identity] = lambda: {"sub": "seller"}
    try:
        assert client.get("/api/v1/me", headers=HEAD).json()["stores"] == []
        assert client.get("/api/v1/stores/a/products", headers=HEAD).status_code == 403
    finally:
        app.dependency_overrides.clear()
    with Session() as db:
        assert db.query(Event).filter_by(kind="membership.revoked").count() == 1


def test_member_validation_owner_protection_and_scope():
    me = client.get("/api/v1/me", headers=HEAD).json()
    assert "members:write" in me["stores"][0]["permissions"]
    owner = next(
        m
        for m in client.get("/api/v1/stores/a/members", headers=HEAD).json()
        if m["subject"] == "demo-owner"
    )
    assert (
        client.delete(
            "/api/v1/stores/a/members/" + owner["id"], headers=HEAD
        ).status_code
        == 409
    )
    assert (
        client.put(
            "/api/v1/stores/a/members",
            headers=HEAD,
            json={"subject": "demo-owner", "name": "Owner", "role": "salesperson"},
        ).status_code
        == 409
    )
    assert (
        client.put(
            "/api/v1/stores/a/members",
            headers=HEAD,
            json={
                "subject": "seller",
                "name": "Seller",
                "role": "salesperson",
                "permissions": ["arbitrary:write"],
            },
        ).status_code
        == 422
    )
    assert client.get("/api/v1/stores/b/members", headers=HEAD).status_code == 403
    assert (
        client.delete(
            "/api/v1/stores/b/members/" + owner["id"], headers=HEAD
        ).status_code
        == 403
    )


def test_permissions_union_and_entitlement_enforcement():
    from app.auth import identity

    with Session.begin() as db:
        db.add(
            Membership(
                subject="seller",
                name="Seller",
                tenant_id="a",
                store_id=None,
                role="manager",
            )
        )
    assert authorize({"sub": "seller"}, "a", "dashboard:read").own_only is False
    with Session.begin() as db:
        db.get(Tenant, "a").modules = ["catalog"]
    with pytest.raises(Exception):
        authorize({"sub": "seller"}, "a", "attendance:write")
    app.dependency_overrides[identity] = lambda: {"sub": "seller"}
    try:
        grants = client.get("/api/v1/me", headers=HEAD).json()["stores"][0][
            "permissions"
        ]
        assert (
            "attendance:write" not in grants
            and "shifts:write" not in grants
            and "catalog:read" in grants
        )
    finally:
        app.dependency_overrides.clear()


def test_monthly_targets_and_validation():
    for month, amount in [("2026-11", 10000), ("2026-12", 20000)]:
        assert (
            client.put(
                "/api/v1/stores/a/target",
                headers=HEAD,
                json={"month": month, "amount": amount},
            ).status_code
            == 200
        )
    assert (
        client.get("/api/v1/stores/a/target?month=2026-11", headers=HEAD).json()[
            "amount"
        ]
        == 10000
    )
    assert (
        client.get("/api/v1/stores/a/target?month=2026-12", headers=HEAD).json()[
            "amount"
        ]
        == 20000
    )
    assert (
        client.get("/api/v1/stores/a/target?month=2027-01", headers=HEAD).json()[
            "amount"
        ]
        == 0
    )
    assert (
        client.put(
            "/api/v1/stores/a/target",
            headers=HEAD,
            json={"month": "2026-13", "amount": 100},
        ).status_code
        == 422
    )
    assert (
        client.get("/api/v1/stores/a/target?month=bad", headers=HEAD).status_code == 422
    )
    assert (
        client.put(
            "/api/v1/stores/a/target",
            headers=HEAD,
            json={"month": "2026-11", "amount": -1},
        ).status_code
        == 422
    )
    assert client.get("/api/v1/stores/b/target", headers=HEAD).status_code == 403


def test_store_settings_publish_and_role_denial():
    from app.auth import identity

    p = {
        "address": "Test address",
        "hours": "09h às 18h",
        "whatsapp": "5511999990000",
        "instagram": "test.store",
    }
    assert (
        client.put("/api/v1/stores/a/details", headers=HEAD, json=p).status_code == 200
    )
    assert (
        client.get("/api/v1/stores/a/details", headers=HEAD).json()["address"]
        == "Test address"
    )
    endpoint = "/api/v1/stores/a/details"
    assert client.put(endpoint, headers=HEAD, json={**p, "trading_hours": [19, 9]}).status_code == 422
    schedule = {
        "weekdays": {"0": {"opening": "09:30", "closing": "20:00"}, "6": None},
        "exceptions": {"2026-12-23": {"opening": "09:00", "closing": "24:00"}},
    }
    assert client.put(endpoint, headers=HEAD, json={
        **p, "trading_hours": [9, 19], "attendance_schedule": schedule,
    }).status_code == 200
    for invalid in (
        {"weekdays": {"7": None}},
        {"exceptions": {"2026-02-30": None}},
        {"exceptions": {"2026-12-23": {"opening": "09:00", "closing": "24:01"}}},
        {"weekdays": {"0": {"opening": "20:00", "closing": "09:00"}}},
    ):
        assert client.put(endpoint, headers=HEAD, json={**p, "attendance_schedule": invalid}).status_code == 422
    assert client.put(endpoint, headers=HEAD, json=p).status_code == 200
    details = client.get(endpoint, headers=HEAD).json()
    assert details["trading_hours"] == [9, 19]
    assert details["attendance_schedule"] == schedule
    public = client.get("/api/v1/public/stores/a").json()
    assert public["details"] == p
    app.dependency_overrides[identity] = lambda: {"sub": "seller"}
    try:
        assert (
            client.put("/api/v1/stores/a/details", headers=HEAD, json=p).status_code
            == 403
        )
        assert (
            client.put(
                "/api/v1/stores/a/target", headers=HEAD, json={"amount": 100}
            ).status_code
            == 403
        )
    finally:
        app.dependency_overrides.clear()


def test_shift_edit_publish_cancel_and_conflict_versions():
    from app.auth import identity

    start = datetime(2026, 11, 16, 22, tzinfo=timezone.utc)
    p = {
        "subject": "seller",
        "start": start.isoformat(),
        "end": (start + timedelta(hours=8)).isoformat(),
        "break_minutes": 60,
        "published": False,
    }
    result = post("shifts", p).json()
    shift_id = result["id"]
    assert result["version"] == 1
    app.dependency_overrides[identity] = lambda: {"sub": "seller"}
    try:
        assert client.get("/api/v1/stores/a/shifts", headers=HEAD).json() == []
    finally:
        app.dependency_overrides.clear()
    updated = {**p, "published": True, "version": 1}
    assert (
        client.put(
            "/api/v1/stores/a/shifts/" + shift_id, headers=HEAD, json=updated
        ).json()["version"]
        == 2
    )
    assert (
        client.put(
            "/api/v1/stores/a/shifts/" + shift_id, headers=HEAD, json=updated
        ).status_code
        == 409
    )
    app.dependency_overrides[identity] = lambda: {"sub": "seller"}
    try:
        assert len(client.get("/api/v1/stores/a/shifts", headers=HEAD).json()) == 1
        assert (
            client.put(
                "/api/v1/stores/a/shifts/" + shift_id,
                headers=HEAD,
                json={**updated, "version": 2},
            ).status_code
            == 403
        )
        assert (
            client.delete(
                "/api/v1/stores/a/shifts/" + shift_id + "?version=2", headers=HEAD
            ).status_code
            == 403
        )
    finally:
        app.dependency_overrides.clear()
    assert (
        client.delete(
            "/api/v1/stores/a/shifts/" + shift_id + "?version=1", headers=HEAD
        ).status_code
        == 409
    )
    assert (
        client.delete(
            "/api/v1/stores/a/shifts/" + shift_id + "?version=2", headers=HEAD
        ).status_code
        == 200
    )
    assert client.get("/api/v1/stores/a/shifts", headers=HEAD).json() == []
    with Session() as db:
        assert db.get(Record, shift_id).data["cancelled"] is True
        assert (
            db.query(Event)
            .filter(
                Event.kind.in_(["shift.created", "shift.updated", "shift.cancelled"])
            )
            .count()
            == 3
        )
    assert post("shifts", p, "recreate-cancelled").status_code == 200


def test_cross_store_shift_overlap_and_cross_tenant_edit_denial():
    with Session.begin() as db:
        db.add(Store(id="a2", tenant_id="a", name="A2", slug="a2"))
        db.flush()
        db.add_all(
            [
                Membership(
                    subject="demo-owner",
                    name="Owner",
                    tenant_id="a",
                    store_id="a2",
                    role="owner",
                ),
                Membership(
                    subject="seller",
                    name="Seller",
                    tenant_id="a",
                    store_id="a2",
                    role="salesperson",
                ),
            ]
        )
    start = datetime(2026, 11, 16, 22, tzinfo=timezone.utc)
    p = {
        "subject": "seller",
        "start": start.isoformat(),
        "end": (start + timedelta(hours=8)).isoformat(),
    }
    result = post("shifts", p).json()
    assert (
        client.post("/api/v1/stores/a2/shifts", headers=HEAD, json=p).status_code == 409
    )
    assert (
        client.put(
            "/api/v1/stores/b/shifts/" + result["id"],
            headers=HEAD,
            json={**p, "version": 1},
        ).status_code
        == 403
    )


def test_delegated_member_admin_cannot_escalate_or_remove_owner():
    from app.auth import identity

    with Session.begin() as db:
        m = db.query(Membership).filter_by(subject="seller").one()
        m.permissions = ["members:write"]
    owner = next(
        m
        for m in client.get("/api/v1/stores/a/members", headers=HEAD).json()
        if m["subject"] == "demo-owner"
    )
    app.dependency_overrides[identity] = lambda: {"sub": "seller"}
    try:
        assert (
            client.put(
                "/api/v1/stores/a/members",
                headers=HEAD,
                json={"subject": "new", "name": "New", "role": "owner"},
            ).status_code
            == 403
        )
        assert (
            client.put(
                "/api/v1/stores/a/members",
                headers=HEAD,
                json={"subject": "seller", "name": "Seller", "role": "owner"},
            ).status_code
            == 403
        )
        assert (
            client.put(
                "/api/v1/stores/a/members",
                headers=HEAD,
                json={"subject": "new", "name": "New", "role": "salesperson"},
            ).status_code
            == 200
        )
        assert (
            client.delete(
                "/api/v1/stores/a/members/" + owner["id"], headers=HEAD
            ).status_code
            == 403
        )
    finally:
        app.dependency_overrides.clear()


def test_attendance_correction_requires_explicit_permission_and_preserves_record():
    from app.auth import identity

    assert post("attendance", {"action": "start"}).status_code == 200
    with Session() as db:
        event = db.query(Event).filter_by(kind="attendance.start").one()
        event_id = event.id
        original = event.data
    payload = {
        "reason": "Registro revisado pelo responsável",
        "data": {"note": "Conferido"},
    }
    app.dependency_overrides[identity] = lambda: {"sub": "seller"}
    try:
        assert (
            client.post(
                "/api/v1/stores/a/events/" + event_id + "/corrections",
                headers=HEAD,
                json=payload,
            ).status_code
            == 403
        )
    finally:
        app.dependency_overrides.clear()
    with Session.begin() as db:
        db.query(Membership).filter_by(subject="seller").one().permissions = [
            "attendance:correct"
        ]
    app.dependency_overrides[identity] = lambda: {"sub": "seller"}
    try:
        assert (
            client.post(
                "/api/v1/stores/a/events/" + event_id + "/corrections",
                headers=HEAD,
                json=payload,
            ).status_code
            == 200
        )
    finally:
        app.dependency_overrides.clear()
    with Session() as db:
        assert db.get(Event, event_id).data == original
        assert db.query(Event).filter_by(kind="attendance.correction").count() == 1


def test_queue_configuration_independent_of_shift_entitlement():
    with Session.begin() as db:
        db.get(Tenant, "a").modules = ["queue"]
    assert (
        client.put(
            "/api/v1/stores/a/queue/config", headers=HEAD, json={"strategy": "fifo"}
        ).status_code
        == 200
    )
    assert client.get("/api/v1/stores/a/shifts", headers=HEAD).status_code == 403
