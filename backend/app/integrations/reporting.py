"""Stable fact views for Grafana/BI. Relations aggregate before joins to prevent fan-out."""

from datetime import date
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from ..auth import authorize, identity
from ..db import tenant_session
from .api import serialize

# Resolve each sale's unique customer through the scoped directory by source key.
# A plain join can rescan the security-barrier view for every sale on a cold database.
SALES_SELECT = """SELECT d.id, d.tenant_id, d.store_id, d.connection_id, s.external_id,
 d.business_date, d.occurred_at, d.currency, d.number, d.status,
 d.status='canceled' AS canceled, d.party_external_id AS customer_external_id,
 d.references->'seller'->>'external_id' AS seller_external_id,
 coalesce(customer.name,d.attributes->>'party_name') AS customer_name,
 coalesce(seller.name,d.attributes->>'seller_name') AS seller_name,
 d.total AS commercial_net, d.discount AS header_discount,
 d.total + coalesce(l.line_discount,0) AS legacy_gross,
 (d.attributes->>'net_after_exchange_tenders')::numeric AS net_after_exchange_tenders,
 (d.attributes->>'advance_tender')::numeric AS advance_tender,
 (d.attributes->>'exchange_tender')::numeric AS exchange_tender,
 (d.attributes->>'voucher_tender')::numeric AS voucher_tender,
 (d.attributes->>'gift_tender')::numeric AS gift_tender,
 (d.attributes->>'legacy_bi_net')::numeric AS legacy_bi_net,
 (d.attributes->>'freight')::numeric AS freight,
 l.units,l.line_count,l.cost_total,l.unknown_cost_lines,l.line_discount,l.item_discount,l.order_discount_allocated,
 r.scheduled_gross,r.scheduled_net,r.card_fees,r.first_receipt_on,r.last_receipt_on,
 d.references->'provision'->>'external_id' AS provision_external_id,
 s.observed_at
FROM erp_documents d JOIN erp_source_records s ON s.id=d.id AND s.mapping_error IS NULL
LEFT JOIN LATERAL (
 SELECT sum(quantity) FILTER (WHERE attributes->>'source_bucket'='itens') AS units,
        count(*) AS line_count,sum(cost) AS cost_total,count(*) FILTER(WHERE cost IS NULL) AS unknown_cost_lines,
        sum(discount) AS line_discount,sum((attributes->>'item_discount')::numeric) AS item_discount,
        sum((attributes->>'order_discount_allocated')::numeric) AS order_discount_allocated
 FROM erp_document_lines WHERE document_id=d.id AND connection_id=d.connection_id
) l ON true
LEFT JOIN LATERAL (
 SELECT sum(pc.gross) AS scheduled_gross,sum(pc.net) AS scheduled_net,
        sum(pc.gross-pc.net) FILTER(WHERE pc.kind='expected_card_receipt') AS card_fees,
        min(pc.scheduled_on) AS first_receipt_on,max(pc.scheduled_on) AS last_receipt_on
 FROM erp_obligations o JOIN erp_source_records os ON os.id=o.id AND os.mapping_error IS NULL
 JOIN erp_payment_components pc ON pc.obligation_id=o.id
 WHERE o.connection_id=d.connection_id AND o.direction='receivable'
       AND o.references->'provision'->>'external_id'=d.references->'provision'->>'external_id'
) r ON true
LEFT JOIN LATERAL (
 SELECT p.name FROM erp_visible_parties p
 WHERE p.connection_id=d.connection_id AND p.resource='parties'
       AND p.external_id=d.party_external_id
 LIMIT 1
) customer ON true
LEFT JOIN erp_source_records ss ON ss.connection_id=d.connection_id AND ss.resource='sellers' AND ss.external_id=d.references->'seller'->>'external_id' AND ss.mapping_error IS NULL
LEFT JOIN erp_parties seller ON seller.id=ss.id
WHERE d.kind='sales_order'
"""
SALES_VIEW = (
    "CREATE OR REPLACE VIEW erp_reporting_sales WITH (security_invoker=true) AS\n"
    + SALES_SELECT
)
RECEIPTS_SELECT = """SELECT pc.id,pc.tenant_id,pc.store_id,pc.connection_id,pc.obligation_id,
       o.references->'provision'->>'external_id' AS provision_external_id,
       o.party_external_id, o.direction, pc.kind,pc.method,pc.scheduled_on,
       pc.installment_number,pc.installment_count,pc.gross,pc.net,
       CASE WHEN pc.kind='expected_card_receipt' THEN pc.gross-pc.net ELSE NULL END AS fee,
       pc.references
FROM erp_payment_components pc JOIN erp_obligations o ON o.id=pc.obligation_id
JOIN erp_source_records s ON s.id=o.id AND s.mapping_error IS NULL
"""
RECEIPTS_VIEW = (
    "CREATE OR REPLACE VIEW erp_reporting_receipts WITH (security_invoker=true) AS\n"
    + RECEIPTS_SELECT
)
router = APIRouter(prefix="/api/v1/stores/{store_id}/erp/reports")


@router.get("/{report}")
def facts(
    store_id: str,
    report: str,
    since: date,
    until: date,
    after: str = "",
    limit: int = Query(default=100, ge=1, le=500),
    c=Depends(identity),
):
    if since > until:
        raise HTTPException(422, "Período inválido")
    access = authorize(c, store_id, "erp:read")
    if report not in ("sales", "receipts"):
        raise HTTPException(404)
    view, date_field = (
        ("erp_reporting_sales", "business_date")
        if report == "sales"
        else ("erp_reporting_receipts", "scheduled_on")
    )
    with tenant_session(access) as db:
        rows = (
            db.execute(
                text(
                    f"SELECT * FROM {view} WHERE tenant_id=:tenant AND store_id=:store "
                    f"AND {date_field} BETWEEN :since AND :until AND id>:after ORDER BY id LIMIT :limit"
                ),
                {
                    "tenant": access.tenant_id,
                    "store": store_id,
                    "since": since,
                    "until": until,
                    "after": after,
                    "limit": limit + 1,
                },
            )
            .mappings()
            .all()
        )
        return {
            "items": [serialize(dict(row)) for row in rows[:limit]],
            "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None,
        }


@router.get("/metrics/{report}")
def metrics(
    store_id: str,
    report: str,
    since: date,
    until: date,
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    c=Depends(identity),
):
    from .grafana import QUERIES

    if report not in QUERIES:
        raise HTTPException(404)
    if since > until:
        raise HTTPException(422, "Período inválido")
    access = authorize(c, store_id, "erp:read")
    with tenant_session(access) as db:
        db.execute(text("SET LOCAL statement_timeout='10s'"))
        query = (
            "SELECT * FROM ("
            + QUERIES[report]
            + ") report_rows LIMIT :limit OFFSET :offset"
        )
        rows = (
            db.execute(
                text(query),
                {
                    "tenant": access.tenant_id,
                    "store": store_id,
                    "since": since,
                    "until": until,
                    "limit": limit + 1,
                    "offset": offset,
                },
            )
            .mappings()
            .all()
        )
        return {
            "items": [serialize(dict(row)) for row in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit else None,
        }
