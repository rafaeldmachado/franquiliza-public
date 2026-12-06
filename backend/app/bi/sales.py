"""Commercial performance without installment joins or cross-unit arithmetic."""

from datetime import date, timedelta
from calendar import monthrange
from decimal import Decimal

from .presentation import rows, one, metric, column, table, chart, report

PERIOD = "day BETWEEN getvariable('bi_start') AND getvariable('bi_end')"
KNOWN_SUM = "CASE WHEN count(*) FILTER(WHERE revenue IS NULL)=0 THEN sum(revenue) END"


def totals(con, start, end):
    return one(
        con,
        f"""SELECT count(*) AS transactions, {KNOWN_SUM} AS revenue,
        count(*) FILTER(WHERE revenue IS NULL) AS unknown_revenue,
        count(*) FILTER(WHERE customer_id IS NOT NULL
          AND upper(trim(coalesce(customer_name,''))) NOT IN ('','DIVERSOS')) AS registered,
        sum(discounts) AS discounts FROM s WHERE day BETWEEN ? AND ?""",
        [start, end],
    )


def unit_totals(con, start, end):
    return one(
        con,
        """SELECT count(DISTINCT analysis_unit) AS unit_count,
        count(*) FILTER(WHERE unit IS NULL OR unit='' OR quantity IS NULL) AS unknown_units,
        sum(quantity) AS units, max(analysis_unit) AS unit FROM l WHERE day BETWEEN ? AND ?""",
        [start, end],
    )


def sales_metrics(con, request):
    current = totals(con, request.start, request.end)
    duration = request.end - request.start + timedelta(days=1)
    prior = totals(con, request.start - duration, request.start - timedelta(days=1))
    units = unit_totals(con, request.start, request.end)
    count = current["transactions"]
    comparable = units["unit_count"] == 1 and not units["unknown_units"]
    revenue = current["revenue"]
    metrics = [
        metric(
            "revenue",
            "Receita na base da loja",
            revenue,
            "money",
            "Base explícita da loja; créditos aplicados permanecem separados.",
            prior["revenue"],
        ),
        metric(
            "transactions",
            "Atendimentos",
            count,
            "integer",
            "Pedidos não cancelados, inclusive vendas cobertas por crédito.",
            prior["transactions"],
        ),
        metric(
            "ticket",
            "Ticket médio",
            revenue / count if count and revenue is not None else None,
            "money",
            "Receita da base selecionada por atendimento.",
        ),
        metric(
            "units-per-sale",
            "Unidades por atendimento",
            units["units"] / count if comparable and count else None,
            "number",
            (
                "Itens comerciais; kits, pares e embalagens contam como unidades de venda."
                if units["unit"] == "ITEM_COMERCIAL"
                else f"Unidade: {units['unit']}"
            )
            if comparable
            else "Requer uma unidade comum conhecida; não soma peças, kg e horas.",
        ),
        metric(
            "registration",
            "Vendas com cliente identificado",
            Decimal(current["registered"]) / count if count else None,
            "percent",
            "Exclui identificações ausentes e o cadastro genérico DIVERSOS.",
        ),
    ]
    if request.margins:
        margin = one(
            con,
            f"""SELECT CASE WHEN count(*) FILTER(WHERE cost IS NULL OR
            unknown_cost_lines>0 OR commercial_net IS NULL)=0 THEN sum(commercial_net-cost) END AS margin
            FROM s WHERE {PERIOD}""",
        )["margin"]
        metrics.append(
            metric(
                "margin",
                "Margem comercial bruta",
                margin,
                "money",
                "Valor comercial completo menos custo conhecido; créditos não são descontos comerciais.",
            )
        )
    return metrics, current


def sales(con, request, meta):
    metrics, current = sales_metrics(con, request)
    notes = []
    if current["unknown_revenue"]:
        notes.append(
            "Há vendas sem valor na base escolhida; totais financeiros incompletos não são apresentados como zero."
        )
    daily = rows(
        con,
        f"""SELECT day AS label,{KNOWN_SUM} AS revenue FROM s
        WHERE {PERIOD} GROUP BY day ORDER BY day""",
    )
    running = Decimal(0)
    cumulative = []
    for row in daily:
        if row["revenue"] is None:
            cumulative = []
            break
        running += row["revenue"]
        cumulative.append({"label": row["label"], "revenue": running})
    hour = meta["now"].hour if request.end == meta["today"] else 23
    history = one(
        con,
        "SELECT min(day) AS first_day,count(*) FILTER(WHERE occurred_at IS NULL OR revenue IS NULL) AS incomplete FROM s WHERE day BETWEEN ? AND ?",
        [request.end - timedelta(days=56), request.end],
    )
    first_day = max(
        request.end - timedelta(days=56), history["first_day"] or request.end
    )
    intraday = rows(
        con,
        """WITH hourly AS (
        SELECT day,date_part('hour',timezone(getvariable('bi_timezone'),occurred_at))::INT AS hour,
        sum(revenue) AS value FROM s WHERE day BETWEEN ? AND ? AND occurred_at IS NOT NULL
        GROUP BY day,hour), grid AS (
        SELECT day::DATE AS day,hour FROM generate_series(?, ?,INTERVAL '1 day') d(day)
        CROSS JOIN range(24) h(hour)), running AS (
        SELECT g.day,g.hour,sum(coalesce(h.value,0)) OVER(PARTITION BY g.day ORDER BY g.hour) AS value
        FROM grid g LEFT JOIN hourly h ON h.day=g.day AND h.hour=g.hour)
        SELECT hour AS label,max(value) FILTER(WHERE day=?) AS selected,
        avg(value) FILTER(WHERE day<? AND dayofweek(day)=dayofweek(CAST(? AS DATE))) AS weekday
        FROM running WHERE hour<=? GROUP BY hour ORDER BY hour""",
        [
            first_day,
            request.end,
            first_day,
            request.end,
            request.end,
            request.end,
            request.end,
            hour,
        ],
    )
    if history["incomplete"]:
        intraday = []
    items = rows(
        con,
        f"""SELECT id,number,day,seller_name, revenue,
        gross,discounts,item_discount,order_discount,exchange_credit,freight
        {",customer_name" if request.customer_identity else ""}
        {",cost,card_fees" if request.costs and request.margins else ""}
        FROM s WHERE {PERIOD} AND (contains(lower(coalesce(number,'')),lower(?))
        OR contains(lower(coalesce(seller_name,'')),lower(?)))
        ORDER BY day DESC, id DESC LIMIT ? OFFSET ?""",
        [request.search, request.search, request.limit + 1, request.offset],
    )
    columns = [
        column("number", "Pedido"),
        column("day", "Data", "date"),
        column("seller_name", "Vendedor"),
        column("revenue", "Receita na base da loja", "money"),
        column("gross", "Valor bruto comercial", "money"),
        column("discounts", "Descontos", "money"),
        column("exchange_credit", "Adiantamentos aplicados", "money"),
    ]
    if request.customer_identity:
        columns.insert(3, column("customer_name", "Cliente"))
    if request.costs and request.margins:
        columns += [
            column("cost", "Custo conhecido", "money"),
            column("card_fees", "Taxas previstas", "money"),
        ]
    cancellations = one(
        con, f"SELECT count(*) AS count FROM all_sales WHERE canceled AND {PERIOD}"
    )["count"]
    metrics.append(
        metric(
            "cancellations",
            "Cancelamentos",
            cancellations,
            "integer",
            "Excluídos da receita e dos atendimentos.",
        )
    )
    anchor = request.end
    previous_month = anchor.replace(day=1) - timedelta(days=1)
    comparisons = []
    for label, year, month in (
        ("Mês selecionado", anchor.year, anchor.month),
        ("Mês anterior", previous_month.year, previous_month.month),
        ("Mesmo mês do ano anterior", anchor.year - 1, anchor.month),
    ):
        until = date(year, month, min(anchor.day, monthrange(year, month)[1]))
        values = totals(con, until.replace(day=1), until)
        comparisons.append(
            {
                "id": label,
                "window": label,
                "until": until,
                "revenue": values["revenue"],
                "transactions": values["transactions"],
            }
        )
    if request.store_sales:
        target = one(
            con,
            "SELECT max(amount) AS amount FROM bi_targets WHERE month=? AND currency=getvariable('bi_currency')",
            [anchor.strftime("%Y-%m")],
        )["amount"]
        mtd = comparisons[0]["revenue"]
        metrics.extend(
            [
                metric(
                    "monthly-target",
                    "Meta do mês",
                    target,
                    "money",
                    "Meta cadastrada para a mesma base de receita da loja.",
                ),
                metric(
                    "target-attainment",
                    "Atingimento até o dia selecionado",
                    mtd / target if mtd is not None and target else None,
                    "percent",
                    "Receita desde o primeiro dia do mês dividido pela meta mensal; não projeta o fechamento.",
                ),
            ]
        )
    extra_tables = [
        table(
            "monthly-comparison",
            "Comparação mensal até o mesmo dia",
            [
                column("window", "Janela"),
                column("until", "Até", "date"),
                column("revenue", "Receita", "money"),
                column("transactions", "Atendimentos", "integer"),
            ],
            comparisons,
            description="Meses menores são limitados ao último dia; primeira compra conhecida não comprova histórico completo.",
        )
    ]
    if request.store_sales:
        from .inventory import assortment

        dimensions, categories = assortment(con, request)
        if request.facet:
            columns_facet = [
                column("category", "Classificação"),
                column("unit", "Unidade"),
                column("quantity", "Quantidade", "number"),
                column("transactions", "Pedidos", "integer"),
                column("commercial_sales", "Venda comercial dos itens", "money"),
            ]
            if request.margins:
                columns_facet.append(column("cost", "Custo conhecido", "money"))
            extra_tables.append(
                table(
                    "assortment", "Desempenho do sortimento", columns_facet, categories
                )
            )
    else:
        dimensions = []
    result = report(
        metrics,
        [
            chart("daily", "Receita por dia", daily, [("revenue", "Receita")]),
            chart(
                "cumulative",
                "Acumulado do período",
                cumulative,
                [("revenue", "Acumulado")],
            ),
            chart(
                "intraday",
                "Ritmo do último dia",
                intraday,
                [
                    ("selected", "Dia selecionado"),
                    ("weekday", "Mesmo dia da semana — 8 semanas"),
                ],
                description="Comparação até a mesma hora; somente datas dentro do histórico conhecido. Datas ou valores incompletos impedem a comparação.",
            ),
        ],
        [
            table(
                "sales-detail",
                "Detalhes das vendas",
                columns,
                items,
                request,
                "Uma linha por pedido; parcelas e itens são agregados separadamente para evitar duplicação.",
            ),
            *extra_tables,
        ],
        notes,
    )
    result["dimensions"] = dimensions
    return result


def sellers(con, request, meta):
    metrics, _ = sales_metrics(con, request)
    items = rows(
        con,
        f"""WITH quantities AS (
        SELECT document_id,sum(quantity) AS quantity,count(DISTINCT analysis_unit) AS units,max(analysis_unit) AS unit,
        count(*) FILTER(WHERE unit IS NULL OR unit='' OR quantity IS NULL) AS missing_unit FROM l
        GROUP BY document_id)
        SELECT coalesce(seller_id,'unassigned') AS id,max(seller_name) AS seller,
        count(*) AS transactions,{KNOWN_SUM} AS revenue,
        CASE WHEN count(*) FILTER(WHERE q.missing_unit>0)=0 AND max(q.units)=1 AND count(DISTINCT q.unit)=1
            THEN sum(q.quantity)/nullif(count(*),0) END AS units_per_sale,

        count(*) FILTER(WHERE customer_id IS NOT NULL AND upper(trim(coalesce(customer_name,''))) NOT IN ('','DIVERSOS'))::DECIMAL/nullif(count(*),0) AS registration
        FROM s LEFT JOIN quantities q ON q.document_id=s.id WHERE {PERIOD}
        GROUP BY seller_id ORDER BY revenue DESC NULLS LAST,id LIMIT ? OFFSET ?""",
        [request.limit + 1, request.offset],
    )
    for item in items:
        item["ticket"] = (
            item["revenue"] / item["transactions"]
            if item["revenue"] is not None and item["transactions"]
            else None
        )
    daily = rows(
        con,
        f"SELECT day AS label,{KNOWN_SUM} AS revenue FROM s WHERE {PERIOD} GROUP BY day ORDER BY day",
    )
    return report(
        metrics,
        [
            chart(
                "seller-daily",
                "Evolução das vendas autorizadas",
                daily,
                [("revenue", "Receita")],
            )
        ],
        [
            table(
                "seller-ranking",
                "Resultados por vendedor",
                [
                    column("seller", "Vendedor"),
                    column("transactions", "Atendimentos", "integer"),
                    column("revenue", "Receita na base da loja", "money"),
                    column("ticket", "Ticket médio", "money"),
                    column("units_per_sale", "Unidades por atendimento", "number"),
                    column("registration", "Identificação de clientes", "percent"),
                ],
                items,
                request,
            )
        ],
        [
            "O vínculo ERP é resolvido pelo BFF a cada consulta; usuários com acesso próprio não recebem totais da equipe."
        ],
    )
