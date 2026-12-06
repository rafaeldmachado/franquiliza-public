"""Health summaries group the whole scoped dataset, not the current detail page."""

from uuid import UUID
from datetime import datetime, timedelta
from sqlalchemy import insert, select
from test_operations import data, client, HEAD  # noqa: F401
from test_erp import erp_environment  # noqa: F401
from app.db import Connection, Session, now
from app.erp_models import RateLimit, SyncStream
from app.integrations.client import rate_key

BASE = "/api/v1/stores/a/connections/conn-a/streams"


def populate():
    with Session.begin() as db:
        db.get(Connection, "conn-a").config = {
            "resources": ["goods_invoices", "price_lists", "products", "sales_orders"]
        }
        db.add_all(
            [
                Connection(
                    id="other-source",
                    tenant_id="a",
                    store_id="a",
                    branch_id="2",
                    credentials="",
                    config={},
                ),
                Connection(
                    id="foreign-source",
                    tenant_id="b",
                    store_id="b",
                    branch_id="1",
                    credentials="",
                    config={},
                ),
            ]
        )
        db.flush()
        records = []
        for i in range(150):
            status = "completed" if i < 130 else "pending"
            if i == 148:
                status = "running"
            if i == 149:
                status = "failed"
            records.append(
                dict(
                    id=str(UUID(int=i + 1)),
                    tenant_id="a",
                    store_id="a",
                    connection_id="conn-a",
                    resource=f"invoice_xml:{i + 1}",
                    status=status,
                    rows=1 if status == "completed" else 0,
                    last_success_at=now() if status == "completed" else None,
                    error="http_403" if status == "failed" else None,
                )
            )
        for i, resource in enumerate(
            [
                "invoice_cancel_xml:10",
                "invoice_cancel_xml:20",
                "invoice_cancel_xml:30",
                "prices:1",
                "prices:2",
                "prices:3",
                "products",
            ]
        ):
            records.append(
                dict(
                    id=str(UUID(int=1000 + i)),
                    tenant_id="a",
                    store_id="a",
                    connection_id="conn-a",
                    resource=resource,
                    status="completed",
                    rows=1,
                    error=None,
                )
            )
        for i, (connection, tenant, store) in enumerate(
            [("other-source", "a", "a"), ("foreign-source", "b", "b")]
        ):
            records.append(
                dict(
                    id=str(UUID(int=2000 + i)),
                    tenant_id=tenant,
                    store_id=store,
                    connection_id=connection,
                    resource="invoice_xml:1",
                    status="failed",
                    rows=0,
                    error="http_403",
                )
            )
        db.execute(insert(SyncStream), records)


def test_summary_aggregates_before_pagination_and_keeps_late_failures_visible():
    populate()
    response = client.get(BASE + "/summary?limit=1", headers=HEAD)
    assert response.status_code == 200, response.text
    result = response.json()
    assert len(result["items"]) == 1
    fiscal = result["items"][0]
    assert fiscal["resource"] == "fiscal_files"
    assert fiscal["stream_count"] == 153
    assert fiscal["completed_count"] == 133
    assert fiscal["running_count"] == 1
    assert fiscal["pending_count"] == 18
    assert fiscal["failed_count"] == 1
    assert fiscal["status"] == "failed" and fiscal["error"] == "http_403"
    assert fiscal["rows"] == 133 and fiscal["quarantine_count"] == 0
    assert fiscal["last_success_at"]
    second = client.get(
        BASE + "/summary",
        params={"after": result["next_cursor"], "limit": 1},
        headers=HEAD,
    ).json()
    assert second["items"][0]["resource"] == "price_items"
    assert second["items"][0]["stream_count"] == 3
    assert second["items"][0]["status"] == "completed"
    third = client.get(
        BASE + "/summary",
        params={"after": second["next_cursor"], "limit": 1},
        headers=HEAD,
    ).json()
    assert third["items"][0]["resource"] == "products"
    assert third["next_cursor"] is None
    # Recovery updates the projection without mutating, removing or duplicating any file task.
    with Session.begin() as db:
        row = db.get(SyncStream, str(UUID(int=150)))
        row.status = "completed_with_errors"
        row.quarantine_count = 1
        row.error = None
    fiscal = client.get(BASE + "/summary", headers=HEAD).json()["items"][0]
    assert fiscal["status"] == "running" and fiscal["failed_count"] == 0
    assert fiscal["warning_count"] == 1 and fiscal["quarantine_count"] == 1


def test_next_retry_is_shown_for_enabled_imports_and_uses_earliest_group_time():
    populate()
    first_retry = now() + timedelta(minutes=2)
    with Session.begin() as db:
        connection = db.get(Connection, "conn-a")
        connection.config = {"resources": ["goods_invoices", "products"]}
        file = db.get(SyncStream, str(UUID(int=149)))
        file.status = "partial"
        file.error = "invalid_json"
        file.next_poll_at = first_retry
        db.get(SyncStream, str(UUID(int=150))).next_poll_at = first_retry + timedelta(
            hours=1
        )

    fiscal = client.get(BASE + "/summary", headers=HEAD).json()["items"][0]
    assert datetime.fromisoformat(fiscal["next_retry_at"]) == first_retry
    details = client.get(
        BASE + "?group=fiscal_files&issues_only=true", headers=HEAD
    ).json()["items"]
    assert datetime.fromisoformat(details[0]["next_retry_at"]) == first_retry
    assert datetime.fromisoformat(details[1]["next_retry_at"]) > first_retry

    with Session.begin() as db:
        db.get(Connection, "conn-a").paused = True
    fiscal = client.get(BASE + "/summary", headers=HEAD).json()["items"][0]
    assert fiscal["next_retry_at"] is None


def test_disabled_resources_leave_health_but_keep_history():
    populate()
    with Session.begin() as db:
        connection = db.get(Connection, "conn-a")
        db.add(
            SyncStream(
                tenant_id="a",
                store_id="a",
                connection_id=connection.id,
                resource="sale_configurations",
                status="failed",
                error="http_404",
            )
        )
        connection.config = {
            "resources": [*connection.config["resources"], "sale_configurations"]
        }
    initial = client.get(BASE + "/summary", headers=HEAD).json()["items"]
    assert any(
        row["resource"] == "sale_configurations" and row["error"] == "http_404"
        for row in initial
    )

    settings = "/api/v1/stores/a/connections/conn-a"
    assert (
        client.patch(
            settings, headers=HEAD, json={"resources": ["products"]}
        ).status_code
        == 200
    )
    page = client.get(BASE + "/summary?limit=1&order=status", headers=HEAD).json()
    assert [row["resource"] for row in page["items"]] == ["products"]
    assert page["next_cursor"] is None
    details = client.get(
        BASE + "?group=fiscal_files&enabled_only=true", headers=HEAD
    ).json()
    assert details == {"items": [], "next_cursor": None}
    history = client.get(BASE + "?limit=200", headers=HEAD).json()["items"]
    (sale,) = (row for row in history if row["resource"] == "sale_configurations")
    assert sale["error"] == "http_404" and sale["next_retry_at"] is None
    assert len(history) == 158

    assert (
        client.patch(
            settings,
            headers=HEAD,
            json={"resources": ["products", "sale_configurations"]},
        ).status_code
        == 200
    )
    page = client.get(BASE + "/summary?limit=1&order=status", headers=HEAD).json()
    assert page["items"][0]["resource"] == "sale_configurations"
    assert page["items"][0]["next_retry_at"]


def test_group_details_are_bounded_scoped_and_filterable():
    populate()
    response = client.get(BASE + "?group=fiscal_files&limit=25", headers=HEAD)
    assert response.status_code == 200, response.text
    page = response.json()
    assert len(page["items"]) == 25 and page["next_cursor"]
    assert all(
        row["resource"].startswith(("invoice_xml:", "invoice_cancel_xml:"))
        for row in page["items"]
    )
    next_page = client.get(
        BASE,
        params={"group": "fiscal_files", "limit": 25, "after": page["next_cursor"]},
        headers=HEAD,
    ).json()
    assert not {row["id"] for row in page["items"]} & {
        row["id"] for row in next_page["items"]
    }
    issues = client.get(
        BASE + "?group=fiscal_files&issues_only=true", headers=HEAD
    ).json()["items"]
    assert len(issues) == 1 and issues[0]["id"] == str(UUID(int=150))
    assert (
        len(client.get(BASE + "?group=price_items", headers=HEAD).json()["items"]) == 3
    )
    # Existing callers retain the original detailed endpoint semantics.
    assert len(client.get(BASE + "?limit=200", headers=HEAD).json()["items"]) == 157
    assert client.get(BASE + "?group=unknown", headers=HEAD).status_code == 422
    assert client.get(BASE + "/summary?limit=201", headers=HEAD).status_code == 422
    assert (
        client.get(
            "/api/v1/stores/a/connections/foreign-source/streams/summary", headers=HEAD
        ).status_code
        == 404
    )
    assert (
        client.get(
            "/api/v1/stores/b/connections/foreign-source/streams/summary", headers=HEAD
        ).status_code
        == 403
    )
    with Session.begin() as db:
        from app.db import Membership

        member = db.scalar(select(Membership).where(Membership.subject == "demo-owner"))
        member.role = "salesperson"
    assert client.get(BASE + "/summary", headers=HEAD).status_code == 403
    assert client.get(BASE + "?group=fiscal_files", headers=HEAD).status_code == 403


def test_summary_distinguishes_active_cooldown_from_historical_job_errors():
    populate()
    assert client.get(BASE + "/summary", headers=HEAD).json()["rate_limit"] == {
        "blocked_until": None
    }
    with Session.begin() as db:
        db.add(RateLimit(id=rate_key(), blocked_until=now() + timedelta(minutes=3)))
        row = db.get(SyncStream, str(UUID(int=150)))
        row.status = "partial"
        row.error = "rate_limited"
    result = client.get(BASE + "/summary", headers=HEAD).json()
    assert result["rate_limit"]["blocked_until"]
    issues = client.get(
        BASE + "?group=fiscal_files&issues_only=true", headers=HEAD
    ).json()["items"]
    assert len(issues) == 1 and issues[0]["error"] == "rate_limited"
    with Session.begin() as db:
        db.get(RateLimit, rate_key()).blocked_until = now() - timedelta(seconds=1)
    result = client.get(BASE + "/summary", headers=HEAD).json()
    assert result["rate_limit"]["blocked_until"] is None
    assert result["items"][0]["pending_count"] == 19


def test_status_order_sorts_before_pagination_and_preserves_legacy_order():
    populate()
    with Session.begin() as db:
        db.add(
            SyncStream(
                tenant_id="a",
                store_id="a",
                connection_id="conn-a",
                resource="sales_orders",
                status="pending",
            )
        )
    cursor = None
    summaries = []
    while True:
        response = client.get(
            BASE + "/summary",
            params={
                "order": "status",
                "limit": 1,
                **({"after": cursor} if cursor else {}),
            },
            headers=HEAD,
        )
        assert response.status_code == 200, response.text
        page = response.json()
        summaries += page["items"]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert [r["resource"] for r in summaries] == [
        "fiscal_files",
        "sales_orders",
        "price_items",
        "products",
    ]
    assert [r["status_order"] for r in summaries] == [0, 4, 6, 6]
    first = client.get(
        BASE,
        params={"order": "status", "group": "fiscal_files", "limit": 1},
        headers=HEAD,
    ).json()
    assert first["items"][0]["status"] == "failed"
    page = client.get(
        BASE,
        params={
            "order": "status",
            "group": "fiscal_files",
            "limit": 25,
            "after": first["next_cursor"],
        },
        headers=HEAD,
    ).json()
    assert page["items"][0]["status"] == "running"
    assert page["items"][-1]["status"] == "completed"
    assert (
        client.get(BASE + "?order=status&after=invalid", headers=HEAD).status_code
        == 422
    )
    assert (
        client.get(
            BASE + "/summary?order=status&after=99:products", headers=HEAD
        ).status_code
        == 422
    )
    assert client.get(BASE + "?after=invalid", headers=HEAD).status_code == 422
