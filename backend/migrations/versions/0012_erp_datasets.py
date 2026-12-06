"""Register explicitly shared ERP resources and store-scoped read projections."""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE connections ADD COLUMN upstream_namespace VARCHAR")
    op.execute("""
        CREATE TABLE erp_dataset_shares (
            id VARCHAR PRIMARY KEY,
            source_connection_id VARCHAR NOT NULL REFERENCES connections(id),
            resource VARCHAR NOT NULL,
            target_connection_id VARCHAR REFERENCES connections(id),
            brand_id VARCHAR REFERENCES storefront_brands(id),
            CONSTRAINT ck_erp_dataset_share_audience
                CHECK ((target_connection_id IS NULL) <> (brand_id IS NULL)),
            CONSTRAINT ck_erp_dataset_share_distinct_connection
                CHECK (source_connection_id <> target_connection_id),
            UNIQUE (target_connection_id, resource),
            UNIQUE (source_connection_id, resource, brand_id)
        )
    """)


def downgrade():
    raise RuntimeError("Restore a verified backup to downgrade the ERP dataset schema")
