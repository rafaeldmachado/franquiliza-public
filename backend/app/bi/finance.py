"""Titles, scheduled receipts and actual cash stay separate throughout reporting."""

from .presentation import rows, one, metric, column, table, chart, report

OPEN = "(outstanding IS NULL OR outstanding<>0) AND status<>'settled'"
DUE_WINDOW = "(due_date BETWEEN getvariable('bi_start') AND getvariable('bi_end') OR due_date IS NULL)"
KNOWN_BALANCE = (
    "CASE WHEN count(*) FILTER(WHERE outstanding IS NULL)=0 THEN sum(outstanding) END"
)


def title_totals(con, direction, window=False):
    result = one(
        con,
        f"""SELECT count(*) AS count,{KNOWN_BALANCE} AS outstanding,
        count(*) FILTER(WHERE outstanding IS NULL) AS unknown,
        count(*) FILTER(WHERE due_date IS NULL) AS undated,
        CASE WHEN count(*) FILTER(WHERE outstanding IS NULL AND due_date<getvariable('bi_today'))=0
            THEN sum(outstanding) FILTER(WHERE due_date<getvariable('bi_today')) END AS overdue,
        count(*) FILTER(WHERE due_date<getvariable('bi_today')) AS overdue_count
        FROM o WHERE direction=? AND {OPEN} {"AND " + DUE_WINDOW if window else ""}""",
        [direction],
    )

    if not result["overdue_count"] and result["count"]:
        result["overdue"] = 0
    # Zero titles is only evidence of a zero balance after a successful full cycle.
    if not result["count"]:
        complete = one(
            con,
            "SELECT count(*) AS count FROM bi_streams WHERE connection_id=getvariable('bi_source') AND resource=? AND last_success_at IS NOT NULL AND status='completed' AND quarantine_count=0",
            ["receivables" if direction == "receivable" else "payables"],
        )["count"]
        if complete:
            result["outstanding"], result["overdue"] = 0, 0
    return result


def liquidity(con):
    return rows(
        con,
        f"""SELECT due_date AS label,
        CASE WHEN count(*) FILTER(WHERE direction='receivable' AND outstanding IS NULL)=0
             THEN coalesce(sum(outstanding) FILTER(WHERE direction='receivable'),0) END AS receivable,
        CASE WHEN count(*) FILTER(WHERE direction='payable' AND outstanding IS NULL)=0
             THEN coalesce(sum(outstanding) FILTER(WHERE direction='payable'),0) END AS payable
        FROM o WHERE {OPEN} AND due_date BETWEEN getvariable('bi_start') AND getvariable('bi_end')
        GROUP BY due_date ORDER BY due_date""",
    )


def titles(con, request, meta):
    direction = "receivable" if request.topic == "receivables" else "payable"
    title = "receber" if direction == "receivable" else "pagar"
    totals = title_totals(con, direction, window=True)
    items = rows(
        con,
        f"""SELECT o.id,o.number,o.due_date,o.installment,o.installments,
        o.principal,o.settled,o.outstanding,o.status,parties.name AS party,
        CASE WHEN o.due_date IS NULL THEN NULL ELSE greatest(0,date_diff('day',o.due_date,getvariable('bi_today'))) END AS overdue_days
        FROM o LEFT JOIN parties ON parties.external_id=o.party_id
        WHERE o.direction=? AND {OPEN} AND {DUE_WINDOW}
        AND (contains(lower(coalesce(o.number,'')),lower(?)) OR contains(lower(coalesce(parties.name,'')),lower(?)))
        ORDER BY o.due_date NULLS FIRST,o.id LIMIT ? OFFSET ?""",
        [direction, request.search, request.search, request.limit + 1, request.offset],
    )
    aging = rows(
        con,
        f"""SELECT CASE WHEN due_date IS NULL THEN 'Sem vencimento'
        WHEN due_date>=getvariable('bi_today') THEN 'A vencer'
        WHEN date_diff('day',due_date,getvariable('bi_today'))<=30 THEN '1–30 dias'
        WHEN date_diff('day',due_date,getvariable('bi_today'))<=60 THEN '31–60 dias'
        WHEN date_diff('day',due_date,getvariable('bi_today'))<=90 THEN '61–90 dias'
        ELSE 'Mais de 90 dias' END AS id,count(*) AS titles,{KNOWN_BALANCE} AS outstanding
        FROM o WHERE direction=? AND {OPEN} AND {DUE_WINDOW} GROUP BY 1 ORDER BY 1""",
        [direction],
    )
    tables = [
        table(
            "titles",
            "Títulos em aberto",
            [
                column("number", "Documento"),
                column("party", "Contraparte"),
                column("due_date", "Vencimento", "date"),
                column("installment", "Parcela", "integer"),
                column("principal", "Principal", "money"),
                column("settled", "Baixa informada", "money"),
                column("outstanding", "Saldo explícito", "money"),
                column("overdue_days", "Dias em atraso", "integer"),
            ],
            items,
            request,
        ),
        table(
            "aging",
            "Envelhecimento dos saldos",
            [
                column("id", "Faixa"),
                column("titles", "Títulos", "integer"),
                column("outstanding", "Saldo", "money"),
            ],
            aging,
        ),
    ]
    if direction == "receivable":
        schedules = rows(
            con,
            """SELECT r.id,r.method,r.scheduled_on,r.installment,r.installments,r.gross,r.net,r.fee
            FROM r WHERE kind='expected_card_receipt' AND scheduled_on BETWEEN getvariable('bi_start') AND getvariable('bi_end')
            ORDER BY scheduled_on,id LIMIT 100""",
        )
        tables.append(
            table(
                "card-schedules",
                "Agenda informada de cartões",
                [
                    column("method", "Meio"),
                    column("scheduled_on", "Data prevista", "date"),
                    column("installment", "Parcela", "integer"),
                    column("gross", "Bruto previsto", "money"),
                    column("net", "Líquido previsto", "money"),
                    column("fee", "Taxa informada", "money"),
                ],
                schedules,
                description="Agenda esperada, sem comprovação bancária. Não é adicionada novamente ao saldo dos títulos.",
            )
        )
    notes = [
        "Filtros por vencimento; saldos representam o estado atual importado, não uma reconstrução histórica.",
        "Baixa pode conter compensação, renegociação ou crédito; não representa automaticamente entrada ou saída de caixa.",
    ]
    if totals["unknown"]:
        notes.append(
            f"{totals['unknown']} títulos não possuem saldo devedor explícito; o total permanece indisponível."
        )
    return report(
        [
            metric(
                "outstanding",
                f"Saldo a {title}",
                totals["outstanding"],
                "money",
                "Saldo explícito dos títulos na janela de vencimento.",
            ),
            metric(
                "overdue",
                "Saldo vencido",
                totals["overdue"],
                "money",
                "Atraso medido na data atual da loja.",
            ),
            metric("titles", "Títulos em aberto", totals["count"], "integer"),
            metric("undated", "Sem vencimento informado", totals["undated"], "integer"),
        ],
        [
            chart(
                "liquidity",
                "Vencimentos previstos",
                liquidity(con),
                [("receivable", "A receber"), ("payable", "A pagar")],
            )
        ],
        tables,
        notes,
    )


def bank_position(con, as_of):
    balances = rows(
        con,
        """SELECT account_id AS id,day,amount FROM (
        SELECT *,row_number() OVER(PARTITION BY account_id ORDER BY day DESC,CASE WHEN status IN ('reconciled','confirmed') THEN 0 ELSE 1 END,updated_at DESC,id) AS position
        FROM bi_finance WHERE kind IN ('bank_balance','bank_balance_reconstruction') AND account_id IS NOT NULL
        AND currency=getvariable('bi_currency') AND status IN ('reconciled','confirmed','reconstructed') AND day<=?
        ) balances WHERE position=1 ORDER BY account_id LIMIT 100""",
        [as_of],
    )
    expected_accounts = rows(
        con,
        "SELECT id FROM bi_bank_accounts WHERE currency=getvariable('bi_currency') LIMIT 101",
    )
    covered_accounts = {row["id"] for row in balances}
    reported = (
        sum(row["amount"] for row in balances)
        if balances
        and len(expected_accounts) <= 100
        and all(row["id"] in covered_accounts for row in expected_accounts)
        else None
    )
    return balances, reported


def cash(con, request, meta):
    from .cash_projection import cash_projection, lowest

    # Bank statement rows take precedence as a separate source. Never add the
    # same cash seen in ERP movements and bank imports without reconciliation.
    bank_count = one(
        con,
        """SELECT count(*) AS count FROM bi_finance WHERE kind='bank_transaction'
        AND currency=getvariable('bi_currency') AND status IN ('posted','settled','confirmed','reconciled')""",
    )["count"]
    if bank_count:
        source = """SELECT id,day,direction,amount,description FROM (
            SELECT *,row_number() OVER(PARTITION BY account_id,coalesce(external_reference,id)
                ORDER BY updated_at DESC,id) AS position FROM bi_finance
            WHERE kind='bank_transaction' AND currency=getvariable('bi_currency')
              AND status IN ('posted','settled','confirmed','reconciled')) imported WHERE position=1"""
        source_label = "Extratos bancários importados"
    else:
        source = """SELECT id,timezone(getvariable('bi_timezone'),occurred_at)::DATE AS day,
            direction,amount,method AS description FROM bi_payments
            WHERE connection_id=getvariable('bi_source') AND currency=getvariable('bi_currency')
              AND status IN ('posted','settled','confirmed','reconciled')"""
        source_label = "Movimentos efetivos informados pelo ERP"
    con.execute("CREATE TEMP VIEW cash_movements AS " + source)
    totals = one(
        con,
        """SELECT count(*) AS count,sum(amount) FILTER(WHERE direction='incoming') AS incoming,
        sum(amount) FILTER(WHERE direction='outgoing') AS outgoing,
        sum(CASE WHEN direction='incoming' THEN amount WHEN direction='outgoing' THEN -amount END) AS net
        FROM cash_movements WHERE day BETWEEN getvariable('bi_start') AND getvariable('bi_end')""",
    )
    if totals["count"]:
        totals["incoming"] = totals["incoming"] if totals["incoming"] is not None else 0
        totals["outgoing"] = totals["outgoing"] if totals["outgoing"] is not None else 0
    daily = rows(
        con,
        """SELECT day AS label,
        coalesce(sum(amount) FILTER(WHERE direction='incoming'),0) AS incoming,
        coalesce(sum(amount) FILTER(WHERE direction='outgoing'),0) AS outgoing
        FROM cash_movements WHERE day BETWEEN getvariable('bi_start') AND getvariable('bi_end')
        GROUP BY day ORDER BY day""",
    )
    items = rows(
        con,
        """SELECT * FROM cash_movements
        WHERE day BETWEEN getvariable('bi_start') AND getvariable('bi_end')
        AND contains(lower(coalesce(description,'')),lower(?))
        ORDER BY day DESC,id LIMIT ? OFFSET ?""",
        [request.search, request.limit + 1, request.offset],
    )
    balances, reported = bank_position(con, request.end)
    exposure, criteria = cash_projection(con, request, meta["today"])
    exposure = [row for row in exposure if request.start <= row["label"] <= request.end]
    projection = chart(
        "cash-projection",
        "Saldo de caixa projetado",
        exposure,
        [
            ("without_sales", "Sem novas vendas"),
            ("with_sales", "Com vendas projetadas"),
        ],
        description=criteria,
    )
    projection["projected"] = True
    projection["empty_reason"] = (
        criteria if not exposure and request.end > meta["today"] else None
    )
    return report(
        [
            metric(
                "cash-lowest",
                "Menor saldo projetado",
                lowest(exposure, "without_sales"),
                "money",
                criteria,
            ),
            metric(
                "cash-lowest-with-sales",
                "Menor saldo com vendas projetadas",
                lowest(exposure, "with_sales"),
                "money",
                criteria,
            ),
            metric(
                "incoming",
                "Entradas efetivas registradas",
                totals["incoming"],
                "money",
                source_label,
            ),
            metric(
                "outgoing",
                "Saídas efetivas registradas",
                totals["outgoing"],
                "money",
                source_label,
            ),
            metric(
                "net",
                "Movimento líquido",
                totals["net"],
                "money",
                "Variação observada no período; não é saldo bancário.",
            ),
            metric(
                "bank-balance",
                "Saldo escriturado bancário",
                reported,
                "money",
                "Saldo confirmado ou reconstruído pelo histórico completo declarado; não equivale automaticamente ao saldo disponível.",
            ),
        ],
        [
            *([projection] if request.end > meta["today"] else []),
            chart(
                "cash",
                "Movimentação efetiva",
                daily,
                [("incoming", "Entradas"), ("outgoing", "Saídas")],
            ),
            chart(
                "commitments",
                "Agenda de títulos em aberto",
                liquidity(con),
                [("receivable", "A receber"), ("payable", "A pagar")],
            ),
        ],
        [
            table(
                "cash-movements",
                "Movimentos efetivos",
                [
                    column("day", "Data", "date"),
                    column("direction", "Direção"),
                    column("description", "Descrição"),
                    column("amount", "Valor", "money"),
                ],
                items,
                request,
            ),
            table(
                "bank-balances",
                "Saldos escriturados por conta",
                [
                    column("id", "Conta"),
                    column("day", "Data do saldo", "date"),
                    column("amount", "Saldo informado", "money"),
                ],
                balances,
            ),
        ],
        [
            "Títulos, baixas e parcelas previstas são separados dos movimentos efetivos.",
            "Sem saldo de abertura ou extrato conciliado, não se presume saldo bancário zero.",
            "Os saldos cobrem somente contas importadas; movimentos bancários e ERP não são somados sem conciliação.",
        ],
    )


def capital_position(con, today):
    ar, ap = title_totals(con, "receivable"), title_totals(con, "payable")
    _, bank_cash = bank_position(con, today)
    cash_working = (
        bank_cash + ar["outstanding"] - ap["outstanding"]
        if all(
            value is not None
            for value in [bank_cash, ar["outstanding"], ap["outstanding"]]
        )
        else None
    )
    return cash_working, bank_cash, ar["outstanding"], ap["outstanding"]


BANK_DAILY = """bank_ranked AS (
      SELECT *,row_number() OVER(PARTITION BY kind,account_id,coalesce(external_reference,id)
        ORDER BY updated_at DESC,id DESC) AS position FROM bi_finance
        WHERE kind IN ('bank_transaction','bank_daily_flow') AND currency=getvariable('bi_currency')
        AND status IN ('posted','settled','confirmed','reconciled')
    ), bank AS (
      SELECT day,sum(CASE WHEN direction='incoming' THEN amount WHEN direction='outgoing' THEN -amount END) AS delta
      FROM bank_ranked b WHERE position=1 AND (kind='bank_transaction' OR NOT EXISTS (
        SELECT 1 FROM bank_ranked d WHERE d.position=1 AND d.kind='bank_transaction'
          AND d.account_id=b.account_id AND d.day=b.day
      )) GROUP BY day
    )"""


def bank_activity(con, start, end):
    return rows(
        con,
        f"WITH {BANK_DAILY} SELECT day AS label, delta FROM bank WHERE day BETWEEN ? AND ? ORDER BY day",
        [start, end],
    )


def contractual_trajectory(con, start, end):
    # Difference events keep Grafana's contractual estimate bounded by the requested dates.
    return rows(
        con,
        f"""WITH contracts AS (
      SELECT o.issued_on AS issued,r.scheduled_on AS due,r.net AS amount,'ar' AS kind
      FROM r JOIN o ON o.id=r.obligation_id WHERE r.kind='expected_card_receipt'
        AND o.direction='receivable' AND r.net IS NOT NULL
      UNION ALL SELECT issued_on,due_date,principal,'ap' FROM o WHERE direction='payable'
    ), events AS (
      SELECT issued AS day,kind,amount AS delta FROM contracts WHERE due>issued
      UNION ALL SELECT due,kind,-amount FROM contracts WHERE due>issued
    ), {BANK_DAILY}, bounds AS (
      SELECT least(?,(SELECT min(day) FROM events),(SELECT min(day) FROM bank)) AS first
    ), dates AS (
      SELECT unnest(generate_series(first,?,INTERVAL '1 day'))::DATE AS day FROM bounds
    ), daily AS (
      SELECT d.day,coalesce(sum(e.delta) FILTER(WHERE kind='ar'),0) AS ar_delta,
        coalesce(sum(e.delta) FILTER(WHERE kind='ap'),0) AS ap_delta
      FROM dates d LEFT JOIN events e ON e.day=d.day GROUP BY d.day
    ), cumulative AS (
      SELECT d.day,sum(ar_delta) OVER w AS scheduled_ar,sum(ap_delta) OVER w AS scheduled_ap,
        CASE WHEN (SELECT count(*) FROM bank)>0 THEN sum(coalesce(b.delta,0)) OVER w END AS bank_flow
      FROM daily d LEFT JOIN bank b ON b.day=d.day WINDOW w AS (ORDER BY d.day ROWS UNBOUNDED PRECEDING)
    ) SELECT day AS label,scheduled_ar,scheduled_ap,bank_flow,
      bank_flow+scheduled_ar-scheduled_ap AS position FROM cumulative
      WHERE day BETWEEN ? AND ? ORDER BY day""",
        [start, end, start, end],
    )


def working_capital(con, request, meta):
    from .inventory import inventory_totals

    stock_value = None
    if request.costs:
        prior_date = con.execute("SELECT getvariable('bi_inventory_date')").fetchone()[
            0
        ]
        con.execute("SET VARIABLE bi_inventory_date=?", [meta["today"]])
        try:
            stock_value = inventory_totals(con)["reference_value"]
        finally:
            con.execute("SET VARIABLE bi_inventory_date=?", [prior_date])
    cash_working, bank_cash, ar, ap = capital_position(con, meta["today"])
    values = [stock_value, ar, ap]
    working = (
        values[0] + values[1] - values[2]
        if all(value is not None for value in values)
        else None
    )
    calendar = liquidity(con)
    running = 0
    for row in calendar:
        running = (
            running + row["receivable"] - row["payable"]
            if running is not None
            and row["receivable"] is not None
            and row["payable"] is not None
            else None
        )
        row["net_change"] = running
    result = report(
        [
            metric(
                "working-capital",
                "Caixa + receber − pagar",
                cash_working,
                "money",
                "Saldo bancário escriturado + saldos residuais explícitos a receber − a pagar. Ausência de saldo residual não é zero.",
            ),
            metric(
                "bank-balance",
                "Saldo bancário escriturado",
                bank_cash,
                "money",
                "Saldo confirmado ou reconstruído por histórico integral declarado.",
            ),
            metric(
                "operating-capital",
                "Capital de giro operacional estimado",
                working,
                "money",
                "Estoque a custo referencial + títulos a receber − títulos a pagar.",
            ),
            metric(
                "inventory-value",
                "Estoque a custo referencial",
                stock_value,
                "money",
                "Estimativa com custo atual conhecido; não é avaliação contábil de estoque.",
            ),
            metric(
                "ar",
                "Títulos a receber",
                ar,
                "money",
                "Saldos atuais explícitos, inclusive vencidos.",
            ),
            metric(
                "ap",
                "Títulos a pagar",
                ap,
                "money",
                "Saldos atuais explícitos, inclusive vencidos.",
            ),
        ],
        [
            chart(
                "funding",
                "Variação contratada de caixa",
                calendar,
                [("net_change", "Recebíveis menos pagamentos acumulados")],
                description="Cenário pelos vencimentos dos títulos em aberto. Não presume saldo inicial nem recebimento garantido.",
            )
        ],
        [
            table(
                "liquidity-calendar",
                "Calendário de compromissos",
                [
                    column("label", "Vencimento", "date"),
                    column("receivable", "A receber", "money"),
                    column("payable", "A pagar", "money"),
                    column("net_change", "Variação acumulada", "money"),
                ],
                calendar,
            )
        ],
        [
            "Posição operacional na data atual da loja; o período filtra somente o calendário de vencimentos.",
            "Financiamentos, caixa, impostos e outras contas não são implicitamente incluídos nessa estimativa operacional.",
            "Custos ou saldos desconhecidos tornam a estimativa indisponível, em vez de serem tratados como zero.",
        ],
    )
    trajectory = contractual_trajectory(con, request.start, request.end)
    result["charts"].insert(
        0,
        chart(
            "contractual-working-capital",
            "Capital de giro · trajetória contratual",
            trajectory,
            [
                ("position", "Posição contratual + movimento bancário"),
                ("scheduled_ar", "Recebíveis ainda não previstos para liquidação"),
                ("scheduled_ap", "Pagamentos ainda não vencidos"),
                ("bank_flow", "Movimento bancário acumulado"),
            ],
            description="Reprodução do New panel: datas contratadas e movimento acumulado desde a primeira observação. Não representa saldo bancário conciliado.",
        ),
    )
    result["tables"].insert(
        0,
        table(
            "contractual-trajectory",
            "Trajetória diária",
            [
                column("label", "Data", "date"),
                column("scheduled_ar", "Recebíveis previstos", "money"),
                column("scheduled_ap", "Pagamentos previstos", "money"),
                column("bank_flow", "Movimento bancário acumulado", "money"),
                column("position", "Posição contratual", "money"),
            ],
            trajectory,
        ),
    )
    result["notes"].append(
        "A trajetória contratual mantém títulos entre emissão e vencimento/agenda, sem afirmar saldo devedor histórico. Movimento acumulado toma a primeira observação como origem; não presume saldo inicial da conta."
    )
    position = next(
        (row for row in reversed(trajectory) if row["label"] <= meta["today"]), {}
    )
    result["metrics"] = [
        metric(
            "trajectory-position",
            "Posição contratual",
            position.get("position"),
            "money",
            "Movimento bancário acumulado + cartões previstos − pagamentos não vencidos.",
        ),
        metric(
            "trajectory-bank",
            "Movimento bancário acumulado",
            position.get("bank_flow"),
            "money",
            "Desde a primeira observação; não é saldo da conta.",
        ),
        metric(
            "trajectory-ar",
            "Cartões ainda previstos",
            position.get("scheduled_ar"),
            "money",
            "Entre emissão e data prevista de liquidação.",
        ),
        metric(
            "trajectory-ap",
            "Pagamentos não vencidos",
            position.get("scheduled_ap"),
            "money",
            "Entre emissão e vencimento; não comprova saldo devedor.",
        ),
        *result["metrics"],
    ]
    result["layout"] = "working-capital"
    return result
