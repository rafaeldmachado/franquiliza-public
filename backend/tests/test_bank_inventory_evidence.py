"""Bank and inventory materialization from small, deterministic inputs."""

from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal
import json
from pathlib import Path

import pytest
from sqlalchemy import func, select
from test_operations import data  # noqa: F401

from app.bank_models import (
    BankAccount,
    BankAccountAllocation,
    BankStatement,
    BankTransaction,
    BankBalanceObservation,
)
from app.banking import allocate_account, import_statement
from app.bi import fixture_evidence, fixtures
from app.bi.contracts import ReportRequest
from app.bi.engine import dashboard
from app.bi.snapshot import connect_readonly, snapshot
from app.db import Session, Store


def test_bank_and_sku_materialization(monkeypatch, tmp_path):
    sample = json.loads(
        (Path(__file__).parent / "fixtures" / "bank_inventory_evidence.json").read_text()
    )
    monkeypatch.setenv("ANALYTICS_DATA_DIR", str(tmp_path / "analytics"))
    monkeypatch.setattr(fixtures, "read_fixture", lambda: sample["retail"])
    monkeypatch.setattr(fixture_evidence, "read_evidence", sample.__getitem__)
    with Session.begin() as db:
        source = fixtures.seed(db, "a", "a", "demo-owner")
        assert fixtures.seed(db, "a", "a", "demo-owner") == source
        assert db.scalar(select(func.count()).select_from(BankAccount)) == 1
        assert db.scalar(select(func.count()).select_from(BankStatement)) == 1
        assert db.scalar(select(func.count()).select_from(BankTransaction)) == 3
        observation = db.scalar(select(BankBalanceObservation))
        assert observation.amount == Decimal("120") and not observation.confirmed
        assert (observation.kind, observation.position) == ("booked", "closing")
    path = snapshot("a", "a", force=True)
    with connect_readonly(path) as con:
        # The large legacy amounts in the sample share the typed bank account.
        ledger = con.execute(
            """SELECT kind, count(*), sum(CASE WHEN direction='incoming' THEN amount ELSE -amount END)
               FROM bi_finance WHERE kind IN ('bank_transaction', 'bank_daily_flow')
               GROUP BY kind"""
        ).fetchall()
        assert ledger == [("bank_transaction", 3, Decimal("120"))]
        assert (
            con.execute("SELECT count(*) FROM bi_inventory_aggregates").fetchone()[0]
            == 5
        )
        positions = con.execute(
            """SELECT product_id, on_hand, health_bucket, positive_value
               FROM bi_stock_health ORDER BY product_id"""
        ).fetchall()
        assert positions == [
            ("1", Decimal("4"), "healthy", Decimal("40")),
            ("2", Decimal("4"), "unknown", Decimal("40")),
            ("3", Decimal("-2"), "nonpositive", Decimal("0")),
        ]

    request = ReportRequest(
        tenant_id="a",
        store_id="a",
        connection_id=source,
        topic="cash",
        start=date(2026, 11, 15),
        end=date(2026, 11, 18),
        allowed_topics=["cash", "inventory"],
        costs=True,
        margins=True,
        customer_identity=False,
        store_sales=True,
        source_connected=True,
        reference_at=datetime.fromisoformat("2026-11-18T18:58:17-03:00"),
        reference_cost_currency="BRL",
    )
    report = dashboard(request)
    cash = {row["id"]: row["value"] for row in report["metrics"]}
    assert Decimal(str(cash["bank-balance"])) == Decimal("120")
    assert Decimal(str(cash["incoming"])) == Decimal("100")
    assert Decimal(str(cash["outgoing"])) == Decimal("30")

    observed = date(2026, 11, 19)
    inventory = dashboard(
        request.model_copy(update={"topic": "inventory", "end": observed})
    )
    metrics = {row["id"]: row["value"] for row in inventory["metrics"]}
    assert Decimal(str(metrics["stock-health"])) == Decimal("0.5")
    assert inventory["stock_health"]["observed"] == "2026-11-19"
    assert {
        key: Decimal(str(value))
        for key, value in inventory["stock_health"]["buckets"].items()
    } == {"healthy": Decimal("0.5"), "unknown": Decimal("0.5")}

    overview = dashboard(
        request.model_copy(
            update={
                "topic": "overview",
                "headlines_only": True,
                "inventory_reference_date": observed,
            }
        )
    )
    headline = {row["id"]: row["value"] for row in overview["metrics"]}
    assert headline["stock-health"] == metrics["stock-health"]
    series = next(
        chart for chart in overview["charts"] if chart["id"] == "inventory-groups"
    )
    assert [(point["label"], point["values"]["value"]) for point in series["points"]] == [
        ("2026-11-15", 1),
        ("2026-11-16", None),
        ("2026-11-17", 2),
        ("2026-11-18", 0),
    ]


def test_bank_scope_replay_corrections_and_partial_history():
    payload = {
        "captured_at": "2026-11-19T12:00:00+00:00",
        "source": "isolated-test",
        "coverage": {
            "first": "2026-11-01",
            "through": "2026-11-18",
            "complete_from_account_opening": False,
        },
        "transactions": [
            {
                "id": "credit",
                "day": "2026-11-01",
                "signed_amount": "100.00",
                "category": "PIX",
            },
            {
                "id": "debit",
                "day": "2026-11-02",
                "signed_amount": "-30.00",
                "category": "PAGAMENTO",
            },
        ],
    }
    with Session.begin() as db:
        db.add(
            BankAccount(
                id="bank",
                tenant_id="a",
                provider="test",
                label="Test account",
                currency="BRL",
                external_reference=None,
                attributes={},
            )
        )
        db.add(Store(id="c", tenant_id="a", name="C", slug="c"))
        db.flush()
        allocate_account(db, "a", "a", "bank", ".6")
        allocate_account(db, "a", "c", "bank", ".4")
        with pytest.raises(ValueError, match="ownership"):
            allocate_account(db, "a", "c", "bank", ".5")
        with pytest.raises(ValueError, match="scope"):
            allocate_account(db, "a", "b", "bank", ".1")
        with pytest.raises(ValueError, match="Unknown"):
            import_statement(db, "b", "bank", payload)
        statement = import_statement(db, "a", "bank", payload)
        assert import_statement(db, "a", "bank", payload) == statement
        polled = deepcopy(payload)
        polled["captured_at"] = "2026-11-19T12:10:00+00:00"
        assert import_statement(db, "a", "bank", polled) == statement
        assert db.scalar(select(func.count()).select_from(BankStatement)) == 1
        assert db.scalar(select(func.count()).select_from(BankTransaction)) == 2
        assert db.scalar(select(func.count()).select_from(BankBalanceObservation)) == 0
        amended = deepcopy(payload)
        amended["coverage"]["complete_from_account_opening"] = True
        amended["captured_at"] = "2026-11-19T13:00:00+00:00"
        amended["transactions"][0]["signed_amount"] = "105.00"
        import_statement(db, "a", "bank", amended)
        assert db.scalar(select(BankBalanceObservation.amount)) == Decimal("75")
        assert (
            db.get(BankStatement, statement).payload["transactions"][0]["signed_amount"]
            == "100.00"
        )
        assert db.scalar(select(func.sum(BankAccountAllocation.fraction))) == 1
        shortened = deepcopy(amended)
        shortened["captured_at"] = "2026-11-19T14:00:00+00:00"
        shortened["transactions"] = shortened["transactions"][:1]
        import_statement(db, "a", "bank", shortened)
        assert (
            db.scalar(
                select(BankTransaction.status).where(
                    BankTransaction.external_reference == "debit"
                )
            )
            == "source_missing"
        )
