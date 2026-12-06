"""Allowlisted topic entry points, including a role-aware executive summary."""

from datetime import timedelta

from .catalog import TOPICS
from .presentation import one, rows, metric, column, table, chart, report
from .sales import sellers, sales_metrics, KNOWN_SUM
from .retail_sales import sales
from .inventory import inventory, purchases, inventory_totals
from .customers import marketing, CUSTOMERS
from .relationships import customers
from .finance import titles, cash, working_capital, title_totals
from .forecast import forecast


def forecast_report(con, request, meta):
    origin = min(request.end, meta["today"] - timedelta(days=1))
    unit_rows = rows(
        con,
        "SELECT DISTINCT unit FROM demand_lines WHERE unit IS NOT NULL ORDER BY unit LIMIT 100",
    )
    units = [row["unit"] for row in unit_rows]
    money = request.store_sales and not request.unit

    def finish(result):
        result["units"] = units
        return result

    def unavailable(reason):
        return finish(
            report(
                [
                    metric(
                        "forecast",
                        "Previsão",
                        None,
                        "money" if money else "number",
                        reason,
                    )
                ],
                notes=[reason],
            )
        )

    coverage = one(
        con,
        """SELECT max(timezone(getvariable('bi_timezone'),last_success_at))::DATE AS day
        FROM bi_streams WHERE connection_id=getvariable('bi_source') AND resource='sales_orders' AND quarantine_count=0 AND status NOT IN ('failed','partial','completed_with_errors')""",
    )["day"]
    errors = one(
        con,
        """SELECT coalesce(sum(errors),0) AS count FROM bi_errors
        WHERE connection_id=getvariable('bi_source') AND resource='sales_orders'""",
    )["count"]
    undated = one(con, "SELECT count(*) AS count FROM s WHERE day IS NULL")["count"]
    if coverage is None or errors or undated:
        return unavailable(
            "Conclua uma carga de vendas sem quarentenas ou datas ausentes antes de gerar a previsão."
        )
    origin = min(origin, coverage - timedelta(days=1))
    if money:
        daily = con.execute(
            f"SELECT day,{KNOWN_SUM} FROM s WHERE day BETWEEN ? AND ? GROUP BY day ORDER BY day",
            [origin - timedelta(days=167), origin],
        ).fetchall()
        unit = request.currency
    else:
        unit = request.unit or (units[0] if len(units) == 1 else None)
        if unit is None:
            return unavailable(
                "Selecione uma unidade comum; peças, kg e horas não são somados."
            )
        daily = con.execute(
            """SELECT day,CASE WHEN count(*) FILTER(WHERE quantity IS NULL)=0 THEN sum(quantity) END
            FROM demand_lines WHERE day BETWEEN ? AND ? AND unit=? GROUP BY day ORDER BY day""",
            [origin - timedelta(days=167), origin, unit],
        ).fetchall()
    model = forecast(daily, origin, request.horizon)
    if model["status"] != "estimated":
        return unavailable(model["reason"])
    points = [
        {
            "label": row["date"],
            "value": row["value"],
            "lower": row["lower"],
            "upper": row["upper"],
        }
        for row in model["points"]
    ]
    format = "money" if money else "number"
    result = report(
        [
            metric(
                "forecast",
                f"Previsão para {request.horizon} dias",
                sum(row["value"] for row in points),
                format,
                f"Treinado até {origin.isoformat()}; baseline {model['model']}; unidade {unit}.",
            ),
            metric(
                "wape",
                "Erro percentual ponderado — validação",
                model["wape"],
                "percent",
                "Validação interna nas 28 origens anteriores.",
            ),
            metric("mae", "Erro absoluto médio", model["mae"], format),
            metric(
                "baseline-mae",
                "Erro do baseline semanal ingênuo",
                model["baseline_mae"],
                format,
            ),
        ],
        [
            chart(
                "forecast",
                "Estimativa por dia",
                points,
                [
                    ("value", "Estimativa"),
                    ("lower", "Estimativa menos erro histórico"),
                    ("upper", "Estimativa mais erro histórico"),
                ],
                format,
                model["envelope"],
            )
        ],
        [
            table(
                "forecast-days",
                "Projeção diária",
                [
                    column("label", "Dia", "date"),
                    column("value", "Estimativa", format),
                    column("lower", "Faixa inferior empírica", format),
                    column("upper", "Faixa superior empírica", format),
                ],
                points,
            )
        ],
        [
            f"Treinamento com dias completos até {origin.isoformat()}; o dia atual não é tratado como encerrado.",
            "Dois baselines semanais são comparados por validação temporal; a seleção usa o menor erro médio.",
            "A faixa usa erros históricos, sem garantia de cobertura futura. Promoções, feriados e rupturas futuras não são explicados pelo baseline.",
        ],
    )
    result["model"] = {key: value for key, value in model.items() if key != "points"}
    return finish(result)


def overview(con, request, meta):
    metrics, charts, tables = [], [], []
    allowed = set(request.allowed_topics)
    if "sales" in allowed:
        values, _ = sales_metrics(con, request)
        metrics += values[:2]
        daily = rows(
            con,
            f"SELECT day AS label,{KNOWN_SUM} AS revenue FROM s WHERE day BETWEEN ? AND ? GROUP BY day ORDER BY day",
            [request.start, request.end],
        )
        charts.append(
            chart(
                "overview-sales",
                "Evolução das vendas autorizadas",
                daily,
                [("revenue", "Receita")],
            )
        )
    if "inventory" in allowed:
        stock = inventory_totals(con)
        metrics += [
            metric(
                "inventory-skus",
                "SKUs com saldo observado",
                stock["products"],
                "integer",
            ),
            metric(
                "inventory-stockouts",
                "Posições sem disponibilidade",
                stock["stockouts"],
                "integer",
            ),
        ]
    if "working-capital" in allowed:
        working = working_capital(
            con, request.model_copy(update={"topic": "working-capital"}), meta
        )
        metrics += (
            working["metrics"] if request.summary_only else working["metrics"][:2]
        )
        if not charts:
            charts = working["charts"]
    else:
        for topic, direction, label in (
            ("receivables", "receivable", "Saldo a receber"),
            ("payables", "payable", "Saldo a pagar"),
        ):
            if topic in allowed:
                values = title_totals(con, direction)
                metrics.append(
                    metric(
                        "ar" if direction == "receivable" else "ap",
                        label,
                        values["outstanding"],
                        "money",
                        "Saldo atual explícito.",
                    )
                )
    if "customers" in allowed:
        base = one(
            con,
            CUSTOMERS
            + "SELECT count(*) FILTER(WHERE period_orders>0) AS active,count(*) FILTER(WHERE visits>=2 AND period_orders>0) AS repeat FROM classified",
        )
        metrics += [
            metric(
                "customers-active", "Clientes compradores", base["active"], "integer"
            ),
            metric(
                "customers-repeat",
                "Clientes com mais de uma visita",
                base["repeat"],
                "integer",
            ),
        ]
    if "purchases" in allowed and (len(metrics) < 6 or request.summary_only):
        purchase = purchases(
            con, request.model_copy(update={"topic": "purchases"}), meta
        )
        metrics += purchase["metrics"][:2]
        if not charts:
            charts = purchase["charts"]
    if "marketing" in allowed and (len(metrics) < 6 or request.summary_only):
        relationship = marketing(
            con, request.model_copy(update={"topic": "marketing"}), meta
        )
        metrics += relationship["metrics"][2:4]
        tables += relationship["tables"]
    if "cash" in allowed and (len(metrics) < 6 or request.summary_only):
        money = cash(con, request.model_copy(update={"topic": "cash"}), meta)
        metrics += money["metrics"][:2]
        if not charts:
            charts = money["charts"]
    actions = [
        {"topic": key, "label": TOPICS[key][0], "description": TOPICS[key][2]}
        for key in TOPICS
        if key in allowed
    ]
    return report(
        metrics if request.summary_only else metrics[:8],
        [] if request.summary_only else charts,
        [] if request.summary_only else tables,
        [
            "Esta visão reúne somente assuntos e campos autorizados para seu acesso atual.",
            "As fontes e bases de cálculo são explícitas; ausência de dados não confirma resultado zero.",
        ],
        actions,
    )


REPORTS = {
    "sales": sales,
    "sellers": sellers,
    "inventory": inventory,
    "customers": customers,
    "purchases": purchases,
    "forecast": forecast_report,
    "working-capital": working_capital,
    "cash": cash,
    "receivables": titles,
    "payables": titles,
    "marketing": marketing,
}
