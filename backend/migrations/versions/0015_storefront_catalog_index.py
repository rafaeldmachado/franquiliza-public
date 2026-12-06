"""Add store-scoped current stock and storefront read indexes."""

from alembic import op
from sqlalchemy import text

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade():
    # Concurrent creation allows the live ERP worker to keep writing stock.
    with op.get_context().autocommit_block():
        usable = op.get_bind().scalar(
            text("""
            SELECT indisvalid FROM pg_index
            WHERE indexrelid = to_regclass('public.ix_erp_balance_current_store_stock')
        """)
        )
        if usable is False:
            op.execute(
                "DROP INDEX CONCURRENTLY public.ix_erp_balance_current_store_stock"
            )
        op.execute("""
            CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_erp_balance_current_store_stock
            ON erp_inventory_balances (tenant_id, store_id, connection_id, location_external_id)
            INCLUDE (id, product_external_id)
            WHERE balance_type = 'operational_current' AND (on_hand >= 1 OR available > 0)
        """)
    op.execute("""
        CREATE TABLE storefront_catalog_state (
            store_id VARCHAR PRIMARY KEY,
            tenant_id VARCHAR NOT NULL,
            revision VARCHAR NOT NULL,
            requested_at TIMESTAMPTZ NOT NULL,
            published_revision VARCHAR,
            scope JSONB,
            facet_options JSONB,
            FOREIGN KEY (store_id, tenant_id) REFERENCES stores (id, tenant_id) ON DELETE CASCADE,
            CONSTRAINT uq_storefront_catalog_scope UNIQUE (store_id, tenant_id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_storefront_catalog_pending
        ON storefront_catalog_state (requested_at, store_id)
        WHERE published_revision IS DISTINCT FROM revision
    """)
    op.execute("""
        CREATE TABLE storefront_catalog_variants (
            store_id VARCHAR NOT NULL,
            position INTEGER NOT NULL,
            tenant_id VARCHAR NOT NULL,
            product_id VARCHAR NOT NULL,
            record_id VARCHAR NOT NULL,
            group_key VARCHAR NOT NULL,
            stock NUMERIC(28, 8) NOT NULL,
            name_rank INTEGER NOT NULL,
            search_terms TEXT[] NOT NULL,
            facets JSONB NOT NULL,
            PRIMARY KEY (store_id, position),
            FOREIGN KEY (store_id, tenant_id)
                REFERENCES storefront_catalog_state (store_id, tenant_id) ON DELETE CASCADE
        )
    """)
    op.execute("""
        INSERT INTO storefront_catalog_state (store_id, tenant_id, revision, requested_at)
        SELECT DISTINCT s.id, s.tenant_id, 'initial', now()
        FROM stores s
        JOIN tenants t ON t.id = s.tenant_id
        JOIN connections c ON c.store_id = s.id AND c.tenant_id = s.tenant_id
        WHERE CAST(t.modules AS JSONB) ? 'catalog'
    """)


def downgrade():
    raise RuntimeError(
        "Restore a verified backup to downgrade the storefront index schema"
    )
