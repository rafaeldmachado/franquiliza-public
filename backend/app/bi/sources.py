"""Explicit, scoped PostgreSQL extracts; private JSON/PII is never copied wholesale."""

from .bank_source import FINANCE as BANK_FINANCE
from ..integrations.reporting import SALES_SELECT, RECEIPTS_SELECT

VALID = "JOIN erp_source_records src ON src.id=d.id AND src.mapping_error IS NULL"
SCOPE = "d.tenant_id=:tenant AND d.store_id=:store"

# Table/schema/query. Column order is the bounded CSV bulk-load contract.
SOURCES = {
    "sales": (
        "id VARCHAR, day DATE, seller VARCHAR, customer VARCHAR, amount DECIMAL(28,8), units DECIMAL(28,8)",
        """SELECT source_id, (data->>'date')::date, coalesce(data->>'seller',''),
        coalesce(data->>'customer',''), (data->>'net')::numeric,
        coalesce((data->>'units')::numeric,0) FROM records d
        WHERE """
        + SCOPE
        + " AND kind='sale'",
    ),
    "bi_sales": (
        """id VARCHAR, connection_id VARCHAR, external_id VARCHAR, day DATE,
        occurred_at TIMESTAMPTZ, currency VARCHAR, number VARCHAR, canceled BOOLEAN,
        seller_id VARCHAR, seller_name VARCHAR, customer_id VARCHAR, customer_name VARCHAR,
        commercial_net DECIMAL(28,8), adjusted_net DECIMAL(28,8), units DECIMAL(28,8),
        cost DECIMAL(28,8), unknown_cost_lines BIGINT, discounts DECIMAL(28,8),
        exchange_credit DECIMAL(28,8), card_fees DECIMAL(28,8), gross DECIMAL(28,8),
        item_discount DECIMAL(28,8), order_discount DECIMAL(28,8), freight DECIMAL(28,8),
        source_net DECIMAL(28,8), exchange_tender DECIMAL(28,8), provision_id VARCHAR, header_discount DECIMAL(28,8)""",
        """SELECT id,connection_id,external_id,business_date,occurred_at,currency,number,canceled,
        seller_external_id,seller_name,customer_external_id,customer_name,
        commercial_net,legacy_bi_net,units,cost_total,unknown_cost_lines,line_discount,
        advance_tender,card_fees,legacy_gross,item_discount,order_discount_allocated,freight,
        net_after_exchange_tenders,exchange_tender,provision_external_id,header_discount
        FROM ("""
        + SALES_SELECT
        + ") d WHERE "
        + SCOPE,
    ),
    "bi_lines": (
        """id VARCHAR, document_id VARCHAR, connection_id VARCHAR, product_id VARCHAR,
        product_resource VARCHAR, description VARCHAR, unit VARCHAR, quantity DECIMAL(28,8),
        amount DECIMAL(28,8), discount DECIMAL(28,8), cost DECIMAL(28,8), bucket VARCHAR,
        location_id VARCHAR, kind VARCHAR, day DATE, currency VARCHAR, canceled BOOLEAN""",
        """SELECT l.id,l.document_id,l.connection_id,l.product_external_id,
        coalesce(l.references->'product'->>'resource','products'),l.description,l.unit,
        l.quantity,l.total,l.discount,l.cost,l.attributes->>'source_bucket',
        d.location_external_id,d.kind,d.business_date,d.currency,d.status='canceled'
        FROM erp_document_lines l JOIN erp_documents d ON d.id=l.document_id
        """
        + VALID
        + " WHERE "
        + SCOPE,
    ),
    "bi_products": (
        """connection_id VARCHAR, resource VARCHAR, external_id VARCHAR, name VARCHAR,
        sku VARCHAR, unit VARCHAR, tracking_mode VARCHAR, active BOOLEAN,
        reference_cost DECIMAL(28,8), variants JSON, classifications JSON""",
        """SELECT d.connection_id,src.resource,src.external_id,d.name,d.sku,d.unit,
        d.tracking_mode,d.active,
        CASE WHEN d.attributes->>'reference_cost' ~ '^-?[0-9]+([.][0-9]+)?$'
        THEN (d.attributes->>'reference_cost')::numeric ELSE NULL END,
        d.variant_attributes::text,d.classifications::text
        FROM erp_visible_products d JOIN erp_product_sources src ON src.id=d.id
        WHERE """
        + SCOPE,
    ),
    "bi_inventory": (
        """id VARCHAR, connection_id VARCHAR, product_id VARCHAR, location_id VARCHAR,
        kind VARCHAR, as_of DATE, observed_on DATE, on_hand DECIMAL(28,8),
        reserved DECIMAL(28,8), available DECIMAL(28,8), minimum DECIMAL(28,8),
        maximum DECIMAL(28,8), in_transit DECIMAL(28,8)""",
        """SELECT d.id,d.connection_id,d.product_external_id,d.location_external_id,
        d.balance_type,d.as_of,timezone(:timezone,src.observed_at)::date,d.on_hand,
        d.reserved,d.available,d.minimum,d.maximum,d.in_transit
        FROM erp_inventory_balances d """
        + VALID
        + " WHERE "
        + SCOPE,
    ),
    "bi_obligations": (
        """id VARCHAR, connection_id VARCHAR, external_id VARCHAR, direction VARCHAR,
        party_id VARCHAR, number VARCHAR, installment INTEGER, installments INTEGER,
        issued_on DATE, due_date DATE, currency VARCHAR, principal DECIMAL(28,8),
        settled DECIMAL(28,8), outstanding DECIMAL(28,8), status VARCHAR, provision_id VARCHAR""",
        """SELECT d.id,d.connection_id,src.external_id,d.direction,d.party_external_id,
        d.document_number,d.installment_number,d.installment_count,d.issued_on,
        d.due_date,d.currency,d.principal,d.settled_amount,d.outstanding,d.status,d.references->'provision'->>'external_id'
        FROM erp_obligations d """
        + VALID
        + " WHERE "
        + SCOPE,
    ),
    "bi_receipts": (
        """id VARCHAR, connection_id VARCHAR, obligation_id VARCHAR, kind VARCHAR,
        method VARCHAR, scheduled_on DATE, installment INTEGER, installments INTEGER,
        gross DECIMAL(28,8), net DECIMAL(28,8), fee DECIMAL(28,8)""",
        """SELECT id,connection_id,obligation_id,kind,method,scheduled_on,
        installment_number,installment_count,gross,net,fee FROM ("""
        + RECEIPTS_SELECT
        + ") d WHERE "
        + SCOPE,
    ),
    "bi_payments": (
        """id VARCHAR, connection_id VARCHAR, direction VARCHAR, currency VARCHAR,
        amount DECIMAL(28,8), occurred_at TIMESTAMPTZ, status VARCHAR, method VARCHAR""",
        """SELECT d.id,d.connection_id,d.direction,d.currency,d.amount,d.occurred_at,
        d.status,d.method FROM erp_payments d """
        + VALID
        + " WHERE "
        + SCOPE,
    ),
    "bi_bank_accounts": (
        "id VARCHAR, currency VARCHAR, fraction DECIMAL(12,10), history_basis VARCHAR",
        """SELECT a.id,a.currency,d.fraction,a.attributes->>'history_basis'
        FROM erp_bank_account_allocations d JOIN erp_bank_accounts a ON a.id=d.account_id AND a.tenant_id=d.tenant_id
        WHERE a.account_type IN ('deposit','cash') AND NOT (a.attributes ? 'balance_feed_id') AND """
        + SCOPE,
    ),
    "bi_inventory_aggregates": (
        "id VARCHAR, connection_id VARCHAR, location_id VARCHAR, grain_key VARCHAR, dimensions JSON, as_of DATE, statistic VARCHAR, quantity_kind VARCHAR, quantity DECIMAL(28,8), unit VARCHAR",
        """SELECT d.id,d.connection_id,d.location_external_id,d.grain_key,d.dimensions::text,d.as_of,d.statistic,d.quantity_kind,d.quantity,d.unit
        FROM erp_inventory_aggregates d """
        + VALID
        + " WHERE "
        + SCOPE,
    ),
    "bi_finance": (
        """id VARCHAR, kind VARCHAR, direction VARCHAR, currency VARCHAR,
        amount DECIMAL(28,8), day DATE, status VARCHAR, description VARCHAR,
        account_id VARCHAR, external_reference VARCHAR, updated_at TIMESTAMPTZ""",
        BANK_FINANCE,
    ),
    "bi_parties": (
        """connection_id VARCHAR, external_id VARCHAR, name VARCHAR,
        email_consent BOOLEAN, sms_consent BOOLEAN, whatsapp_consent BOOLEAN,
        party_id VARCHAR, document VARCHAR, emails JSON, phones JSON, deleted BOOLEAN""",
        # Reports join parties only by these references. An ERP directory holds the
        # whole network register (1.29M Varejonline parties for one store), so the
        # snapshot loads referenced parties only. The array filter is leakproof and
        # reaches the source-record index inside the security-barrier view; a join
        # or EXISTS cannot, and scans the full register.
        """WITH referenced AS (
            SELECT party_external_id AS external_id FROM erp_documents
            WHERE tenant_id=:tenant AND store_id=:store AND party_external_id IS NOT NULL
            UNION
            SELECT party_external_id FROM erp_obligations
            WHERE tenant_id=:tenant AND store_id=:store AND party_external_id IS NOT NULL
            UNION
            SELECT data->>'customer_id' FROM records
            WHERE tenant_id=:tenant AND store_id=:store AND kind='crm_contact'
        )
        SELECT d.connection_id,d.external_id,d.name,
        d.attributes->'email_consent'='true'::jsonb,
        d.attributes->'sms_consent'='true'::jsonb,
        d.attributes->'whatsapp_consent'='true'::jsonb,d.id,d.tax_id,
        coalesce(d.attributes->'emails','[]'::jsonb)::text,coalesce(d.attributes->'phones','[]'::jsonb)::text,
        coalesce(d.attributes->'deleted'='true'::jsonb,false)
        FROM erp_visible_parties d WHERE """
        + SCOPE
        + """ AND d.resource='parties'
        AND d.external_id = ANY(ARRAY(SELECT external_id FROM referenced))""",
    ),
    "bi_sellers": (
        "connection_id VARCHAR, external_id VARCHAR, party_id VARCHAR, name VARCHAR, active BOOLEAN",
        """SELECT d.connection_id,src.external_id,d.id,d.name,
        coalesce(d.attributes->'active'='true'::jsonb,false)
        FROM erp_parties d """
        + VALID
        + " WHERE "
        + SCOPE
        + " AND src.resource='sellers'",
    ),
    "bi_purchases": (
        """id VARCHAR, connection_id VARCHAR, kind VARCHAR, day DATE, currency VARCHAR,
        party_id VARCHAR, number VARCHAR, amount DECIMAL(28,8), status VARCHAR""",
        """SELECT d.id,d.connection_id,d.kind,d.business_date,d.currency,
        d.party_external_id,d.number,d.total,d.status FROM erp_documents d """
        + VALID
        + " WHERE "
        + SCOPE
        + " AND d.kind IN ('purchase_order','inbound_movement')",
    ),
    "bi_targets": (
        "month VARCHAR, currency VARCHAR, amount DECIMAL(28,8)",
        """SELECT source_id,coalesce(data->>'currency','BRL'),
        CASE WHEN data->>'amount' ~ '^[0-9]+([.][0-9]+)?$' THEN (data->>'amount')::numeric END
        FROM records d WHERE """
        + SCOPE
        + " AND kind='target'",
    ),
    "bi_links": (
        "connection_id VARCHAR, external_id VARCHAR, subject VARCHAR",
        """SELECT data->>'connection_id',data->>'external_id',data->>'subject'
        FROM records d WHERE """
        + SCOPE
        + " AND kind='erp_identity_link' AND data->>'resource'='sellers'",
    ),
    "bi_streams": (
        """connection_id VARCHAR, resource VARCHAR, status VARCHAR,
        last_success_at TIMESTAMPTZ, quarantine_count BIGINT, next_poll_at TIMESTAMPTZ""",
        """SELECT d.connection_id,d.resource,d.status,d.last_success_at,d.quarantine_count,d.next_poll_at
        FROM erp_visible_streams d WHERE """
        + SCOPE,
    ),
    "bi_errors": (
        "connection_id VARCHAR, resource VARCHAR, errors BIGINT",
        "SELECT d.connection_id,d.resource,count(*) FROM erp_source_records d WHERE "
        + SCOPE
        + " AND resource<>'parties' AND mapping_error IS NOT NULL GROUP BY d.connection_id,d.resource"
        + " UNION ALL SELECT d.connection_id,d.resource,count(*) FROM erp_party_sources d WHERE "
        + SCOPE
        + " AND mapping_error IS NOT NULL GROUP BY d.connection_id,d.resource",
    ),
}
