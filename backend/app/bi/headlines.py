"""Dashboard metrics whose observation windows are independent of pane filters."""

from calendar import monthrange
from datetime import timedelta
from decimal import Decimal

from .cash_projection import cash_projection, lowest, streams_complete
from .customers import cohort_returns_by_day, known_cohort
from .finance import bank_activity, capital_position, contractual_trajectory
from .inventory import stock_health
from .presentation import chart, one, metric, report, rows
from .retail_sales import daily_values, shifted
from .sales import totals


def days(start, end):
    return (start + timedelta(days=offset) for offset in range((end - start).days + 1))


def series(key, label, start, end, values, format="money", missing=None):
    return chart(
        key,
        label,
        [{"label": day, "value": values.get(day, missing)} for day in days(start, end)],
        [("value", label)],
        format,
    )


def headlines(con, request, meta):
    today = meta["today"]
    start = today.replace(day=1)
    recent = today - timedelta(days=29)
    allowed = set(request.allowed_topics)
    metrics, charts = [], []
    if "cash" in allowed:
        points, criteria = cash_projection(con, request, today)
        metrics.extend(
            [
                metric(
                    "cash-lowest",
                    "Menor saldo em 7 dias",
                    lowest(points, "without_sales"),
                    "money",
                    criteria,
                ),
                metric(
                    "cash-lowest-with-sales",
                    "Menor saldo com vendas",
                    lowest(points, "with_sales"),
                    "money",
                    criteria,
                ),
            ]
        )
        charts.append(
            chart(
                "cash-projection",
                "Caixa previsto · 7 dias",
                points,
                [
                    ("without_sales", "Sem novas vendas"),
                    ("with_sales", "Com vendas projetadas"),
                ],
            )
        )
        if not points:
            activity = bank_activity(con, recent, today)
            charts.append(
                series(
                    "cash-activity",
                    "Movimento bancário diário",
                    recent,
                    today,
                    {row["label"]: row["delta"] for row in activity},
                )
            )
    if "sales" in allowed:
        has_seller_scope = request.seller_ids != []
        current = totals(con, start, today)
        daily = totals(con, today, today)
        observed_zero = has_seller_scope and streams_complete(con, ["sales_orders"])

        def observed(values):
            if not has_seller_scope or values["unknown_revenue"]:
                return None
            return (
                values["revenue"]
                if values["transactions"]
                else (0 if observed_zero else None)
            )

        mtd = observed(current)
        if has_seller_scope:
            sales_by_day = daily_values(con, start, today)
            charts.append(
                series(
                    "sales-daily",
                    "Receita diária no mês",
                    start,
                    today,
                    {
                        row["day"]: None if row["unknown"] else row["value"]
                        for row in sales_by_day
                    },
                    missing=0 if observed_zero else None,
                )
            )
        target = (
            one(
                con,
                "SELECT max(amount) AS value FROM bi_targets WHERE month=? AND currency=getvariable('bi_currency') AND amount>0",
                [today.strftime("%Y-%m")],
            )["value"]
            if request.store_sales
            else None
        )
        paced = (
            target * Decimal(today.day) / monthrange(today.year, today.month)[1]
            if target
            else None
        )
        sales = metric("sales-mtd", "Receita no mês", mtd, "money")
        if mtd is not None and observed_zero and paced is not None:
            prior = shifted(today, years=-1)
            year = totals(con, prior.replace(day=1), prior)["revenue"]
            if year is not None and mtd < year:
                sales.update(tone="negative", signal="Abaixo do ano anterior")
            elif mtd < paced:
                sales.update(tone="warning", signal="Abaixo do ritmo da meta")
            elif mtd > paced:
                sales.update(tone="positive", signal="Acima do ritmo da meta")
        metrics.extend(
            [sales, metric("sales-today", "Receita hoje", observed(daily), "money")]
        )
    if "inventory" in allowed:
        inventory_date = request.inventory_reference_date or today
        health, _, observed_at = stock_health(con, inventory_date)
        health["observed_at"] = observed_at
        metrics.append(health)
        aggregates = rows(
            con,
            """SELECT as_of, count(*) FILTER(WHERE quantity>0) AS positive_groups
            FROM bi_inventory_aggregates
            WHERE connection_id=getvariable('bi_source')
              AND statistic='daily_max' AND quantity_kind='positive_physical'
              AND as_of BETWEEN ? AND ?
            GROUP BY as_of ORDER BY as_of""",
            [inventory_date - timedelta(days=29), inventory_date],
        )
        if aggregates:
            charts.append(
                series(
                    "inventory-groups",
                    "Grupos com saldo · máximos diários",
                    aggregates[0]["as_of"],
                    aggregates[-1]["as_of"],
                    {row["as_of"]: row["positive_groups"] for row in aggregates},
                    "integer",
                )
            )
    if "working-capital" in allowed:
        position, *_ = capital_position(con, today)
        metrics.append(
            metric("working-capital", "Caixa + receber − pagar", position, "money")
        )
        trajectory = contractual_trajectory(con, recent, today)
        charts.append(
            chart(
                "capital-trajectory",
                "Trajetória contratual",
                trajectory,
                [("position", "Trajetória contratual")],
            )
        )
    if "customers" in allowed:
        cohort = known_cohort(con, start, today)
        metrics.extend(
            [
                metric(
                    "customer-retention",
                    "Retenção da base conhecida",
                    cohort["retention"],
                    "percent",
                ),
                metric("customer-new", "Novos clientes", cohort["new"], "integer"),
            ]
        )
        if cohort["known"]:
            returned = {
                row["label"]: row["returned"]
                for row in cohort_returns_by_day(con, start, today)
            }
            count = 0
            points = []
            for day in days(start, today):
                count += returned.get(day, 0)
                points.append({"label": day, "value": count / cohort["known"]})
            charts.append(
                chart(
                    "cohort-retention",
                    "Retenção ao longo do mês",
                    points,
                    [("value", "Retenção da coorte")],
                    "percent",
                )
            )
    return report(metrics, charts)
