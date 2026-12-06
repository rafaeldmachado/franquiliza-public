"""Permission-aware consolidation: additive facts only, with explicit coverage."""

from concurrent.futures import ThreadPoolExecutor, wait
from decimal import Decimal, localcontext

from .presentation import metric, column, table, report, serializable

PORTFOLIO_TIMEOUT = 15

FIELDS = {
    "revenue": ("Receita das lojas autorizadas", "money", {"sales"}),
    "transactions": ("Atendimentos nas lojas autorizadas", "integer", {"sales"}),
    "inventory-skus": ("SKUs observados por loja", "integer", {"inventory"}),
    "inventory-stockouts": ("Posições sem disponibilidade", "integer", {"inventory"}),
    "operating-capital": (
        "Capital de giro operacional estimado",
        "money",
        {"working-capital"},
    ),
    "inventory-value": (
        "Estoque a custo referencial — financeiro",
        "money",
        {"working-capital"},
    ),
    "ar": ("Títulos a receber", "money", {"receivables", "working-capital"}),
    "ap": ("Títulos a pagar", "money", {"payables", "working-capital"}),
    "customers-active": ("Compradores por loja", "integer", {"customers"}),
    "customers-repeat": ("Compradores recorrentes por loja", "integer", {"customers"}),
    "purchase-orders": ("Pedidos de compra registrados", "integer", {"purchases"}),
    "receipts": ("Entradas físicas registradas", "integer", {"purchases"}),
    "incoming": ("Entradas efetivas registradas", "money", {"cash"}),
    "outgoing": ("Saídas efetivas registradas", "money", {"cash"}),
}


def consolidate(entries, fetch, start, end, currency, timezone):
    """Each entry already contains a separately authorized store request (or a gap)."""

    def load(entry):
        if entry["request"] is None:
            return {**entry, "result": None, "status": "Origem pendente de seleção"}
        try:
            result = fetch(entry["request"])
            status = (
                "Desatualizado"
                if result["meta"]["stale"]
                else "Carga parcial"
                if result["meta"]["partial"]
                else "Consultado"
            )
            return {**entry, "result": result, "status": status}
        except Exception:
            # Errors carry no source payloads or denied-store information.
            return {**entry, "result": None, "status": "Dados indisponíveis"}

    executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="bi-portfolio")
    futures = [executor.submit(load, entry) for entry in entries]
    try:
        completed, _ = wait(futures, timeout=PORTFOLIO_TIMEOUT)
        stores = [
            future.result()
            if future in completed
            else {**entry, "result": None, "status": "Tempo limite da consolidação"}
            for entry, future in zip(entries, futures, strict=True)
        ]
    finally:
        # Running calls retain their HTTP timeout; queued stores are cancelled.
        # Waiting here would defeat the response deadline.
        executor.shutdown(wait=False, cancel_futures=True)
    metrics, columns = [], [column("store_name", "Loja"), column("status", "Situação")]
    for entry in stores:
        result = entry["result"]
        entry["values"] = (
            {item["id"]: item["value"] for item in result["metrics"]} if result else {}
        )
    columns += [
        column("access_scope", "Escopo"),
        column("revenue_basis", "Base de receita"),
    ]
    public_rows = [
        {
            "id": entry["id"],
            "store_id": entry["id"],
            "store_name": entry["name"],
            "status": entry["status"],
            "access_scope": "Próprio"
            if entry["result"] and entry["result"]["meta"]["scope"] == "self"
            else "Loja",
            "revenue_basis": entry["result"]["meta"]["revenue_basis"]
            if entry["result"]
            else None,
        }
        for entry in stores
    ]
    for key, (label, format, topics) in FIELDS.items():
        eligible = [
            (index, entry)
            for index, entry in enumerate(stores)
            if topics & set(entry["allowed"])
        ]
        if not eligible:
            continue
        values = []
        for index, entry in eligible:
            value = entry["values"].get(key)
            if value is not None:
                parsed = Decimal(str(value))
                if parsed.is_finite():
                    values.append(parsed)
                    public_rows[index][key] = parsed
        # Missing eligible stores do not silently become zero in a network total.
        with localcontext() as decimals:
            decimals.prec = 50
            total = sum(values, Decimal(0)) if len(values) == len(eligible) else None
        context = f"Valor conhecido em {len(values)} de {len(eligible)} lojas com permissão para este indicador."
        if (
            key == "revenue"
            and len(
                {
                    entry["result"]["meta"]["revenue_basis"]
                    for _, entry in eligible
                    if entry["result"]
                }
            )
            > 1
        ):
            total = None
            context = "As bases de receita são diferentes; consulte por loja ou padronize a política antes de somar."
        metrics.append(metric(key, label, total, format, context))
        columns.append(column(key, label, format))
    by_id = {item["id"]: item["value"] for item in metrics}
    if "revenue" in by_id:
        with localcontext() as decimals:
            decimals.prec = 50
            revenue, count = by_id["revenue"], by_id.get("transactions")
            ticket = (
                revenue / count
                if revenue is not None and count is not None and count > 0
                else None
            )
        metrics.insert(
            2,
            metric(
                "weighted-ticket",
                "Ticket médio dos escopos autorizados",
                ticket,
                "money",
                "Receita autorizada total dividida pelos atendimentos autorizados; não soma médias de lojas.",
            ),
        )
    snapshots = [
        entry["result"]["meta"]["snapshot_at"] for entry in stores if entry["result"]
    ]
    result = report(
        metrics,
        tables=[
            table(
                "store-comparison",
                "Resultados por loja",
                columns,
                public_rows,
                description="Cada célula segue as permissões daquela loja. Abra a loja para consultar seus detalhes.",
            )
        ],
        notes=[
            "A consolidação inclui somente lojas autorizadas da rede selecionada e mantém o filtro de moeda.",
            "Clientes e SKUs são somas de observações por loja; não representam identidades unificadas entre origens.",
            "Tickets, taxas e unidades por atendimento não são somados. Saldos ausentes impedem um total financeiro completo.",
            "Lojas com múltiplas origens sem uma origem principal precisam de revisão; os ERPs nunca são somados automaticamente.",
        ],
    )
    result["meta"] = {
        "topic": "overview",
        "start": start,
        "end": end,
        "currency": currency,
        "timezone": timezone,
        "snapshot_at": min(snapshots) if snapshots else None,
        "source_success_at": None,
        "stale": any(
            entry["result"] and entry["result"]["meta"]["stale"] for entry in stores
        ),
        "partial": any(
            not entry["result"] or entry["result"]["meta"]["partial"]
            for entry in stores
        ),
        "revenue_basis": "per-store",
        "scope": "portfolio",
        "connection_id": None,
        "stores_count": len(stores),
    }
    return serializable(result)
