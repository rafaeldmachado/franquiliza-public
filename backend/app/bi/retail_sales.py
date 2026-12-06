"""Retail decision panels: pacing, comparison, composition, terms and basket shape."""

from calendar import monthrange
from collections import defaultdict
from datetime import date, time, timedelta
from decimal import Decimal
from statistics import mean

from ..forecast_calendar import DAY, TradingCalendar
from ..prior_year_pace import HISTORY_DAYS, PriorYearPace, days
from .presentation import chart, column, metric, one, report, rows, table
from .quality import sales_history_through
from .sales import sales_metrics, unit_totals

ZERO = Decimal(0)


def visual(
    key, title, items, series, kind="line", format="money", description="", **options
):
    result = chart(key, title, items, series, format, description)
    if alternate := options.pop("alternate", None):
        for point, item in zip(result["points"], items, strict=True):
            point["values"].update({field: item.get(field) for field in alternate})
        options["alternate"] = {
            "series": [{"key": key, "label": label} for key, label in alternate.items()],
            "format": options.pop("alternate_format", format),
        }
    result.update({"kind": kind, **options})
    return result


def gauge(key, title, value, reference, context):
    return {
        "id": key,
        "title": title,
        "value": value,
        "reference": reference,
        "context": context,
        "format": "money",
    }


def shifted(day, months=0, years=0):
    month = day.month - 1 + months
    year = day.year + years + month // 12
    month = month % 12 + 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def daily_values(con, start, end):
    return rows(
        con,
        """SELECT day,sum(revenue) AS value,count(*) FILTER(WHERE revenue IS NULL) AS unknown
        FROM s WHERE day BETWEEN ? AND ? GROUP BY day ORDER BY day""",
        [start, end],
    )


def pacing(con, request, meta):
    anchor = min(request.end, meta["today"])
    hour = meta["now"].hour if anchor == meta["today"] else request.close_hour - 1
    minute = meta["now"].minute if anchor == meta["today"] else 59
    current_x = Decimal(hour) + Decimal(minute) / 60
    records = rows(
        con,
        """SELECT day,date_part('hour',timezone(getvariable('bi_timezone'),occurred_at))::INT AS hour,
        sum(revenue) AS value,count(*) FILTER(WHERE revenue IS NULL) AS unknown
        FROM s WHERE day BETWEEN ? AND ? AND occurred_at IS NOT NULL GROUP BY day,hour ORDER BY day,hour""",
        [anchor - timedelta(days=59), anchor],
    )
    by_day = defaultdict(dict)
    for row in records:
        by_day[row["day"]][row["hour"]] = None if row["unknown"] else row["value"]
    history = {
        day: data
        for day, data in by_day.items()
        if day < anchor and day.weekday() == anchor.weekday()
    }
    points = []
    current = ZERO
    past = {day: ZERO for day in history}
    for at in range(request.open_hour, request.close_hour):
        value = by_day.get(anchor, {}).get(at, ZERO)
        current = current + value if current is not None and value is not None else None
        for day, data in history.items():
            value = data.get(at, ZERO)
            past[day] = (
                past[day] + value
                if past[day] is not None and value is not None
                else None
            )
        known = [value for value in past.values() if value is not None]
        points.append(
            {
                "label": at + 1,
                "average": mean(known)
                if known and len(known) == len(history)
                else None,
                "best": max(known) if known and len(known) == len(history) else None,
                "actual": current if at < hour else None,
            }
        )
        if at == hour:
            actual_at_hour = current
            reference = mean(known) if known and len(known) == len(history) else None
            # Place the still-open hour at the current minute, preserving the gaps.
            points.append(
                {"label": current_x, "average": None, "best": None, "actual": current}
            )
    points.sort(key=lambda row: row["label"])
    actual = locals().get("actual_at_hour")
    reference = locals().get("reference")
    best = (
        max([v for v in past.values() if v is not None], default=None)
        if hour >= request.close_hour - 1
        else next(
            (
                max([v for v in [p.get("best")] if v is not None], default=None)
                for p in reversed(points)
                if p["label"] == hour + 1
            ),
            None,
        )
    )
    intraday = visual(
        "intraday",
        "Ritmo de vendas do dia",
        points,
        [
            ("actual", "Hoje"),
            ("average", "Média do mesmo dia da semana"),
            ("best", "Melhor dia comparável"),
        ],
        description="Acumulado até a hora atual, com os mesmos dias da semana dos últimos 59 dias.",
        x_format="hour",
    )
    # The inserted fractional-hour point has only today's observation. Keep the
    # historical reference curves continuous across that artificial point.
    for series in intraday["series"]:
        series["connect_nulls"] = series["key"] != "actual"
    g = gauge(
        "intraday",
        "Ritmo do dia",
        actual,
        best,
        "Referência: melhor dia comparável até esta hora",
    )
    g["benchmark"] = reference
    return intraday, g, anchor


def month_projection(con, request, meta, anchor):
    month_start = anchor.replace(day=1)
    month_end = anchor.replace(day=monthrange(anchor.year, anchor.month)[1])
    daily = daily_values(con, anchor - HISTORY_DAYS * DAY, anchor)
    values = {row["day"]: None if row["unknown"] else row["value"] for row in daily}
    weekdays = {day: [] for day in range(7)}
    for day, value in values.items():
        if anchor - 56 * DAY <= day < anchor:
            weekdays[day.weekday()].append(value)
    averages = {
        day: mean(amounts) if amounts and all(v is not None for v in amounts) else None
        for day, amounts in weekdays.items()
    }
    live = anchor == meta["today"]
    calendar = TradingCalendar(request.forecast_calendar)
    annual = {}
    # For historical views the anchor is a closed date and its actual is known.
    # Live views train through yesterday and use the partial day only for pacing.
    cutoff = anchor - DAY if live else anchor
    if anchor < month_end or live:
        coverage = sales_history_through(con)
        if coverage is not None and coverage >= cutoff:
            pace = PriorYearPace(values.items(), anchor, calendar)
            estimates = {day: pace.predict(day) for day in days(anchor, month_end)}
            if all(value is not None for value in estimates.values()):
                annual = {day: Decimal(str(value)) for day, value in estimates.items()}
                remaining = {day: value for day, value in annual.items() if day > anchor}
                annual.update(pace.shape_remaining(remaining))

    cut = (
        meta["now"].time().replace(tzinfo=None)
        if anchor == meta["today"]
        else time(23, 59, 59)
    )
    fractions = rows(
        con,
        """SELECT day,CASE WHEN count(*) FILTER(WHERE revenue IS NULL)=0 THEN
        sum(revenue) FILTER(WHERE timezone(getvariable('bi_timezone'),occurred_at)::TIME<=?)/nullif(sum(revenue),0) END AS fraction
        FROM s WHERE day BETWEEN ? AND ? AND dayofweek(day)=dayofweek(CAST(? AS DATE))
        GROUP BY day ORDER BY day""",
        [cut, anchor - timedelta(days=56), anchor - timedelta(days=1), anchor],
    )
    fractions = [
        Decimal(str(row["fraction"]))
        for row in fractions
        if row["fraction"] is not None and (not annual or not calendar.group(row["day"]))
    ]
    fraction = mean(fractions) if fractions else None
    today = values.get(anchor, ZERO)
    if annual:
        projected_today = today
        if live and today is not None:
            estimate = annual[anchor]
            if not calendar.group(anchor) and fraction is not None and fraction >= Decimal(".10"):
                weight = min(Decimal(".85"), fraction)
                estimate = (1 - weight) * estimate + weight * today / fraction
            projected_today = max(today, estimate)
    else:
        projected_today = (
            averages[anchor.weekday()]
            if fraction is None or fraction < Decimal(".10")
            else today / fraction
            if today is not None
            else None
        )
    prior_start = shifted(month_start, months=-1)
    prior_end = prior_start.replace(
        day=monthrange(prior_start.year, prior_start.month)[1]
    )
    year_start = shifted(month_start, years=-1)
    prior = {
        row["day"].day: None if row["unknown"] else row["value"]
        for row in daily_values(con, prior_start, prior_end)
    }
    previous_year = {
        day.day: value for day, value in values.items()
        if day.year == year_start.year and day.month == year_start.month
    }
    actual = ZERO
    forecast = ZERO
    last = ZERO if prior else None
    year = ZERO if previous_year else None
    points = []
    forecast_start = anchor - DAY if live and annual else anchor
    for day in range(1, month_end.day + 1):
        stamp = date(anchor.year, anchor.month, day)
        value = values.get(stamp, ZERO)
        if stamp <= anchor:
            actual = (
                actual + value if actual is not None and value is not None else None
            )
        predicted = (
            value
            if stamp < anchor
            else projected_today
            if stamp == anchor
            else annual[stamp]
            if annual
            else averages[stamp.weekday()]
        )
        forecast = (
            forecast + predicted
            if forecast is not None and predicted is not None
            else None
        )
        if last is not None:
            last = (
                last + prior.get(day, ZERO)
                if prior.get(day, ZERO) is not None
                else None
            )
        if year is not None:
            year = (
                year + previous_year.get(day, ZERO)
                if previous_year.get(day, ZERO) is not None
                else None
            )
        points.append(
            {
                "label": day,
                "actual": actual if stamp <= anchor else None,
                "forecast": forecast if stamp >= forecast_start else None,
                "last_month": last,
                "last_year": year,
            }
        )
    last_same = (
        sum((v for d, v in prior.items() if d <= anchor.day), ZERO)
        if prior and all(v is not None for v in prior.values())
        else None
    )
    year_total = (
        sum(previous_year.values(), ZERO)
        if previous_year and all(v is not None for v in previous_year.values())
        else None
    )
    return visual(
        "month-forecast",
        "Mês até agora e previsão de fechamento",
        points,
        [
            ("actual", "Realizado"),
            ("forecast", "Ano anterior ajustado" if annual else "Previsão por dia da semana"),
            ("last_month", "Mês anterior"),
            ("last_year", "Mesmo mês do ano anterior"),
        ],
        description=(
            "O mesmo mês do ano anterior é ajustado pelo ritmo recente, pelos dias da semana "
            "e pelos eventos do calendário da loja. A distribuição diária considera picos recorrentes "
            "e as vendas dos dias equivalentes da semana no ano anterior. A linha parte do realizado."
            if annual
            else "Projeção pelo dia da semana e ritmo intradiário observado."
        ),
        projection_model="prior-year-pace" if annual else "weekday",
        forecast_cutoff=anchor,
        x_format="day-of-month",
    ), [
        gauge(
            "monthly-forecast",
            "Fechamento projetado",
            forecast,
            year_total,
            "Referência: mês completo do ano anterior",
        ),
        gauge(
            "monthly-comparison",
            "Mês vs. mês anterior",
            actual,
            last_same,
            "Referência: mês anterior até o mesmo dia",
        ),
    ]


COMPONENTS = [
    ("net", "Venda líquida ajustada"),
    ("external_credit", "Troca externa"),
    ("internal_credit", "Troca interna"),
    ("order_discount", "Desconto da compra"),
    ("item_discount", "Desconto dos itens"),
]


def composition(con, anchor):
    sql = """SELECT {period} AS label,sum(revenue) AS net,sum(exchange_credit) AS external_credit,
        sum(exchange_tender) AS internal_credit,sum(header_discount) AS order_discount,
        sum(discounts-header_discount) AS item_discount FROM (
        SELECT s.*,coalesce(order_discount,0) AS unused FROM s) s
        WHERE {condition} GROUP BY 1 ORDER BY 1"""
    # header_discount is a distinct header fact; line-discount allocations are not added twice.
    daily = rows(
        con,
        sql.format(period="day", condition="day BETWEEN ? AND ?"),
        [anchor.replace(day=1), anchor],
    )
    monthly = rows(
        con,
        sql.format(
            period="date_trunc('month',day)::DATE",
            condition="day>=? AND day<=? AND dayofmonth(day)<=?",
        ),
        [date(anchor.year - 1, 1, 1), anchor, anchor.day],
    )
    return [
        visual(
            "gross-daily",
            "Composição das vendas no mês",
            daily,
            COMPONENTS,
            "stacked-bar",
            description="Receita, créditos aplicados e descontos apresentados separadamente.",
        ),
        visual(
            "gross-monthly",
            "Meses até o mesmo dia",
            monthly,
            COMPONENTS,
            "stacked-bar",
            description=f"Comparação até o dia {anchor.day} de cada mês; mesma composição do Grafana.",
            x_format="month",
        ),
    ]


def seller_results(con, request, anchor):
    items = rows(
        con,
        """WITH quantities AS (SELECT document_id,sum(quantity) AS units,count(DISTINCT analysis_unit) AS unit_count,
        count(*) FILTER(WHERE unit IS NULL OR quantity IS NULL) AS missing FROM l GROUP BY document_id)
        SELECT coalesce(s.seller_id,'unassigned') AS id,max(s.seller_name) AS seller,count(*) AS transactions,
        sum(s.revenue) AS revenue,sum(q.units) AS units,count(DISTINCT l_unit.unit) AS unit_types,
        sum(q.missing)+count(*) FILTER(WHERE q.unit_count>1) AS missing_units,
        count(*) FILTER(WHERE s.customer_id IS NOT NULL AND upper(coalesce(s.customer_name,''))<>'DIVERSOS') AS registered,
        count(DISTINCT s.customer_id) AS customers,
        count(*) FILTER(WHERE s.customer_name NOT ILIKE '%divers%' AND contains(s.customer_name,' ')) AS full_name_count,
        count(*) FILTER(WHERE p.document IS NOT NULL) AS document_count,
        count(*) FILTER(WHERE json_array_length(p.emails)>0) AS email_count,
        count(*) FILTER(WHERE json_array_length(p.phones)>0) AS phone_count,
        count(*) FILTER(WHERE s.customer_name NOT ILIKE '%divers%' AND contains(s.customer_name,' ') AND json_array_length(p.emails)>0 AND json_array_length(p.phones)>0) AS quality_count
        FROM s LEFT JOIN quantities q ON q.document_id=s.id
        LEFT JOIN (SELECT document_id,max(analysis_unit) AS unit FROM l GROUP BY document_id) l_unit ON l_unit.document_id=s.id
        LEFT JOIN parties p ON p.external_id=s.customer_id
        WHERE s.day BETWEEN ? AND ? GROUP BY s.seller_id ORDER BY revenue DESC NULLS LAST,id""",
        [anchor.replace(day=1), anchor],
    )
    for item in items:
        n = item["transactions"]
        revenue = item["revenue"]
        units = (
            item["units"]
            if item["unit_types"] == 1 and not item["missing_units"]
            else None
        )
        item.update(
            ticket=revenue / n if revenue is not None and n else None,
            average_price=revenue / units if revenue is not None and units else None,
            pa=units / n if units is not None and n else None,
            registration=Decimal(item["registered"]) / n if n else None,
            quality=Decimal(item["quality_count"]) / n if n else None,
            full_name=Decimal(item["full_name_count"]) / n if n else None,
            documents=Decimal(item["document_count"]) / n if n else None,
            emails=Decimal(item["email_count"]) / n if n else None,
            phones=Decimal(item["phone_count"]) / n if n else None,
        )
    columns = [
        column("seller", "Vendedor"),
        column("revenue", "Vendas", "money"),
        column("transactions", "Atendimentos", "integer"),
        column("units", "Unidades", "number"),
        column("pa", "PA", "number"),
        column("ticket", "Ticket médio", "money"),
        column("average_price", "Preço médio", "money"),
        column("registration", "Cadastro", "percent"),
        column("customers", "Clientes únicos", "integer"),
        column("full_name", "Nome completo", "percent"),
        column("documents", "Documento", "percent"),
        column("emails", "Email", "percent"),
        column("phones", "Telefone", "percent"),
        column("quality", "Cadastro completo", "percent"),
    ]
    return table("seller-month", "Resultados por vendedor no mês", columns, items)


def week_working_hours(start, end, clock, schedule, default_hours):
    elapsed = ZERO
    now_minutes = clock.hour * 60 + clock.minute + Decimal(clock.second) / 60
    today = clock.date()
    for day in days(start, end):
        interval = schedule.hours_for(day, default_hours)
        if interval is None:
            return None
        opening, closing = interval
        cutoff = min(closing, now_minutes) if day == today else closing
        elapsed += max(ZERO, cutoff - opening)
    return elapsed / 60


def weekly_metrics(con, request, anchor, clock):
    start = shifted(anchor.replace(day=1), months=-4)
    default_hours = tuple(hour * 60 for hour in request.attendance_hours) if request.attendance_hours else None
    items = rows(
        con,
        """WITH quantities AS (SELECT document_id,sum(quantity) AS quantity,count(DISTINCT analysis_unit) AS units,
        max(analysis_unit) AS unit,count(*) FILTER(WHERE unit IS NULL OR quantity IS NULL) AS missing FROM l GROUP BY document_id)
        SELECT date_trunc('week',s.day)::DATE AS label,count(*) AS tickets,sum(s.revenue) AS revenue,
        count(*) FILTER(WHERE s.day < ? OR s.occurred_at IS NULL OR s.occurred_at <= ?) AS attendances,
        sum(q.quantity) AS quantity,count(DISTINCT q.unit) AS unit_count,max(q.units) AS max_units,sum(q.missing) AS missing
        FROM s LEFT JOIN quantities q ON q.document_id=s.id WHERE s.day BETWEEN ? AND ? GROUP BY 1 ORDER BY 1""",
        [clock.date(), clock, start, anchor],
    )
    for item in items:
        comparable = (
            item["unit_count"] == 1 and item["max_units"] == 1 and not item["missing"]
        )
        revenue = item["revenue"]
        quantity = item["quantity"]
        n = item["tickets"]
        item.update(
            ticket=revenue / n if revenue is not None and n else None,
            average_price=revenue / quantity
            if comparable and quantity and revenue is not None
            else None,
            pa=quantity / n if comparable and n else None,
        )
        week = item["label"]
        hours = week_working_hours(
            max(start, week), min(anchor, week + 6 * DAY), clock, request.attendance_schedule, default_hours
        )
        item["attendances_per_hour"] = Decimal(item["attendances"]) / hours if hours else None

    attendance = visual(
        "weekly-attendances",
        "Atendimentos por semana",
        items,
        [("attendances_per_hour", "Por hora")],
        format="number",
        description=(
            "Pedidos válidos por hora de funcionamento. A semana atual usa somente as horas "
            "decorridas até agora no fuso da loja. Total semanal mostra a contagem de pedidos."
        ),
        alternate={"attendances": "Total semanal"},
        alternate_format="integer",
        empty_reason=(
            None if default_hours is not None or len(request.attendance_schedule.weekdays) == 7
            else "Informe a abertura e o fechamento para indicadores em Configurações da loja."
        ),
    )
    return [
        visual(
            "average-price",
            "Preço médio por semana",
            items,
            [("average_price", "Preço médio")],
        ),
        visual(
            "average-ticket",
            "Ticket médio por semana",
            items,
            [("ticket", "Ticket médio")],
        ),
        visual(
            "average-pa",
            "PA por semana",
            items,
            [("pa", "Unidades por atendimento")],
            format="number",
        ),
        attendance,
    ]


def histogram(con, request):
    items = rows(
        con,
        """WITH bins AS (SELECT CASE WHEN revenue>=2200 THEN 2200 ELSE floor(revenue/100)*100 END AS start,
        count(*) AS count,sum(revenue) AS amount FROM s WHERE day BETWEEN ? AND ? AND revenue IS NOT NULL GROUP BY 1)
        SELECT start AS id,CASE WHEN start=2200 THEN '2.200+' ELSE CAST(start AS BIGINT)::VARCHAR||'–'||CAST(start+100 AS BIGINT)::VARCHAR END AS label,
        count,amount,sum(count) OVER(ORDER BY start)::DOUBLE/nullif(sum(count) OVER(),0) AS cumulative_count,
        sum(amount) OVER(ORDER BY start)/nullif(sum(amount) OVER(),0) AS cumulative_amount FROM bins ORDER BY start""",
        [request.start, request.end],
    )
    return visual(
        "basket-histogram",
        "Como se distribuem as compras",
        items,
        [("count", "Atendimentos"), ("cumulative_count", "Atendimentos acumulados")],
        "histogram",
        "integer",
        description="Faixas de R$ 100; linha acumulada na escala percentual.",
        alternate={"amount": "Valor vendido", "cumulative_amount": "Valor acumulado"},
        alternate_format="money",
    )


def receivable_terms(con, request):
    items = rows(
        con,
        """WITH provisions AS (SELECT provision_id,min(day) AS day FROM s
        WHERE day BETWEEN ? AND ? AND provision_id IS NOT NULL GROUP BY provision_id),
        receipts AS (SELECT DISTINCT receipts.id,provisions.day,receipts.scheduled_on,receipts.net
        FROM bi_receipts receipts JOIN bi_obligations obligation ON obligation.id=receipts.obligation_id AND obligation.connection_id=receipts.connection_id
        JOIN provisions ON provisions.provision_id=obligation.provision_id
        WHERE receipts.connection_id=getvariable('bi_source') AND obligation.currency=getvariable('bi_currency') AND receipts.method IN ('card','cash')),
        grouped AS (SELECT day,round(date_diff('day',day,scheduled_on)/30)*30 AS term_days,sum(net) AS amount
        FROM receipts WHERE scheduled_on IS NOT NULL GROUP BY day,term_days)
        SELECT day::VARCHAR||':'||CAST(term_days AS INTEGER)::VARCHAR AS id,day,CAST(term_days AS INTEGER) AS term_days,amount,
        sum(amount) OVER(PARTITION BY day) AS day_total,amount/nullif(sum(amount) OVER(PARTITION BY day),0) AS share
        FROM grouped ORDER BY day DESC,term_days""",
        [request.start, request.end],
    )
    by_day = {}
    terms = sorted({item["term_days"] for item in items})
    for item in items:
        row = by_day.setdefault(item["day"], {"label": item["day"]})
        row["term_" + str(item["term_days"])] = item["amount"]
    for row in by_day.values():
        for term in terms:
            row.setdefault("term_" + str(term), ZERO)
    plot = visual(
        "receivable-terms",
        "Recebíveis por prazo",
        [by_day[day] for day in sorted(by_day)],
        [("term_" + str(term), f"{term} dias") for term in terms],
        "stacked-bar",
        description="Agenda informada de cartão e dinheiro, agrupada em faixas de 30 dias após a venda.",
    )
    return plot, table(
        "receivable-terms",
        "Recebíveis por prazo",
        [
            column("day", "Venda", "date"),
            column("term_days", "Prazo (dias)", "integer"),
            column("amount", "Líquido previsto", "money"),
            column("share", "Participação", "percent"),
        ],
        items[:100],
    )


def assortment_panels(con, request):
    categories = rows(
        con,
        """SELECT DISTINCT j.value->>'scheme' AS scheme FROM p,json_each(p.classifications) j
        WHERE upper(replace(j.value->>'scheme','Ç','C')) IN ('COLECAO','COLLECTION') ORDER BY scheme LIMIT 1""",
    )
    if not categories:
        return []
    scheme = categories[0]["scheme"]
    panels = []
    for kind, pattern, title in [
        ("season", "[^a-zA-Z]", "Vendas por coleção / estação"),
        ("year", "[a-zA-Z]", "Vendas por coleção / ano"),
    ]:
        items = rows(
            con,
            """WITH dimensions AS (SELECT l.*,j.value->>'name' AS collection FROM l JOIN p ON p.external_id=l.product_id AND p.resource=l.product_resource
            CROSS JOIN json_each(p.classifications) j WHERE j.value->>'scheme'=? AND l.day BETWEEN ? AND ?)
            SELECT date_trunc('month',day)::DATE AS month,coalesce(nullif(regexp_replace(collection,?,'','g'),''),'Sem informação') AS category,
            sum(amount-discount) AS amount,sum(cost) AS cost FROM dimensions GROUP BY 1,2 ORDER BY 1,2""",
            [scheme, request.start, request.end, pattern],
        )
        labels = sorted({row["category"] for row in items})
        mapping = {name: "category_" + str(index) for index, name in enumerate(labels)}
        by_month = {}
        for row in items:
            by_month.setdefault(row["month"], {"label": row["month"]})[
                mapping[row["category"]]
            ] = row["amount"]
        for row in by_month.values():
            for key in mapping.values():
                row.setdefault(key, ZERO)
        panels.append(
            visual(
                "assortment-" + kind,
                title,
                list(by_month.values()),
                [(key, name) for name, key in mapping.items()],
                "stacked-bar",
                x_format="month",
            )
        )
    return panels


def sales(con, request, meta):
    metrics, _ = sales_metrics(con, request)
    units = unit_totals(con, request.start, request.end)
    revenue = metrics[0]["value"]
    quantity = units["units"]
    average = (
        revenue / quantity
        if revenue is not None
        and quantity
        and units["unit_count"] == 1
        and not units["unknown_units"]
        else None
    )
    metrics.insert(
        2,
        metric(
            "average-price",
            "Preço médio",
            average,
            "money",
            "Receita ajustada por unidade comparável.",
        ),
    )
    intraday, intraday_gauge, anchor = pacing(con, request, meta)
    monthly, monthly_gauges = month_projection(con, request, meta, anchor)
    charts = [
        intraday,
        monthly,
        *composition(con, anchor),
        *weekly_metrics(con, request, anchor, meta["now"]),
        histogram(con, request),
    ]
    monthly_sellers = seller_results(con, request, anchor)
    breakdown = rows(
        con,
        """SELECT coalesce(seller_id,'unassigned') AS id,max(seller_name) AS label,sum(revenue) AS month,
        sum(revenue) FILTER(WHERE day>=?-INTERVAL '7 days') AS week,sum(revenue) FILTER(WHERE day=?) AS today
        FROM s WHERE day BETWEEN ? AND ? GROUP BY seller_id ORDER BY month DESC""",
        [anchor, anchor, anchor.replace(day=1), anchor],
    )
    for row in breakdown:
        row["week"] = row["week"] if row["week"] is not None else ZERO
        row["today"] = row["today"] if row["today"] is not None else ZERO
    charts.append(
        visual(
            "seller-sales",
            "Vendas por vendedora",
            breakdown,
            [("month", "Mês"), ("week", "Últimos 7 dias"), ("today", "Hoje")],
            "grouped-bar",
        )
    )
    search_fields = "contains(lower(coalesce(number,'')),lower(?)) OR contains(lower(coalesce(seller_name,'')),lower(?))"
    search_params = [request.search, request.search]
    if request.customer_identity:
        search_fields += " OR contains(lower(coalesce(customer_name,'')),lower(?))"
        search_params.append(request.search)
    day_rows = rows(
        con,
        f"""SELECT id,number,day,strftime(timezone(getvariable('bi_timezone'),occurred_at),'%H:%M') AS time,
        seller_name,revenue,exchange_credit,exchange_tender,header_discount AS order_discount,discounts-header_discount AS item_discount,
        (SELECT sum(quantity) FROM l WHERE l.document_id=s.id) AS units,
        CASE WHEN discounts+source_net=0 THEN 0 ELSE discounts/nullif(discounts+source_net,0) END AS discount_rate,
        {"customer_name,p.document,p.emails::VARCHAR AS emails,p.phones::VARCHAR AS phones," if request.customer_identity else ""}cost FROM s LEFT JOIN parties p ON p.external_id=s.customer_id WHERE day=? AND ({search_fields}) ORDER BY occurred_at DESC,id LIMIT ? OFFSET ?""",
        [anchor, *search_params, request.limit + 1, request.offset],
    )
    period_rows = rows(
        con,
        f"""SELECT id,number,day,strftime(timezone(getvariable('bi_timezone'),occurred_at),'%H:%M') AS time,
        seller_name,revenue,exchange_credit,exchange_tender,header_discount AS order_discount,discounts-header_discount AS item_discount,
        (SELECT sum(quantity) FROM l WHERE l.document_id=s.id) AS units,
        CASE WHEN discounts+source_net=0 THEN 0 ELSE discounts/nullif(discounts+source_net,0) END AS discount_rate,
        {"customer_name,p.document,p.emails::VARCHAR AS emails,p.phones::VARCHAR AS phones," if request.customer_identity else ""}cost FROM s LEFT JOIN parties p ON p.external_id=s.customer_id WHERE day BETWEEN ? AND ? AND ({search_fields})
        ORDER BY day DESC,occurred_at DESC,id LIMIT ? OFFSET ?""",
        [request.start, request.end, *search_params, request.limit + 1, request.offset],
    )
    if not request.costs or not request.margins:
        for row in [*day_rows, *period_rows]:
            row.pop("cost", None)
    columns = [column("time", "Hora"), column("number", "Pedido")]
    if request.customer_identity:
        columns.append(column("customer_name", "Cliente"))
    columns.extend(
        [
            column("seller_name", "Vendedor"),
            column("revenue", "Venda líquida", "money"),
            column("exchange_credit", "Troca externa", "money"),
            column("exchange_tender", "Troca interna", "money"),
            column("order_discount", "Desconto compra", "money"),
            column("item_discount", "Desconto itens", "money"),
            column("discount_rate", "Desconto total", "percent"),
            column("units", "Unidades comerciais", "number"),
        ]
    )
    if request.customer_identity:
        columns.extend(
            [
                column("document", "Documento"),
                column("emails", "Emails"),
                column("phones", "Telefones"),
            ]
        )
    if request.costs and request.margins:
        columns.append(column("cost", "Custo", "money"))
    tables = [
        table(
            "sales-detail",
            "Vendas no período",
            [column("day", "Data", "date"), *columns],
            period_rows,
            request,
        ),
        table(
            "day-sales",
            "Vendas do dia",
            columns,
            day_rows,
            request,
            anchor.strftime("%d/%m/%Y"),
        ),
        monthly_sellers,
    ]
    if request.store_sales and "receivables" in request.allowed_topics:
        terms, terms_table = receivable_terms(con, request)
        charts.append(terms)
        tables.append(terms_table)
    if request.store_sales:
        charts.extend(assortment_panels(con, request))
        from .inventory import assortment

        dimensions, categories = assortment(con, request)
        if not (request.costs and request.margins):
            for category in categories:
                category.pop("cost", None)
        if request.facet:
            facet_columns = [
                column("category", "Classificação"),
                column("unit", "Unidade"),
                column("quantity", "Quantidade", "number"),
                column("transactions", "Pedidos", "integer"),
                column("commercial_sales", "Venda comercial dos itens", "money"),
            ]
            if request.costs and request.margins:
                facet_columns.append(column("cost", "Custo conhecido", "money"))
            tables.append(
                table(
                    "assortment",
                    "Desempenho do sortimento",
                    facet_columns,
                    categories,
                    description="Agrupamento pelas classificações e variantes desta origem; quantidades separadas por unidade.",
                )
            )
        target = one(
            con,
            "SELECT max(amount) AS amount FROM bi_targets WHERE month=? AND currency=getvariable('bi_currency')",
            [anchor.strftime("%Y-%m")],
        )["amount"]
        if target is not None:
            mtd = monthly_gauges[1]["value"]
            metrics.extend(
                [
                    metric("monthly-target", "Meta do mês", target, "money"),
                    metric(
                        "target-attainment",
                        "Atingimento do mês",
                        mtd / target if mtd is not None and target > 0 else None,
                        "percent",
                    ),
                ]
            )
    else:
        dimensions = []
    metrics.append(
        metric(
            "cancellations",
            "Cancelamentos",
            one(
                con,
                "SELECT count(*) AS count FROM all_sales WHERE canceled AND day BETWEEN ? AND ?",
                [request.start, request.end],
            )["count"],
            "integer",
        )
    )
    result = report(
        metrics,
        charts,
        tables,
        [
            "Receita na base da loja. Adiantamentos e créditos de troca continuam separados de descontos.",
            "Ritmo intradiário compara os mesmos dias da semana com venda nos últimos 59 dias; a hora corrente permanece parcial.",
            "Fechamento mensal usa médias de dias da semana e fração intradiária das últimas oito semanas. É uma referência operacional, sem intervalo de confiança.",
            "Composição bruta reproduz receita líquida, trocas e descontos sem somar parcelas aos pedidos.",
            "Recebíveis por prazo mostra agenda prevista, não caixa recebido; este painel exige permissão financeira.",
        ],
    )
    result["gauges"] = [intraday_gauge, *monthly_gauges]
    result["layout"] = "retail-sales"
    result["dimensions"] = dimensions
    return result
