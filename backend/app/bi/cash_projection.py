"""Seven-day cash scenarios based on dated balances and explicit net commitments."""

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from statistics import median

from .finance import OPEN, bank_position
from .presentation import one, rows
from .retail_sales import daily_values


def streams_complete(con, resources):
    return one(
        con,
        """SELECT count(DISTINCT resource) FILTER(WHERE last_success_at IS NOT NULL
          AND quarantine_count=0 AND status IN ('completed','idle','success'))=? AND
          NOT EXISTS (SELECT 1 FROM bi_errors WHERE connection_id=getvariable('bi_source')
            AND resource IN (SELECT unnest(CAST(? AS VARCHAR[]))) AND errors>0) AS ok
        FROM bi_streams WHERE connection_id=getvariable('bi_source')
          AND resource IN (SELECT unnest(CAST(? AS VARCHAR[])))""",
        [len(resources), resources, resources],
    )["ok"]


def scheduled_commitments(con, end):
    return rows(
        con,
        f"""WITH schedules AS (
        SELECT r.obligation_id,sum(r.gross) AS gross,
          count(*) FILTER(WHERE r.scheduled_on IS NULL OR r.gross IS NULL OR r.net IS NULL
            OR r.gross<0 OR r.net<0 OR r.net>r.gross) AS unknown
        FROM r WHERE r.kind='expected_card_receipt' GROUP BY r.obligation_id
        ), commitments AS (
          SELECT o.due_date AS day,o.direction,o.outstanding AS amount
          FROM o LEFT JOIN schedules ON schedules.obligation_id=o.id
          WHERE {OPEN} AND (o.direction='payable' OR schedules.obligation_id IS NULL)
          UNION ALL
          SELECT r.scheduled_on,o.direction,
            CASE WHEN schedules.unknown=0 AND schedules.gross=o.outstanding THEN r.net END
          FROM o JOIN schedules ON schedules.obligation_id=o.id JOIN r ON r.obligation_id=o.id
          WHERE o.direction='receivable' AND {OPEN} AND r.kind='expected_card_receipt'
        ) SELECT day,direction,CASE WHEN count(*) FILTER(WHERE amount IS NULL OR amount<0)=0
          THEN sum(amount) END AS amount
        FROM commitments WHERE day<=? OR day IS NULL GROUP BY day,direction""",
        [end],
    )


def projected_settlements(con, request, today, days):
    if not request.store_sales or not streams_complete(con, ["sales_orders"]):
        return None
    first = today - timedelta(days=90)
    history = daily_values(con, first, today - timedelta(days=1))
    if (
        not history
        or history[0]["day"] > today - timedelta(days=56)
        or any(row["unknown"] or row["value"] < 0 for row in history)
    ):
        return None
    sales = {row["day"]: row["value"] for row in history}
    mix = rows(
        con,
        """WITH sales AS (SELECT provision_id,min(day) AS day FROM s
          WHERE day>=? AND day<? AND provision_id IS NOT NULL GROUP BY provision_id),
        receipts AS (
          SELECT date_diff('day',sales.day,r.scheduled_on) AS lag,r.net,r.gross
          FROM r JOIN o ON o.id=r.obligation_id JOIN sales ON sales.provision_id=o.provision_id
          WHERE o.direction='receivable' AND r.method IN ('card','cash','pix','transfer')
        ) SELECT lag,sum(net) AS net,count(*) FILTER(WHERE net IS NULL OR gross IS NULL
          OR net<0 OR net>gross) AS unknown FROM receipts GROUP BY lag""",
        [first, today],
    )
    revenue = sum(sales.values(), Decimal(0))
    if (
        not mix
        or not revenue
        or any(row["unknown"] or row["lag"] is None or row["lag"] < 0 for row in mix)
        or sum(row["net"] for row in mix) > revenue
    ):
        return None
    settlements = defaultdict(Decimal)
    for sale_day in days:
        # Matching weekdays must all be closed, including the last forecast day.
        prior = sale_day - timedelta(days=7)
        if prior >= today:
            prior -= timedelta(days=7)
        estimate = median(
            [sales.get(prior - timedelta(weeks=w), Decimal(0)) for w in range(8)]
        )
        for row in mix:
            due = sale_day + timedelta(days=row["lag"])
            if due <= days[-1]:
                settlements[due] += estimate * row["net"] / revenue
    return settlements


CASH_CRITERIA = (
    "Estimativa de fechamento diário a partir de saldo bancário datado e compromissos "
    "com saldo residual explícito. Usa o líquido agendado do cartão quando as parcelas "
    "cobrem o saldo devedor. O cenário com vendas usa a mediana de oito dias da semana "
    "comparáveis e a distribuição líquida de prazos observada. Vendas futuras não "
    "repetem recebíveis existentes."
)


def cash_projection(con, request, today):
    days = [today + timedelta(days=i) for i in range(1, 8)]
    balances, opening = bank_position(con, today)
    if opening is None or any(balance["day"] != today for balance in balances):
        return (
            [],
            "É necessário saldo bancário com data de hoje para todas as contas importadas.",
        )
    if not streams_complete(con, ["receivables", "payables"]):
        return [], "Carga de contas a receber e a pagar incompleta."
    commitments = scheduled_commitments(con, days[-1])
    if any(
        not row["day"] or row["day"] <= today or row["amount"] is None
        for row in commitments
    ):
        return (
            [],
            "Há compromissos vencidos, sem data ou sem saldo líquido verificável.",
        )
    amounts = {(row["day"], row["direction"]): row["amount"] for row in commitments}
    settlements = projected_settlements(con, request, today, days)
    points = []
    balance = opening
    new_sales = Decimal(0)
    for day in days:
        balance += amounts.get((day, "receivable"), 0) - amounts.get(
            (day, "payable"), 0
        )
        if settlements is not None:
            new_sales += settlements[day]
        points.append(
            {
                "label": day,
                "without_sales": balance,
                "with_sales": balance + new_sales if settlements is not None else None,
            }
        )
    return points, CASH_CRITERIA


def lowest(points, scenario):
    return min(
        (row[scenario] for row in points if row[scenario] is not None), default=None
    )
