"""Inventory evidence and generic assortment dimensions, independent of industry."""

from .presentation import rows, one, metric, column, table, chart, report


def inventory_totals(con):
    return one(
        con,
        """SELECT count(DISTINCT product_id) AS products,count(*) AS positions,
        count(*) FILTER(WHERE available<=0) AS stockouts,
        count(*) FILTER(WHERE available IS NULL) AS unknown_availability,
        count(*) FILTER(WHERE minimum IS NULL) AS unknown_minimum,
        count(*) FILTER(WHERE on_hand<=0) AS physical_empty,
        count(*) FILTER(WHERE available<minimum) AS below_minimum,
        count(*) FILTER(WHERE on_hand<0) AS negative,
        count(*) FILTER(WHERE on_hand IS NULL OR (on_hand<>0 AND reference_cost IS NULL)) AS unknown_cost,
        CASE WHEN getvariable('bi_cost_currency')=getvariable('bi_currency')
          AND count(*) FILTER(WHERE on_hand IS NULL OR on_hand<0 OR (on_hand<>0 AND reference_cost IS NULL))=0
          THEN sum(CASE WHEN on_hand=0 THEN 0 ELSE on_hand*reference_cost END) END AS reference_value
        FROM stock WHERE coalesce(tracking_mode,'unknown')<>'none'""",
    )


def assortment(con, request):
    dimensions = rows(
        con,
        """SELECT DISTINCT 'classification:'||(j.value->>'scheme') AS id,
        j.value->>'scheme' AS label FROM p,json_each(p.classifications) j
        WHERE j.value->>'scheme' IS NOT NULL
        UNION SELECT DISTINCT 'variant:'||j.key AS id,j.key AS label FROM p,json_each(p.variants) j
        ORDER BY label LIMIT 50""",
    )
    if not request.facet:
        return dimensions, []
    kind, _, key = request.facet.partition(":")
    if kind not in ("classification", "variant") or not key:
        raise ValueError("Dimensão de análise inválida")
    label = (
        "j.value->>'name'"
        if kind == "classification"
        else "json_extract_string(j.value,'$')"
    )
    source = "p.classifications" if kind == "classification" else "p.variants"
    predicate = "j.value->>'scheme'=?" if kind == "classification" else "j.key=?"
    items = rows(
        con,
        f"""WITH classified AS (
        SELECT l.*,coalesce(dimension.label,'Sem classificação') AS category
        FROM {"l" if request.store_sales else "demand_lines"} l
        LEFT JOIN p ON p.external_id=l.product_id AND p.resource=l.product_resource
        LEFT JOIN LATERAL (SELECT {label} AS label FROM json_each({source}) j
            WHERE {predicate} ORDER BY label LIMIT 1) dimension ON true
        WHERE l.day BETWEEN getvariable('bi_start') AND getvariable('bi_end'))
        SELECT category||':'||coalesce(unit,'?') AS id,category,unit,
        {"CASE WHEN count(*) FILTER(WHERE amount IS NULL OR discount IS NULL)=0 THEN sum(amount-discount) END AS commercial_sales," if request.store_sales else ""}
        CASE WHEN count(*) FILTER(WHERE quantity IS NULL)=0 THEN sum(quantity) END AS quantity,
        count(DISTINCT document_id) AS transactions
        {",CASE WHEN count(*) FILTER(WHERE cost IS NULL)=0 THEN sum(cost) END AS cost" if request.margins and request.store_sales else ""}
        FROM classified GROUP BY category,unit ORDER BY transactions DESC,category LIMIT 100""",
        [key],
    )
    return dimensions, items


def stock_health(con, as_of):
    positions = rows(
        con,
        """SELECT health_bucket AS label, sum(positive_value) AS value,
        count(*) FILTER(WHERE on_hand IS NULL OR (on_hand>0 AND reference_cost IS NULL)) AS unknown_value,
        max(coalesce(as_of,observed_on)) AS latest
        FROM bi_stock_health WHERE connection_id=getvariable('bi_source')
        AND cost_currency=getvariable('bi_cost_currency')
        GROUP BY health_bucket ORDER BY health_bucket""",
    )
    latest = max((row["latest"] for row in positions if row["latest"]), default=None)
    total = sum(row["value"] or 0 for row in positions)
    ratios = (
        {
            row["label"]: (row["value"] or 0) / total
            for row in positions
            if row["label"] != "nonpositive"
        }
        if latest
        and latest <= as_of
        and total > 0
        and not any(row["unknown_value"] for row in positions)
        else {}
    )
    return (
        metric(
            "stock-health",
            "Estoque saudável por valor",
            ratios.get("healthy", 0) if ratios else None,
            "percent",
            "Proporção pelo custo referencial positivo. Usa idade FIFO estimada, giro e cobertura. Sem posição completa na data selecionada, a proporção fica indisponível.",
        ),
        ratios,
        latest if latest and latest <= as_of else None,
    )


def inventory(con, request, meta):
    totals = inventory_totals(con)
    days = max(1, (request.end - request.start).days + 1)
    items = rows(
        con,
        """WITH demand AS (
        SELECT product_id,unit,CASE WHEN count(*) FILTER(WHERE quantity IS NULL)=0 THEN sum(quantity) END AS units FROM demand_lines
        WHERE day BETWEEN getvariable('bi_start') AND getvariable('bi_end') GROUP BY product_id,unit)
        SELECT stock.id,stock.name,stock.sku,stock.unit,stock.location_id,stock.on_hand,
        stock.reserved,stock.available,stock.minimum,stock.in_transit,
        coalesce(stock.as_of,stock.observed_on) AS balance_on,demand.units AS sold_units,
        CASE WHEN demand.units>0 THEN stock.available*?/demand.units END AS cover_days
        FROM stock LEFT JOIN demand ON demand.product_id=stock.product_id AND demand.unit=stock.unit
        WHERE coalesce(stock.tracking_mode,'unknown')<>'none'
        AND (contains(lower(coalesce(stock.name,'')),lower(?)) OR contains(lower(coalesce(stock.sku,'')),lower(?)))
        ORDER BY CASE WHEN stock.available<=0 THEN 0 WHEN stock.available<stock.minimum THEN 1 ELSE 2 END,
        cover_days NULLS LAST,stock.id LIMIT ? OFFSET ?""",
        [days, request.search, request.search, request.limit + 1, request.offset],
    )
    health, buckets, observed = stock_health(con, request.end)
    metrics = [
        health,
        metric("skus", "SKUs com saldo observado", totals["products"], "integer"),
        metric(
            "physical-empty",
            "Posições sem saldo físico",
            totals["physical_empty"] if totals["positions"] else None,
            "integer",
        ),
        metric(
            "stockouts",
            "Posições sem disponibilidade",
            totals["stockouts"]
            if totals["positions"] and not totals["unknown_availability"]
            else None,
            "integer",
            "Por produto e local; saldos negativos são preservados.",
        ),
        metric(
            "below-minimum",
            "Abaixo do mínimo informado",
            totals["below_minimum"]
            if totals["positions"]
            and not totals["unknown_availability"]
            and not totals["unknown_minimum"]
            else None,
            "integer",
        ),
        metric(
            "negative",
            "Posições com saldo negativo",
            totals["negative"],
            "integer",
            "Prioridade para conciliação operacional.",
        ),
    ]
    if request.costs:
        metrics.append(
            metric(
                "reference-value",
                "Estoque a custo referencial",
                totals["reference_value"],
                "money",
                "Custo referencial atual; indisponível se houver custos desconhecidos ou saldos negativos.",
            )
        )
    age = rows(
        con,
        """WITH receipts AS (
        SELECT d.*,sum(quantity) OVER(PARTITION BY d.product_id,d.location_id
            ORDER BY d.day DESC,d.id DESC ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS newer
        FROM bi_lines d WHERE connection_id=getvariable('bi_source') AND currency=getvariable('bi_currency')
        AND kind='inbound_movement' AND NOT canceled AND quantity>0
        AND day<=getvariable('bi_inventory_date')),
        layers AS (SELECT stock.product_id,stock.location_id,stock.on_hand,
            stock.unit,stock.name,receipts.day,
            greatest(0,least(receipts.quantity,stock.on_hand-coalesce(receipts.newer,0))) AS remaining
            FROM stock JOIN receipts ON receipts.product_id=stock.product_id
                AND receipts.location_id=stock.location_id
            WHERE stock.on_hand>0 AND stock.unit IS NOT NULL
                AND (receipts.unit IS NULL OR receipts.unit='' OR receipts.unit=stock.unit))
        SELECT product_id||':'||location_id AS id,max(name) AS name,max(unit) AS unit,
            max(on_hand) AS on_hand,sum(remaining) AS traced,
            CASE WHEN sum(remaining)>=max(on_hand) THEN
                sum(remaining*date_diff('day',day,getvariable('bi_inventory_date')))/nullif(sum(remaining),0)
            END AS estimated_age_days
        FROM layers GROUP BY product_id,location_id
        ORDER BY estimated_age_days DESC NULLS LAST,id LIMIT 30""",
    )
    dimensions, categories = assortment(con, request)
    tables = [
        table(
            "inventory",
            "Disponibilidade e reposição",
            [
                column("name", "Produto"),
                column("sku", "SKU"),
                column("unit", "Unidade"),
                column("location_id", "Local"),
                column("balance_on", "Data do saldo", "date"),
                column("on_hand", "Físico", "number"),
                column("reserved", "Reservado", "number"),
                column("available", "Disponível", "number"),
                column("sold_units", "Vendido no período", "number"),
                column("cover_days", "Cobertura em dias", "number"),
            ],
            items,
            request,
            "Último saldo ERP disponível até o fim do período. Cobertura usa a demanda observada por produto e unidade.",
        ),
        table(
            "inventory-age",
            "Idade estimada do estoque — hipótese FIFO",
            [
                column("name", "Produto"),
                column("unit", "Unidade"),
                column("on_hand", "Físico", "number"),
                column("traced", "Com recebimento identificado", "number"),
                column("estimated_age_days", "Idade média estimada (dias)", "number"),
            ],
            age,
            description="Hipótese de consumo dos lotes mais antigos; não reconstrói uma valorização contábil auditada.",
        ),
    ]
    if request.facet:
        columns = [
            column("category", "Classificação"),
            column("unit", "Unidade"),
            column("quantity", "Quantidade", "number"),
            column("transactions", "Pedidos", "integer"),
        ]
        if request.store_sales:
            columns.append(
                column("commercial_sales", "Venda comercial dos itens", "money")
            )
        if request.margins and request.store_sales:
            columns.append(column("cost", "Custo conhecido", "money"))
        tables.append(
            table(
                "assortment",
                "Desempenho por classificação",
                columns,
                categories,
                description="Classificações e variantes do ERP; uma classificação principal por dimensão evita duplicar valores.",
            )
        )
    result = report(
        metrics,
        tables=tables,
        notes=[
            "Quantidades de unidades diferentes não são somadas. Cobertura ausente indica demanda ou disponibilidade insuficiente.",
            "Saldo físico histórico não informa automaticamente reservas históricas; valores desconhecidos permanecem indisponíveis.",
            "A idade FIFO é uma estimativa: transferências, devoluções, ajustes e recebimentos ausentes podem alterar os lotes reais.",
        ],
    )
    result["dimensions"] = dimensions
    result["stock_health"] = {"observed": observed, "buckets": buckets}
    return result


def purchases(con, request, meta):
    summary = one(
        con,
        """SELECT count(*) FILTER(WHERE kind='purchase_order') AS orders,
        count(*) FILTER(WHERE kind='inbound_movement') AS receipts,
        sum(amount) FILTER(WHERE kind='purchase_order') AS ordered,
        sum(amount) FILTER(WHERE kind='inbound_movement') AS received
        FROM purchases WHERE day BETWEEN getvariable('bi_start') AND getvariable('bi_end')""",
    )
    items = rows(
        con,
        f"""SELECT purchases.id,kind,day,number,parties.name AS supplier,status
        {",amount" if request.costs else ""} FROM purchases LEFT JOIN parties ON parties.external_id=purchases.party_id
        WHERE day BETWEEN getvariable('bi_start') AND getvariable('bi_end')
        AND (contains(lower(coalesce(number,'')),lower(?)) OR contains(lower(coalesce(parties.name,'')),lower(?)))
        ORDER BY day DESC,purchases.id LIMIT ? OFFSET ?""",
        [request.search, request.search, request.limit + 1, request.offset],
    )
    metrics = [
        metric(
            "purchase-orders",
            "Pedidos de compra registrados",
            summary["orders"],
            "integer",
        ),
        metric(
            "receipts", "Entradas físicas registradas", summary["receipts"], "integer"
        ),
    ]
    if request.costs:
        metrics += [
            metric(
                "ordered",
                "Valor dos pedidos",
                summary["ordered"],
                "money",
                "Intenção de compra; não aumenta estoque.",
            ),
            metric(
                "received",
                "Valor das entradas",
                summary["received"],
                "money",
                "Recebimentos; não é somado novamente aos pedidos.",
            ),
        ]
    columns = [
        column("kind", "Documento"),
        column("number", "Número"),
        column("day", "Data", "date"),
        column("supplier", "Fornecedor"),
        column("status", "Situação"),
    ]
    if request.costs:
        columns.append(column("amount", "Valor", "money"))
    daily = rows(
        con,
        """SELECT day AS label,count(*) FILTER(WHERE kind='purchase_order') AS orders,
        count(*) FILTER(WHERE kind='inbound_movement') AS receipts FROM purchases
        WHERE day BETWEEN getvariable('bi_start') AND getvariable('bi_end') GROUP BY day ORDER BY day""",
    )
    return report(
        metrics,
        [
            chart(
                "purchasing",
                "Compras e recebimentos",
                daily,
                [("orders", "Pedidos"), ("receipts", "Entradas físicas")],
                "integer",
            )
        ],
        [table("purchases", "Documentos de compra e entrada", columns, items, request)],
        [
            "Pedido, recebimento físico, nota fiscal e título a pagar são fatos distintos; seus totais não são somados como novas compras.",
            "Sem vínculo explícito de atendimento, a diferença entre pedidos e entradas não é rotulada como compra pendente.",
        ],
    )
