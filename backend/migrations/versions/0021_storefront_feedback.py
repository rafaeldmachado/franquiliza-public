"""Add storefront preferences and brand catalog configuration."""

from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE storefront_brands ADD COLUMN catalog_normalization json")
    op.execute(
        "ALTER TABLE storefront_catalog_variants ADD COLUMN has_photo boolean NOT NULL DEFAULT false"
    )
    op.execute("""
        UPDATE storefront_catalog_state
        SET published_revision = NULL, requested_at = now()
    """)

    op.execute("""
        CREATE TABLE storefront_customers (
            tenant_id varchar NOT NULL, store_id varchar NOT NULL, device varchar NOT NULL,
            phone_key varchar NOT NULL, phone_encrypted varchar NOT NULL, marketing_at timestamptz,
            PRIMARY KEY (tenant_id, store_id, device),
            FOREIGN KEY (store_id, tenant_id) REFERENCES stores (id, tenant_id) ON DELETE CASCADE
        )
    """)
    op.execute(
        "CREATE INDEX ix_storefront_customers_phone ON storefront_customers (tenant_id, store_id, phone_key)"
    )
    op.execute("""
        CREATE TABLE storefront_likes (
            tenant_id varchar NOT NULL, store_id varchar NOT NULL, device varchar NOT NULL,
            product varchar NOT NULL, name varchar NOT NULL, created_at timestamptz NOT NULL,
            PRIMARY KEY (tenant_id, store_id, device, product),
            FOREIGN KEY (tenant_id, store_id, device)
                REFERENCES storefront_customers (tenant_id, store_id, device) ON DELETE CASCADE
        )
    """)
    op.execute(
        "CREATE INDEX ix_storefront_likes_product ON storefront_likes (tenant_id, store_id, product)"
    )
    for table in ("storefront_customers", "storefront_likes"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        scope = "tenant_id = current_setting('app.tenant_id', true) AND store_id = current_setting('app.store_id', true)"
        op.execute(
            f"CREATE POLICY storefront_customer_scope ON {table} USING ({scope}) WITH CHECK ({scope})"
        )


def downgrade():
    raise RuntimeError(
        "Restore a verified backup before downgrading storefront feedback"
    )
