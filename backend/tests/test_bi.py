"""Decision-support math and authorization over actual PostgreSQL→DuckDB extracts."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json

import pytest
from sqlalchemy import select
from test_operations import data, client, HEAD  # noqa: F401
from test_erp import erp_environment, ingest, product, order, balance  # noqa: F401
from app.bi import api, engine
from app.bi.catalog import TOPICS
from app.bi.contracts import ReportRequest
from app.bi.snapshot import snapshot
from app.db import Session, Membership, Record, Store

START, END = date(2026, 11, 1), date(2026, 11, 18)


@pytest.fixture
def facts(monkeypatch, tmp_path):
    monkeypatch.setenv("ANALYTICS_DATA_DIR", str(tmp_path / "analytics"))
    ingest(
        "products",
        [
            product(
                unidade="UN",
                custoReferencial="20",
                categorias=[{"nivel": "CATEGORIA", "nome": "Equipamentos"}],
            )
        ],
    )
    ingest(
        "parties",
        [
            {
                "id": 7,
                "nome": "Cliente sintético",
                "classes": ["CLIENTE"],
                "autorizaReceberWhatsapp": True,
            }
        ],
    )
    ingest(
        "sellers",
        [
            {"id": 9, "nome": "Vendedor A", "ativo": True, "terceiroId": 17},
            {"id": 10, "nome": "Vendedor B", "ativo": True, "terceiroId": 18},
        ],
    )
    for id, seller in ((1, 9), (2, 10)):
        ingest(
            "sales_orders",
            [
                order(
                    id=id,
                    horario="10:30:00",
                    representante={"id": seller},
                    valorLiquido="80.01",
                    composicaoPagamento={"valorAdiantamento": "20"},
                    itens=[
                        {
                            "produto": {"id": 1},
                            "quantidade": 2,
                            "valorTotal": "100.01",
                            "valorDesconto": "10",
                            "valorCusto": "40",
                        }
                    ],
                )
            ],
        )
    ingest("inventory_current", [balance()])
    ingest(
        "receivables",
        [
            {
                "id": 1,
                "entidade": {"id": 1},
                "valor": "100",
                "baixada": False,
                "terceiro": {"id": 7},
                "dataEmissao": "01/11/2026",
                "dataVencimento": "17/11/2026",
                "composicaoValorBaixado": {"saldoDevedor": "60"},
            }
        ],
    )
    ingest(
        "payables",
        [
            {
                "id": 1,
                "entidade": {"id": 1},
                "valor": "30",
                "baixada": False,
                "dataEmissao": "01/11/2026",
                "dataVencimento": "18/11/2026",
                "composicaoValorBaixado": {"saldoDevedor": "30"},
            }
        ],
    )
    snapshot("a", "a", force=True)
    monkeypatch.setattr(api, "fetch_report", engine.dashboard)


def request(topic, **kwargs):
    return ReportRequest(
        **(
            dict(
                tenant_id="a",
                store_id="a",
                connection_id="conn-a",
                topic=topic,
                start=START,
                end=END,
                allowed_topics=list(TOPICS),
                seller_ids=None,
                costs=True,
                margins=True,
                customer_identity=True,
                store_sales=True,
                reference_cost_currency="BRL",
            )
            | kwargs
        )
    )


def test_weekly_attendances_use_only_elapsed_store_hours(facts):
    ingest("sales_orders", [
        order(id=11, data="16-11-2026", horario="15:00:00"),
        order(id=12, data="18-11-2026", horario="20:00:00"),
        order(id=13, data="18-11-2026", horario="11:00:00", cancelado=True),
        order(id=14, data="10-11-2026", horario="12:00:00"),
    ])
    snapshot("a", "a", force=True)
    now = datetime.fromisoformat("2026-11-18T17:30:00+00:00")

    def attendance(**settings):
        query = request("sales", **{
            "attendance_hours": (9, 19),
            "reference_at": now, **settings,
        })
        chart = next(chart for chart in engine.dashboard(query)["charts"]
                     if chart["id"] == "weekly-attendances")
        return chart, {point["label"]: point["values"] for point in chart["points"]}

    chart, weeks = attendance()
    assert chart["format"] == "number"
    assert chart["series"] == [{"key": "attendances_per_hour", "label": "Por hora"}]
    assert chart["alternate"] == {
        "format": "integer", "series": [{"key": "attendances", "label": "Total semanal"}],
    }
    assert chart["empty_reason"] is None
    full = weeks["2026-11-09"]
    assert full["attendances"] == 1
    assert Decimal(full["attendances_per_hour"]).quantize(Decimal(".000001")) == Decimal(".014286")
    current = weeks["2026-11-16"]
    assert current["attendances"] == 3
    assert Decimal(current["attendances_per_hour"]).quantize(Decimal(".000001")) == Decimal(".117647")

    _, weeks = attendance(end=date(2026, 11, 17))
    assert weeks["2026-11-16"]["attendances"] == 3
    assert Decimal(weeks["2026-11-16"]["attendances_per_hour"]) == Decimal(".15")

    _, weeks = attendance(reference_at=datetime.fromisoformat("2026-11-19T00:00:00+00:00"))
    assert weeks["2026-11-16"]["attendances"] == 4
    assert Decimal(weeks["2026-11-16"]["attendances_per_hour"]).quantize(Decimal(".000001")) == Decimal(".133333")

    _, weeks = attendance(reference_at=datetime.fromisoformat("2026-11-16T11:00:00+00:00"))
    assert weeks["2026-11-16"] == {"attendances": 0, "attendances_per_hour": None}

    chart, weeks = attendance(attendance_hours=None)
    assert chart["series"] == [{"key": "attendances_per_hour", "label": "Por hora"}]
    assert "Configurações da loja" in chart["empty_reason"]
    assert weeks["2026-11-16"] == {"attendances_per_hour": None, "attendances": 3}


@pytest.mark.parametrize(
    "published, indicator, expected_rate",
    [
        ("10:00-22:00", None, Decimal(".070175")),
        ("10:00-22:00", [9, 19], Decimal(".078431")),
        ("Seg–Sáb 10:00-22:00", None, None),
    ],
)
def test_weekly_attendances_use_configured_or_public_daily_hours(facts, monkeypatch, published, indicator, expected_rate):
    with Session.begin() as db:
        store = db.get(Store, "a")
        store.settings = {**store.settings, "hours": published, "bi_trading_hours": indicator}

    def fetch(authorized):
        assert (authorized.open_hour, authorized.close_hour) == tuple(indicator or (0, 24))
        return engine.dashboard(authorized.model_copy(update={
            "reference_at": datetime.fromisoformat("2026-11-18T17:30:00+00:00")
        }))

    monkeypatch.setattr(api, "fetch_report", fetch)
    response = client.get(f"/api/v1/stores/a/bi/sales?start={START}&end={END}", headers=HEAD)
    assert response.status_code == 200, response.text
    attendance = next(chart for chart in response.json()["charts"] if chart["id"] == "weekly-attendances")
    point = next(point["values"] for point in attendance["points"] if point["label"] == "2026-11-16")
    assert point["attendances"] == 2
    rate = point["attendances_per_hour"]
    assert (Decimal(rate).quantize(Decimal(".000001")) if rate is not None else None) == expected_rate


def test_weekly_attendances_apply_weekday_hours_and_dated_exceptions(facts, monkeypatch):
    ingest("sales_orders", [
        order(id=20, data="18-12-2026", horario="14:00:00"),
        order(id=21, data="21-12-2026", horario="12:00:00"),
        order(id=22, data="23-12-2026", horario="23:15:00"),
        order(id=23, data="23-12-2026", horario="23:45:00"),
    ])
    snapshot("a", "a", force=True)
    settings = {
        "hours": "10:00-22:00",
        "attendance_schedule": {
            "weekdays": {"1": None, "2": {"opening": "10:00", "closing": "20:00"}},
            "exceptions": {
                "2026-12-20": None,
                "2026-12-23": {"opening": "10:00", "closing": "24:00"},
            },
        },
    }
    details = client.put("/api/v1/stores/a/details", headers=HEAD, json=settings)
    assert details.status_code == 200, details.text

    def attendance_at(stamp):
        def fetch(authorized):
            return engine.dashboard(authorized.model_copy(update={
                "reference_at": datetime.fromisoformat(stamp),
            }))

        monkeypatch.setattr(api, "fetch_report", fetch)
        report = client.get("/api/v1/stores/a/bi/sales?start=2026-12-01&end=2026-12-23", headers=HEAD)
        assert report.status_code == 200, report.text
        chart = next(c for c in report.json()["charts"] if c["id"] == "weekly-attendances")
        return {point["label"]: point["values"] for point in chart["points"]}

    # Wednesday 23:30 local. Monday contributed 12h, Tuesday was closed,
    # and Wednesday's exception contributes 13.5h and two orders are recorded.
    weeks = attendance_at("2026-12-24T02:30:00+00:00")
    previous = weeks["2026-12-14"]
    # The regular Wednesday was 10h, and Tuesday and Sunday were closed.
    assert previous["attendances"] == 1
    assert float(previous["attendances_per_hour"]) == pytest.approx(1 / 58)
    partial = weeks["2026-12-21"]
    assert partial["attendances"] == 2
    assert float(partial["attendances_per_hour"]) == pytest.approx(2 / 25.5)

    historical = attendance_at("2026-12-28T15:00:00+00:00")["2026-12-21"]
    assert historical["attendances"] == 3
    assert float(historical["attendances_per_hour"]) == pytest.approx(3 / 26)


@pytest.mark.parametrize("topic", ["overview", *TOPICS])
def test_every_topic_executes_over_scoped_canonical_snapshot(facts, topic):
    result = engine.dashboard(request(topic))
    assert result["metrics"] and result["meta"]["topic"] == topic
    assert result["meta"]["connection_id"] == "conn-a"


def test_exact_adjusted_sales_are_not_multiplied_by_related_facts(facts):
    result = engine.dashboard(request("sales"))
    metrics = {item["id"]: item["value"] for item in result["metrics"]}
    assert Decimal(metrics["revenue"]) == Decimal("120.02")
    assert metrics["transactions"] == 2
    assert Decimal(metrics["units-per-sale"]) == 2


def test_headlines_use_the_store_clock_and_current_authorization(facts, monkeypatch):
    def fetch(authorized):
        return engine.dashboard(
            authorized.model_copy(
                update={
                    "reference_at": datetime.fromisoformat("2026-11-18T20:00:00+00:00"),
                }
            )
        )

    monkeypatch.setattr(api, "fetch_report", fetch)
    url = "/api/v1/stores/a/bi/headlines?start=2025-01-01&end=2025-02-01&search=missing"
    owner = client.get(url, headers=HEAD)
    assert (
        owner.status_code == 200
        and owner.headers["Cache-Control"] == "private, no-store"
    )
    assert owner.json()["meta"]["start"] == "2026-11-01"
    assert Decimal(metrics(owner.json())["sales-mtd"]) == Decimal("120.02")
    assert client.get("/api/v1/stores/b/bi/headlines", headers=HEAD).status_code == 403
    with Session.begin() as db:
        owner = db.scalar(select(Membership).where(Membership.subject == "demo-owner"))
        owner.role = "manager"
    manager = client.get(url, headers=HEAD)
    assert manager.status_code == 200
    items = metrics(manager.json())
    assert {"sales-mtd", "stock-health", "customer-retention"} <= set(items)
    assert not {"cash-lowest", "working-capital"} & set(items)


@pytest.mark.parametrize(
    "role",
    ["manager", "coordinator", "salesperson", "operations", "procurement", "marketing"],
)
def test_non_financial_roles_cannot_read_financial_bff_topics(facts, role):
    with Session.begin() as db:
        member = db.scalar(
            select(Membership).where(
                Membership.subject == "demo-owner", Membership.store_id == "a"
            )
        )
        member.role = role
    catalog = client.get("/api/v1/stores/a/bi/catalog", headers=HEAD)
    assert catalog.status_code == 200, catalog.text
    assert not {"working-capital", "cash", "receivables", "payables"} & {
        item["id"] for item in catalog.json()["topics"]
    }
    for topic in ("working-capital", "cash", "receivables", "payables"):
        response = client.get(
            f"/api/v1/stores/a/bi/{topic}?start={START}&end={END}", headers=HEAD
        )
        assert response.status_code == 403


def test_bff_rejects_cross_store_and_wrong_source(facts):
    assert (
        client.get(
            f"/api/v1/stores/b/bi/sales?start={START}&end={END}", headers=HEAD
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/stores/a/bi/sales?start={START}&end={END}&connection_id=foreign",
            headers=HEAD,
        ).status_code
        == 404
    )


def metrics(result):
    return {item["id"]: item["value"] for item in result["metrics"]}


def change_role(role):
    with Session.begin() as db:
        member = db.scalar(
            select(Membership).where(
                Membership.subject == "demo-owner", Membership.store_id == "a"
            )
        )
        member.role = role


def read(topic, **params):
    return client.get(
        f"/api/v1/stores/a/bi/{topic}",
        params={"start": str(START), "end": str(END), **params},
        headers=HEAD,
    )


def test_live_seller_assignment_is_not_cached_in_snapshot(facts):
    change_role("salesperson")
    assert metrics(read("sales").json())["transactions"] == 0
    with Session.begin() as db:
        db.add(
            Record(
                tenant_id="a",
                store_id="a",
                kind="erp_identity_link",
                source_id="conn-a:sellers:9",
                data={
                    "connection_id": "conn-a",
                    "resource": "sellers",
                    "external_id": "9",
                    "subject": "demo-owner",
                },
            )
        )
    first = read("sales").json()
    assert metrics(first)["revenue"] == "60.01000000"
    assert "Cliente sintético" not in json.dumps(first, ensure_ascii=False)
    assert "margin" not in metrics(first)
    assert len(first["tables"][0]["rows"]) == 1
    with Session.begin() as db:
        link = db.scalar(select(Record).where(Record.kind == "erp_identity_link"))
        link.data = {**link.data, "subject": "someone-else"}
    assert metrics(read("sales").json())["transactions"] == 0


def test_manager_receives_no_costs_or_margin_but_keeps_sales(facts):
    change_role("manager")
    sales = read("sales").json()
    assert metrics(sales)["transactions"] == 2
    assert "margin" not in metrics(sales)
    assert "cost" not in sales["tables"][0]["rows"][0]
    grouped = engine.dashboard(
        request("sales", facet="classification:CATEGORIA", costs=False, margins=True)
    )
    assert grouped["dimensions"]
    assert all("cost" not in row for t in grouped["tables"] for row in t["rows"])
    inventory = read("inventory", facet="classification:CATEGORIA").json()
    assert "reference-value" not in metrics(inventory)
    assert all(
        "cost" not in row for table in inventory["tables"] for row in table["rows"]
    )


def test_procurement_assortment_and_forecast_do_not_expose_sales_values(facts):
    change_role("procurement")
    result = read("inventory", facet="classification:CATEGORIA").json()
    table = next(item for item in result["tables"] if item["id"] == "assortment")
    assert table["rows"] and all(
        "commercial_sales" not in row and "cost" not in row for row in table["rows"]
    )
    forecast = read("forecast").json()
    assert forecast["units"] == ["UN"]
    assert forecast["metrics"][0]["format"] == "number"
    assert read("sales").status_code == 403


@pytest.mark.parametrize(
    "topic", ["working-capital", "cash", "receivables", "payables"]
)
def test_finance_role_has_authorized_financial_views(facts, topic):
    change_role("finance")
    assert read(topic).status_code == 200


def test_cash_does_not_invent_bank_balances_or_turn_titles_into_cash(facts):
    result = engine.dashboard(request("cash"))
    assert metrics(result)["bank-balance"] is None
    assert metrics(result)["incoming"] is None
    assert (
        metrics(engine.dashboard(request("receivables")))["outstanding"]
        == "60.00000000"
    )


def test_cash_scenarios_use_net_card_schedule_without_counting_the_title_twice(facts):
    from app.erp_models import FinanceEntry, Obligation, PaymentComponent, SyncStream

    stamp = datetime(2026, 11, 18, 23, tzinfo=timezone.utc)
    with Session.begin() as db:
        ar, ap = db.scalars(
            select(Obligation).order_by(Obligation.direction.desc())
        ).all()
        ar.due_date = END + timedelta(days=2)
        ap.due_date = END + timedelta(days=3)
        db.add(
            PaymentComponent(
                id="scheduled-installment",
                tenant_id="a",
                store_id="a",
                connection_id="conn-a",
                obligation_id=ar.id,
                component_key="scheduled-installment",
                kind="expected_card_receipt",
                method="card",
                scheduled_on=ar.due_date,
                gross=Decimal("60"),
                net=Decimal("57"),
            )
        )
        for resource in ["receivables", "payables"]:
            db.add(
                SyncStream(
                    tenant_id="a",
                    store_id="a",
                    connection_id="conn-a",
                    resource=resource,
                    status="completed",
                    last_success_at=stamp,
                )
            )
        db.add(
            FinanceEntry(
                tenant_id="a",
                store_id="a",
                entry_type="bank_balance",
                direction="balance",
                amount=Decimal("100"),
                business_date=END,
                description="Synthetic dated balance",
                status="confirmed",
                attributes={"account_id": "verified-bank"},
            )
        )
    snapshot("a", "a", force=True)
    report = engine.dashboard(
        request(
            "cash",
            start=END + timedelta(days=1),
            end=END + timedelta(days=7),
            reference_at=stamp,
        )
    )
    points = report["charts"][0]["points"]
    assert [Decimal(point["values"]["without_sales"]) for point in points[:3]] == [
        Decimal("100"),
        Decimal("157"),
        Decimal("127"),
    ]
    assert metrics(report)["cash-lowest"] == "100.00000000"
    assert all(point["values"]["with_sales"] is None for point in points)


def test_projected_sale_cash_uses_net_receipts_at_observed_settlement_lag():
    import duckdb

    from app.bi.cash_projection import projected_settlements

    with duckdb.connect() as con:
        con.execute("SET VARIABLE bi_source='scoped'")
        con.execute("""CREATE TABLE bi_streams AS SELECT 'scoped' AS connection_id,
          'sales_orders' AS resource, TIMESTAMP '2026-11-18' AS last_success_at,
          0 AS quarantine_count, 'completed' AS status""")
        con.execute(
            "CREATE TABLE bi_errors(connection_id VARCHAR, resource VARCHAR, errors INTEGER)"
        )
        con.execute("""CREATE TABLE s AS SELECT day::DATE AS day, day::VARCHAR AS provision_id,
          100::DECIMAL(18,2) AS revenue FROM generate_series(
            DATE '2026-08-20', DATE '2026-11-17', INTERVAL 1 DAY
          ) t(day)""")
        con.execute(
            "CREATE TABLE o AS SELECT provision_id AS id, provision_id, 'receivable' AS direction FROM s"
        )
        con.execute("""CREATE TABLE r AS SELECT provision_id AS obligation_id, 'card' AS method,
          day+2 AS scheduled_on, revenue AS gross, revenue-5 AS net FROM s""")
        days = [END + timedelta(days=offset) for offset in range(1, 8)]
        settlements = projected_settlements(con, request("cash"), END, days)
        assert [settlements[day] for day in days] == [0, 0, 95, 95, 95, 95, 95]


def test_unknown_outstanding_is_not_inferred_from_principal(facts):
    from app.erp_models import Obligation

    with Session.begin() as db:
        obligation = db.scalar(
            select(Obligation).where(Obligation.direction == "receivable")
        )
        obligation.outstanding = None
    snapshot("a", "a", force=True)
    result = engine.dashboard(request("receivables"))
    assert metrics(result)["outstanding"] is None
    assert result["tables"][0]["rows"][0]["principal"] == "100.00000000"


def test_bank_import_revisions_are_not_counted_twice(facts):
    from app.erp_models import FinanceEntry

    with Session.begin() as db:
        for key, amount in [("old", "25"), ("new", "30")]:
            db.add(
                FinanceEntry(
                    id=key,
                    tenant_id="a",
                    store_id="a",
                    entry_type="bank_transaction",
                    direction="incoming",
                    amount=Decimal(amount),
                    business_date=END,
                    description="Synthetic bank",
                    status="reconciled",
                    external_reference="bank-1",
                    attributes={"account_id": "account-a"},
                )
            )
        db.add(
            FinanceEntry(
                tenant_id="a",
                store_id="a",
                entry_type="bank_balance",
                direction="balance",
                amount=Decimal("500"),
                business_date=END,
                description="Synthetic balance",
                status="reconciled",
                attributes={"account_id": "account-a"},
            )
        )
        db.add(
            FinanceEntry(
                tenant_id="a",
                store_id="a",
                entry_type="bank_daily_flow",
                direction="incoming",
                amount=Decimal("30"),
                business_date=END,
                description="Synthetic daily aggregate",
                status="posted",
                external_reference="aggregate-bank-1",
                attributes={"account_id": "account-a"},
            )
        )
    snapshot("a", "a", force=True)
    result = engine.dashboard(request("cash"))
    assert metrics(result)["incoming"] == "30.00000000"
    assert metrics(result)["bank-balance"] == "500.00000000"
    capital = engine.dashboard(request("working-capital"))
    curve = next(
        c for c in capital["charts"] if c["id"] == "contractual-working-capital"
    )
    assert Decimal(curve["points"][-1]["values"]["bank_flow"]) == 30
    assert len(result["tables"][0]["rows"]) == 1


def test_missing_source_and_currency_never_fall_back_to_all_facts(facts):
    assert (
        metrics(engine.dashboard(request("sales", connection_id=None)))["transactions"]
        == 0
    )
    assert (
        metrics(engine.dashboard(request("sales", currency="USD")))["transactions"] == 0
    )


def test_cancelled_sales_are_kept_separate_from_revenue(facts):
    ingest("sales_orders", [order(id=3, cancelado=True)])
    snapshot("a", "a", force=True)
    result = metrics(engine.dashboard(request("sales")))
    assert result["transactions"] == 2 and result["cancellations"] == 1
    assert result["revenue"] == "120.02000000"


def test_mixed_units_disable_units_per_sale(facts):
    ingest("products", [product(id=2, unidade="KG")])
    ingest(
        "sales_orders",
        [
            order(
                id=3,
                itens=[{"produto": {"id": 2}, "quantidade": "0.5", "valorTotal": "20"}],
            )
        ],
    )
    snapshot("a", "a", force=True)
    assert metrics(engine.dashboard(request("sales")))["units-per-sale"] is None


def test_as_of_inventory_never_uses_a_future_current_balance(facts):
    result = engine.dashboard(request("inventory", end=START))
    assert result["tables"][0]["rows"] == []


def test_customer_search_does_not_bypass_date_or_identity_scope(facts):
    result = engine.dashboard(request("customers", search="does-not-match"))
    assert result["tables"][0]["rows"] == []
    hidden = engine.dashboard(request("customers", customer_identity=False))
    assert "Cliente sintético" not in json.dumps(hidden, ensure_ascii=False)
    row = hidden["tables"][0]["rows"][0]
    assert row["visits"] == 1 and row["orders"] == 2
    assert Decimal(row["ticket"]) == Decimal("60.01")
    assert row["last_seller"] == "Vendedor A, Vendedor B"


def test_untrusted_search_and_facet_are_bound_values(facts):
    assert (
        engine.dashboard(request("sales", search="' OR 1=1 --"))["tables"][0]["rows"]
        == []
    )
    result = engine.dashboard(
        request("inventory", facet="classification:'; DROP TABLE bi_sales; --")
    )
    assert result["tables"]
    assert metrics(engine.dashboard(request("sales")))["transactions"] == 2


def test_source_refresh_keeps_old_generation_when_row_budget_is_exceeded(
    facts, monkeypatch
):
    path = snapshot("a", "a")
    before = path.read_bytes()
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700
    monkeypatch.setenv("ANALYTICS_MAX_SOURCE_ROWS", "1")
    assert snapshot("a", "a", force=True) == path
    assert path.read_bytes() == before
    assert metrics(engine.dashboard(request("sales")))["transactions"] == 2


def test_fresh_snapshot_does_not_hide_a_paused_source(facts):
    result = engine.dashboard(request("sales", source_connected=False))
    assert result["meta"]["stale"] and result["meta"]["partial"]


def test_forecast_requires_real_history_and_is_invariant_to_future_rows():
    from datetime import timedelta
    from app.bi.forecast import forecast

    origin = END
    history = [(origin - timedelta(days=n), Decimal(100 + n % 7)) for n in range(100)]
    result = forecast(history, origin, 90)
    assert result["status"] == "estimated" and len(result["points"]) == 90
    assert result["validation_days"] == 28
    assert result == forecast(
        history + [(origin + timedelta(days=1), Decimal(999999))], origin, 90
    )
    assert forecast(history[:20], origin)["status"] == "insufficient"
    assert forecast(history + [(origin, None)], origin)["status"] == "insufficient"


def test_sales_report_receives_the_authorized_store_calendar(facts, monkeypatch):
    payload = {"forecast_calendar": {"events": [
        {"group": "local_closure", "anchor": "date", "on": "2026-11-20"}
    ]}}
    saved = client.put(
        "/api/v1/stores/a/catalog-configuration",
        headers=HEAD,
        json={"version": 0, "rules": payload},
    )
    assert saved.status_code == 200, saved.text

    calendars = {}

    def fetch(authorized):
        calendars[authorized.topic] = authorized.forecast_calendar
        return engine.dashboard(authorized)

    monkeypatch.setattr(api, "fetch_report", fetch)
    response = read("sales")
    assert response.status_code == 200, response.text
    assert calendars["sales"].events[0].on == date(2026, 11, 20)
    chart = next(item for item in response.json()["charts"] if item["id"] == "month-forecast")
    assert chart["projection_model"] == "weekday"
    assert read("purchases").status_code == 200
    assert calendars["purchases"].events == []


def test_portfolio_reauthorizes_each_store_and_excludes_other_tenants(facts):
    from app.db import Store

    with Session.begin() as db:
        db.add(Store(id="a2", tenant_id="a", name="Second store", slug="second"))
        db.flush()
        db.add(
            Membership(
                subject="demo-owner",
                name="Owner",
                tenant_id="a",
                store_id="a2",
                role="manager",
            )
        )
    result = read("portfolio").json()
    rows = result["tables"][0]["rows"]
    assert {row["store_id"] for row in rows} == {"a", "a2"}
    assert metrics(result)["ar"] == "60.00000000"
    assert "ar" not in next(row for row in rows if row["store_id"] == "a2")
    assert metrics(result)["revenue"] is None
    assert client.get("/api/v1/stores/a/bi/catalog", headers=HEAD).json()[
        "capabilities"
    ]["portfolio"]


def test_portfolio_does_not_sum_incompatible_revenue_bases(facts, monkeypatch):
    from app.bi.portfolio import consolidate

    first = engine.dashboard(request("overview", summary_only=True))
    second = json.loads(json.dumps(first))
    second["meta"]["revenue_basis"] = "commercial_net"
    entries = [
        {"id": str(i), "name": str(i), "allowed": ["sales"], "request": i}
        for i in (1, 2)
    ]
    result = consolidate(
        entries,
        lambda key: first if key == 1 else second,
        START,
        END,
        "BRL",
        "America/Sao_Paulo",
    )
    assert (
        metrics(result)["revenue"] is None
        and metrics(result)["weighted-ticket"] is None
    )
    second["meta"]["revenue_basis"] = first["meta"]["revenue_basis"]
    second["metrics"][0]["value"] = "300"
    second["metrics"][1]["value"] = 3
    result = consolidate(
        entries,
        lambda key: first if key == 1 else second,
        START,
        END,
        "BRL",
        "America/Sao_Paulo",
    )
    assert Decimal(metrics(result)["weighted-ticket"]) == Decimal("84.004")


def test_multiple_sources_require_selection_and_primary_source_is_scoped(facts):
    from app.db import Connection

    with Session.begin() as db:
        db.add(
            Connection(
                id="conn-other",
                tenant_id="a",
                store_id="a",
                branch_id="2",
                status="connected",
                config={},
            )
        )
    assert read("sales").status_code == 409
    assert read("sales", connection_id="conn-a").status_code == 200
    assert (
        client.put(
            "/api/v1/stores/a/bi/primary-source",
            headers=HEAD,
            json={"connection_id": "foreign"},
        ).status_code
        == 404
    )
    response = client.put(
        "/api/v1/stores/a/bi/primary-source",
        headers=HEAD,
        json={"connection_id": "conn-a"},
    )
    assert response.status_code == 200, response.text
    assert read("sales").status_code == 200
    change_role("manager")
    assert (
        client.put(
            "/api/v1/stores/a/bi/primary-source",
            headers=HEAD,
            json={"connection_id": "conn-other"},
        ).status_code
        == 403
    )


def test_disabled_dashboard_module_denies_bff_even_for_owner(facts):
    from app.db import Tenant

    with Session.begin() as db:
        db.get(Tenant, "a").modules = ["catalog"]
    assert read("sales").status_code == 403
    assert client.get("/api/v1/stores/a/bi/catalog", headers=HEAD).status_code == 403


def test_partial_portfolio_does_not_silently_drop_a_failed_store(facts):
    from app.bi.portfolio import consolidate

    first = engine.dashboard(request("overview", summary_only=True))
    entries = [
        {"id": str(i), "name": str(i), "allowed": ["sales"], "request": i}
        for i in (1, 2)
    ]

    def fetch(key):
        if key == 2:
            raise RuntimeError("private-error-must-not-escape")
        return first

    result = consolidate(entries, fetch, START, END, "BRL", "America/Sao_Paulo")
    assert metrics(result)["revenue"] is None
    assert result["meta"]["partial"]
    assert "private-error" not in json.dumps(result)


def test_warm_queries_serve_old_generation_while_next_snapshot_builds(
    facts, monkeypatch
):
    import importlib
    from concurrent.futures import ThreadPoolExecutor
    import threading

    module = importlib.import_module("app.bi.snapshot")
    entered, release = threading.Event(), threading.Event()
    original = module.load_table

    def slow(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(module, "load_table", slow)
    with ThreadPoolExecutor(max_workers=1) as pool:
        next_generation = pool.submit(snapshot, "a", "a", force=True)
        try:
            assert entered.wait(3)
            assert metrics(engine.dashboard(request("sales")))["transactions"] == 2
        finally:
            release.set()
        assert next_generation.result(timeout=10).exists()


def test_100000_order_warm_duckdb_query(facts, record_property):
    import duckdb

    path = snapshot("a", "a")
    with duckdb.connect(str(path)) as con:
        con.execute(
            "INSERT INTO bi_sales SELECT bi_sales.* REPLACE ('scale-'||range::VARCHAR||'-'||id AS id) FROM bi_sales CROSS JOIN range(50000)"
        )
    result = engine.dashboard(request("sales"))
    assert metrics(result)["transactions"] == 100002
    assert Decimal(metrics(result)["revenue"]) == Decimal("6001120.02")
    record_property("warm_100k_query_ms", result["meta"]["query_ms"])
    print("100002-order warm sales query: ", result["meta"]["query_ms"], "ms")


def test_preview_seed_is_explicit_synthetic_and_never_schedules_erp(monkeypatch):
    from app.bi.demo import seed
    from app.db import Connection

    with Session.begin() as db:
        with pytest.raises(RuntimeError):
            seed(db, "a", "a", "demo-owner")
        monkeypatch.setenv("FQ_ENV", "preview")
        monkeypatch.setenv("ALLOW_DEMO_AUTH", "false")
        seed(db, "a", "a", "demo-owner")
        source = db.get(Connection, "bi-demo-a")
        assert source.status == "synthetic" and source.paused and not source.credentials


def test_unknown_line_quantity_disables_pa(facts):
    from app.erp_models import DocumentLine

    with Session.begin() as db:
        line = db.scalar(select(DocumentLine))
        line.quantity = None
    snapshot("a", "a", force=True)
    assert metrics(engine.dashboard(request("sales")))["units-per-sale"] is None


def test_public_query_cannot_grant_itself_costs_or_wider_topics(facts):
    change_role("manager")
    result = read("sales", margins="true", costs="true", allowed_topics="cash").json()
    assert "margin" not in metrics(result)
    assert "cost" not in result["tables"][0]["rows"][0]
    assert read("cash", allowed_topics="cash").status_code == 403


def test_private_analytics_requires_service_credential(facts):
    from fastapi.testclient import TestClient
    from app.analytics_server import app

    internal = TestClient(app)
    payload = request("sales").model_dump(mode="json")
    assert internal.post("/report", json=payload).status_code == 403
    assert (
        internal.post(
            "/report", json=payload, headers={"X-Internal-Key": "wrong"}
        ).status_code
        == 403
    )


def test_portfolio_deadline_returns_gaps_without_waiting_for_slow_stores(monkeypatch):
    import threading
    from app.bi import portfolio

    release = threading.Event()
    monkeypatch.setattr(portfolio, "PORTFOLIO_TIMEOUT", 0.02)
    entries = [
        {"id": str(i), "name": str(i), "allowed": ["sales"], "request": i}
        for i in range(5)
    ]

    def blocked(_):
        release.wait(5)
        raise RuntimeError("slow store")

    try:
        result = portfolio.consolidate(
            entries, blocked, START, END, "BRL", "America/Sao_Paulo"
        )
        assert result["meta"]["partial"]
        assert metrics(result)["revenue"] is None
        assert all(
            row["status"] == "Tempo limite da consolidação"
            for row in result["tables"][0]["rows"]
        )
    finally:
        release.set()


def test_private_bulk_refresh_requires_key_and_publishes_scoped_generation(
    facts, monkeypatch
):
    from fastapi.testclient import TestClient
    from app.analytics_server import app
    from app.bi.snapshot import filename

    monkeypatch.setenv("INTERNAL_API_KEY", "isolated-refresh-test-key")
    internal = TestClient(app)
    path = filename("a", "a")
    before = path.stat().st_mtime_ns if path.exists() else None
    assert internal.post("/refresh?tenant_id=a&store_id=a").status_code == 403
    assert (
        internal.post(
            "/refresh?tenant_id=a&store_id=a", headers={"X-Internal-Key": "wrong"}
        ).status_code
        == 403
    )
    assert (path.stat().st_mtime_ns if path.exists() else None) == before
    response = internal.post(
        "/refresh?tenant_id=a&store_id=a",
        headers={"X-Internal-Key": "isolated-refresh-test-key"},
    )
    assert response.status_code == 200 and response.json() == {"status": "ready"}
    assert path.exists() and path.stat().st_mtime_ns != before

    # A failed bulk refresh cannot advertise the previous file as a fresh publication.
    def retain_prior(*args, **kwargs):
        return path

    monkeypatch.setattr("app.analytics_server.snapshot", retain_prior)
    assert (
        internal.post(
            "/refresh?tenant_id=a&store_id=a",
            headers={"X-Internal-Key": "isolated-refresh-test-key"},
        ).status_code
        == 503
    )
