"""On-demand reconciliation against the full archived bank and inventory fixture."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from test_operations import data  # noqa: F401

from app.bank_models import (
    BankAccount,
    BankBalanceObservation,
    BankStatement,
    BankTransaction,
)
from app.bi.contracts import ReportRequest
from app.bi.engine import dashboard
from app.bi.fixture_evidence import read_evidence
from app.bi.fixtures import seed
from app.bi.snapshot import connect_readonly, snapshot
from app.db import Session


def test_real_bank_and_sku_materialization(monkeypatch, tmp_path):
    monkeypatch.setenv("ANALYTICS_DATA_DIR", str(tmp_path / "analytics"))
    with Session.begin() as db:
        source = seed(db, "a", "a", "demo-owner")
        assert seed(db, "a", "a", "demo-owner") == source
        assert db.scalar(select(func.count()).select_from(BankAccount)) == 1
        assert db.scalar(select(func.count()).select_from(BankTransaction)) == 5143
        assert db.scalar(select(func.count()).select_from(BankStatement)) == 1
        observation = db.scalar(select(BankBalanceObservation))
        assert observation.amount == Decimal("30982.07") and not observation.confirmed
        assert observation.kind == "booked" and observation.position == "closing"
    path = snapshot("a", "a", force=True)
    with connect_readonly(path) as con:
        ledger = con.execute(
            "SELECT count(*),sum(CASE WHEN direction='incoming' THEN amount ELSE -amount END) FROM bi_finance WHERE kind='bank_transaction'"
        ).fetchone()
        assert ledger == (5143, Decimal("30982.07"))
        assert (
            con.execute(
                "SELECT count(*) FROM bi_finance WHERE kind='bank_daily_flow'"
            ).fetchone()[0]
            == 0
        )
        assert (
            con.execute("SELECT count(*) FROM bi_inventory_aggregates").fetchone()[0]
            == 9771
        )
        values = con.execute(
            "SELECT count(*),sum(positive_value),sum(positive_value) FILTER(WHERE health_bucket='healthy') FROM bi_stock_health"
        ).fetchone()
        assert values[0] == 15530
        assert abs(values[1] - Decimal("461988.63")) < Decimal(".01")
        assert abs(values[2] - Decimal("153530.26")) < Decimal(".01")
    request = ReportRequest(
        tenant_id="a",
        store_id="a",
        connection_id=source,
        topic="cash",
        start=date(2026, 9, 18),
        end=date(2026, 11, 18),
        allowed_topics=["cash", "inventory"],
        costs=True,
        margins=True,
        customer_identity=False,
        store_sales=True,
        source_connected=True,
        reference_at=datetime.fromisoformat("2026-11-18T18:58:17-03:00"),
    )
    report = dashboard(request)
    metrics = {row["id"]: row["value"] for row in report["metrics"]}
    assert Decimal(str(metrics["bank-balance"])) == Decimal("30982.07")
    transactions = read_evidence("bank")["transactions"]
    for direction, sign in [("incoming", 1), ("outgoing", -1)]:
        expected = sum(
            (
                abs(Decimal(str(row["signed_amount"])))
                for row in transactions
                if "2026-09-18" <= row["day"][:10] <= "2026-11-18"
                and (
                    row["signed_amount"] >= 0 if sign == 1 else row["signed_amount"] < 0
                )
            ),
            Decimal(0),
        )
        assert Decimal(str(metrics[direction])) == expected
    inventory = dashboard(
        request.model_copy(
            update={
                "topic": "inventory",
                "end": date(2026, 11, 19),
                "reference_cost_currency": "BRL",
            }
        )
    )
    health = next(
        metric["value"]
        for metric in inventory["metrics"]
        if metric["id"] == "stock-health"
    )
    assert abs(Decimal(str(health)) - Decimal("0.33232444")) < Decimal(".00001")
    assert Decimal(str(inventory["stock_health"]["buckets"]["healthy"])) == Decimal(
        str(health)
    )
    assert inventory["stock_health"]["observed"] == "2026-11-19"

    headlines = dashboard(
        request.model_copy(
            update={
                "topic": "overview",
                "headlines_only": True,
                "inventory_reference_date": date(2026, 11, 19),
                "reference_cost_currency": "BRL",
            }
        )
    )
    headline = {row["id"]: row["value"] for row in headlines["metrics"]}
    stock_trend = next(
        chart for chart in headlines["charts"] if chart["id"] == "inventory-groups"
    )
    assert [point["label"] for point in stock_trend["points"]] == [
        "2026-11-15",
        "2026-11-16",
        "2026-11-17",
        "2026-11-18",
    ]
    assert (
        sum(point["values"]["value"] is not None for point in stock_trend["points"])
        >= 2
    )
    assert headline["stock-health"] == health
    assert headline["cash-lowest"] is None
    assert headline["cash-lowest-with-sales"] is None
