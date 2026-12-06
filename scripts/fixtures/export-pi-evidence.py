"""Read-only, identity-masked extraction. Run inside the specified source container.

Bank: pi-server-fastapi-1, DATABASE_URL. Inventory: pi-server-varejonline-bi-1,
KELP_INTEL_DATABASE_URL. No provider calls, credentials or source writes.
"""

import gzip, hashlib, json, os, sys
from datetime import datetime, timezone
from sqlalchemy import create_engine, text

mode = sys.argv[1]
url = os.environ["DATABASE_URL" if mode == "bank" else "KELP_INTEL_DATABASE_URL"]
result = {
    "format": 1,
    "captured_at": datetime.now(timezone.utc).isoformat(),
    "detail_window": {"start": "2026-09-18", "end": "2026-11-18"},
    "source": "pi-server/fastapi" if mode == "bank" else "pi-server/varejonline-bi",
    "masking": "No account numbers, credentials, counterparties, transaction narratives or customer identifiers.",
}
with create_engine(url).connect() as c:
    c.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
    c.execute(text("SET LOCAL statement_timeout='30s'"))

    def query(sql):
        return [dict(row) for row in c.execute(text(sql)).mappings()]

    if mode == "bank":
        result["account"] = {
            "key": "bank-inter-01",
            "provider": "banco_inter",
            "currency": "BRL",
            "label": "Conta bancária 01",
        }
        rows = query(
            'SELECT id,"dataTransacao" AS day,"tipoTransacao" AS category,"tipoOperacao" AS operation,valor AS signed_amount FROM transacaocontacorrente WHERE left("dataTransacao",10)<=\'2026-11-18\' ORDER BY "dataTransacao",id'
        )
        for row in rows:
            row["id"] = hashlib.sha256(
                ("fastapi-bank:" + row["id"]).encode()
            ).hexdigest()
        result["transactions"] = rows
        result["balances"] = []
        result["coverage"] = {
            "first": min(row["day"][:10] for row in rows),
            "through": "2026-11-18",
            "opening_balance_known": False,
            "complete_from_account_opening": False,
        }
    else:
        result["stock"] = query(
            "SELECT produto_id AS product_id,quantity,updated_at AS observed_at FROM storefront_stock WHERE user_id=2 AND entidade_id=1 ORDER BY produto_id"
        )
        result["history"] = query(
            "SELECT reference,color AS variant,day,quantity FROM storefront_inventory_day WHERE user_id=2 AND entidade_id=1 AND day BETWEEN '2026-09-18' AND '2026-11-18' ORDER BY day,reference,color"
        )
        # Only generic product identifiers/dimensions and values, never parties or credentials.
        result["products"] = query(
            'SELECT id,"codigoReferenciaBase" AS reference,cor AS variant,unidade AS unit,"custoReferencial" AS reference_cost,"estoqueMinimo" AS minimum,"estoqueMaximo" AS maximum FROM produto WHERE user_id=2 ORDER BY id'
        )
        result["receipts"] = query(
            'SELECT e.id,e."data",e.cancelado,e."idOperacao",i.id AS line_id,i.tipo AS bucket,i."idProduto" AS product_id,i.quantidade AS quantity,i."valorTotal" AS amount,i.unidade AS unit FROM entrada e JOIN entradaitem i ON i."idEntrada"=e.id AND i.user_id=e.user_id WHERE e.user_id=2 AND e."idEntidade"=1 ORDER BY e.id,i.id'
        )
        result["outbound"] = query(
            'SELECT s.id,s."data",s.cancelado,s."idOperacao",s."idPedido",i.id AS line_id,i."idProduto" AS product_id,i.quantidade AS quantity,i.unidade AS unit FROM saida s JOIN item i ON i."idSaida"=s.id AND i.user_id=s.user_id WHERE s.user_id=2 AND s."idEntidade"=1 ORDER BY s.id,i.id'
        )
        result["coverage"] = {
            "history_grain": "reference_and_variant",
            "sku_grain": "current_snapshot",
            "historical_sku_positions": False,
            "history_statistic": "daily_max_positive_physical",
        }
encoded = json.dumps(
    result, ensure_ascii=False, default=str, separators=(",", ":")
).encode()
sys.stdout.buffer.write(gzip.compress(encoded, mtime=0))
