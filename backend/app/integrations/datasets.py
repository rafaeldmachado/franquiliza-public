"""Route shared ERP reads and imports through an explicitly published connection."""

import hashlib

from sqlalchemy import Boolean, column, table, text
from sqlalchemy.orm import aliased

from ..erp_models import Party, Product, SourceRecord, SyncStream

# These views grant access only through the receiving store; underlying ERP rows
# keep their existing RLS policies, and publisher credentials are never projected.
_RECEIVER_SCOPE = """
    (current_user <> 'franquiliza_app'
     OR (reader.tenant_id = current_setting('app.tenant_id', true)
         AND reader.store_id = current_setting('app.store_id', true)))
"""

DATASET_ROUTES_VIEW = (
    """
CREATE OR REPLACE VIEW erp_dataset_routes WITH (security_barrier=true) AS
SELECT DISTINCT ON (reader.id, share.resource)
    reader.id AS connection_id, reader.tenant_id, reader.store_id, share.resource,
    publisher.id AS source_connection_id
FROM erp_dataset_shares share
JOIN connections publisher ON publisher.id=share.source_connection_id
JOIN stores publisher_store ON publisher_store.id=publisher.store_id
JOIN connections reader ON reader.provider=publisher.provider
    AND reader.upstream_namespace=publisher.upstream_namespace
    AND reader.id<>publisher.id AND reader.branch_id<>''
JOIN stores reader_store ON reader_store.id=reader.store_id
WHERE ((share.target_connection_id=reader.id)
    OR (share.brand_id=reader_store.storefront_brand_id
        AND share.brand_id=publisher_store.storefront_brand_id))
    AND NOT EXISTS (
        SELECT 1 FROM erp_dataset_shares outgoing
        WHERE outgoing.source_connection_id=reader.id AND outgoing.resource=share.resource
    )
    AND """
    + _RECEIVER_SCOPE
    + """
ORDER BY reader.id, share.resource, (share.target_connection_id IS NULL), share.id
"""
)

PARTY_SOURCES_VIEW = (
    """
CREATE OR REPLACE VIEW erp_party_sources WITH (security_barrier=true) AS
SELECT src.id, src.resource, src.external_id, src.payload, src.payload_hash,
    src.source_updated_at, src.observed_at, src.schema_version, src.mapping_version,
    src.mapping_error, reader.tenant_id, reader.store_id, reader.id AS connection_id
FROM connections reader
LEFT JOIN erp_dataset_routes route ON route.connection_id=reader.id AND route.resource='parties'
JOIN erp_source_records src ON src.connection_id=coalesce(route.source_connection_id,reader.id)
    AND src.resource='parties'
WHERE """
    + _RECEIVER_SCOPE
)

DIRECTORY_VIEW = (
    """
CREATE OR REPLACE VIEW erp_visible_parties WITH (security_barrier=true) AS
SELECT p.id, src.tenant_id, src.store_id, src.connection_id, p.attributes, p.references,
    p.updated_at, p.name, p.tax_id, p.roles, src.external_id, src.resource
FROM erp_party_sources src JOIN erp_parties p ON p.id=src.id
WHERE src.mapping_error IS NULL
UNION ALL
SELECT p.id, p.tenant_id, p.store_id, p.connection_id, p.attributes, p.references,
    p.updated_at, p.name, p.tax_id, p.roles, src.external_id, src.resource
FROM erp_source_records src JOIN erp_parties p ON p.id=src.id
JOIN connections reader ON reader.id=p.connection_id
WHERE src.resource<>'parties' AND src.mapping_error IS NULL
    AND """
    + _RECEIVER_SCOPE
)

CUSTOMER_DIRECTORY_VIEW = """
CREATE OR REPLACE VIEW crm_visible_customers WITH (security_barrier=true) AS
SELECT p.id, src.tenant_id, src.store_id, src.connection_id, p.attributes,
       p.name, p.tax_id, p.roles, src.external_id
FROM erp_party_sources src JOIN erp_parties p ON p.id=src.id
WHERE src.mapping_error IS NULL
"""

STREAMS_VIEW = """
CREATE OR REPLACE VIEW erp_visible_streams WITH (security_invoker=true) AS
SELECT s.id, s.resource, s.watermark, s.cycle_started_at, s.cursor, s.offset, s.status,
    s.next_poll_at, s.last_success_at, s.rows, s.error, s.last_page_hash, s.quarantine_count,
    s.tenant_id, s.store_id, s.connection_id, false AS shared
FROM erp_sync_streams s
WHERE NOT EXISTS (SELECT 1 FROM erp_dataset_routes route
    WHERE route.connection_id=s.connection_id AND route.resource=s.resource)
UNION ALL
SELECT s.id, s.resource, s.watermark, s.cycle_started_at, '{}'::jsonb, s.offset, s.status,
    s.next_poll_at, s.last_success_at, s.rows, s.error, NULL, s.quarantine_count,
    s.tenant_id, s.store_id, s.connection_id, true AS shared
FROM erp_shared_stream_checkpoints s
"""

# This bridge exposes only checkpoints reached via an effective route. A shared
# resource has one checkpoint even when its recipients are in different tenants.
SHARED_STREAMS_VIEW = """
CREATE OR REPLACE VIEW erp_shared_stream_checkpoints WITH (security_barrier=true) AS
SELECT s.id, s.resource, s.watermark, s.cycle_started_at, s.offset, s.status,
    s.next_poll_at, s.last_success_at, s.rows, s.error, s.quarantine_count,
    route.tenant_id, route.store_id, route.connection_id
FROM erp_dataset_routes route
JOIN erp_sync_streams s ON s.connection_id=route.source_connection_id AND s.resource=route.resource
"""

PRODUCT_SOURCES_VIEW = (
    """
CREATE OR REPLACE VIEW erp_product_sources WITH (security_barrier=true) AS
SELECT src.id, src.tenant_id, src.store_id, src.connection_id,
    src.resource, src.external_id, src.payload, src.payload_hash,
    src.source_updated_at, src.observed_at, src.schema_version, src.mapping_version,
    src.mapping_error
FROM erp_source_records src
JOIN connections reader ON reader.id=src.connection_id
WHERE src.resource IN ('products', 'services')
  AND NOT EXISTS (
      SELECT 1 FROM erp_dataset_routes route
      WHERE route.connection_id=src.connection_id AND route.resource=src.resource
  )
  AND """
    + _RECEIVER_SCOPE
    + """
UNION ALL
SELECT md5(route.connection_id || ':products:' || src.external_id)::uuid::text::varchar AS id,
    route.tenant_id, route.store_id, route.connection_id,
    src.resource, src.external_id, src.payload, src.payload_hash,
    src.source_updated_at, src.observed_at, src.schema_version, src.mapping_version,
    src.mapping_error
FROM erp_dataset_routes route
JOIN erp_source_records src ON src.connection_id=route.source_connection_id
    AND src.resource='products'
WHERE route.resource='products'
"""
)

_PRODUCTS_FIELDS = ", ".join(
    f"p.{item.name}"
    for item in Product.__table__.columns
    if item.name not in {"id", "tenant_id", "store_id", "connection_id"}
)
VISIBLE_PRODUCTS_VIEW = f"""
CREATE OR REPLACE VIEW erp_visible_products WITH (security_barrier=true) AS
SELECT src.id, src.tenant_id, src.store_id, src.connection_id, {_PRODUCTS_FIELDS}
FROM erp_source_records src
JOIN erp_products p ON p.id=src.id
JOIN connections reader ON reader.id=src.connection_id
WHERE src.mapping_error IS NULL AND src.resource IN ('products', 'services')
  AND NOT EXISTS (
      SELECT 1 FROM erp_dataset_routes route
      WHERE route.connection_id=src.connection_id AND route.resource=src.resource
  )
  AND {_RECEIVER_SCOPE}
UNION ALL
SELECT md5(route.connection_id || ':products:' || src.external_id)::uuid::text::varchar,
       route.tenant_id, route.store_id, route.connection_id, {_PRODUCTS_FIELDS}
FROM erp_dataset_routes route
JOIN erp_source_records src ON src.connection_id=route.source_connection_id
    AND src.resource='products' AND src.mapping_error IS NULL
JOIN erp_products p ON p.id=src.id
WHERE route.resource='products'
"""


DATASET_VIEWS = (
    DATASET_ROUTES_VIEW,
    PARTY_SOURCES_VIEW,
    PRODUCT_SOURCES_VIEW,
    VISIBLE_PRODUCTS_VIEW,
    DIRECTORY_VIEW,
    CUSTOMER_DIRECTORY_VIEW,
    SHARED_STREAMS_VIEW,
    STREAMS_VIEW,
)


def upstream_namespace(company):
    """Only a company identifier returned by the authenticated ERP is accepted."""
    if not isinstance(company, str) or not company.strip():
        return None
    return hashlib.sha256(company.strip().encode()).hexdigest()


def shared_resources(db, connection_id):
    return set(
        db.scalars(
            text("""
        SELECT resource FROM erp_dataset_routes WHERE connection_id=:connection
    """),
            {"connection": connection_id},
        )
    )


def dataset_routes(db, tenant, store):
    return db.execute(
        text("""
        SELECT connection_id, resource, source_connection_id FROM erp_dataset_routes
        WHERE tenant_id=:tenant AND store_id=:store
        ORDER BY connection_id, resource
    """),
        {"tenant": tenant, "store": store},
    ).all()


def product_recipients(db, publisher):
    return db.execute(
        text("""
        SELECT DISTINCT tenant_id, store_id FROM erp_dataset_routes
        WHERE source_connection_id = :publisher AND resource = 'products'
        ORDER BY tenant_id, store_id
    """),
        {"publisher": publisher},
    ).all()


VISIBLE_PARTIES = table(
    "erp_visible_parties", *(column(c.name, c.type) for c in Party.__table__.columns)
)
VISIBLE_STREAMS = table(
    "erp_visible_streams",
    *(column(c.name, c.type) for c in SyncStream.__table__.columns),
    column("shared", Boolean),
)


VisibleProduct = aliased(
    Product,
    table(
        "erp_visible_products",
        *(column(c.name, c.type) for c in Product.__table__.columns),
    ),
    adapt_on_names=True,
)
VisibleProductSource = aliased(
    SourceRecord,
    table(
        "erp_product_sources",
        *(column(c.name, c.type) for c in SourceRecord.__table__.columns),
    ),
    adapt_on_names=True,
)
