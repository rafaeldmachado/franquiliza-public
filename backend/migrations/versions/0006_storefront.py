"""Shared storefront brands and scoped product assets."""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE storefront_brands (
            id VARCHAR(60) PRIMARY KEY,
            name VARCHAR(100) NOT NULL,
            theme JSON NOT NULL,
            asset_prefix VARCHAR(120) NOT NULL,
            version INTEGER NOT NULL
        )
    """)
    op.execute("""
        CREATE TABLE storefront_brand_changes (
            brand_id VARCHAR(60) REFERENCES storefront_brands(id),
            version INTEGER NOT NULL,
            subject VARCHAR NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            PRIMARY KEY (brand_id, version)
        )
    """)
    op.execute("""
        ALTER TABLE stores ADD COLUMN storefront_brand_id VARCHAR(60)
            REFERENCES storefront_brands(id)
    """)
    op.execute(
        "CREATE INDEX ix_stores_storefront_brand_id ON stores (storefront_brand_id)"
    )
    op.execute("""
        ALTER TABLE records ADD CONSTRAINT uq_record_store_scope UNIQUE (id, tenant_id, store_id)
    """)
    op.execute("""
        CREATE TABLE storefront_product_assets (
            product_id VARCHAR PRIMARY KEY,
            tenant_id VARCHAR NOT NULL,
            store_id VARCHAR NOT NULL,
            source_url VARCHAR(2048),
            digest VARCHAR(64),
            content BYTEA,
            FOREIGN KEY (product_id, tenant_id, store_id)
                REFERENCES records(id, tenant_id, store_id) ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE TABLE storefront_asset_keys (
            store_id VARCHAR PRIMARY KEY,
            tenant_id VARCHAR NOT NULL,
            subject VARCHAR NOT NULL,
            digest VARCHAR(64) NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL,
            FOREIGN KEY (store_id, tenant_id) REFERENCES stores(id, tenant_id)
        )
    """)


def downgrade():
    raise RuntimeError(
        "Restore a verified backup; destructive downgrade is not automatic"
    )
