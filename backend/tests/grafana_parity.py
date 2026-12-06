"""On-demand audit of canonical BI against the archived Grafana SQL."""

from datetime import date, datetime
from decimal import Decimal
import json

from test_operations import data  # noqa: F401
from app.db import Session
from app.bi import retail_sales
from app.bi.fixtures import DIRECTORY, seed
from app.bi.contracts import ReportRequest
from app.bi.catalog import TOPICS
from app.bi.engine import dashboard
from app.bi.snapshot import snapshot
from grafana_reference import load_reference, run_reference
from app.db import engine


def close(actual, expected, tolerance="0.00001"):
    if expected is None or actual is None:
        assert actual is None and expected is None, (actual, expected)
    else:
        assert abs(Decimal(str(actual)) - Decimal(str(expected))) <= Decimal(
            tolerance
        ), (actual, expected)


def test_real_grafana_fixture_matches_original_sql(monkeypatch, tmp_path):
    monkeypatch.setenv("ANALYTICS_DATA_DIR", str(tmp_path / "analytics"))
    with Session.begin() as db:
        source = seed(db, "a", "a", "demo-owner", evidence=False)
    snapshot("a", "a", force=True)
    raw = engine.raw_connection()
    try:
        fixture = load_reference(raw.driver_connection)
        queries = json.loads((DIRECTORY / "reference-queries.json").read_text())
        oracle = {
            (e["dashboard"], e["panel_id"], e["ref"]): run_reference(
                raw.driver_connection, fixture, e
            )
            for e in queries
        }
    finally:
        raw.rollback()
        raw.close()

    def reference(name, panel, ref=0):
        return oracle[name, panel, ref]

    def request(topic, **kwargs):
        return ReportRequest(
            tenant_id="a",
            store_id="a",
            connection_id=source,
            topic=topic,
            start=date(2026, 9, 18),
            end=date(2026, 11, 18),
            allowed_topics=list(TOPICS),
            seller_ids=None,
            costs=True,
            margins=True,
            customer_identity=True,
            store_sales=True,
            reference_cost_currency="BRL",
            source_connected=True,
            reference_at=datetime.fromisoformat(fixture["manifest"]["captured_at"]),
            open_hour=9,
            assignment_seed="milon-recorrencia-sorteio-20261105",
            profile_dimensions=["classification:GENERO", "variant:TAMANHO"],
            **kwargs,
        )

    sales = dashboard(request("sales", limit=100))
    charts = {c["id"]: c for c in sales["charts"]}
    tables = {t["id"]: t for t in sales["tables"]}
    gauges = {g["id"]: g for g in sales["gauges"]}
    seasonal = charts["month-forecast"]
    assert seasonal["projection_model"] == "prior-year-pace"
    close(seasonal["points"][-1]["values"]["forecast"], gauges["monthly-forecast"]["value"])

    # The archive is an oracle for the weekly fallback. The seasonal line uses
    # the same actuals and comparison series with its own forecast from the cutoff.
    with monkeypatch.context() as legacy:
        legacy.setattr(retail_sales, "sales_history_through", lambda con: None)
        fallback = dashboard(request("sales", limit=100))
    fallback_month = next(c for c in fallback["charts"] if c["id"] == "month-forecast")
    fallback_gauge = next(g for g in fallback["gauges"] if g["id"] == "monthly-forecast")
    assert fallback_month["projection_model"] == "weekday"
    for point, previous in zip(seasonal["points"], fallback_month["points"], strict=True):
        for key in ("actual", "last_month", "last_year"):
            close(point["values"][key], previous["values"][key])

    metrics = {m["id"]: m["value"] for m in sales["metrics"]}
    assert metrics["transactions"] == 777 and metrics["cancellations"] == 35
    close(metrics["revenue"], "305616.96")
    close(metrics["units-per-sale"], Decimal(1783) / 777)
    headlines = dashboard(
        request("overview", headlines_only=True, search="filtro do painel")
    )
    headline = {item["id"]: item["value"] for item in headlines["metrics"]}
    trends = {item["id"]: item["points"] for item in headlines["charts"]}
    daily = [Decimal(str(point["values"]["value"])) for point in trends["sales-daily"]]
    close(sum(daily), headline["sales-mtd"])
    close(daily[-1], headline["sales-today"])
    close(
        trends["cohort-retention"][-1]["values"]["value"],
        headline["customer-retention"],
    )
    close(headline["sales-mtd"], "94670.84")
    close(headline["sales-today"], "2462.32")
    close(headline["customer-retention"], Decimal(78) / 5228)
    assert headline["customer-new"] == 112
    for key, panel in [
        ("intraday", 3),
        ("monthly-forecast", 31),
        ("monthly-comparison", 5),
    ]:
        old = reference("Vendas", panel)[0]
        gauge = fallback_gauge if key == "monthly-forecast" else gauges[key]
        close(round(Decimal(gauge["value"])), round(Decimal(str(old["value"]))))
        close(
            round(Decimal(gauges[key]["reference"])),
            round(Decimal(str(old["max_100"]))),
        )
    pacing = {
        round(float(p["label"]), 6): p["values"] for p in charts["intraday"]["points"]
    }
    for row in reference("Vendas", 6):
        new = pacing[round(row["hora"], 6)]
        for a, b in [
            ("actual", "dia_atual"),
            ("average", "acumulado_media"),
            ("best", "acumulado_max"),
        ]:
            close(new[a], row[b])
    for row, point in zip(
        reference("Vendas", 32), fallback_month["points"], strict=True
    ):
        for a, b in [
            ("actual", "corrente"),
            ("forecast", "projetado"),
            ("last_month", "passado"),
            ("last_year", "ano_anterior"),
        ]:
            # Carry prior cumulative totals over non-trading dates, unlike the
            # source's sparse join. All observed comparisons must still agree.
            if row[b] is not None or a in {"actual", "forecast"}:
                close(point["values"][a], row[b])
    old_day = {r["numero"]: r for r in reference("Vendas", 23)}
    close(
        headline["sales-today"],
        sum(Decimal(str(r["valor_liquido"])) for r in old_day.values()),
    )
    assert len(tables["day-sales"]["rows"]) == 11
    for row in tables["day-sales"]["rows"]:
        old = old_day[row["number"]]
        for a, b in [
            ("revenue", "valor_liquido"),
            ("exchange_credit", "troca_externa"),
            ("exchange_tender", "troca_interna"),
            ("order_discount", "desconto_compra"),
            ("item_discount", "desconto_item"),
        ]:
            close(row[a], old[b])
    old_sellers = {r["vendedor"]: r for r in reference("Vendas", 24)}
    for row in tables["seller-month"]["rows"]:
        old = old_sellers[row["seller"]]
        for a, b in [
            ("revenue", "valor"),
            ("transactions", "atendimentos"),
            ("units", "itens"),
            ("pa", "pa"),
            ("ticket", "ticket_medio"),
            ("average_price", "preco_medio"),
            ("registration", "taxa_cadastros_nome"),
            ("quality", "taxa_cadastros_com_qualidade"),
        ]:
            close(row[a], old[b])
    components = [
        ("net", "liquido"),
        ("external_credit", "troca_externa"),
        ("internal_credit", "troca_interna"),
        ("order_discount", "desconto_compra"),
        ("item_discount", "desconto_item"),
    ]
    for key, panel in [("gross-daily", 9), ("gross-monthly", 15)]:
        old = {
            str(int(r["coalesce"])) if panel == 9 else r["month"]: r
            for r in reference("Vendas", panel)
        }
        for p in charts[key]["points"]:
            source_key = str(int(p["label"][-2:])) if panel == 9 else p["label"][:7]
            for a, b in components:
                close(p["values"][a], old[source_key][b])
    old_week = {str(r["period"])[:10]: r for r in reference("Vendas", 20)}
    for key, a, b in [
        ("average-price", "average_price", "preco_medio"),
        ("average-ticket", "ticket", "ticket_medio"),
        ("average-pa", "pa", "pa"),
    ]:
        for p in charts[key]["points"]:
            close(p["values"][a], old_week[p["label"]][b])
    hist = charts["basket-histogram"]["points"]
    for p, r in zip(hist, reference("Vendas", 30), strict=True):
        close(p["values"]["count"], r["contagem"])
        close(p["values"]["amount"], r["soma"])
        close(
            Decimal(p["values"]["cumulative_count"]) * 100, r["acumulado_pct"], "0.051"
        )
    term_rows = reference("Vendas", 7)
    terms = {
        (
            datetime.strptime(r["data"], "%d-%m-%Y").date().isoformat(),
            int(r["days_receivables"]),
        ): r
        for r in term_rows
    }
    for p in charts["receivable-terms"]["points"]:
        for key, value in p["values"].items():
            close(
                value,
                terms.get((p["label"], int(key.removeprefix("term_"))), {}).get(
                    "valorLiquido", 0
                ),
            )
    for key, panel in [("assortment-season", 1), ("assortment-year", 3)]:
        old = {
            (str(r["date_trunc"])[:7], r["macro_categoria"] or "Sem informação"): r
            for r in reference("aaaaa", panel)
        }
        for p in charts[key]["points"]:
            for field in charts[key]["series"]:
                close(
                    p["values"][field["key"]],
                    old.get((p["label"][:7], field["label"]), {}).get("valor", 0),
                )
    # Contractual trajectory matches the legacy New panel; current debtor
    # balances stay unavailable when no explicit source balance was exported.
    capital = dashboard(request("working-capital"))
    curve = next(
        c for c in capital["charts"] if c["id"] == "contractual-working-capital"
    )
    old_capital = {r["dia"]: r for r in reference("Working-Capital", 2)}
    for point in curve["points"]:
        for a, b in [
            ("scheduled_ar", "saldo_receber"),
            ("scheduled_ap", "saldo_pagar"),
            ("bank_flow", "saldo_banco_inicial"),
            ("position", "giro_total"),
        ]:
            close(point["values"][a], old_capital[point["label"]][b], "0.001")
    assert next(m for m in capital["metrics"] if m["id"] == "ar")["value"] is None
    customers = dashboard(
        request(
            "customers", customer_view="queue", customer_channel="whatsapp", limit=100
        )
    )
    assert customers["base_count"] == 5265
    assert customers["metrics"][0]["value"] == 947
    old_customers = [
        r
        for r in reference("Milon", 7)
        if r["situacao"]
        in {"Janela de recorrência", "Estimular segunda visita", "Reativação cuidadosa"}
        and r["whatsapp"]
        and r["telefone"]
    ]
    assert len(old_customers) == 947
    for row, old in zip(
        customers["tables"][0]["rows"], old_customers[:100], strict=True
    ):
        assert row["customer_ref"] == str(old["cliente"])
        assert row["assigned_seller_id"] == str(old["vendedora_id"])
        for a, b in [
            ("recency_days", "recencia"),
            ("visits", "visitas"),
            ("orders", "pedidos"),
            ("relationship_ticket", "ticket"),
            ("interval_days", "intervalo"),
            ("sample", "amostra"),
            ("return_rate", "propensao"),
            ("priority", "prioridade"),
        ]:
            close(row[a], old[b])
    results = dashboard(request("customers", customer_view="results"))
    assert results["metrics"][0]["value"] == 0
    assert all(
        row["mature"] == 0 and row["rate"] is None
        for row in results["tables"][0]["rows"]
    )
    # All originally requested query frames ran against PostgreSQL, even when
    # the UI combines multiple frames into one composed visualization.
    assert len(oracle) == 24
